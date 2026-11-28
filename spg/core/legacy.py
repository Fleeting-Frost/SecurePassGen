"""Reader for the v2 vault format (salt.bin + meta.json + vault.json, Fernet/PBKDF2) for one-time migration."""

from __future__ import annotations

import base64
import json
import os
import shutil
import time
from typing import TYPE_CHECKING

from .crypto import InvalidPassword

if TYPE_CHECKING:  # 仅类型检查需要，运行时不导入 cryptography
    from cryptography.fernet import Fernet

# 探测旧库只需盐文件与校验令牌；vault.json 缺失时按空库处理
LEGACY_DETECT_FILES = ("salt.bin", "meta.json")
LEGACY_FILES = LEGACY_DETECT_FILES + ("vault.json",)
LEGACY_ITERATIONS = 480_000
LEGACY_KEY_LEN = 32   # PBKDF2 输出长度（字节），Fernet 要求 32 字节密钥

# 迁移备份目录命名（本地时间戳），不可更改
BACKUP_NAME_FORMAT = "legacy_v2_backup_%Y%m%d_%H%M%S"

_DEFAULT_CATEGORY = "默认"


def detect(data_dir: str) -> bool:
    """True when the legacy salt and verification-token files are present."""
    return all(os.path.exists(os.path.join(data_dir, n)) for n in LEGACY_DETECT_FILES)


def _build_fernet(data_dir: str, master: str) -> "Fernet":
    """Derive the legacy Fernet key from ``salt.bin`` and verify it against ``meta.json``.

    cryptography 延迟导入：未安装该依赖时本模块仍可被导入（例如仅探测旧库是否存在）。
    """
    from cryptography.fernet import Fernet, InvalidToken
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

    with open(os.path.join(data_dir, "salt.bin"), "rb") as f:
        salt = f.read()
    with open(os.path.join(data_dir, "meta.json"), "r", encoding="utf-8") as f:
        token = json.load(f).get("verification_token", "")

    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=LEGACY_KEY_LEN, salt=salt,
                     iterations=LEGACY_ITERATIONS)
    fernet = Fernet(base64.urlsafe_b64encode(kdf.derive(master.encode("utf-8"))))
    try:
        fernet.decrypt(token.encode("utf-8"))
    except InvalidToken as exc:
        raise InvalidPassword("主密码错误") from exc
    return fernet


def _entry_dict(item: dict, password: str) -> dict:
    """Map one decrypted legacy record onto v4 entry fields."""
    updated = float(item.get("updated_at") or time.time())
    return {
        "title": item.get("title", ""),
        "username": item.get("username", ""),
        "password": password,
        "url": item.get("url", ""),
        "category": item.get("category", _DEFAULT_CATEGORY) or _DEFAULT_CATEGORY,
        "notes": item.get("notes", ""),
        "created_at": float(item.get("created_at") or updated),
        "updated_at": updated,
        "password_changed_at": updated,
    }


def load_entries(data_dir: str, master: str) -> list[dict]:
    """Decrypt the legacy vault with ``master`` and return v4-compatible entry dicts."""
    fernet = _build_fernet(data_dir, master)

    vault_path = os.path.join(data_dir, "vault.json")
    if not os.path.exists(vault_path):
        return []
    with open(vault_path, "r", encoding="utf-8") as f:
        raw = json.load(f)

    out: list[dict] = []
    for item in raw:
        try:
            pwd = fernet.decrypt(item.get("password_encrypted", "").encode("utf-8")).decode("utf-8")
        except Exception:
            continue
        out.append(_entry_dict(item, pwd))
    return out


def archive(data_dir: str) -> str:
    """Move the legacy files into a timestamped backup directory and return its path."""
    dest = os.path.join(data_dir, time.strftime(BACKUP_NAME_FORMAT))
    os.makedirs(dest, exist_ok=True)
    for name in LEGACY_FILES:
        src = os.path.join(data_dir, name)
        if os.path.exists(src):
            shutil.move(src, os.path.join(dest, name))
    return dest
