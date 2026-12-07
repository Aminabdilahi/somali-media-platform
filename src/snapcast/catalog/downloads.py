"""Software download center.

Two trusted acquisition paths put installers into the USB library:

1. **Package-manager downloads** (``winget download``, ``apt-get download``,
   ``dnf download``, ``snap download``): the package manager fetches from the
   official channel and verifies hashes/signatures.
2. **Official direct downloads** declared in the catalog: HTTPS only, every
   redirect must stay on HTTPS, optional publisher SHA-256 is enforced and
   Windows installers must carry a valid Authenticode signature.

Arbitrary URLs are not accepted.
"""

from __future__ import annotations

import logging
import shutil
import ssl
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

from .. import __version__
from ..core.errors import CancelledError, IntegrityError, NetworkUnavailableError, SnapCastError
from ..core.models import OperationResult
from ..platforms.base import package_ref
from ..security import runner
from ..security.integrity import check_signature, verify_sha256
from ..security.runner import CancelToken
from ..security.validation import sanitize_filename
from .library import detect_format, guess_name_version

log = logging.getLogger(__name__)

Progress = Callable[[int, int], None]
Output = Callable[[str], None]


class _HttpsOnlyRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlparse(newurl).scheme != "https":
            raise urllib.error.URLError(f"Refusing non-HTTPS redirect to {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _opener() -> urllib.request.OpenerDirector:
    ctx = ssl.create_default_context()
    return urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx), _HttpsOnlyRedirect(),
                                       urllib.request.ProxyHandler())


class DownloadService:
    def __init__(self, ctx):
        self.ctx = ctx

    def _staging(self) -> Path:
        d = self.ctx.layout.cache / f"dl-{uuid.uuid4().hex[:12]}"
        d.mkdir(parents=True)
        return d

    def package_manager_options(self, app: dict) -> list[tuple[str, str]]:
        """[(source_key, label)] usable on this host for downloading installers."""
        out = []
        for key, src in self.ctx.sources.items():
            if src.supports_download:
                ids, _ = package_ref(app.get("packages", {}), key)
                if ids:
                    out.append((key, f"{src.label} ({ids[0]})"))
        return out

    def via_package_manager(self, app: dict, source_key: str, cancel: CancelToken | None = None,
                            on_output: Output | None = None) -> OperationResult:
        out = on_output or (lambda s: None)
        src = self.ctx.sources.get(source_key)
        if not src or not src.supports_download:
            return OperationResult(False, f"{source_key} cannot download packages on this computer.")
        ids, opts = package_ref(app.get("packages", {}), source_key)
        pid = src.resolve_id(ids)
        if not pid:
            return OperationResult(False, f"{app['name']} is not available from {src.label}.")
        self.ctx.require_drive()
        self.ctx.library.ensure_space(50 * 1024 * 1024)
        stage = self._staging()
        try:
            for cmd in src.download_commands(pid, str(stage), opts):
                out(f"$ {' '.join(cmd.argv)}")
                res = runner.run(cmd, cancel=cancel, on_output=out)
                if res.returncode != 0:
                    raise SnapCastError(f"{cmd.description} failed (exit code {res.returncode}).",
                                        detail=res.output[-3000:])
            os_family = self.ctx.system.os_family.value
            added = []
            for f in sorted(p for p in stage.rglob("*") if p.is_file()):
                if not detect_format(f.name, os_family):
                    continue
                _, version = guess_name_version(f.name)
                meta = {"name": app["name"], "app_id": app["id"], "version": version,
                        "publisher": app.get("publisher", ""), "license": app.get("license", ""),
                        "source_url": app.get("homepage", ""), "description": app.get("description", ""),
                        "acquired_via": f"{src.label} ({pid})"}
                out(f"Adding {f.name} to the USB library…")
                self.ctx.library.add_file(f, os_family, self.ctx.catalog.library_folder(app["category"]), meta,
                                          cancel=cancel, move=True)
                added.append(f.name)
            if not added:
                raise SnapCastError("The package manager did not produce an installer file.")
            msg = f"Downloaded {', '.join(added)} to the USB library."
            self.ctx.db.log_activity("download", app["name"], "ok", f"{msg} via {src.label}")
            return OperationResult(True, msg)
        except CancelledError as e:
            return OperationResult(False, e.user_message)
        except SnapCastError as e:
            self.ctx.db.log_activity("download", app["name"], "failed", e.user_message)
            return OperationResult(False, e.user_message, e.detail)
        finally:
            shutil.rmtree(stage, ignore_errors=True)

    def direct(self, app: dict, dl: dict, cancel: CancelToken | None = None, progress: Progress | None = None,
               on_output: Output | None = None) -> OperationResult:
        out = on_output or (lambda s: None)
        url = dl.get("url", "")
        if urlparse(url).scheme != "https":
            return OperationResult(False, "Only HTTPS downloads from the catalog are allowed.")
        os_family = dl.get("os", self.ctx.system.os_family.value)
        filename = sanitize_filename(dl.get("filename") or Path(urlparse(url).path).name or "download")
        if not detect_format(filename, os_family):
            return OperationResult(False, f"{filename} is not a supported installer format.")
        self.ctx.require_drive()
        stage = self._staging()
        target = stage / filename
        try:
            out(f"Downloading {url}")
            req = urllib.request.Request(url, headers={"User-Agent": f"SnapCast-USB-Manager/{__version__}"})
            try:
                with _opener().open(req, timeout=60) as resp:
                    total = int(resp.headers.get("Content-Length") or 0)
                    if total:
                        self.ctx.library.ensure_space(total * 2)  # staging + library copy
                    done = 0
                    with open(target, "wb") as f:
                        while True:
                            if cancel:
                                cancel.raise_if_cancelled()
                            chunk = resp.read(256 * 1024)
                            if not chunk:
                                break
                            f.write(chunk)
                            done += len(chunk)
                            if progress:
                                progress(done, total)
                    if total and done != total:
                        raise NetworkUnavailableError("The download was interrupted (incomplete file).")
            except (urllib.error.URLError, TimeoutError, ConnectionError, ssl.SSLError) as e:
                raise NetworkUnavailableError(f"Download failed: {getattr(e, 'reason', e)}. "
                                              "Check the network connection and try again.") from e
            integrity = []
            if dl.get("sha256"):
                verify_sha256(target, dl["sha256"], cancel)
                integrity.append("publisher SHA-256 verified")
            fmt = detect_format(filename, os_family)
            if fmt in ("exe", "msi", "msix") and self.ctx.system.os_family.value == "windows":
                sig = check_signature(target)
                if sig.status != "valid":
                    raise IntegrityError(f"The downloaded installer does not have a valid digital signature "
                                         f"({sig.status}). It was discarded.")
                integrity.append(f"signed by {sig.signer}")
            elif fmt in ("exe", "msi", "msix"):
                integrity.append("Authenticode signature will be checked on Windows before installation")
            meta = {"name": app["name"], "app_id": app["id"], "publisher": app.get("publisher", ""),
                    "license": app.get("license", ""), "source_url": url, "description": app.get("description", ""),
                    "sha256": dl.get("sha256", ""), "arch": dl.get("arch", "any"),
                    "silent_args": dl.get("silent_args", []), "acquired_via": "official download",
                    "integrity": ", ".join(integrity)}
            out("Adding to the USB library…")
            self.ctx.library.add_file(target, os_family, self.ctx.catalog.library_folder(app["category"]), meta,
                                      cancel=cancel, move=True)
            msg = f"{filename} saved to the USB library" + (f" ({', '.join(integrity)})." if integrity else ".")
            self.ctx.db.log_activity("download", app["name"], "ok", f"{msg} from {url}")
            return OperationResult(True, msg)
        except CancelledError as e:
            return OperationResult(False, e.user_message)
        except SnapCastError as e:
            self.ctx.db.log_activity("download", app["name"], "failed", e.user_message)
            return OperationResult(False, e.user_message, e.detail)
        finally:
            shutil.rmtree(stage, ignore_errors=True)
