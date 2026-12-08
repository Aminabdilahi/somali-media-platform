"""Checksum and digital-signature verification."""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from ..core.errors import IntegrityError
from .runner import CancelToken, run_simple
from .validation import ps_quote

log = logging.getLogger(__name__)

CHUNK = 1024 * 1024


def sha256_file(path: Path, cancel: CancelToken | None = None, progress=None) -> str:
    h = hashlib.sha256()
    total = path.stat().st_size
    done = 0
    with open(path, "rb") as f:
        while True:
            if cancel:
                cancel.raise_if_cancelled()
            chunk = f.read(CHUNK)
            if not chunk:
                break
            h.update(chunk)
            done += len(chunk)
            if progress and total:
                progress(done, total)
    return h.hexdigest()


def verify_sha256(path: Path, expected: str, cancel: CancelToken | None = None) -> str:
    expected = expected.strip().lower()
    if len(expected) != 64 or any(c not in "0123456789abcdef" for c in expected):
        raise IntegrityError(f"Malformed SHA-256 checksum recorded for {path.name}.")
    actual = sha256_file(path, cancel)
    if actual != expected:
        raise IntegrityError(
            f"Checksum mismatch for {path.name}. The file may be corrupted or tampered with.",
            detail=f"expected {expected}\nactual   {actual}",
        )
    return actual


@dataclass
class SignatureInfo:
    status: str            # "valid", "invalid", "unsigned", "unavailable"
    signer: str = ""
    detail: str = ""

    @property
    def trusted(self) -> bool:
        return self.status == "valid"


def check_signature(path: Path) -> SignatureInfo:
    """Verify an Authenticode signature (Windows) or detached GPG signature (Linux).

    Linux packages installed through package managers are verified by the
    package manager itself (APT/DNF GPG keys, Flatpak OSTree signatures, Snap
    assertions). For loose files we check for a ``<file>.sig``/``.asc`` next
    to it and verify it with ``gpg`` when available.
    """
    if sys.platform.startswith("win"):
        return _authenticode(path)
    return _gpg_detached(path)


def _authenticode(path: Path) -> SignatureInfo:
    from .privileges import powershell_exe

    script = (
        f"$s = Get-AuthenticodeSignature -LiteralPath {ps_quote(str(path))};"
        "[pscustomobject]@{Status=[string]$s.Status;"
        "Signer=[string]$s.SignerCertificate.Subject;"
        "Message=[string]$s.StatusMessage} | ConvertTo-Json -Compress"
    )
    res = run_simple([powershell_exe(), "-NoProfile", "-NonInteractive", "-Command", script], timeout=60)
    try:
        data = json.loads(res.output.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return SignatureInfo("unavailable", detail=res.output[-500:])
    status = str(data.get("Status", ""))
    message = data.get("Message") or ""
    if status == "Valid":
        return SignatureInfo("valid", data.get("Signer") or "", message)
    if status == "NotSigned":
        return SignatureInfo("unsigned", detail=message)
    # HashMismatch: modified after signing. NotTrusted: certificate not trusted.
    # NotSupportedFileFormat / UnknownError / Incompatible: not a valid signed
    # program file. All of these refuse to run, with Windows' own explanation.
    reasons = {
        "HashMismatch": "the file was changed after it was signed",
        "NotTrusted": "it is signed with a certificate this computer does not trust",
        "NotSupportedFileFormat": "the file is not a valid Windows program or installer",
        "UnknownError": "Windows could not verify the signature",
        "Incompatible": "the signature uses an unsupported format",
    }
    reason = reasons.get(status, f"Windows reported '{status or 'no result'}'")
    return SignatureInfo("invalid", data.get("Signer") or "", f"{reason}. {message}".strip())


def _gpg_detached(path: Path) -> SignatureInfo:
    sig = None
    for ext in (".sig", ".asc"):
        cand = path.with_name(path.name + ext)
        if cand.exists():
            sig = cand
            break
    if sig is None:
        return SignatureInfo("unsigned", detail="No detached signature file found.")
    gpg = shutil.which("gpg") or shutil.which("gpg2")
    if not gpg:
        return SignatureInfo("unavailable", detail="gpg is not installed.")
    res = run_simple([gpg, "--batch", "--status-fd", "1", "--verify", str(sig), str(path)], timeout=60)
    signer = ""
    for line in res.output.splitlines():
        if line.startswith("[GNUPG:] GOODSIG"):
            signer = line.split(" ", 3)[-1]
    if res.returncode == 0 and "[GNUPG:] VALIDSIG" in res.output:
        return SignatureInfo("valid", signer)
    if "NO_PUBKEY" in res.output:
        return SignatureInfo("unavailable", detail="Signer's public key is not in your keyring.")
    return SignatureInfo("invalid", signer, res.output[-500:])
