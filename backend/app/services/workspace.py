from __future__ import annotations

import difflib
import os
import stat
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.security import (
    SENSITIVE_PARTS,
    SecurityError,
    is_reparse_or_symlink,
    is_sensitive_relpath,
    resolve_safe_workspace_path,
    sha256_bytes,
)
from app.models.entities import FileRevision, Project

IGNORED_DIRS = frozenset(
    {
        ".git", "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache",
        ".ruff_cache", ".mypy_cache", "dist", "build", ".next", "coverage",
    }
)

TEXT_EXTENSIONS = frozenset(
    {
        ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".json", ".toml", ".yaml", ".yml",
        ".md", ".mdx", ".txt", ".css", ".scss", ".html", ".htm", ".svg", ".xml", ".sql", ".sh",
        ".ps1", ".bat", ".ini", ".cfg", ".conf", ".rs", ".go", ".java", ".kt", ".c", ".cpp", ".h",
        ".hpp", ".cs", ".rb", ".php", ".vue", ".svelte", ".glsl", ".wgsl", ".dockerfile", ".example",
    }
)


class StaleFileError(Exception):
    """Raised when a file's SHA-256 changed since it was last read/proposed."""


def get_active_project(db: Session) -> Project | None:
    return db.query(Project).filter(Project.is_active.is_(True)).first()


def ensure_root_valid(path_str: str, settings: Settings | None = None) -> Path:
    raw = path_str.strip()
    if not raw:
        raise SecurityError("Workspace path cannot be empty.")
    p = Path(raw).expanduser()
    if not p.exists() or not p.is_dir():
        raise FileNotFoundError(f"Workspace directory does not exist: {raw}")
    if is_reparse_or_symlink(p):
        raise SecurityError("Workspace root cannot be a symlink or NTFS junction.")
    resolved = p.resolve(strict=True)
    if str(resolved).startswith("\\\\?\\"):
        resolved = Path(str(resolved)[4:])
    if resolved == resolved.anchor or resolved.parent == resolved:
        raise SecurityError("Filesystem root cannot be registered as a workspace.")
    for part in resolved.parts:
        if part.rstrip(" .").lower() in SENSITIVE_PARTS:
            raise SecurityError(f"Sensitive directory cannot be registered as a workspace: {part}")
    if settings is not None:
        data_root = settings.data_dir_path.resolve()
        if resolved == data_root or data_root in resolved.parents or resolved in data_root.parents:
            if resolved == data_root or data_root in resolved.parents:
                raise SecurityError("NEXORA internal data directory cannot be opened as a workspace.")
    return resolved


def list_tree(root: Path, *, max_entries: int = 1200) -> list[dict[str, Any]]:
    """List workspace entries safely, skipping sensitive paths, symlinks, and heavy build dirs."""
    root_real = root.resolve(strict=True)
    ignored_lower = {d.lower() for d in IGNORED_DIRS}
    items: list[dict[str, Any]] = []

    def walk(directory: Path, depth: int) -> None:
        if depth > 8 or len(items) >= max_entries:
            return
        try:
            with os.scandir(directory) as it:
                entries = sorted(it, key=lambda e: (not e.is_dir(follow_symlinks=False), e.name.lower()))
        except (PermissionError, OSError):
            return
        for entry in entries:
            if len(items) >= max_entries:
                break
            try:
                if entry.is_symlink():
                    continue
                name = entry.name
                if name.lower() in ignored_lower:
                    continue
                full = Path(entry.path)
                rel = full.relative_to(root_real)
                if is_sensitive_relpath(rel) or is_reparse_or_symlink(full):
                    continue
                st = os.lstat(full)
                is_dir = entry.is_dir(follow_symlinks=False)
            except (ValueError, OSError, SecurityError):
                continue
            items.append(
                {
                    "path": rel.as_posix(),
                    "name": name,
                    "type": "dir" if is_dir else "file",
                    "size": 0 if is_dir else int(st.st_size),
                    "depth": depth,
                }
            )
            if is_dir:
                walk(full, depth + 1)

    walk(root_real, 0)
    return items


def read_workspace_file(root: Path, relative_path: str, settings: Settings) -> dict[str, Any]:
    target = resolve_safe_workspace_path(root, relative_path, must_exist=True)
    st = os.lstat(target)
    if stat.S_ISDIR(st.st_mode):
        raise IsADirectoryError(f"Path is a directory, not a file: {relative_path}")
    if not stat.S_ISREG(st.st_mode):
        raise SecurityError(f"Only regular files can be read: {relative_path}")
    if st.st_size > settings.nexora_max_file_read_bytes:
        raise ValueError(
            f"File exceeds read limit ({st.st_size} > {settings.nexora_max_file_read_bytes} bytes): {relative_path}"
        )
    data = target.read_bytes()
    if b"\x00" in data[:4096]:
        raise ValueError(f"Binary files are not editable as text: {relative_path}")
    try:
        content = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"File is not valid UTF-8 text: {relative_path}") from exc
    norm_rel = target.relative_to(root.resolve(strict=True)).as_posix()
    return {
        "path": norm_rel,
        "content": content,
        "sha256": sha256_bytes(data),
        "size": st.st_size,
        "language": _infer_language(target),
    }


def write_workspace_file(
    db: Session,
    project: Project,
    relative_path: str,
    content: str,
    settings: Settings,
    *,
    expected_sha256: str | None = None,
    reason: str = "editor save",
    allow_create: bool = True,
) -> dict[str, Any]:
    import tempfile

    root = ensure_root_valid(project.root_path, settings)
    target = resolve_safe_workspace_path(root, relative_path, must_exist=not allow_create)
    encoded = content.encode("utf-8")
    if len(encoded) > settings.nexora_max_file_read_bytes:
        raise ValueError(
            f"Content exceeds max file size ({len(encoded)} > {settings.nexora_max_file_read_bytes} bytes)."
        )

    sha_before: str | None = None
    backup_content: str | None = None
    if target.exists():
        st = os.lstat(target)
        if stat.S_ISDIR(st.st_mode):
            raise IsADirectoryError(f"Cannot overwrite directory: {relative_path}")
        if not stat.S_ISREG(st.st_mode):
            raise SecurityError(f"Only regular files may be written: {relative_path}")
        if st.st_size > settings.nexora_max_file_read_bytes:
            raise ValueError("Existing file exceeds max editable size limit.")
        existing_bytes = target.read_bytes()
        sha_before = sha256_bytes(existing_bytes)
        if expected_sha256 is not None and sha_before != expected_sha256:
            raise StaleFileError(
                f"Stale edit rejected for {relative_path}: file hash changed on disk. Reload and retry."
            )
        try:
            backup_content = existing_bytes.decode("utf-8")
        except UnicodeDecodeError:
            backup_content = None
    elif expected_sha256 is not None and expected_sha256 != "":
        raise StaleFileError(f"Stale edit rejected for {relative_path}: expected existing file was removed.")

    target.parent.mkdir(parents=True, exist_ok=True)
    # Re-verify parent wasn't swapped with a symlink/junction
    target = resolve_safe_workspace_path(root, relative_path, must_exist=False)
    # Atomic write via temp file in same directory + os.replace
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=".nexora-tmp-")
    try:
        with os.fdopen(fd, "wb") as tmp_file:
            tmp_file.write(encoded)
        os.replace(tmp_name, target)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise

    sha_after = sha256_bytes(encoded)
    norm_rel = target.relative_to(root).as_posix()

    rev = FileRevision(
        project_id=project.id,
        relative_path=norm_rel,
        sha256_before=sha_before,
        sha256_after=sha_after,
        backup_content=backup_content,
        reason=reason[:255],
    )
    db.add(rev)
    db.commit()
    db.refresh(rev)
    return {
        "path": rev.relative_path,
        "sha256": sha_after,
        "revision_id": rev.id,
        "size": len(encoded),
    }


def make_unified_diff(relative_path: str, before: str, after: str) -> str:
    lines = difflib.unified_diff(
        before.splitlines(keepends=True),
        after.splitlines(keepends=True),
        fromfile=f"a/{relative_path}",
        tofile=f"b/{relative_path}",
    )
    return "".join(lines)


def search_workspace_text(
    root: Path,
    query: str,
    settings: Settings,
    *,
    max_matches: int = 100,
) -> list[dict[str, Any]]:
    needle = query.strip()
    if not needle:
        return []
    low_needle = needle.lower()
    results: list[dict[str, Any]] = []
    entries = list_tree(root, max_entries=1000)
    for entry in entries:
        if entry["type"] != "file" or entry["size"] > min(512_000, settings.nexora_max_file_read_bytes):
            continue
        p = Path(entry["path"])
        ext = p.suffix.lower()
        name_low = p.name.lower()
        if ext and ext not in TEXT_EXTENSIONS and name_low not in {"dockerfile", "makefile", "readme"}:
            continue
        try:
            full = resolve_safe_workspace_path(root, entry["path"], must_exist=True)
            data = full.read_bytes()
            if b"\x00" in data[:2048]:
                continue
            text = data.decode("utf-8", errors="ignore")
        except (SecurityError, OSError):
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            if low_needle in line.lower():
                results.append(
                    {
                        "path": entry["path"],
                        "line": lineno,
                        "preview": line.strip()[:220],
                    }
                )
                if len(results) >= max_matches:
                    return results
    return results


def _infer_language(path: Path) -> str:
    mapping = {
        ".py": "python",
        ".ts": "typescript",
        ".tsx": "typescript",
        ".js": "javascript",
        ".jsx": "javascript",
        ".mjs": "javascript",
        ".json": "json",
        ".html": "html",
        ".htm": "html",
        ".css": "css",
        ".scss": "scss",
        ".md": "markdown",
        ".sql": "sql",
        ".yaml": "yaml",
        ".yml": "yaml",
        ".toml": "ini",
        ".sh": "shell",
        ".ps1": "powershell",
        ".rs": "rust",
        ".go": "go",
        ".xml": "xml",
        ".svg": "xml",
    }
    return mapping.get(path.suffix.lower(), "plaintext")
