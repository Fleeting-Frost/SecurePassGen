"""Cryptographic primitives: scrypt key derivation + AES-256-GCM authenticated encryption."""

from __future__ import annotations

import base64
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

SCRYPT_N = 2 ** 17   # 128 MiB memory-hard cost
SCRYPT_R = 8
SCRYPT_P = 1
NONCE_LEN = 12
KEY_LEN = 32         # AES-256
SALT_LEN = 16        # KDF salt length (scrypt / pbkdf2)
GCM_TAG_LEN = 16     # AES-GCM authentication tag appended to ciphertext

# NOTE: b64e/b64d intentionally stay as thin local wrappers so this module keeps no
# dependency on other spg modules and the wire format stays obvious at the call site.


class InvalidPassword(Exception):
    """Wrong master password (or tampered data)."""


class CorruptVault(Exception):
    """Vault file is unreadable or malformed."""


def b64e(data: bytes) -> str:
    """Encode raw bytes as a standard base64 ASCII string."""
    return base64.b64encode(data).decode("ascii")


def b64d(text: str) -> bytes:
    """Decode a standard base64 ASCII string back to raw bytes."""
    return base64.b64decode(text.encode("ascii"))


def new_kdf_params() -> dict:
    """Build fresh scrypt KDF parameters, including a random salt."""
    return {"name": "scrypt", "n": SCRYPT_N, "r": SCRYPT_R, "p": SCRYPT_P, "salt": b64e(os.urandom(SALT_LEN))}


def _derive_scrypt(kdf: dict, password: bytes, salt: bytes) -> bytes:
    """Derive a key with scrypt using the parameters stored in the vault."""
    return Scrypt(salt=salt, length=KEY_LEN, n=int(kdf["n"]), r=int(kdf["r"]), p=int(kdf["p"])).derive(password)


def _derive_pbkdf2(kdf: dict, password: bytes, salt: bytes) -> bytes:
    """Derive a key with PBKDF2-HMAC-SHA256 using the parameters stored in the vault."""
    return PBKDF2HMAC(algorithm=hashes.SHA256(), length=KEY_LEN, salt=salt,
                      iterations=int(kdf["iterations"])).derive(password)


def derive_key(password: str, kdf: dict) -> bytes:
    """Derive a KEY_LEN-byte key from a master password and vault KDF parameters."""
    pw = password.encode("utf-8")
    try:
        salt = b64d(kdf["salt"])
        name = kdf.get("name")
        if name == "scrypt":
            return _derive_scrypt(kdf, pw, salt)
        if name == "pbkdf2-sha256":
            return _derive_pbkdf2(kdf, pw, salt)
    except (KeyError, ValueError, TypeError) as exc:
        raise CorruptVault(f"密钥派生参数无效: {exc}") from exc
    raise CorruptVault(f"不支持的密钥派生算法: {kdf.get('name')}")


def seal(key: bytes, plaintext: bytes, aad: bytes) -> str:
    """Encrypt plaintext with AES-256-GCM; returns base64(nonce || ciphertext || tag)."""
    nonce = os.urandom(NONCE_LEN)
    return b64e(nonce + AESGCM(key).encrypt(nonce, plaintext, aad))


def unseal(key: bytes, token: str, aad: bytes) -> bytes:
    """Decrypt a token produced by seal(); raise InvalidPassword if authentication fails."""
    try:
        raw = b64d(token)
    except Exception as exc:
        raise CorruptVault("密文编码损坏") from exc
    if len(raw) < NONCE_LEN + GCM_TAG_LEN:
        raise CorruptVault("密文长度异常")
    try:
        return AESGCM(key).decrypt(raw[:NONCE_LEN], raw[NONCE_LEN:], aad)
    except InvalidTag as exc:
        raise InvalidPassword("主密码错误") from exc
