"""Backup recovery primitives: file-hash key slot & 6x12-digit numeric recovery codes."""

from __future__ import annotations

import hashlib
import secrets

CODE_COUNT = 6
CODE_DIGITS = 12
RECOVERY_SCRYPT_N = 2 ** 16
# Key files are hashed in 64 KiB chunks to keep memory flat for large files.
HASH_CHUNK_BYTES = 64 * 1024
# Printed recovery codes are grouped in blocks of 4 digits for handwriting clarity.
CODE_GROUP_SIZE = 4
CODE_SEPARATORS = (" ", "-", "_")


def hash_file_sha256(path: str) -> str:
    """Compute SHA-256 hex digest of a key file (streams in 64 KiB chunks)."""
    h = hashlib.sha256()
    total = 0
    try:
        with open(path, "rb") as f:
            while chunk := f.read(HASH_CHUNK_BYTES):
                h.update(chunk)
                total += len(chunk)
    except OSError as exc:
        raise ValueError(f"无法读取文件：{exc}") from exc
    if total == 0:
        raise ValueError("所选文件为空，无法作为密钥文件")
    return h.hexdigest()


def generate_recovery_codes(count: int = CODE_COUNT, digits: int = CODE_DIGITS) -> list[str]:
    """Generate unique random numeric recovery codes (12 digits each by default).

    Digits come from the ``secrets`` CSPRNG; codes are regenerated until unique.
    """
    codes: list[str] = []
    seen: set[str] = set()
    while len(codes) < count:
        code = "".join(str(secrets.randbelow(10)) for _ in range(digits))
        if code not in seen:
            seen.add(code)
            codes.append(code)
    return codes


def format_code(code: str) -> str:
    """Format a 12-digit recovery code as '1234 5678 9012' for handwriting clarity."""
    clean = "".join(ch for ch in code if ch.isdigit())
    return " ".join(clean[i:i + CODE_GROUP_SIZE] for i in range(0, len(clean), CODE_GROUP_SIZE))


def normalize_code(text: str) -> str:
    """Strip separators and validate a 12-digit recovery code."""
    clean = (text or "").strip()
    for sep in CODE_SEPARATORS:
        clean = clean.replace(sep, "")
    if len(clean) != CODE_DIGITS or not (clean.isascii() and clean.isdigit()):
        raise ValueError(f"恢复码必须为 {CODE_DIGITS} 位数字")
    return clean
