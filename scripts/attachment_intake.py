"""Attachment identity gate. Host must supply receipts out of band from the case.

A trusted current-message receipt grants one source; a trusted recovery provider
must independently bind that same source to the locally staged bytes. An ID or
digest declared in a case, spreadsheet, or user-visible text is not a receipt.
"""
from dataclasses import dataclass
import hashlib
import hmac
import os
from pathlib import Path, PureWindowsPath
import re
import stat
from typing import Callable


class IntakeError(ValueError):
    pass


@dataclass(frozen=True)
class AttachmentIdentity:
    attachment_id: str
    backing_id: str
    version: str
    sha256: str


@dataclass(frozen=True)
class RecoveredAttachment:
    identity: AttachmentIdentity
    relative_path: str


def _valid(identity):
    return isinstance(identity, AttachmentIdentity) and all(
        isinstance(x, str) and 0 < len(x) <= 512 and x.strip() == x
        and all(c.isprintable() for c in x)
        for x in (identity.attachment_id, identity.backing_id, identity.version)
    ) and isinstance(identity.sha256, str) and re.fullmatch(r"[0-9a-f]{64}", identity.sha256)


def _read_no_links(root: Path, relative: str, limit: int) -> bytes:
    # No portable link-proof equivalent is assumed; Windows needs a trusted
    # native no-reparse handle resolver before enabling this entry point there.
    if (os.open not in os.supports_dir_fd or not hasattr(os, "O_NOFOLLOW")
            or not hasattr(os, "O_DIRECTORY") or not hasattr(os, "O_NONBLOCK")):
        raise IntakeError("safe_attachment_open_unavailable")
    if (not isinstance(relative, str) or "\\" in relative or ":" in relative
            or not relative or "\x00" in relative or PureWindowsPath(relative).anchor
            or any(p in {"", ".", ".."} for p in relative.split("/"))):
        raise IntakeError("attachment_path_invalid")
    root = Path(root)
    if not root.is_absolute() or ".." in root.parts:
        raise IntakeError("attachment_root_invalid")
    dirs = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    opened = []
    try:
        opened.append(os.open(root.anchor, dirs))
        parts = relative.split("/")
        for part in (*root.parts[1:], *parts[:-1]):
            opened.append(os.open(part, dirs, dir_fd=opened[-1]))
        # Reject devices/FIFOs before open; fstat the actual handle as well.
        src = os.stat(parts[-1], dir_fd=opened[-1], follow_symlinks=False)
        if not stat.S_ISREG(src.st_mode) or src.st_nlink != 1:
            raise IntakeError("attachment_not_regular")
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=opened[-1])
        with os.fdopen(fd, "rb") as file:
            before = os.fstat(file.fileno())
            if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
                    or (before.st_dev, before.st_ino) != (src.st_dev, src.st_ino)):
                raise IntakeError("attachment_not_regular")
            if before.st_size > limit:
                raise IntakeError("attachment_size_limit")
            raw = file.read(limit + 1)
            after = os.fstat(file.fileno())
            if len(raw) > limit:
                raise IntakeError("attachment_size_limit")
            if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                    after.st_size, after.st_mtime_ns, after.st_ctime_ns):
                raise IntakeError("attachment_changed_during_read")
            return raw
    except OSError as exc:
        raise IntakeError("attachment_path_unsafe_or_unavailable") from exc
    finally:
        for fd in reversed(opened):
            os.close(fd)


def verified_attachment_bytes(
    *,
    requested: AttachmentIdentity,
    admitted: AttachmentIdentity | None,
    recover: Callable[[str, str], RecoveredAttachment | None] | None,
    staging_root: Path,
    max_bytes: int,
) -> bytes:
    """Return only verified immutable bytes; downstream must not reopen a path.

    admitted is a host-derived current-message receipt, not a case parameter.
    recover is host-installed and looks up the exact attachment ID + version
    independently in the authorized recovery service. Never construct either
    from requested. IDs are opaque and compared exactly, with no aliasing.
    """
    if not _valid(requested):
        raise IntakeError("requested_attachment_identity_invalid")
    if not _valid(admitted) or not callable(recover):
        raise IntakeError("trusted_attachment_source_unavailable")
    if requested != admitted:
        raise IntakeError("attachment_admission_identity_mismatch")
    restored = recover(admitted.attachment_id, admitted.version)
    if not isinstance(restored, RecoveredAttachment) or not _valid(restored.identity):
        raise IntakeError("trusted_recovery_receipt_unavailable")
    if restored.identity != admitted:
        raise IntakeError("attachment_recovery_identity_mismatch")
    if type(max_bytes) is not int or max_bytes < 1:
        raise IntakeError("attachment_size_limit_invalid")
    raw = _read_no_links(staging_root, restored.relative_path, max_bytes)
    if not hmac.compare_digest(hashlib.sha256(raw).hexdigest(), admitted.sha256):
        raise IntakeError("attachment_content_sha256_mismatch")
    return raw
