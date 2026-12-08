"""Security primitives: path containment, validation, command execution, integrity."""

import os
import threading
import time
from pathlib import Path

import pytest

from snapcast.core.errors import CancelledError, CommandError, IntegrityError, UnsafePathError
from snapcast.core.paths import safe_join
from snapcast.installer.extract import extract_zip
from snapcast.security.integrity import sha256_file, verify_sha256
from snapcast.security.runner import CancelToken, run
from snapcast.security.validation import (ValidationError, ps_quote, safe_filename, sanitize_filename,
                                          validate_identifier)
from tests.conftest import make_cmd


def test_safe_join_blocks_traversal(tmp_path):
    assert safe_join(tmp_path, "a", "b") == (tmp_path / "a" / "b").resolve()
    for bad in ("../x", "a/../../x", "/etc/passwd"):
        with pytest.raises(UnsafePathError):
            safe_join(tmp_path, bad)


def test_safe_join_blocks_symlink_escape(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    root = tmp_path / "root"
    root.mkdir()
    (root / "link").symlink_to(outside)
    with pytest.raises(UnsafePathError):
        safe_join(root, "link/file")


@pytest.mark.parametrize("kind,value", [
    ("apt", "vlc"), ("apt", "libc6:amd64"), ("flatpak", "org.videolan.VLC"), ("snap", "code"),
    ("winget", "Mozilla.Firefox"), ("winget", "Notepad++.Notepad++"), ("dnf", "python3"),
])
def test_valid_identifiers(kind, value):
    assert validate_identifier(kind, value) == value


@pytest.mark.parametrize("kind,value", [
    ("apt", "-y"), ("apt", "vlc; rm -rf /"), ("apt", "--purge"), ("flatpak", "vlc"), ("snap", "a b"),
    ("winget", "--source"), ("winget", "x|y"), ("dnf", "$(id)"),
])
def test_invalid_identifiers(kind, value):
    with pytest.raises(ValidationError):
        validate_identifier(kind, value)


def test_ps_quote_and_filenames():
    assert ps_quote("it's") == "'it''s'"
    assert safe_filename("setup.exe") == "setup.exe"
    for bad in ("../x", "a/b", "con:", ".."):
        with pytest.raises(ValidationError):
            safe_filename(bad)
    assert sanitize_filename('a<b>:"c"/d') == "a_b_c_d"


def test_runner_uses_argv_without_shell(tmp_path):
    marker = tmp_path / "pwned"
    res = run(make_cmd("echo", f"hello; touch {marker}"))
    assert res.returncode == 0 and "hello; touch" in res.output
    assert not marker.exists()


def test_runner_streams_output_and_check():
    lines = []
    res = run(make_cmd("sh", "-c", "echo one; echo two"), on_output=lines.append)
    assert lines == ["one", "two"] and res.returncode == 0
    with pytest.raises(CommandError):
        run(make_cmd("sh", "-c", "exit 3"), check=True)
    with pytest.raises(CommandError, match="Program not found"):
        run(make_cmd("definitely-not-a-program-xyz"))


def test_runner_cancellation_kills_process_tree():
    token = CancelToken()
    threading.Timer(0.3, token.cancel).start()
    start = time.monotonic()
    with pytest.raises(CancelledError):
        run(make_cmd("sh", "-c", "sleep 30 & sleep 30; wait"), cancel=token)
    assert time.monotonic() - start < 10


def test_runner_timeout():
    spec = make_cmd("sleep", "20")
    spec.timeout = 0.5
    with pytest.raises(CommandError, match="Timed out"):
        run(spec)


def test_sha256_verification(tmp_path):
    f = tmp_path / "x.bin"
    f.write_bytes(b"snapcast")
    digest = sha256_file(f)
    assert verify_sha256(f, digest.upper()) == digest
    with pytest.raises(IntegrityError):
        verify_sha256(f, "0" * 64)
    with pytest.raises(IntegrityError, match="Malformed"):
        verify_sha256(f, "abc")


def test_zip_slip_is_blocked(tmp_path):
    import zipfile

    z = tmp_path / "evil.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("ok.txt", "fine")
        zf.writestr("../../escape.txt", "bad")
    with pytest.raises(UnsafePathError):
        extract_zip(z, tmp_path / "out")
    assert not (tmp_path / "escape.txt").exists()


def test_drive_authorization_detects_changed_launcher(tmp_path):
    from snapcast.notifications.authorization import AuthorizationStore

    home = tmp_path / "SnapCast"
    (home / "Engine" / "snapcast").mkdir(parents=True)
    launcher = home / "SnapCast.py"
    launcher.write_text("print('hi')")
    engine_file = home / "Engine" / "snapcast" / "x.py"
    engine_file.write_text("A = 1")
    store = AuthorizationStore(tmp_path / "auth.json")
    assert store.status("drive-1", launcher) == "unknown"
    store.authorize("drive-1", launcher, auto_launch=True)
    assert store.status("drive-1", launcher) == "trusted-auto"
    engine_file.write_text("A = 2  # tampered")
    assert store.status("drive-1", launcher) == "changed"
    store.revoke("drive-1")
    assert store.status("drive-1", launcher) == "unknown"
    if os.name != "nt":   # POSIX permissions; on Windows the file lives in the per-user profile
        assert Path(store.path).stat().st_mode & 0o077 == 0


def test_runner_does_not_wait_for_background_children(monkeypatch):
    # The program exits, but a child it left running still holds the output
    # pipe (as some installers' updater services do). The runner must return.
    import snapcast.security.runner as runner_mod

    monkeypatch.setattr(runner_mod, "_EXITED_DRAIN", 1.0)
    start = time.monotonic()
    res = run(make_cmd("sh", "-c", "sleep 30 & echo started"))
    assert res.returncode == 0 and "started" in res.output
    assert time.monotonic() - start < 10
