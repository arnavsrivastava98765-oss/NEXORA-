from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
import re
import secrets
import socket
import stat
import time
from collections import defaultdict, deque
from pathlib import Path
from urllib.parse import urlparse

from app.core.config import LOOPBACK_HOSTS

# Windows NTFS reserved device names (case-insensitive, with or without extension)
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "con", "prn", "aux", "nul",
        *(f"com{i}" for i in range(1, 10)),
        *(f"lpt{i}" for i in range(1, 10)),
    }
)

# Sensitive file/folder patterns blocked from workspace APIs, staging, and model exposure
_SENSITIVE_FILENAMES = frozenset(
    {
        ".env",
        ".envrc",
        ".htpasswd",
        "kubeconfig",
        "id_rsa",
        "id_dsa",
        "id_ecdsa",
        "id_ed25519",
        "credentials.json",
        "secrets.json",
        "service-account.json",
        "service_account.json",
        "npmrc",
        ".npmrc",
        ".pypirc",
        ".netrc",
        ".git-credentials",
        "shadow",
        "passwd",
        "nexora.db",
    }
)

_SENSITIVE_EXTENSIONS = frozenset(
    {
        ".pem", ".key", ".ppk", ".p12", ".pfx", ".jks", ".keystore",
        ".kdbx", ".db", ".sqlite", ".sqlite3", ".tfstate", ".tfvars",
    }
)

SENSITIVE_PARTS = frozenset(
    {".git", ".ssh", ".aws", ".gnupg", ".azure", ".kube", ".docker"}
)

_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
_NAT64_WELL_KNOWN = ipaddress.ip_network("64:ff9b::/96")
_NAT64_LOCAL = ipaddress.ip_network("64:ff9b:1::/48")

_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9@._:/-]+$")
_GEMINI_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_GITHUB_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


class SecurityError(Exception):
    """Raised when a security boundary (path, URL, SSRF, CSRF, auth) is violated."""


class CSRFManager:
    """Cryptographic CSRF nonce (per-process locally; deployment-seeded on stateless serverless)."""

    def __init__(self, seed: str = "") -> None:
        if seed:
            self._token = hmac.new(seed.encode("utf-8"), b"nexora-csrf-v1", hashlib.sha256).hexdigest()
        else:
            self._token = secrets.token_urlsafe(32)

    @property
    def token(self) -> str:
        return self._token

    def verify(self, candidate: str | None) -> bool:
        if not candidate:
            return False
        return hmac.compare_digest(self._token, candidate.strip())


class SlidingWindowRateLimiter:
    """Bounded-memory per-key sliding-window rate limiter."""

    def __init__(self, max_requests: int = 120, window_seconds: int = 60, max_keys: int = 2048) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.max_keys = max_keys
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._last_prune = time.monotonic()

    def _prune(self, cutoff: float) -> None:
        stale = [k for k, dq in self._hits.items() if not dq or dq[-1] < cutoff]
        for k in stale:
            del self._hits[k]
        while len(self._hits) > self.max_keys:
            oldest_key = next(iter(self._hits))
            del self._hits[oldest_key]
        self._last_prune = time.monotonic()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        if (now - self._last_prune) > self.window_seconds or len(self._hits) > self.max_keys:
            self._prune(cutoff)
        bucket = self._hits[key]
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= self.max_requests:
            return False
        bucket.append(now)
        return True


def _norm_segment(segment: str) -> str:
    return segment.rstrip(" .").lower()


def canonical_relpath_key(relative_path: str) -> str:
    """Canonical NTFS-safe lowercase forward-slash path key for conflict detection."""
    parts = [_norm_segment(p) for p in re.split(r"[\\/]+", relative_path.strip()) if p.strip(" .")]
    return "/".join(parts)


def is_sensitive_relpath(rel_path: Path) -> bool:
    """Return True if any normalized segment or filename matches secret/DB rules."""
    for part in rel_path.parts:
        low = _norm_segment(part)
        if not low:
            continue
        if low in SENSITIVE_PARTS:
            return True
        if low == ".env" or low.endswith(".env") or (low.startswith(".env.") and low != ".env.example"):
            return True
        if low in _SENSITIVE_FILENAMES:
            return True
        if low.endswith((".db-wal", ".db-shm", ".db-journal")):
            return True
        if any(low.endswith(ext) for ext in _SENSITIVE_EXTENSIONS):
            return True
        if "secret" in low and low.endswith((".json", ".yaml", ".yml", ".toml", ".ini", ".txt")):
            return True
    return False


def is_reparse_or_symlink(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False
    except NotADirectoryError:
        return False
    except OSError as exc:
        raise SecurityError(f"Cannot safely inspect path: {path.name}") from exc
    if stat.S_ISLNK(st.st_mode):
        return True
    file_attrs = getattr(st, "st_file_attributes", 0)
    return bool(file_attrs & _FILE_ATTRIBUTE_REPARSE_POINT)


def resolve_safe_workspace_path(
    workspace_root: Path,
    relative_path: str,
    *,
    allow_sensitive: bool = False,
    must_exist: bool = False,
    allow_root: bool = False,
) -> Path:
    """
    Resolve a relative path safely inside workspace_root.
    Defends against .. traversal, absolute/UNC/extended prefixes, NTFS ADS,
    reserved device names, trailing-space/dot spoofing, 8.3 short-name aliases,
    symlinks/NTFS junctions along every segment, and sensitive files.
    """
    if "\x00" in relative_path:
        raise SecurityError("Null bytes are forbidden in paths.")

    raw = relative_path.strip()
    if raw in ("", "."):
        if allow_root:
            if is_reparse_or_symlink(workspace_root):
                raise SecurityError("Workspace root cannot be a symlink or junction.")
            return workspace_root.resolve(strict=True)
        raise SecurityError("A relative file path is required.")

    if raw.startswith(("\\\\", "//", "/", "\\")):
        raise SecurityError("Absolute or UNC paths are forbidden.")
    if ":" in raw:
        raise SecurityError("Drive letters and alternate data streams are forbidden.")

    parts = [p for p in re.split(r"[\\/]+", raw) if p != ""]
    if not parts:
        if allow_root:
            return workspace_root.resolve(strict=True)
        raise SecurityError("Path cannot be empty.")

    normalized_parts: list[str] = []
    for part in parts:
        trimmed = part.strip(" .")
        if trimmed == "" or part.rstrip(" ") in (".", "..") or trimmed == "..":
            raise SecurityError("Path traversal or dot/space-only segments are forbidden.")
        stem = part.split(".")[0].rstrip(" ").lower()
        if stem in _WINDOWS_RESERVED_NAMES:
            raise SecurityError(f"Reserved Windows device name forbidden: {part}")
        normalized_parts.append(part.rstrip(" ."))

    rel = Path(*normalized_parts)
    if not allow_sensitive and is_sensitive_relpath(rel):
        raise SecurityError(f"Access to sensitive path is blocked: {relative_path}")

    root_real = workspace_root.resolve(strict=True)
    if not root_real.is_dir():
        raise SecurityError("Configured workspace root is not a directory.")

    # Walk every segment checking symlinks / NTFS junctions BEFORE resolving
    current = root_real
    for part in parts:
        current = current / part
        if is_reparse_or_symlink(current):
            raise SecurityError(f"Symlink or NTFS junction escape blocked: {relative_path}")

    resolved = current.resolve(strict=False)
    try:
        resolved_rel = resolved.relative_to(root_real)
    except ValueError as exc:
        raise SecurityError("Resolved path escapes workspace root.") from exc

    # Re-check sensitivity on the canonical resolved path (catches Windows 8.3 aliases)
    if not allow_sensitive and is_sensitive_relpath(resolved_rel):
        raise SecurityError(f"Access to sensitive resolved path is blocked: {relative_path}")

    if must_exist and not resolved.exists():
        raise FileNotFoundError(f"Path not found: {relative_path}")

    return resolved


def validate_model_id(model_id: str, *, gemini: bool = False) -> str:
    cleaned = model_id.strip()
    if not cleaned or len(cleaned) > 200 or ".." in cleaned:
        raise SecurityError("Invalid model identifier.")
    pat = _GEMINI_MODEL_ID_RE if gemini else _MODEL_ID_RE
    if not pat.fullmatch(cleaned):
        raise SecurityError(f"Model identifier contains forbidden characters: {cleaned[:40]}")
    return cleaned


def validate_github_repo(repo: str) -> str:
    cleaned = repo.strip().strip("/")
    if ".." in cleaned or not _GITHUB_REPO_RE.fullmatch(cleaned):
        raise ValueError("Repository must be strictly in 'owner/repo' format.")
    return cleaned


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def is_ip_blocked(ip_str: str) -> bool:
    """Block loopback, private, link-local, CGNAT, NAT64, multicast, reserved, and non-global IPs."""
    ip = ipaddress.ip_address(ip_str)
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif ip.sixtofour is not None:
            if is_ip_blocked(str(ip.sixtofour)):
                return True
        elif ip.teredo is not None:
            if any(is_ip_blocked(str(addr)) for addr in ip.teredo):
                return True
        elif ip in _NAT64_WELL_KNOWN or ip in _NAT64_LOCAL:
            return True
    if isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT_NET:
        return True
    return (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_host_header(host_header: str | None, configured_host: str, allow_public: bool) -> bool:
    """Defend against DNS rebinding against localhost APIs with strict port validation."""
    if allow_public:
        return bool(host_header)
    if not host_header:
        return False
    raw = host_header.strip().lower()
    if "@" in raw or "/" in raw or "\\" in raw:
        return False
    if raw.startswith("["):
        end = raw.find("]")
        if end == -1:
            return False
        hostname = raw[: end + 1]
        remainder = raw[end + 1 :]
    else:
        parts = raw.split(":")
        if len(parts) > 2:
            return False
        hostname = parts[0]
        remainder = f":{parts[1]}" if len(parts) == 2 else ""

    if remainder:
        if not remainder.startswith(":") or not remainder[1:].isdigit():
            return False
        port = int(remainder[1:])
        if not (1 <= port <= 65535):
            return False

    allowed = set(LOOPBACK_HOSTS) | {configured_host.strip().lower()}
    return hostname in allowed


def validate_remote_provider_url(url: str, *, allow_loopback_http: bool = False) -> str:
    """Validate configurable LLM/search endpoint URLs: require HTTPS for remote endpoints."""
    cleaned = url.strip().rstrip("/")
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise SecurityError(f"Invalid endpoint URL: {url}")
    if parsed.username or parsed.password:
        raise SecurityError("Embedded credentials in endpoint URLs are forbidden.")
    hostname = parsed.hostname.rstrip(".").lower()
    is_loopback = hostname in {"127.0.0.1", "localhost", "::1"}
    if parsed.scheme == "http" and not (allow_loopback_http and is_loopback):
        raise SecurityError("Remote provider endpoints must use HTTPS.")
    return cleaned


def validate_public_research_url(url: str) -> tuple[str, list[str]]:
    """Validate URL & resolve public IPs for SSRF defense."""
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"}:
        raise SecurityError("Only http and https URLs are permitted.")
    if not parsed.hostname:
        raise SecurityError("URL must include a hostname.")
    if parsed.username or parsed.password:
        raise SecurityError("Embedded credentials in URLs are forbidden.")
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as exc:
        raise SecurityError("URL contains an invalid port.") from exc

    hostname = parsed.hostname.strip().rstrip(".").lower()
    if hostname in {"localhost", "metadata.google.internal", "metadata"}:
        raise SecurityError(f"Blocked internal hostname: {hostname}")

    try:
        ip = ipaddress.ip_address(hostname)
        if is_ip_blocked(str(ip)):
            raise SecurityError(f"Blocked non-public IP address: {hostname}")
        return url.strip(), [str(ip)]
    except ValueError:
        pass

    try:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise SecurityError(f"DNS resolution failed for {hostname}: {exc}") from exc

    ips: list[str] = []
    for info in infos:
        addr = info[4][0]
        if is_ip_blocked(addr):
            raise SecurityError(f"Blocked DNS resolution to non-public address ({addr}) for {hostname}")
        if addr not in ips:
            ips.append(addr)

    if not ips:
        raise SecurityError(f"No valid public addresses resolved for {hostname}")
    return url.strip(), ips
