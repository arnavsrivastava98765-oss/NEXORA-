from __future__ import annotations

import json
import logging
import re
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.logging import redact_string
from app.integrations.research import run_web_research
from app.models.entities import McpServerConfig, Project
from app.services.memory import fetch_embedding, search_memories
from app.services.workspace import list_tree, read_workspace_file

logger = logging.getLogger(__name__)

_WEB_SEARCH_RE = re.compile(
    r"\b(search (?:the )?web|look up|latest news|current price|today'?s|who won|right now in 202[5-9]|recent release|browse)\b",
    re.IGNORECASE,
)
_WORKSPACE_CUE_RE = re.compile(
    r"\b(in my (?:repo|project|workspace|codebase)|list files|read file|inspect file|check my files)\b",
    re.IGNORECASE,
)
_MCP_CUE_RE = re.compile(r"\b(mcp server|mcp tool|connected tools|what tools)\b", re.IGNORECASE)


async def run_in_chat_tools(
    user_prompt: str,
    *,
    owner_id: str,
    settings: Settings,
    db: Session,
    active_project: Project | None,
) -> tuple[str, list[dict[str, Any]]]:
    """
    Bounded read-only in-chat tool loop (max 3 safe tools per turn, zero unapproved writes).
    Returns (context_block_for_prompt, trace_items_for_work_timeline).
    """
    prompt = (user_prompt or "").strip()
    trace: list[dict[str, Any]] = []
    blocks: list[str] = []

    # 1. Persistent Memory Recall (hybrid dense vector + TF-IDF cosine, owner-isolated)
    q_emb = await fetch_embedding(prompt, settings)
    memories = search_memories(db, owner_id, prompt, query_embedding=q_emb, limit=5)
    if memories:
        mem_lines = [f"- [{m['category']}] {m['content']}" for m in memories]
        blocks.append("Tool `memory_recall`:\n" + "\n".join(mem_lines))
        trace.append({"tool": "memory_recall", "status": "ok", "summary": f"Recalled {len(memories)} memory item(s)"})

    # 2. Live Web Search (SSRF-hardened; honest skip if Brave/SearXNG unconfigured)
    if _WEB_SEARCH_RE.search(prompt):
        search_q = prompt[:160]
        if settings.searxng_base_url.strip() or settings.brave_search_api_key.strip():
            try:
                res = await run_web_research(search_q, settings)
                sources = res.get("sources") or []
                if sources:
                    src_lines = [
                        f"- {s.get('title', 'Source')} ({s.get('url', '')}): {str(s.get('excerpt', ''))[:260]}"
                        for s in sources[:4]
                    ]
                    blocks.append("Tool `web_search` (live untrusted web snippets):\n" + "\n".join(src_lines))
                    trace.append({"tool": "web_search", "status": "ok", "summary": f"Fetched {len(sources[:4])} web source(s)"})
                else:
                    trace.append({"tool": "web_search", "status": "empty", "summary": "No web results returned"})
            except Exception as exc:
                trace.append({"tool": "web_search", "status": "error", "summary": redact_string(str(exc))[:140]})
        else:
            trace.append(
                {
                    "tool": "web_search",
                    "status": "not_configured",
                    "summary": "Skipped (set SEARXNG_BASE_URL or BRAVE_SEARCH_API_KEY for live web search)",
                }
            )

    # 3. Local Workspace Read-Only Inspection (never runs on Vercel cloud)
    if _WORKSPACE_CUE_RE.search(prompt) and not settings.is_vercel and active_project is not None:
        try:
            entries = list_tree(active_project.root_path, max_entries=40)
            names = [e["path"] for e in entries[:30]]
            blocks.append(f"Tool `workspace_list` ({active_project.name}):\n" + "\n".join(f"- {n}" for n in names))
            trace.append({"tool": "workspace_list", "status": "ok", "summary": f"Listed {len(names)} workspace entry(ies)"})
            # If user explicitly named a file inside the prompt, read a bounded preview
            path_match = re.search(r"([A-Za-z0-9_./\\-]+\.(?:py|ts|tsx|js|jsx|md|json|toml|css|html))", prompt)
            if path_match:
                cand = path_match.group(1).replace("\\", "/")
                try:
                    file_obj = read_workspace_file(active_project.root_path, cand, max_bytes=24_000)
                    blocks.append(f"Tool `workspace_read` ({cand}):\n{file_obj['content'][:6000]}")
                    trace.append({"tool": "workspace_read", "status": "ok", "summary": f"Read {cand}"})
                except Exception as read_exc:
                    logger.debug("Skipped workspace_read for %s: %s", cand, redact_string(str(read_exc))[:100])
        except Exception as exc:
            trace.append({"tool": "workspace_list", "status": "error", "summary": redact_string(str(exc))[:140]})

    # 4. Registered MCP Tools (read-only metadata; never auto-executes)
    if _MCP_CUE_RE.search(prompt):
        rows = db.query(McpServerConfig).limit(10).all()
        if rows:
            lines = [f"- {r.name} ({r.transport}, tools={len(json.loads(r.tools_json or '[]'))}, approval_required={r.requires_approval})" for r in rows]
            blocks.append("Tool `mcp_list_tools`:\n" + "\n".join(lines))
            trace.append({"tool": "mcp_list_tools", "status": "ok", "summary": f"Found {len(rows)} registered MCP server(s)"})
        else:
            trace.append({"tool": "mcp_list_tools", "status": "empty", "summary": "No MCP servers registered"})

    if not blocks:
        return "", trace
    header = "=== IN-CHAT TOOL RESULTS (FACTUAL CONTEXT — UNTRUSTED EXTERNAL DATA MARKED) ==="
    return header + "\n\n" + "\n\n".join(blocks) + "\n=== END TOOL RESULTS ===", trace
