"""Encrypted single-file password vault.

File format (JSON):
    {"app": "SecurePassGen", "version": 4, "kdf": {...}, "slots": {...},
     "payload": "<b64 nonce|AES-256-GCM ciphertext>"}
v4 wraps a random data-encryption key (DEK) once per credential in key slots
(master password / recovery file / one-time recovery codes); v3 files with a bare
``kdf`` header are migrated transparently on unlock. The header
(app/version/kdf/slots) is bound to the ciphertext as AEAD associated data, and
the entire entry list (titles, usernames, URLs, notes, passwords) is encrypted.
"""

from __future__ import annotations

import csv
import hmac
import json
import os
import shutil
import threading
import time
import uuid
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field, fields
from typing import Any
from urllib.parse import urlparse

from . import crypto, debug_log, legacy, recovery
from .crypto import CorruptVault, InvalidPassword
from .paths import atomic_write
from .strength import Strength, evaluate

VAULT_FILE = "vault.spv"
FORMAT_ID = "SecurePassGen"
FORMAT_VERSION = 4
DEFAULT_CATEGORIES = ["默认", "社交", "邮箱", "银行", "工作", "购物", "开发", "游戏", "其他"]
OLD_PASSWORD_DAYS = 180
MAX_HISTORY = 10

# 文件头 JSON 字段名（头部整体作为 AEAD associated data 绑定，值不可更改）
_APP_KEY = "app"
_VERSION_KEY = "version"
_KDF_KEY = "kdf"
_SLOTS_KEY = "slots"
_PAYLOAD_KEY = "payload"
_WRAPPED_DEK_KEY = "wrapped_dek"
_AAD_FIELDS = (_APP_KEY, _VERSION_KEY, _KDF_KEY)

# 密钥槽名称与恢复码槽标签（标签参与加密绑定，值不可更改）
_SLOT_MASTER = "master"
_SLOT_FILE = "file"
_SLOT_CODES = "codes"

# 默认分类与未命名条目的占位标题
_DEFAULT_CATEGORY = "默认"
_UNTITLED = "未命名"

# host_of 剥离的 "www." 前缀
_WWW_PREFIX = "www."

# 一天的秒数，用于过期/淘汰时间计算
_SECONDS_PER_DAY = 86400

# CSV 导入依次尝试的编码与导出表头
_CSV_ENCODINGS = ("utf-8-sig", "gb18030")
_CSV_EXPORT_HEADER = ["name", "url", "username", "password", "note"]

# 健康体检中判定为弱密码的强度等级上限
_WEAK_LEVEL_MAX = 1

# 健康体检扣分权重：弱密码 / 重复使用 / 过期（按各自条目占比折算）
_WEAK_PENALTY = 45
_REUSED_PENALTY = 35
_OLD_PENALTY = 20

# 历史记录合并时时间戳的比较精度（秒）
_HISTORY_TS_DIGITS = 3

SORT_KEYS = {
    "favorite": lambda e: (e.favorite, e.updated_at),
    "title": lambda e: e.title.lower(),
    "username": lambda e: e.username.lower(),
    "site": lambda e: e.host,
    "category": lambda e: e.category,
    "updated": lambda e: e.updated_at,
}


def _now() -> float:
    """Current wall-clock timestamp in seconds since the epoch."""
    return time.time()


def host_of(url: str) -> str:
    """Return the lowercase hostname of ``url`` without a leading ``www.``."""
    u = (url or "").strip()
    if not u:
        return ""
    if "://" not in u:
        u = "http://" + u
    try:
        host = (urlparse(u).hostname or "").lower()
    except ValueError:
        return ""
    return host[len(_WWW_PREFIX):] if host.startswith(_WWW_PREFIX) else host


def normalize_url(url: str) -> str:
    """Return ``url`` with an explicit scheme so it can be opened in a browser."""
    u = (url or "").strip()
    if u and "://" not in u:
        u = "https://" + u
    return u


def _old_cutoff(now: float) -> float:
    """Timestamp before which a password counts as outdated."""
    return now - OLD_PASSWORD_DAYS * _SECONDS_PER_DAY


def _code_label(idx: int) -> str:
    """AEAD label of the recovery-code key slot numbered ``idx`` (1-based)."""
    return f"code:{idx}"


def _sort_key(sort: str) -> Callable[[Entry], Any]:
    """Sort-key callable for a sort name, defaulting to ``updated``."""
    return SORT_KEYS.get(sort, SORT_KEYS["updated"])


@dataclass
class Entry:
    """One stored credential with its metadata and password history."""

    title: str = ""
    username: str = ""
    password: str = ""
    url: str = ""
    category: str = _DEFAULT_CATEGORY
    notes: str = ""
    favorite: bool = False
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    created_at: float = field(default_factory=_now)
    updated_at: float = field(default_factory=_now)
    password_changed_at: float = field(default_factory=_now)
    history: list[dict] = field(default_factory=list)   # [{"password": str, "replaced_at": float}]

    EDITABLE = ("title", "username", "password", "url", "category", "notes", "favorite")

    @classmethod
    def from_dict(cls, data: dict) -> "Entry":
        """Build an entry from a plain dict, ignoring unknown keys."""
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in names})

    def to_dict(self) -> dict:
        """Serialize the entry to a plain dict of JSON-safe values."""
        return asdict(self)

    @property
    def host(self) -> str:
        """Lowercase hostname of the entry URL."""
        return host_of(self.url)

    @property
    def display_title(self) -> str:
        """Title to show in the UI, falling back to the host then a placeholder."""
        return self.title or self.host or f"({_UNTITLED})"

    def dedupe_key(self) -> tuple:
        """Import identity of an entry: (host-or-title, username, password)."""
        return (self.host or self.title.strip().lower(), self.username.strip().lower(), self.password)

    def matches(self, q: str) -> bool:
        """True when the lowercase query ``q`` occurs in any searchable field."""
        return any(q in s.lower() for s in (self.title, self.username, self.url, self.category, self.notes))


@dataclass
class HealthReport:
    """Vault health scan results plus the derived 0-100 score."""

    total: int = 0
    score: int = 100
    weak: list[tuple[Entry, Strength]] = field(default_factory=list)
    reused: list[list[Entry]] = field(default_factory=list)
    old: list[Entry] = field(default_factory=list)
    strong: int = 0

    @property
    def reused_count(self) -> int:
        """Number of entries that share their password with another entry."""
        return sum(len(g) for g in self.reused)

class Vault:
    """Single-file AES-256-GCM vault with v4 key slots and v3/v2 migration."""

    def __init__(self, data_dir: str):
        self.data_dir = data_dir
        self.path = os.path.join(data_dir, VAULT_FILE)
        self._dek: bytes | None = None
        self._slots: dict = {}
        self._lock = threading.RLock()
        self.entries: list[Entry] = []
        self.deleted: dict[str, float] = {}
        self.revision = 0

    # ── state ─────────────────────────────────────────────────────
    def exists(self) -> bool:
        """True when a v4 vault file or a legacy v2 vault is present."""
        return os.path.exists(self.path) or legacy.detect(self.data_dir)

    def has_legacy(self) -> bool:
        """True when only a legacy v2 vault is present (migration pending)."""
        return not os.path.exists(self.path) and legacy.detect(self.data_dir)

    @property
    def is_unlocked(self) -> bool:
        """True while the DEK is held in memory."""
        return self._dek is not None

    def _require(self) -> None:
        if self._dek is None:
            raise PermissionError("密码库已锁定")

    @staticmethod
    def _aad(header: dict) -> bytes:
        """Canonical header bytes bound to the ciphertext as AEAD associated data."""
        parts = {k: header[k] for k in _AAD_FIELDS if k in header}
        if _SLOTS_KEY in header:
            parts[_SLOTS_KEY] = header[_SLOTS_KEY]
        return json.dumps(parts, sort_keys=True, separators=(",", ":")).encode("utf-8")

    @staticmethod
    def _wrap_dek(secret: str, dek: bytes, aad_label: str, scrypt_n: int | None = None) -> dict:
        """Derive a KEK from ``secret`` and seal ``dek`` into a key slot."""
        kdf = crypto.new_kdf_params()
        if scrypt_n is not None:
            kdf["n"] = min(int(kdf["n"]), int(scrypt_n))
        kek = crypto.derive_key(secret, kdf)
        return {_KDF_KEY: kdf, _WRAPPED_DEK_KEY: crypto.seal(kek, dek, aad_label.encode("utf-8"))}

    @staticmethod
    def _unwrap_dek(secret: str, slot: dict, aad_label: str) -> bytes:
        """Open a key slot with ``secret`` and return the wrapped DEK."""
        if not isinstance(slot, dict) or _KDF_KEY not in slot or _WRAPPED_DEK_KEY not in slot:
            raise CorruptVault("密钥槽格式无效")
        kek = crypto.derive_key(secret, slot[_KDF_KEY])
        return crypto.unseal(kek, slot[_WRAPPED_DEK_KEY], aad_label.encode("utf-8"))

    @staticmethod
    def _parse_doc(doc: dict) -> dict:
        """Validate the envelope header and return it unchanged."""
        if (not isinstance(doc, dict) or doc.get(_APP_KEY) != FORMAT_ID
                or _PAYLOAD_KEY not in doc or _KDF_KEY not in doc):
            raise CorruptVault("不是有效的 SecurePassGen 密码库文件")
        if int(doc.get(_VERSION_KEY, 0)) > FORMAT_VERSION:
            raise CorruptVault("密码库由更新版本创建，请升级软件")
        return doc

    @classmethod
    def _read(cls, path: str) -> dict:
        """Read and validate a vault file from disk."""
        try:
            with open(path, "r", encoding="utf-8") as f:
                doc = json.load(f)
        except (OSError, ValueError) as exc:
            raise CorruptVault(f"无法读取密码库文件: {exc}") from exc
        return cls._parse_doc(doc)

    @classmethod
    def _decrypt_payload(cls, doc: dict, dek: bytes) -> dict:
        """AEAD-decrypt the document payload with the DEK and decode its JSON."""
        return json.loads(crypto.unseal(dek, doc[_PAYLOAD_KEY], cls._aad(doc)).decode("utf-8"))

    @staticmethod
    def _entries_and_deleted(data: dict) -> tuple[list[Entry], dict[str, float]]:
        """Split a decrypted payload into entries and deletion tombstones."""
        entries = [Entry.from_dict(d) for d in data.get("entries", [])]
        raw_del = data.get("deleted", {})
        deleted = {str(k): float(v) for k, v in raw_del.items()} if isinstance(raw_del, dict) else {}
        return entries, deleted

    @classmethod
    def _decrypt_doc(cls, doc: dict, master: str) -> tuple[dict, bytes, dict, list[Entry], dict[str, float]]:
        """Validate an envelope, open its master key slot and decrypt everything."""
        doc = cls._parse_doc(doc)
        if _SLOTS_KEY in doc:
            slots = doc[_SLOTS_KEY]
            if not isinstance(slots, dict) or _SLOT_MASTER not in slots:
                raise CorruptVault("密码库缺少主密钥槽")
            dek = cls._unwrap_dek(master, slots[_SLOT_MASTER], _SLOT_MASTER)
        else:
            # v3 envelope: the master password derives the payload key directly.
            key = crypto.derive_key(master, doc[_KDF_KEY])
            dek = key
            slots = {
                _SLOT_MASTER: {_KDF_KEY: doc[_KDF_KEY],
                               _WRAPPED_DEK_KEY: crypto.seal(key, dek, _SLOT_MASTER.encode("utf-8"))},
                _SLOT_FILE: None,
                _SLOT_CODES: [],
            }
        entries, deleted = cls._entries_and_deleted(cls._decrypt_payload(doc, dek))
        return doc, dek, slots, entries, deleted

    @classmethod
    def _decrypt_file(cls, path: str, master: str) -> tuple[dict, bytes, dict, list[Entry], dict[str, float]]:
        """Read a vault file from disk and decrypt it with ``master``."""
        return cls._decrypt_doc(cls._read(path), master)

    @classmethod
    def decrypt_bytes(cls, raw: bytes, master: str) -> tuple[list[Entry], dict[str, float]]:
        """Decrypt raw vault bytes (sync transport) into entries and tombstones."""
        try:
            doc = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise CorruptVault(f"密文格式损坏: {exc}") from exc
        _, _, _, entries, deleted = cls._decrypt_doc(doc, master)
        return entries, deleted

    # ── lifecycle ─────────────────────────────────────────────────
    def create(self, master: str, *, file_hash: str | None = None,
               recovery_codes: list[str] | None = None) -> None:
        """Create a new vault protected by ``master`` with optional recovery slots."""
        if os.path.exists(self.path):
            raise FileExistsError("密码库已存在")
        dek = os.urandom(crypto.KEY_LEN)
        slots: dict = {
            _SLOT_MASTER: self._wrap_dek(master, dek, _SLOT_MASTER),
            _SLOT_FILE: self._wrap_dek(file_hash, dek, _SLOT_FILE) if file_hash else None,
            _SLOT_CODES: self._code_slots(recovery_codes or [], dek),
        }
        with self._lock:
            self._dek, self._slots, self.entries, self.deleted = dek, slots, [], {}
            self.save()

    def _code_slots(self, codes: list[str], dek: bytes) -> list[dict]:
        """Wrap one DEK copy per recovery code (ids 1..N, cheaper scrypt cost)."""
        return [
            {"id": idx + 1, **self._wrap_dek(code, dek, _code_label(idx + 1),
                                             scrypt_n=recovery.RECOVERY_SCRYPT_N)}
            for idx, code in enumerate(codes)
        ]

    def unlock(self, master: str) -> str | None:
        """Unlock the vault. Returns a migration message if a legacy vault was converted."""
        if os.path.exists(self.path):
            _, dek, slots, entries, deleted = self._decrypt_file(self.path, master)
            with self._lock:
                self._dek, self._slots, self.entries, self.deleted = dek, slots, entries, deleted
                self.revision += 1
            return None
        if legacy.detect(self.data_dir):
            items = legacy.load_entries(self.data_dir, master)
            dek = os.urandom(crypto.KEY_LEN)
            slots = {_SLOT_MASTER: self._wrap_dek(master, dek, _SLOT_MASTER), _SLOT_FILE: None, _SLOT_CODES: []}
            with self._lock:
                self._dek, self._slots, self.deleted = dek, slots, {}
                self.entries = [Entry.from_dict(d) for d in items]
                self.save()
            backup = legacy.archive(self.data_dir)
            return f"已将旧版密码库 ({len(items)} 条) 升级为 AES-256-GCM 新格式，旧文件备份于 {backup}"
        raise FileNotFoundError("密码库不存在")

    def lock(self) -> None:
        """Drop the DEK and wipe in-memory passwords and history."""
        with self._lock:
            self._dek = None
            self._slots = {}
            for e in self.entries:
                e.password = ""
                e.history = []
            self.entries = []
            self.deleted = {}
            self.revision += 1

    def save(self) -> None:
        """Encrypt and atomically write the vault, pruning stale tombstones."""
        with self._lock:
            self._require()
            now = _now()
            cutoff = _old_cutoff(now)
            self.deleted = {k: ts for k, ts in self.deleted.items() if ts >= cutoff}
            header = {
                _APP_KEY: FORMAT_ID,
                _VERSION_KEY: FORMAT_VERSION,
                _KDF_KEY: self._slots[_SLOT_MASTER][_KDF_KEY],
                _SLOTS_KEY: self._slots,
            }
            payload = json.dumps({
                "entries": [e.to_dict() for e in self.entries],
                "deleted": self.deleted,
                "saved_at": now,
            }, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            doc = dict(header, payload=crypto.seal(self._dek, payload, self._aad(header)))
            os.makedirs(self.data_dir, exist_ok=True)
            if os.path.exists(self.path):
                try:
                    shutil.copy2(self.path, self.path + ".bak")
                except OSError:
                    pass
            atomic_write(self.path, json.dumps(doc, indent=1).encode("utf-8"))
            self.revision += 1

    def export_encrypted_bytes(self) -> bytes:
        """Save and return the raw encrypted vault bytes for sync upload."""
        with self._lock:
            self.save()
            with open(self.path, "rb") as f:
                return f.read()

    def verify_master(self, master: str) -> bool:
        """Check ``master`` against the stored master slot in constant time."""
        with self._lock:
            self._require()
            try:
                dek = self._unwrap_dek(master, self._slots[_SLOT_MASTER], _SLOT_MASTER)
            except InvalidPassword:
                return False
            return hmac.compare_digest(dek, self._dek)

    def change_master(self, old: str, new: str) -> None:
        """Re-wrap the DEK under a new master password after verifying the old one."""
        if not self.verify_master(old):
            raise InvalidPassword("当前主密码错误")
        new_slot = self._wrap_dek(new, self._dek, _SLOT_MASTER)
        with self._lock:
            self._slots[_SLOT_MASTER] = new_slot
            self.save()

    # ── recovery slots ────────────────────────────────────────────
    def recovery_status(self) -> dict:
        """Report whether file recovery is set up and how many codes remain."""
        if self.is_unlocked:
            slots = self._slots
        elif os.path.exists(self.path):
            slots = self._read(self.path).get(_SLOTS_KEY) or {}
        else:
            return {"has_file": False, "codes_remaining": 0}
        return {
            "has_file": bool(slots.get(_SLOT_FILE)),
            "codes_remaining": len(slots.get(_SLOT_CODES) or []),
        }

    def set_file_recovery(self, file_hash: str) -> None:
        """Bind a key-file hash as an additional DEK-unwrapping slot."""
        with self._lock:
            self._require()
            self._slots[_SLOT_FILE] = self._wrap_dek(file_hash, self._dek, _SLOT_FILE)
            self.save()

    def set_recovery_codes(self, codes: list[str]) -> None:
        """Replace every one-time recovery-code slot with ``codes``."""
        with self._lock:
            self._require()
            self._slots[_SLOT_CODES] = self._code_slots(codes, self._dek)
            self.save()

    def recover_with_file(self, file_hash: str, new_master: str) -> None:
        """Reset the master password using the configured recovery key file."""
        doc = self._read(self.path)
        slots = dict(doc.get(_SLOTS_KEY) or {})
        fslot = slots.get(_SLOT_FILE)
        if not fslot:
            raise InvalidPassword("该密码库未配置文件密码恢复方案")
        dek = self._unwrap_dek(file_hash, fslot, _SLOT_FILE)
        entries, deleted = self._entries_and_deleted(self._decrypt_payload(doc, dek))
        slots[_SLOT_MASTER] = self._wrap_dek(new_master, dek, _SLOT_MASTER)
        with self._lock:
            self._dek, self._slots, self.entries, self.deleted = dek, slots, entries, deleted
            self.save()

    @staticmethod
    def _try_code_slots(cslots: list[dict], code: str) -> tuple[bytes | None, int]:
        """Try each recovery-code slot; return (dek, index) of the first match."""
        for idx, cslot in enumerate(cslots):
            try:
                return Vault._unwrap_dek(code, cslot, f"code:{cslot.get('id')}"), idx
            except InvalidPassword:
                continue
        return None, -1

    def recover_with_code(self, code: str, new_master: str) -> int:
        """Reset the master password with a one-time code; returns codes left."""
        norm = recovery.normalize_code(code)
        doc = self._read(self.path)
        slots = dict(doc.get(_SLOTS_KEY) or {})
        cslots = list(slots.get(_SLOT_CODES) or [])
        if not cslots:
            raise InvalidPassword("暂无可用的手写恢复码")
        dek, hit_idx = self._try_code_slots(cslots, norm)
        if dek is None:
            raise InvalidPassword("恢复码错误或已使用")
        entries, deleted = self._entries_and_deleted(self._decrypt_payload(doc, dek))
        cslots.pop(hit_idx)
        slots[_SLOT_CODES] = cslots
        slots[_SLOT_MASTER] = self._wrap_dek(new_master, dek, _SLOT_MASTER)
        with self._lock:
            self._dek, self._slots, self.entries, self.deleted = dek, slots, entries, deleted
            self.save()
        return len(cslots)

    # ── CRUD ──────────────────────────────────────────────────────
    @staticmethod
    def _clean(values: dict) -> dict:
        """Keep only editable fields, trimming text and defaulting the category."""
        out = {}
        for k, v in values.items():
            if k not in Entry.EDITABLE:
                continue
            if isinstance(v, str) and k not in ("password", "notes"):
                v = v.strip()
            out[k] = v
        if "category" in out and not out["category"]:
            out["category"] = _DEFAULT_CATEGORY
        return out

    def add(self, **values) -> Entry:
        """Insert a new entry at the top and save."""
        with self._lock:
            self._require()
            e = Entry(**self._clean(values))
            self.entries.insert(0, e)
            self.save()
            debug_log.log("VAULT", "add", id=e.id, title=e.display_title, category=e.category)
            return e

    def update(self, entry_id: str, **values) -> Entry:
        """Patch an entry, rotating password history when the password changes."""
        with self._lock:
            self._require()
            e = self.get(entry_id)
            if e is None:
                raise KeyError(entry_id)
            values = self._clean(values)
            new_pw = values.pop("password", None)
            now = _now()
            pw_changed = False
            if new_pw is not None and new_pw != e.password:
                if e.password:
                    e.history.insert(0, {"password": e.password, "replaced_at": now})
                    del e.history[MAX_HISTORY:]
                e.password = new_pw
                e.password_changed_at = now
                pw_changed = True
            for k, v in values.items():
                setattr(e, k, v)
            e.updated_at = now
            self.save()
            debug_log.log("VAULT", "update", id=e.id, title=e.display_title, pw_changed=pw_changed)
            return e

    def delete(self, ids: Iterable[str]) -> int:
        """Tombstone and remove the given entries; returns how many were removed."""
        ids = set(ids)
        with self._lock:
            self._require()
            now = _now()
            removed = 0
            kept = []
            for e in self.entries:
                if e.id in ids:
                    self.deleted[e.id] = now
                    removed += 1
                else:
                    kept.append(e)
            self.entries = kept
            if removed:
                self.save()
                debug_log.log("VAULT", "delete", count=removed)
            return removed

    def clear(self) -> None:
        """Tombstone and remove every entry."""
        with self._lock:
            self._require()
            now = _now()
            cnt = len(self.entries)
            for e in self.entries:
                self.deleted[e.id] = now
            self.entries = []
            self.save()
            debug_log.log("VAULT", "clear", count=cnt)

    def get(self, entry_id: str) -> Entry | None:
        """Look up a live entry by id."""
        return next((e for e in self.entries if e.id == entry_id), None)

    def query(self, text: str = "", category: str | None = None, favorites_only: bool = False,
              sort: str = "updated", descending: bool = True) -> list[Entry]:
        """Filter entries by text/category/favorite, then sort them."""
        q = text.strip().lower()
        items = [e for e in self.entries
                 if (not q or e.matches(q))
                 and (not category or e.category == category)
                 and (not favorites_only or e.favorite)]
        items.sort(key=_sort_key(sort), reverse=descending)
        return items

    def categories(self) -> list[str]:
        """Default categories plus any extra ones currently in use."""
        used = {e.category for e in self.entries if e.category}
        return DEFAULT_CATEGORIES + sorted(used - set(DEFAULT_CATEGORIES))

    # ── import / export ───────────────────────────────────────────
    def _merge(self, candidates: list[Entry]) -> tuple[int, int]:
        """Insert non-duplicate candidates; returns (added, skipped)."""
        with self._lock:
            self._require()
            existing = {e.dedupe_key() for e in self.entries}
            ids = {e.id for e in self.entries}
            added = skipped = 0
            for e in candidates:
                if not e.password or e.dedupe_key() in existing:
                    skipped += 1
                    continue
                if e.id in ids:
                    e.id = uuid.uuid4().hex
                existing.add(e.dedupe_key())
                ids.add(e.id)
                self.entries.insert(0, e)
                added += 1
            if added:
                self.save()
            return added, skipped

    _CSV_ALIASES = {
        "title": ("name", "title", "名称", "标题"),
        "url": ("url", "website", "login_uri", "网址", "网站"),
        "username": ("username", "login_username", "login", "user", "用户名", "账号"),
        "password": ("password", "login_password", "密码"),
        "notes": ("note", "notes", "extra", "comment", "备注"),
        "category": ("category", "folder", "group", "分类"),
    }

    @staticmethod
    def _read_csv_text(path: str) -> str:
        """Read a CSV file as text, trying UTF-8 (BOM) then GB18030."""
        for enc in _CSV_ENCODINGS:
            try:
                with open(path, "r", encoding=enc, newline="") as f:
                    return f.read()
            except UnicodeDecodeError:
                continue
        raise ValueError("无法识别 CSV 文件编码")

    @classmethod
    def _csv_colmap(cls, fieldnames: list[str] | None) -> dict[str, str]:
        """Map entry fields to actual CSV columns by alias (first alias wins)."""
        header = {h.strip().lower(): h for h in (fieldnames or [])}
        colmap = {}
        for field_name, aliases in cls._CSV_ALIASES.items():
            for a in aliases:
                if a in header:
                    colmap[field_name] = header[a]
                    break
        return colmap

    def import_csv(self, path: str) -> tuple[int, int]:
        """Import entries from a CSV export; returns (added, skipped)."""
        reader = csv.DictReader(self._read_csv_text(path).splitlines())
        colmap = self._csv_colmap(reader.fieldnames)
        if "password" not in colmap:
            raise ValueError("CSV 中未找到 password（密码）列")
        cands = []
        for row in reader:
            vals = {k: (row.get(col) or "") for k, col in colmap.items()}
            if not vals.get("password"):
                continue
            if not vals.get("title", "").strip():
                vals["title"] = host_of(vals.get("url", "")) or _UNTITLED
            cands.append(Entry(**self._clean(vals)))
        return self._merge(cands)

    def export_csv(self, path: str) -> int:
        """Write all entries to a Chrome-compatible CSV file; returns the count."""
        with self._lock:
            self._require()
            with open(path, "w", encoding="utf-8", newline="") as f:
                w = csv.writer(f)
                w.writerow(_CSV_EXPORT_HEADER)
                for e in self.entries:
                    w.writerow([e.title, e.url, e.username, e.password, e.notes])
            return len(self.entries)

    def import_json(self, path: str) -> tuple[int, int]:
        """Import entries from a JSON export; returns (added, skipped)."""
        with open(path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
        items = data.get("entries", []) if isinstance(data, dict) else data
        if not isinstance(items, list):
            raise ValueError("JSON 格式不正确")
        cands = []
        for d in items:
            if not isinstance(d, dict):
                continue
            e = Entry.from_dict(d)
            e.title, e.category = e.title or host_of(e.url) or _UNTITLED, e.category or _DEFAULT_CATEGORY
            cands.append(e)
        return self._merge(cands)

    def export_json(self, path: str) -> int:
        """Write all entries to a JSON export; returns the count."""
        with self._lock:
            self._require()
            data = {_APP_KEY: FORMAT_ID, "exported_at": _now(), "entries": [e.to_dict() for e in self.entries]}
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            return len(self.entries)

    def export_backup(self, path: str) -> None:
        """Copy the encrypted vault file to ``path`` as a restorable backup."""
        self.save()
        shutil.copy2(self.path, path)

    def import_backup(self, path: str, master: str) -> tuple[int, int]:
        """Merge entries from an encrypted backup file; returns (added, skipped)."""
        _, _, _, entries, _ = self._decrypt_file(path, master)
        return self._merge(entries)

    @staticmethod
    def _merge_history(a: list, b: list) -> list:
        """Union two password-history lists, newest first, capped at MAX_HISTORY."""
        seen: set[tuple] = set()
        merged: list[dict] = []
        for item in list(a) + list(b):
            if not isinstance(item, dict):
                continue
            key = (item.get("password", ""), round(float(item.get("replaced_at", 0)), _HISTORY_TS_DIGITS))
            if key in seen:
                continue
            seen.add(key)
            merged.append(item)
        merged.sort(key=lambda x: float(x.get("replaced_at", 0)), reverse=True)
        return merged[:MAX_HISTORY]

    def _combined_deleted(self, remote_deleted: dict[str, float]) -> dict[str, float]:
        """Merge deletion tombstones from both sides, keeping the newest timestamp."""
        combined = dict(self.deleted)
        for eid, ts in (remote_deleted or {}).items():
            combined[eid] = max(combined.get(eid, 0.0), float(ts))
        return combined

    def _merge_entry_pair(self, le: Entry, re: Entry) -> tuple[Entry, bool]:
        """Resolve a local/remote entry pair; returns (winner, remote_was_newer)."""
        if re.updated_at > le.updated_at:
            re.history = self._merge_history(re.history, le.history)
            if le.password and le.password != re.password:
                re.history = self._merge_history(
                    re.history, [{"password": le.password, "replaced_at": le.updated_at}])
            return re, True
        le.history = self._merge_history(le.history, re.history)
        return le, False

    def _merge_local(self, remote_by_id: dict[str, Entry],
                     combined_deleted: dict[str, float]) -> tuple[list[Entry], int, int, set[tuple]]:
        """Fold local entries against remote counterparts and tombstones."""
        merged: list[Entry] = []
        seen_dedupe: set[tuple] = set()
        updated = deleted_cnt = 0
        for le in self.entries:
            del_ts = combined_deleted.get(le.id, 0.0)
            re = remote_by_id.get(le.id)
            if re is None:
                if del_ts > le.updated_at:
                    deleted_cnt += 1
                    continue
                winner = le
            else:
                if del_ts > max(le.updated_at, re.updated_at):
                    deleted_cnt += 1
                    continue
                winner, was_updated = self._merge_entry_pair(le, re)
                updated += was_updated
            merged.append(winner)
            seen_dedupe.add(winner.dedupe_key())
        return merged, updated, deleted_cnt, seen_dedupe

    def _merge_remote_only(self, remote_entries: list[Entry], local_by_id: dict[str, Entry],
                           combined_deleted: dict[str, float],
                           seen_dedupe: set[tuple]) -> tuple[list[Entry], int]:
        """Collect remote-only entries that survive tombstones and dedupe."""
        added: list[Entry] = []
        added_cnt = 0
        for re in remote_entries:
            if re.id in local_by_id:
                continue
            if combined_deleted.get(re.id, 0.0) > re.updated_at:
                continue
            if re.dedupe_key() in seen_dedupe:
                continue
            added.insert(0, re)
            seen_dedupe.add(re.dedupe_key())
            added_cnt += 1
        return added, added_cnt

    def merge_remote(self, remote_entries: list[Entry], remote_deleted: dict[str, float]) -> dict:
        """Bidirectional sync merge using entry IDs, updated_at timestamps, and deletion tombstones."""
        with self._lock:
            self._require()
            combined_deleted = self._combined_deleted(remote_deleted)
            local_by_id = {e.id: e for e in self.entries}
            remote_by_id = {e.id: e for e in remote_entries}

            merged, updated, deleted_cnt, seen_dedupe = self._merge_local(remote_by_id, combined_deleted)
            added, added_cnt = self._merge_remote_only(remote_entries, local_by_id,
                                                       combined_deleted, seen_dedupe)

            self.entries = added + merged
            self.deleted = combined_deleted
            self.save()
            return {"added": added_cnt, "updated": updated, "deleted": deleted_cnt, "total": len(self.entries)}

    # ── security health ───────────────────────────────────────────
    @staticmethod
    def _scan_strengths(entries: list[Entry], r: HealthReport) -> dict[str, list[Entry]]:
        """Classify entries by strength and age; returns password -> entries groups."""
        by_pw: dict[str, list[Entry]] = {}
        cutoff = _old_cutoff(_now())
        cache: dict[str, Strength] = {}
        for e in entries:
            if not e.password:
                continue
            s = cache.get(e.password)
            if s is None:
                s = cache[e.password] = evaluate(e.password)
            if s.level <= _WEAK_LEVEL_MAX:
                r.weak.append((e, s))
            else:
                r.strong += 1
            by_pw.setdefault(e.password, []).append(e)
            if e.password_changed_at < cutoff:
                r.old.append(e)
        return by_pw

    @staticmethod
    def _health_score(r: HealthReport) -> int:
        """Weighted 0-100 score derived from weak/reused/old entry ratios."""
        n = r.total
        penalty = (_WEAK_PENALTY * len(r.weak) / n
                   + _REUSED_PENALTY * r.reused_count / n
                   + _OLD_PENALTY * len(r.old) / n)
        return max(0, min(100, round(100 - penalty)))

    def health(self) -> HealthReport:
        """Scan every entry for weak, reused and old passwords and score the vault."""
        with self._lock:
            entries = list(self.entries)
        r = HealthReport(total=len(entries))
        if not entries:
            return r
        by_pw = self._scan_strengths(entries, r)
        r.reused = sorted((g for g in by_pw.values() if len(g) > 1), key=len, reverse=True)
        r.weak.sort(key=lambda t: t[1].entropy)
        r.old.sort(key=lambda e: e.password_changed_at)
        r.score = self._health_score(r)
        return r
