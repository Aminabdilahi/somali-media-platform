"""Secure subprocess execution.

* argv lists only - ``shell=True`` is never used;
* stdin is closed so a command can never block waiting for input;
* output is streamed line by line to a callback (for progress views);
* cooperative cancellation kills the whole process tree;
* timeouts are enforced;
* elevation is delegated to :mod:`privileges` (UAC / polkit).
"""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from typing import Callable

from ..core.errors import CancelledError, CommandError
from ..core.models import CommandSpec
from .privileges import wrap_for_elevation

log = logging.getLogger(__name__)

OutputCallback = Callable[[str], None]


class CancelToken:
    def __init__(self) -> None:
        self._event = threading.Event()
        self._callbacks: list[Callable[[], None]] = []
        self._lock = threading.Lock()

    def cancel(self) -> None:
        with self._lock:
            self._event.set()
            cbs = list(self._callbacks)
        for cb in cbs:
            try:
                cb()
            except Exception:  # pragma: no cover - defensive
                log.exception("cancel callback failed")

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def raise_if_cancelled(self) -> None:
        if self.cancelled:
            raise CancelledError()

    def on_cancel(self, cb: Callable[[], None]) -> None:
        with self._lock:
            self._callbacks.append(cb)
            already = self._event.is_set()
        if already:
            cb()

    def remove(self, cb: Callable[[], None]) -> None:
        with self._lock:
            if cb in self._callbacks:
                self._callbacks.remove(cb)


@dataclass
class CommandResult:
    returncode: int
    output: str
    duration: float
    output_captured: bool = True


def _base_env(extra: dict[str, str] | None) -> dict[str, str]:
    env = dict(os.environ)
    if not sys.platform.startswith("win"):
        # Parsers expect untranslated output.
        env["LC_ALL"] = "C.UTF-8"
        env["LANG"] = "C.UTF-8"
        env["DEBIAN_FRONTEND"] = "noninteractive"
        # A PyInstaller build sets LD_LIBRARY_PATH to its private libraries;
        # system tools must run with the original value.
        if getattr(sys, "frozen", False):
            orig = os.environ.get("LD_LIBRARY_PATH_ORIG")
            if orig is not None:
                env["LD_LIBRARY_PATH"] = orig
            else:
                env.pop("LD_LIBRARY_PATH", None)
    if extra:
        env.update(extra)
    return {k: v for k, v in env.items() if v is not None}


# How long to keep reading output after the process has exited (or was stopped).
_EXITED_DRAIN = 10.0
_STOPPED_DRAIN = 2.0


def _kill_tree(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        if sys.platform.startswith("win"):
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
        else:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, OSError, subprocess.SubprocessError):
        try:
            proc.kill()
        except OSError:
            pass


def run(
    spec: CommandSpec,
    *,
    cancel: CancelToken | None = None,
    on_output: OutputCallback | None = None,
    check: bool = False,
    elevate: bool | None = None,
) -> CommandResult:
    """Run *spec*. ``elevate`` defaults to ``spec.needs_admin``."""
    if not isinstance(spec.argv, list) or not spec.argv or not all(isinstance(a, str) for a in spec.argv):
        raise CommandError("Internal error: command must be a non-empty list of strings.")
    if any("\x00" in a for a in spec.argv):
        raise CommandError("Internal error: NUL byte in command argument.")
    if cancel:
        cancel.raise_if_cancelled()

    argv = list(spec.argv)
    captured = True
    if elevate if elevate is not None else spec.needs_admin:
        argv, captured = wrap_for_elevation(argv)

    log.info("run: %s", spec.description)
    log.debug("argv: %r", argv)

    kwargs: dict = dict(
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=_base_env(spec.env),
        cwd=spec.cwd,
        shell=False,
    )
    if sys.platform.startswith("win"):
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        kwargs["start_new_session"] = True

    start = time.monotonic()
    try:
        proc = subprocess.Popen(argv, **kwargs)
    except FileNotFoundError as e:
        raise CommandError(f"Program not found: {argv[0]}", output=str(e)) from e
    except OSError as e:
        # ERROR_ELEVATION_REQUIRED: the executable's manifest demands admin
        # rights. Ask Windows for consent (UAC) instead of failing.
        if getattr(e, "winerror", None) == 740 and captured:
            argv, captured = wrap_for_elevation(list(spec.argv))
            proc = subprocess.Popen(argv, **kwargs)
        elif isinstance(e, PermissionError):
            raise CommandError(f"Permission denied running {argv[0]}", output=str(e)) from e
        else:
            raise CommandError(f"Could not start {argv[0]}: {e}", output=str(e)) from e

    killer = lambda: _kill_tree(proc)  # noqa: E731
    if cancel:
        cancel.on_cancel(killer)

    lines: list[str] = []
    timed_out = threading.Event()

    def watchdog() -> None:
        if spec.timeout is None:
            return
        try:
            proc.wait(timeout=spec.timeout)
        except subprocess.TimeoutExpired:
            timed_out.set()
            _kill_tree(proc)

    wd = threading.Thread(target=watchdog, daemon=True)
    wd.start()

    def reader() -> None:
        assert proc.stdout is not None
        try:
            for raw in iter(proc.stdout.readline, b""):
                line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                # Progress bars emit carriage returns; keep the last segment.
                if "\r" in line:
                    line = line.split("\r")[-1]
                lines.append(line)
                if on_output:
                    on_output(line)
        except (OSError, ValueError):
            pass    # pipe closed underneath us

    rd = threading.Thread(target=reader, daemon=True)
    rd.start()
    try:
        rc = proc.wait()
        # A background child (for example an installer's updater service) can
        # inherit the output pipe and keep it open long after the program we
        # started has exited - on Windows it may also survive taskkill /T. Read
        # what is left, but never wait for that child: the operation is over.
        stopped = (cancel is not None and cancel.cancelled) or timed_out.is_set()
        rd.join(timeout=_STOPPED_DRAIN if stopped else _EXITED_DRAIN)
        if rd.is_alive():
            log.info("output pipe still held by a background process after %s exited; not waiting for it",
                     argv[0])
    finally:
        if cancel:
            cancel.remove(killer)
    duration = time.monotonic() - start
    output = "\n".join(lines)

    if cancel and cancel.cancelled:
        raise CancelledError()
    if timed_out.is_set():
        raise CommandError(f"Timed out after {spec.timeout:.0f}s: {spec.description}", output=output)

    result = CommandResult(rc, output, duration, captured)
    if check and rc not in spec.ok_returncodes:
        raise CommandError(
            f"{spec.description} failed (exit code {rc}).", returncode=rc, output=output
        )
    return result


def run_simple(argv: list[str], timeout: float = 120, env: dict[str, str] | None = None) -> CommandResult:
    """Convenience for read-only queries. Never elevated, never raises on rc != 0."""
    return run(CommandSpec(argv=argv, description=" ".join(argv[:3]), timeout=timeout, env=env))
