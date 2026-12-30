from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import httpx

from app.core.config import Settings
from app.core.secrets import get_secret, get_secret_status
from app.core.security import is_reparse_or_symlink, validate_github_repo


def integrations_status(settings: Settings) -> list[dict[str, Any]]:
    gh = get_secret_status("github", settings)
    vercel = get_secret_status("vercel", settings)
    netlify = get_secret_status("netlify", settings)
    openai = get_secret_status("openai", settings)
    video = get_secret_status("video_provider", settings)
    brave = get_secret_status("brave_search", settings)
    searxng = bool(settings.searxng_base_url.strip())

    return [
        {
            "id": "research",
            "label": "Web Research",
            "configured": searxng or brave.configured,
            "status": "configured_untested" if (searxng or brave.configured) else "not_configured",
            "detail": (
                "SearXNG endpoint configured." if searxng
                else ("Brave Search API key configured." if brave.configured else "Set SEARXNG_BASE_URL or BRAVE_SEARCH_API_KEY.")
            ),
            "requires_approval": False,
        },
        {
            "id": "media_image",
            "label": "Image Generation",
            "configured": openai.configured,
            "status": "configured_untested" if openai.configured else "disabled",
            "detail": (
                f"Uses OpenAI ({settings.openai_image_model}) when explicitly requested."
                if openai.configured
                else "Disabled — add OPENAI_API_KEY to enable real image generation."
            ),
            "requires_approval": True,
        },
        {
            "id": "media_video",
            "label": "Video Generation",
            "configured": bool(settings.video_provider_endpoint.strip() and video.configured),
            "status": "configured_untested" if (settings.video_provider_endpoint.strip() and video.configured) else "disabled",
            "detail": (
                "Custom documented video endpoint configured."
                if (settings.video_provider_endpoint.strip() and video.configured)
                else "Disabled — set VIDEO_PROVIDER_ENDPOINT and VIDEO_PROVIDER_API_KEY."
            ),
            "requires_approval": True,
        },
        {
            "id": "github",
            "label": "GitHub",
            "configured": gh.configured,
            "status": "configured_untested" if gh.configured else "not_configured",
            "detail": (
                f"Token source: {gh.source}. Push/PR actions require approval."
                if gh.configured
                else "Add a least-privilege GITHUB_TOKEN via Settings or .env."
            ),
            "requires_approval": True,
        },
        {
            "id": "vercel",
            "label": "Vercel Deploy",
            "configured": vercel.configured,
            "status": "configured_untested" if vercel.configured else "not_configured",
            "detail": (
                f"Token source: {vercel.source}. Deploys require approval."
                if vercel.configured
                else "Add VERCEL_TOKEN to inspect/approve deployments."
            ),
            "requires_approval": True,
        },
        {
            "id": "netlify",
            "label": "Netlify Deploy",
            "configured": netlify.configured,
            "status": "configured_untested" if netlify.configured else "not_configured",
            "detail": (
                f"Token source: {netlify.source}. Deploys require approval."
                if netlify.configured
                else "Add NETLIFY_TOKEN to inspect/approve deployments."
            ),
            "requires_approval": True,
        },
    ]


def git_workspace_status(root: Path) -> dict[str, Any]:
    """Hardened read-only git status/branch/diff summary for an untrusted workspace."""
    git_bin = shutil.which("git")
    if not git_bin:
        return {"is_git_repo": False, "message": "Git binary is not available on PATH."}
    git_dir = root / ".git"
    if not git_dir.is_dir() or is_reparse_or_symlink(git_dir):
        return {"is_git_repo": False, "message": "Workspace is not a safe local Git directory."}

    safe_env = {
        **os.environ,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_ATTR_NOSYSTEM": "1",
    }
    common_flags = [
        git_bin,
        "-c", "core.fsmonitor=false",
        "-c", f"core.hooksPath={os.devnull}",
        "-c", "diff.external=",
        "-c", "core.pager=cat",
    ]
    try:
        branch = subprocess.run(  # noqa: S603
            [*common_flags, "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=root,
            env=safe_env,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        status = subprocess.run(  # noqa: S603
            [*common_flags, "status", "--no-optional-locks", "--porcelain=v1"],
            cwd=root,
            env=safe_env,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        diff_stat = subprocess.run(  # noqa: S603
            [*common_flags, "diff", "--no-ext-diff", "--no-textconv", "--stat"],
            cwd=root,
            env=safe_env,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        changes = [ln for ln in status.stdout.splitlines() if ln.strip()]
        return {
            "is_git_repo": True,
            "branch": branch.stdout.strip() or "unknown",
            "changes": changes[:100],
            "diff_stat": diff_stat.stdout.strip()[:4000],
        }
    except Exception as exc:
        return {"is_git_repo": False, "message": f"Git inspection failed: {exc}"}


async def fetch_github_repo_info(repo: str, settings: Settings) -> dict[str, Any]:
    token, _ = get_secret("github", settings)
    if not token:
        return {"configured": False, "status": "not_configured", "message": "GITHUB_TOKEN is not configured."}
    cleaned = validate_github_repo(repo)
    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=False) as client:
            resp = await client.get(
                f"https://api.github.com/repos/{cleaned}",
                headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
            )
    except httpx.HTTPError as exc:
        return {"configured": True, "status": "error", "message": f"GitHub network error: {type(exc).__name__}"}
    if 300 <= resp.status_code < 400:
        return {"configured": True, "status": "error", "message": "Unexpected redirect blocked."}
    if resp.status_code >= 400:
        return {"configured": True, "status": "error", "http_status": resp.status_code, "message": "GitHub API request failed."}
    try:
        data = resp.json()
    except ValueError:
        return {"configured": True, "status": "error", "message": "GitHub returned invalid JSON."}
    return {
        "configured": True,
        "status": "ok",
        "full_name": data.get("full_name"),
        "private": data.get("private"),
        "default_branch": data.get("default_branch"),
        "open_issues_count": data.get("open_issues_count"),
        "html_url": data.get("html_url"),
    }


def parse_configured_mcp_descriptors(settings: Settings) -> list[dict[str, Any]]:
    """Return explicitly declared MCP descriptors only; never auto-installs or launches servers."""
    try:
        raw = json.loads(settings.nexora_mcp_servers_json or "[]")
        if not isinstance(raw, list):
            return []
    except json.JSONDecodeError:
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        out.append(
            {
                "name": str(item["name"])[:120],
                "transport": str(item.get("transport", "stdio"))[:24],
                "endpoint": str(item.get("endpoint", ""))[:512],
                "requires_approval": bool(item.get("requires_approval", True)),
                "auto_launch": False,
                "status": "registered_not_launched",
                "tools": item.get("tools") if isinstance(item.get("tools"), list) else [],
            }
        )
    return out
