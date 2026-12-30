from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from app.core.config import Settings
from app.core.security import is_reparse_or_symlink, is_sensitive_relpath
from app.services.workspace import IGNORED_DIRS

# Strict deterministic action allowlist — NO arbitrary model-generated shell strings!
# Note: npm/pytest execute project test definitions inside the isolated container ONLY.
ALLOWED_SANDBOX_ACTIONS: dict[str, tuple[str, str, list[str]]] = {
    "python_pytest": ("python", "Run pytest suite", ["pytest", "-q"]),
    "python_ruff": ("python", "Run ruff lint check", ["ruff", "check", "."]),
    "python_compile": ("python", "Compile Python syntax check", ["python", "-m", "compileall", "-q", "."]),
    "node_test": ("node", "Run package.json test script (sandboxed)", ["npm", "test", "--", "--run"]),
    "node_build": ("node", "Run package.json build script (sandboxed)", ["npm", "run", "build"]),
    "node_typecheck": ("node", "Run TypeScript noEmit check", ["npx", "--no-install", "tsc", "--noEmit"]),
}

_MAX_STAGED_FILES = 5000
_MAX_STAGED_BYTES = 100 * 1024 * 1024  # 100 MiB


@dataclass(frozen=True)
class SandboxAvailability:
    enabled: bool
    docker_installed: bool
    docker_daemon_running: bool
    available: bool
    reason: str


@dataclass
class SandboxResult:
    status: str  # unavailable | passed | failed | timeout | error
    rendered_command: str
    exit_code: int | None
    stdout: str
    stderr: str
    timed_out: bool
    duration_ms: int


def check_sandbox_availability(settings: Settings) -> SandboxAvailability:
    docker_bin = shutil.which("docker")
    if not settings.nexora_sandbox_enabled:
        return SandboxAvailability(
            enabled=False,
            docker_installed=bool(docker_bin),
            docker_daemon_running=False,
            available=False,
            reason="Sandbox execution is disabled by default (set NEXORA_SANDBOX_ENABLED=true after installing Docker).",
        )
    if not docker_bin:
        return SandboxAvailability(
            enabled=True,
            docker_installed=False,
            docker_daemon_running=False,
            available=False,
            reason="Docker CLI is not installed on this host. Execution is unavailable (never falls back to host shell).",
        )
    try:
        proc = subprocess.run(  # noqa: S603
            [docker_bin, "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        running = proc.returncode == 0
    except Exception:
        running = False
    if not running:
        return SandboxAvailability(
            enabled=True,
            docker_installed=True,
            docker_daemon_running=False,
            available=False,
            reason="Docker daemon is not running. Execution is unavailable (never falls back to host shell).",
        )
    return SandboxAvailability(
        enabled=True,
        docker_installed=True,
        docker_daemon_running=True,
        available=True,
        reason="Isolated Docker sandbox is available.",
    )


def build_docker_argv(
    settings: Settings,
    action_key: str,
    staged_dir: Path | str,
    container_name: str = "nexora-sb-<id>",
) -> list[str]:
    if action_key not in ALLOWED_SANDBOX_ACTIONS:
        raise ValueError(f"Action not permitted by sandbox allowlist: {action_key}")
    runtime, _label, inner_cmd = ALLOWED_SANDBOX_ACTIONS[action_key]
    image = settings.nexora_sandbox_image if runtime == "python" else settings.nexora_sandbox_node_image
    mount_src = str(staged_dir.resolve()) if isinstance(staged_dir, Path) else staged_dir
    return [
        "docker", "run", "--rm",
        "--pull", "never",
        "--name", container_name,
        "--network", "none",
        "--read-only",
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges",
        "--user", "65534:65534",
        "--pids-limit", "128",
        "--memory", settings.nexora_sandbox_memory_limit,
        "--cpus", str(settings.nexora_sandbox_cpus),
        "--tmpfs", "/tmp:rw,noexec,nosuid,size=128m",
        "-v", f"{mount_src}:/workspace:ro",
        "-w", "/workspace",
        "-e", "HOME=/tmp",
        "-e", "PYTHONDONTWRITEBYTECODE=1",
        image,
        *inner_cmd,
    ]


def render_approved_command(settings: Settings, action_key: str) -> str:
    argv = build_docker_argv(settings, action_key, "<staged-copy>", "nexora-sb-<id>")
    return " ".join(argv)


def _stage_project_copy(source_root: Path, dest_dir: Path) -> None:
    """Copy workspace safely via os.walk(followlinks=False), pruning junctions/reparse points and sensitive files."""
    root_real = source_root.resolve(strict=True)
    ignored_lower = {d.lower() for d in IGNORED_DIRS}
    files_copied = 0
    bytes_copied = 0

    for dirpath, dirnames, filenames in os.walk(root_real, followlinks=False):
        dp = Path(dirpath)
        # Prune unsafe / ignored / sensitive subdirectories in-place
        kept_dirs: list[str] = []
        for dname in dirnames:
            if dname.lower() in ignored_lower:
                continue
            full_d = dp / dname
            rel_d = full_d.relative_to(root_real)
            if is_sensitive_relpath(rel_d):
                continue
            if is_reparse_or_symlink(full_d):
                continue
            kept_dirs.append(dname)
        dirnames[:] = kept_dirs

        for fname in filenames:
            if files_copied >= _MAX_STAGED_FILES:
                return
            full_f = dp / fname
            rel_f = full_f.relative_to(root_real)
            if is_sensitive_relpath(rel_f) or is_reparse_or_symlink(full_f):
                continue
            try:
                sz = full_f.stat(follow_symlinks=False).st_size
            except OSError:
                continue
            if sz > 5_242_880 or (bytes_copied + sz) > _MAX_STAGED_BYTES:
                continue
            target = dest_dir / rel_f
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(full_f, target, follow_symlinks=False)
            files_copied += 1
            bytes_copied += sz


def _clip(text: str, max_bytes: int) -> str:
    raw = text.encode("utf-8", errors="replace")
    if len(raw) <= max_bytes:
        return text
    return raw[:max_bytes].decode("utf-8", errors="replace") + "\n...[output truncated at sandbox limit]"


def run_sandboxed_action(settings: Settings, source_root: Path, action_key: str) -> SandboxResult:
    rendered = render_approved_command(settings, action_key)
    avail = check_sandbox_availability(settings)
    if not avail.available:
        return SandboxResult(
            status="unavailable",
            rendered_command=rendered,
            exit_code=None,
            stdout="",
            stderr=avail.reason,
            timed_out=False,
            duration_ms=0,
        )

    docker_bin = shutil.which("docker")
    assert docker_bin is not None
    container_name = f"nexora-sb-{uuid.uuid4().hex[:12]}"
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="nexora-stage-") as tmp:
        staged = Path(tmp) / "project"
        staged.mkdir(parents=True, exist_ok=True)
        _stage_project_copy(source_root, staged)
        argv = build_docker_argv(settings, action_key, staged, container_name)
        argv[0] = docker_bin
        try:
            proc = subprocess.run(  # noqa: S603
                argv,
                capture_output=True,
                text=True,
                timeout=settings.nexora_sandbox_timeout_seconds,
                check=False,
            )
            dur = int((time.monotonic() - start) * 1000)
            stdout = _clip(proc.stdout or "", settings.nexora_sandbox_max_output_bytes)
            stderr = _clip(proc.stderr or "", settings.nexora_sandbox_max_output_bytes)
            return SandboxResult(
                status="passed" if proc.returncode == 0 else "failed",
                rendered_command=rendered,
                exit_code=proc.returncode,
                stdout=stdout,
                stderr=stderr,
                timed_out=False,
                duration_ms=dur,
            )
        except subprocess.TimeoutExpired as exc:
            # Force-remove timed-out container so it cannot linger in Docker daemon
            try:
                subprocess.run([docker_bin, "rm", "-f", container_name], capture_output=True, timeout=5, check=False)  # noqa: S603
            except Exception as rm_exc:
                import logging

                logging.getLogger(__name__).warning("Failed to remove timed-out container %s: %s", container_name, rm_exc)
            dur = int((time.monotonic() - start) * 1000)
            out_s = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            err_s = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
            return SandboxResult(
                status="timeout",
                rendered_command=rendered,
                exit_code=None,
                stdout=_clip(out_s, settings.nexora_sandbox_max_output_bytes),
                stderr=_clip(err_s + "\nSandbox execution timed out; container terminated.", settings.nexora_sandbox_max_output_bytes),
                timed_out=True,
                duration_ms=dur,
            )
        except Exception as exc:
            return SandboxResult(
                status="error",
                rendered_command=rendered,
                exit_code=None,
                stdout="",
                stderr=f"Sandbox execution error: {exc}",
                timed_out=False,
                duration_ms=int((time.monotonic() - start) * 1000),
            )
