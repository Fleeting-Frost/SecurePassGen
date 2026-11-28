"""WebDAV ciphertext-only sync client (pure stdlib urllib + xml.etree)."""

from __future__ import annotations

import base64
import json
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from .vault import FORMAT_ID

VAULT_REMOTE_NAME = "vault.spv"
BACKUP_SUBDIR = "backups"
SNAPSHOT_NAME_TEMPLATE = "vault_%Y%m%d_%H%M%S.spv"
SNAPSHOT_SUFFIX = ".spv"
DEFAULT_TIMEOUT = 15.0
USER_AGENT = "SecurePassGen/3.1"
JSON_CONTENT_TYPE = "application/json; charset=utf-8"
# MKCOL is idempotent: these statuses mean "directory ready" (405 = already exists).
DIR_READY_STATUSES = (200, 201, 204, 301, 405)
# HTTP errors tolerated while walking/creating the remote directory tree.
DIR_TOLERATED_ERRORS = (301, 405, 409)


class WebDavError(Exception):
    """WebDAV operation or security-policy error."""


@dataclass
class WebDavConfig:
    url: str
    username: str = ""
    password: str = ""
    remote_dir: str = "SecurePassGen"
    verify_ssl: bool = True


class _MethodRequest(urllib.request.Request):
    """urllib request pinned to an explicit WebDAV method (MKCOL, PROPFIND, ...)."""

    def __init__(self, url: str, method: str, data: bytes | None = None, headers: dict | None = None):
        super().__init__(url, data=data, headers=headers or {}, method=method)


def _is_ciphertext_doc(doc: object) -> bool:
    """Whether a parsed JSON document is a well-formed encrypted .spv container."""
    return (
        isinstance(doc, dict)
        and doc.get("app") == FORMAT_ID
        and isinstance(doc.get("kdf"), dict)
        and isinstance(doc.get("payload"), str)
        and bool(doc["payload"])
        and "entries" not in doc
        and "password" not in doc
    )


def assert_ciphertext_payload(data: bytes) -> None:
    """Block any attempt to upload plaintext vault data to WebDAV."""
    try:
        doc = json.loads(data.decode("utf-8"))
    except Exception as exc:
        raise WebDavError("安全策略拦截：上传数据不是有效的加密 .spv 密文文件") from exc
    if not _is_ciphertext_doc(doc):
        raise WebDavError("安全策略拦截：禁止向 WebDAV 上传明文数据，仅允许加密后的 .spv 密文文件")


class WebDavClient:
    """Minimal WebDAV client restricted to encrypted .spv payloads."""

    def __init__(self, cfg: WebDavConfig, timeout: float = DEFAULT_TIMEOUT):
        base = (cfg.url or "").strip()
        if not base:
            raise WebDavError("请填写 WebDAV 服务器地址")
        if not base.startswith(("http://", "https://")):
            raise WebDavError("WebDAV 地址必须以 https:// 或 http:// 开头")
        self.base_url = base.rstrip("/")
        self.remote_dir = "/".join(seg for seg in (cfg.remote_dir or "").strip("/").split("/") if seg)
        self.username = cfg.username or ""
        self.password = cfg.password or ""
        self.timeout = timeout
        self._opener = self._build_opener(cfg)

    def _build_opener(self, cfg: WebDavConfig) -> urllib.request.OpenerDirector:
        """Build the urllib opener for SSL and digest-auth configuration."""
        handlers: list = []
        if not cfg.verify_ssl:
            ctx = ssl._create_unverified_context()  # noqa: SLF001 - user explicitly disabled SSL check for self-signed NAS
            handlers.append(urllib.request.HTTPSHandler(context=ctx))
        if self.username:
            mgr = urllib.request.HTTPPasswordMgrWithDefaultRealm()
            mgr.add_password(None, self.base_url + "/", self.username, self.password)
            handlers.append(urllib.request.HTTPDigestAuthHandler(mgr))
        return urllib.request.build_opener(*handlers)

    def _auth_header(self) -> dict[str, str]:
        if not self.username and not self.password:
            return {}
        tok = base64.b64encode(f"{self.username}:{self.password}".encode("utf-8")).decode("ascii")
        return {"Authorization": f"Basic {tok}"}

    @staticmethod
    def _split_segments(value: str) -> list[str]:
        """Split a path value into non-empty, slash-free segments."""
        return [s for s in value.strip("/").split("/") if s]

    def _url(self, *parts: str) -> str:
        segs = [self.remote_dir] if self.remote_dir else []
        for p in parts:
            segs.extend(self._split_segments(p))
        encoded = "/".join(urllib.parse.quote(s, safe="") for s in segs)
        return f"{self.base_url}/{encoded}" if encoded else f"{self.base_url}/"

    def _request(self, method: str, url: str, data: bytes | None = None,
                 headers: dict | None = None) -> tuple[int, dict, bytes]:
        hdrs = {"User-Agent": USER_AGENT, **self._auth_header(), **(headers or {})}
        req = _MethodRequest(url, method, data=data, headers=hdrs)
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as err:
            return self._handle_http_error(err)
        except ssl.SSLError as err:
            raise WebDavError(f"SSL 证书校验失败：{err}（如使用自签名 NAS，可关闭校验选项）") from err
        except urllib.error.URLError as err:
            raise WebDavError(f"无法连接 WebDAV 服务器：{err.reason}") from err
        except TimeoutError as err:
            raise WebDavError("连接 WebDAV 服务器超时") from err

    @staticmethod
    def _handle_http_error(err: urllib.error.HTTPError) -> tuple[int, dict, bytes]:
        """Map an HTTP error to a WebDavError, an empty 405 reply, or a re-raise."""
        code = err.code
        if code in (401, 403):
            raise WebDavError("认证失败：请检查用户名与密码 / 应用专用密码（HTTP %d）" % code) from err
        if code == 404:
            raise
        if code == 405:
            return code, dict(err.headers or {}), b""
        raise WebDavError(f"WebDAV 服务器返回错误 (HTTP {code})") from err

    def _mkdir(self, url: str) -> None:
        """Create one remote directory level, tolerating "already exists" replies."""
        try:
            status, _, _ = self._request("MKCOL", url + "/")
            if status not in DIR_READY_STATUSES:
                raise WebDavError(f"创建远端目录失败 (HTTP {status})")
        except urllib.error.HTTPError as err:
            if err.code not in DIR_TOLERATED_ERRORS:
                raise WebDavError(f"创建远端目录失败 (HTTP {err.code})") from err

    def ensure_dir(self, subpath: str = "") -> None:
        """Create the remote directory (and optional subpath) level by level."""
        segs = self._split_segments(self.remote_dir) if self.remote_dir else []
        segs.extend(self._split_segments(subpath))
        cur = self.base_url
        for s in segs:
            cur = f"{cur}/{urllib.parse.quote(s, safe='')}"
            self._mkdir(cur)

    def test_connection(self) -> str:
        """Verify credentials and the remote directory, creating it when missing."""
        try:
            self._request("PROPFIND", self._url(), headers={"Depth": "0"})
        except urllib.error.HTTPError as err:
            if err.code != 404:
                raise WebDavError(f"连接检查失败 (HTTP {err.code})") from err
        self.ensure_dir()
        return f"连接成功 · 远端目录：{self._url()}"

    def _upload(self, data: bytes, subpath: str, url: str, label: str) -> None:
        """Validate the payload as ciphertext, then PUT it to *url*."""
        assert_ciphertext_payload(data)
        self.ensure_dir(subpath)
        try:
            self._request("PUT", url, data=data, headers={"Content-Type": JSON_CONTENT_TYPE})
        except urllib.error.HTTPError as err:
            raise WebDavError(f"{label} (HTTP {err.code})") from err

    def upload_vault(self, data: bytes, filename: str = VAULT_REMOTE_NAME) -> str:
        """Upload the encrypted vault file and return its remote URL."""
        url = self._url(filename)
        self._upload(data, "", url, "上传失败")
        return url

    def download_vault(self, filename: str = VAULT_REMOTE_NAME) -> bytes | None:
        """Download the remote vault file, or None when it does not exist yet."""
        return self._download(self._url(filename), "下载失败", missing_ok=True)

    def upload_snapshot(self, data: bytes) -> str:
        """Upload a timestamped encrypted snapshot and return its remote file name."""
        name = time.strftime(SNAPSHOT_NAME_TEMPLATE)
        self._upload(data, BACKUP_SUBDIR, self._url(BACKUP_SUBDIR, name), "上传快照失败")
        return name

    def _download(self, url: str, label: str, missing_ok: bool) -> bytes | None:
        """GET a remote file; a 404 maps to None only when *missing_ok*."""
        try:
            _, _, body = self._request("GET", url)
            return body
        except urllib.error.HTTPError as err:
            if missing_ok and err.code == 404:
                return None
            raise WebDavError(f"{label} (HTTP {err.code})") from err

    def _snapshot_entry(self, resp: ET.Element) -> dict | None:
        """Extract one snapshot record from a PROPFIND <response> element."""
        href = ""
        size = 0
        modified = ""
        is_dir = False
        for child in resp.iter():
            tag = child.tag.split("}")[-1].lower()
            if tag == "href" and child.text and not href:
                href = child.text.strip()
            elif tag == "getcontentlength" and child.text:
                try:
                    size = int(child.text.strip())
                except ValueError:
                    pass
            elif tag == "getlastmodified" and child.text:
                modified = child.text.strip()
            elif tag == "collection":
                is_dir = True
        if is_dir or not href or href.endswith("/"):
            return None
        name = urllib.parse.unquote(href.rstrip("/").split("/")[-1])
        if not name.endswith(SNAPSHOT_SUFFIX):
            return None
        return {"name": name, "size": size, "modified": modified}

    def list_snapshots(self) -> list[dict]:
        """List remote snapshots as ``{"name", "size", "modified"}``, newest first."""
        self.ensure_dir(BACKUP_SUBDIR)
        try:
            _, _, body = self._request("PROPFIND", self._url(BACKUP_SUBDIR) + "/", headers={"Depth": "1"})
        except urllib.error.HTTPError as err:
            if err.code == 404:
                return []
            raise WebDavError(f"列举快照失败 (HTTP {err.code})") from err
        if not body.strip():
            return []
        try:
            root = ET.fromstring(body)
        except ET.ParseError:
            return []

        items: list[dict] = []
        for resp in root.iter():
            if resp.tag.split("}")[-1].lower() != "response":
                continue
            entry = self._snapshot_entry(resp)
            if entry is not None:
                items.append(entry)
        items.sort(key=lambda x: x["name"], reverse=True)
        return items

    def download_snapshot(self, name: str) -> bytes:
        """Download one remote snapshot by file name."""
        body = self._download(self._url(BACKUP_SUBDIR, name), "下载快照失败", missing_ok=False)
        return body if body is not None else b""
