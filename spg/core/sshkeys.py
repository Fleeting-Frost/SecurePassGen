"""OpenSSH key pair generation (Ed25519 / RSA / ECDSA)."""

from __future__ import annotations

import base64
import hashlib
import os
import time
from dataclasses import dataclass

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa

from . import debug_log

ALGORITHMS = {
    "Ed25519 (推荐)": ("ed25519", None, "id_ed25519"),
    "RSA 4096": ("rsa", 4096, "id_rsa"),
    "RSA 3072": ("rsa", 3072, "id_rsa"),
    "RSA 2048": ("rsa", 2048, "id_rsa"),
    "ECDSA P-256": ("ecdsa", ec.SECP256R1, "id_ecdsa"),
    "ECDSA P-384": ("ecdsa", ec.SECP384R1, "id_ecdsa"),
    "ECDSA P-521": ("ecdsa", ec.SECP521R1, "id_ecdsa"),
}

# RSA 公钥指数（行业惯例值）
_RSA_PUBLIC_EXPONENT = 65537

# 算法类别标识
_KIND_ED25519 = "ed25519"
_KIND_RSA = "rsa"
_KIND_ECDSA = "ecdsa"


@dataclass
class KeyPair:
    """一对 OpenSSH 格式的私钥/公钥及其元信息。"""

    algorithm: str
    private_key: str
    public_key: str
    fingerprint: str
    default_filename: str


def fingerprint_of(public_line: str) -> str:
    """由 OpenSSH 公钥文本计算 SHA256 指纹。"""
    blob = base64.b64decode(public_line.split()[1])
    return "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")


def _new_private_key(
    kind: str,
    param: int | type[ec.EllipticCurve] | None,
) -> ed25519.Ed25519PrivateKey | rsa.RSAPrivateKey | ec.EllipticCurvePrivateKey:
    """按算法类别生成新的私钥（由 cryptography 的 CSPRNG 提供随机数）。"""
    if kind == _KIND_ED25519:
        return ed25519.Ed25519PrivateKey.generate()
    if kind == _KIND_RSA:
        return rsa.generate_private_key(public_exponent=_RSA_PUBLIC_EXPONENT, key_size=param)
    return ec.generate_private_key(param())


def _public_line(
    key: ed25519.Ed25519PrivateKey | rsa.RSAPrivateKey | ec.EllipticCurvePrivateKey,
    comment: str,
) -> str:
    """导出 OpenSSH 公钥文本并附加备注。"""
    public = key.public_key().public_bytes(serialization.Encoding.OpenSSH,
                                           serialization.PublicFormat.OpenSSH).decode()
    comment = comment.strip()
    return f"{public} {comment}" if comment else public


def generate(algorithm: str, passphrase: str = "", comment: str = "") -> KeyPair:
    """生成指定算法的密钥对，私钥可用口令加密。"""
    t0 = time.perf_counter()
    if algorithm not in ALGORITHMS:
        raise ValueError(f"未知算法: {algorithm}")
    kind, param, filename = ALGORITHMS[algorithm]
    debug_log.log("GEN", "ssh_keygen_start", algorithm=algorithm, kind=kind, param=param, has_passphrase=bool(passphrase))
    key = _new_private_key(kind, param)

    enc = (serialization.BestAvailableEncryption(passphrase.encode("utf-8"))
           if passphrase else serialization.NoEncryption())
    private = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH, enc).decode()
    public = _public_line(key, comment)
    fp = fingerprint_of(public)
    debug_log.log(
        "GEN",
        "ssh_keygen_done",
        algorithm=algorithm,
        fingerprint=fp,
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
    )
    return KeyPair(algorithm, private, public, fp, filename)


def _write_text(path: str, text: str) -> None:
    """以 UTF-8 与 LF 换行写入文本文件。"""
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _restrict_permissions(path: str) -> None:
    """在 Windows 上尽量把私钥限制为仅当前用户可读。"""
    try:
        from ..platform.win32 import restrict_to_current_user
        restrict_to_current_user(path)
    except Exception:
        pass


def save(pair: KeyPair, private_path: str) -> tuple[str, str]:
    """把密钥对写入磁盘，返回 (私钥路径, 公钥路径)。"""
    os.makedirs(os.path.dirname(private_path) or ".", exist_ok=True)
    public_path = private_path + ".pub"
    _write_text(private_path, pair.private_key)
    _write_text(public_path, pair.public_key + "\n")
    _restrict_permissions(private_path)
    return private_path, public_path
