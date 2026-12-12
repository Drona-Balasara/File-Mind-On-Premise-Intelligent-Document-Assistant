"""Content-addressed file store: a file lives at <storage_dir>/<sha[:2]>/<sha256>."""

import hashlib
import os
import re
import tempfile
from pathlib import Path

_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def path_for(root: Path, sha256: str) -> Path | None:
    """The file's path, or None when the id is not a sha256 (blocks path traversal)."""
    if not isinstance(sha256, str) or not _SHA256.match(sha256):
        return None
    return root / sha256[:2] / sha256


def save(root: Path, data: bytes) -> str:
    """Store bytes under their sha256 and return it. Saving the same bytes twice is a no-op."""
    sha256 = hashlib.sha256(data).hexdigest()
    path = path_for(root, sha256)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        # Write then rename, so a crash never leaves a half-written file under a valid name.
        fd, tmp = tempfile.mkstemp(dir=path.parent)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    return sha256


def delete(root: Path, sha256: str) -> None:
    path = path_for(root, sha256)
    if path is not None:
        path.unlink(missing_ok=True)
