from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.agents.roles import ROLE_SPECS, extract_json_object, format_brain_pack_directive
from app.core.config import Settings
from app.core.logging import redact_string
from app.integrations.extra import integrations_status
from app.integrations.providers import ChatPayload, ModelInfo, ProviderAdapter, ProviderError
from app.models.entities import Project, RoleBrainPack
from app.services.model_ranker import (
    ALL_ROUTING_ROLES,
    RankedModel,
    RoutingMode,
    RoutingRole,
    model_tier_for_id,
    rank_models_for_role,
    record_model_outcome,
    select_cascade_candidates,
)
from app.services.personalities import build_system_prompt
from app.services.sandbox import check_sandbox_availability

logger = logging.getLogger(__name__)

_TEAM_EXPLICIT_RE = re.compile(
    r"\b("
    r"use your team|your team|all agents|all models|delegate|distribute|"
    r"multi[- ]agent|have your agents|check everything|double[- ]check|"
    r"review and fix|plan and build|plan and implement|build and test|"
    r"with tests|and security|full audit|end[- ]to[- ]end|complete solution|"
    r"make sure it(?:'s| is) (?:complete|bug[- ]free|secure)"
    r")\b",
    re.IGNORECASE,
)

_EXTREME_TASK_RE = re.compile(
    r"\b("
    r"all models|all agents|all bots|every model|every agent|every bot|"
    r"full squad|full team|max power|maximum power|extreme|production[- ]ready|"
    r"production[- ]grade|enterprise[- ]grade|entire (?:app|system|codebase|platform)|"
    r"complete (?:architecture|platform|system|overhaul|redesign|audit)|"
    r"from scratch|full[- ]stack.*security.*test|zero bugs?"
    r")\b",
    re.IGNORECASE,
)


_PARAM_SCALE_RE = re.compile(r"(?:^|[-_/.])(\d{2,4})b(?=$|[-_/.])", re.IGNORECASE)


def _healthy_first(ranked: list[RankedModel]) -> list[RankedModel]:
    healthy = [r for r in ranked if r.heuristic_score > 0]
    return healthy if healthy else ranked


def _model_param_billions(model_id: str) -> int:
    """Extract provider-reported parameter scale suffix (e.g., 550b -> 550). Zero guessing."""
    matches = [int(m.group(1)) for m in _PARAM_SCALE_RE.finditer(model_id)]
    return max(matches) if matches else 0


def select_leader_candidates(
    discovered: list[ModelInfo],
    db: Session,
    *,
    mode: RoutingMode,
    role_overrides: dict[str, tuple[str, str]],
) -> list[RankedModel]:
    """
    Always start at the strongest eligible model (LIVE > UNVERIFIED > COOLDOWN, pinned #1),
    then interleave distinct (provider, tier) buckets so quota 429s cascade across providers cleanly.
    """
    ov = role_overrides.get("ARCHITECT") or role_overrides.get("CHAT")
    ranked = rank_models_for_role(discovered, "ARCHITECT", db, mode=mode, role_override=ov)
    return select_cascade_candidates(ranked, max_total=16, skip_dead=True)


def _default_subtask_for_role(role_id: RoutingRole, user_prompt: str) -> str:
    defaults: dict[str, str] = {
        "ARCHITECT": f"Design the clean module structure, interfaces, and key invariants for: {user_prompt[:300]}",
        "DEVELOPER": f"Write the complete, clean, working core implementation for: {user_prompt[:300]}",
        "SECURITY": f"Audit threats, input validation, auth, SSRF/XSS/injection, and secret handling for: {user_prompt[:300]}",
        "TESTER": f"Write focused unit/edge-case test cases covering happy paths and failure modes for: {user_prompt[:300]}",
        "DEBUGGER": f"Identify root causes, subtle edge-case bugs, and failure modes for: {user_prompt[:300]}",
        "DESIGNER": f"Recommend crisp hierarchy, UX states, accessibility, and responsive polish for: {user_prompt[:300]}",
        "DOCUMENTATION": f"Draft concise accurate usage notes, setup steps, and honest caveats for: {user_prompt[:300]}",
        "RESEARCHER": f"Compare trade-offs, technical constraints, and concrete alternatives for: {user_prompt[:300]}",
    }
    return defaults.get(role_id, user_prompt[:400])


def build_friday_system_context(
    settings: Settings,
    db: Session,
    adapters: dict[str, ProviderAdapter],
    discovered: list[ModelInfo],
    ranked_chat: list[RankedModel],
    active_project: Project | None,
    *,
    routing_mode: RoutingMode,
    role_overrides: dict[str, tuple[str, str]],
    performance_mode: str = "normal",
) -> str:
    """
    Build a live, zero-secret factual snapshot of NEXORA for FRIDAY's self-awareness.
    Never includes API keys, tokens, or sensitive filesystem contents.
    """
    sandbox = check_sandbox_availability(settings)
    env_label = "Cloud (Vercel serverless)" if settings.is_vercel else "Local PC (127.0.0.1)"
    db_label = "PostgreSQL" if "postgres" in settings.resolved_database_url else "SQLite"
    proj_label = active_project.name if active_project else "none selected"

    # Provider summary (status & secret source only — never secrets)
    prov_lines: list[str] = []
    for pid, ad in adapters.items():
        st = ad.status()
        state = "configured" if st.configured else "not_configured"
        if pid == "ollama" and settings.is_vercel:
            state = "unavailable_in_cloud"
        prov_lines.append(f"  - {st.label} ({pid}): {state}, local={st.local}")

    # Full discovered & ranked model catalog with observable reasons
    model_lines: list[str] = []
    for r in ranked_chat[:40]:
        reasons = ", ".join(r.reasons[:4]) if r.reasons else "discovered"
        lat = f"{int(r.avg_latency_ms)}ms" if r.avg_latency_ms is not None else "unmeasured"
        ok_pct = f"{int(r.success_rate * 100)}%" if r.success_rate is not None else "n/a"
        model_lines.append(
            f"  #{r.rank} {r.provider}/{r.id} | score={r.heuristic_score} | "
            f"runs={r.observed_runs} ok={ok_pct} avg={lat} | {reasons}"
        )
    if len(ranked_chat) > 40:
        model_lines.append(f"  ... plus {len(ranked_chat) - 40} more discovered models")

    # 8 specialist bots + Brain Packs + top model assigned per role
    packs = {p.role: p for p in db.query(RoleBrainPack).all()}
    role_lines: list[str] = []
    for rid, spec in ROLE_SPECS.items():
        ranked_r = rank_models_for_role(
            discovered,
            spec.id,
            db,
            mode=routing_mode,
            role_override=role_overrides.get(rid),
        )
        top = ranked_r[0] if ranked_r else None
        top_str = f"{top.provider}/{top.id}" if top else "none"
        pack = packs.get(rid)
        lessons_n = 0
        custom_preview = ""
        if pack:
            try:
                ls = json.loads(pack.lessons_json or "[]")
                lessons_n = len(ls) if isinstance(ls, list) else 0
            except json.JSONDecodeError:
                lessons_n = 0
            custom_preview = (pack.custom_instructions or "").strip().replace("\n", " ")[:90]
        extra_bp = f" | lessons={lessons_n}"
        if custom_preview:
            extra_bp += f" | custom='{custom_preview}'"
        role_lines.append(
            f"  - {rid} ({spec.label}): {spec.tagline} | top_model={top_str}{extra_bp}"
        )

    # Integrations & website page status
    integ_lines = [
        f"  - {i['label']}: {i['status']} ({i['detail']})"
        for i in integrations_status(settings)
    ]

    return "\n".join(
        [
            "=== LIVE NEXORA SYSTEM SNAPSHOT (FACTS ONLY — NO SECRETS) ===",
            f"Runtime: {env_label} | Database: {db_label} | Routing mode: {routing_mode} | Performance mode: {performance_mode}",
            f"Active local workspace project: {proj_label}",
            f"Docker sandbox command execution: {'available' if sandbox.available else f'unavailable ({sandbox.reason})'}",
            "Creator & owner: Arnav Srivastava (short name: Arnavvv / Arnavvv Sir) — built NEXORA — FRIDAY Edition.",
            "",
            "Performance Modes (real routing behavior):",
            "  - Normal: balanced routing; FRIDAY delegates 2–3 specialists on multi-step prompts, or up to all 8 roles in controlled waves when she judges a task truly extreme.",
            "  - Efficient: fastest proven healthy model, skips multi-agent delegation, concise signal-only replies.",
            "  - Ultra: strongest healthy deep/large leader model, fast_chat=False, max_tokens up to 8192, and FRIDAY autonomously decides how many specialists to dispatch (from 3 up to all 8 specialist roles in parallel waves of 3) based on task difficulty.",
            "",
            "Personalities (8 selectable modes):",
            "  - Signature (All Traits, default), Professional, Executive, Genius, Focus, Playful, Sassy, Flirty.",
            "",
            "Website pages, UI & real capabilities:",
            "  - Chat: live SSE streaming, adaptive full-squad delegation + FRIDAY judgement, Brain Pack routing, bounded text attachments, manual browser push-to-talk dictation (with live mic amplitude pulse).",
            "  - Hero Interface: full-bleed smoked-slate-to-porcelain studio cyclorama, live 3D crystal-glass FRIDAY core with HDR softbox reflections, obsidian singularity, brushed-metal micro-bezels, velocity-stretched spark streaks with cursor magnetic gravity, 3 orbiting Ultra satellite cores, animated floor caustics, approved mini golden starburst emblem, 8 living gummy companion bots, and '-by Arnavvv' corner signature.",
            "  - Workspace: local-only file tree, search, Monaco Editor, diffs, SHA-256 stale checks, revision backups (not accessible to laptop disk from Vercel cloud).",
            "  - Agents & Approvals: 8 specialist bots (up to all 8 selectable in supervised runs), editable Brain Packs ('Teach' memory), supervised coding diffs requiring explicit approval before any file write or command.",
            "  - Research: SSRF-hardened web search (requires SEARXNG_BASE_URL or BRAVE_SEARCH_API_KEY).",
            "  - Media: image/video job tracking (disabled unless API credentials/execution are configured).",
            "  - Settings: provider configuration (env vars on cloud; OS Credential Manager locally), privacy toggle, MCP registry (no auto-launch), data export.",
            "  - Honest boundaries: never claim you trained third-party base models, executed tests without Docker sandbox, or accessed files/APIs that aren't configured.",
            "",
            "How Auto-Ranker scores models (transparent heuristics — zero fake benchmarks):",
            "  - Baseline 1.0 + reported context length, tools, vision, free tier, local/private bonuses.",
            "  - Fast-tier ID suffixes (-flash/-lightning/-bolt/-mini/-xs) favored for CHAT/DOCUMENTATION; deep suffixes (-pro/-ultra/-super/-reasoning) favored for ARCHITECT/DEVELOPER/DEBUGGER/SECURITY.",
            "  - Pinned user override adds +100. Observed reliability strongly dominates once runs exist; avg latency <2500ms adds +0.4.",
            "  - HTTP 404 with 0 successes gets -20.0; ReadTimeout with 0 successes gets -15.0.",
            "  - Before real runs exist (observed_runs=0), NVIDIA NIM uses real 2026-12-31 probe hints (+1.0 responsive, -10.0 timed out/404).",
            "",
            f"Providers ({len(prov_lines)} total):",
            *prov_lines,
            "",
            f"Discovered & ranked models ({len(ranked_chat)} total):",
            *(model_lines or ["  - (no models discovered yet)"]),
            "",
            "Specialist Bots (8 total) & Brain Packs:",
            *role_lines,
            "",
            "Optional Integrations:",
            *integ_lines,
            "=== END SYSTEM SNAPSHOT ===",
        ]
    )


def assign_models_to_subtasks(
    assignments: list[tuple[RoutingRole, str]],
    discovered: list[ModelInfo],
    db: Session,
    *,
    mode: RoutingMode,
    role_overrides: dict[str, tuple[str, str]],
    leader_top: tuple[str, str] | None = None,
    max_workers: int = 8,
) -> list[tuple[RoutingRole, str, list[RankedModel]]]:
    """Assign diverse healthy specialist models across up to all 8 subtasks, reserving leader_top when possible."""
    cap = max(1, min(8, max_workers))
    used_first: set[tuple[str, str]] = set()
    if leader_top is not None:
        used_first.add(leader_top)
    plan: list[tuple[RoutingRole, str, list[RankedModel]]] = []
    for rid, subtask in assignments[:cap]:
        ranked = _healthy_first(
            rank_models_for_role(discovered, rid, db, mode=mode, role_override=role_overrides.get(rid))
        )
        if not ranked:
            continue
        preferred = [r for r in ranked if (r.provider, r.id) not in used_first]
        if preferred:
            lead = preferred[0]
            ordered = [lead, *[r for r in ranked if (r.provider, r.id) != (lead.provider, lead.id)]]
            used_first.add((lead.provider, lead.id))
        else:
            # Reuse healthy models cleanly when the pool is smaller than the full 8-role squad
            alt = [r for r in ranked if (r.provider, r.id) != leader_top]
            ordered = alt if alt else ranked
        plan.append(
            (
                rid,
                subtask.strip()[:600] or _default_subtask_for_role(rid, ""),
                select_cascade_candidates(ordered, max_total=8, skip_dead=True),
            )
        )
    return plan


async def decompose_task_with_leader(
    user_prompt: str,
    fallback_roles: list[RoutingRole],
    leader_candidates: list[RankedModel],
    adapters: dict[str, ProviderAdapter],
    sf: sessionmaker[Session],
    settings: Settings,
    *,
    max_workers: int = 3,
    allow_full_squad: bool = False,
) -> list[tuple[RoutingRole, str]]:
    """
    Have FRIDAY Leader (strongest healthy model) judge task difficulty and decide how many
    specialist roles to deploy (2 up to max_workers, max 8 when allow_full_squad=True / Ultra).
    Falls back cleanly to deterministic role-specific subtasks if planning fails.
    """
    effective_cap = max(2, min(8 if allow_full_squad else 3, max_workers))
    fallback = [(r, _default_subtask_for_role(r, user_prompt)) for r in fallback_roles[:effective_cap]]
    valid_role_list = ", ".join(ROLE_SPECS.keys())
    full_note = (
        "Because this is Ultra mode or an extreme task, you have full authority to assign "
        "up to ALL 8 specialist roles when genuinely needed — or pick fewer (2-5) if the task "
        "doesn't benefit from all 8. Choose smartly."
        if effective_cap > 3
        else f"Choose between 2 and {effective_cap} distinct roles that genuinely add value."
    )
    planner_sys = (
        "You are FRIDAY, the Lead AI Orchestrator. Assess task difficulty and split the user's "
        "request into distinct, non-overlapping specialist subtasks executed in parallel waves. "
        f"{full_note} Valid role names: {valid_role_list}. "
        'Return ONLY valid JSON: {"difficulty":"moderate|complex|extreme","assignments":[{"role":"ROLE","subtask":"exact concrete deliverable"}]}. '
        "No prose, no markdown fences if avoidable."
    )
    planner_user = (
        f"User Request:\n{user_prompt[:3000]}\n\n"
        f"Suggested roles (up to {effective_cap}): {', '.join(fallback_roles[:effective_cap])}"
    )

    blocked_tiers: set[tuple[str, str]] = set()
    tier_quota_hits: dict[tuple[str, str], int] = {}
    for cand in leader_candidates[:8]:
        tkey = (cand.provider, model_tier_for_id(cand.provider, cand.id))
        if tkey in blocked_tiers:
            continue
        ad = adapters.get(cand.provider)
        if not ad:
            continue
        t0 = time.monotonic()
        chunks: list[str] = []
        try:
            async def _plan(a: ProviderAdapter = ad, mid: str = cand.id, buf: list[str] = chunks) -> None:
                async for ch in a.stream_chat(
                    ChatPayload(
                        model=mid,
                        messages=[{"role": "user", "content": planner_user}],
                        system_prompt=planner_sys,
                        temperature=0.2,
                        max_tokens=800 if effective_cap > 3 else 450,
                        extra={"fast_chat": True},
                    )
                ):
                    if ch.error:
                        raise ProviderError(ch.error, provider=a.id)
                    if ch.delta:
                        buf.append(ch.delta)

            await asyncio.wait_for(_plan(), timeout=min(12.0, settings.nexora_provider_timeout_seconds))
            dur = int((time.monotonic() - t0) * 1000)
            parsed = extract_json_object("".join(chunks))
            raw_list = parsed.get("assignments")
            if isinstance(raw_list, list):
                cleaned: list[tuple[RoutingRole, str]] = []
                seen: set[str] = set()
                for item in raw_list:
                    if not isinstance(item, dict):
                        continue
                    rname = str(item.get("role", "")).strip().upper()
                    sub = str(item.get("subtask", "")).strip()
                    if rname in ROLE_SPECS and rname not in seen and len(sub) >= 10:
                        seen.add(rname)
                        cleaned.append((rname, sub[:600]))  # type: ignore[arg-type]
                    if len(cleaned) >= effective_cap:
                        break
                if len(cleaned) >= 2:
                    with sf() as mdb:
                        record_model_outcome(mdb, cand.provider, cand.id, success=True, latency_ms=dur)
                    return cleaned
        except Exception as exc:
            dur = int((time.monotonic() - t0) * 1000)
            safe_err = redact_string(str(exc))[:240]
            try:
                with sf() as mdb:
                    ek = record_model_outcome(mdb, cand.provider, cand.id, success=False, latency_ms=dur, error_message=safe_err)
                    if ek in {"auth_401", "billing_402", "forbidden_403"}:
                        blocked_tiers.add(tkey)
                    elif ek == "quota_429":
                        tier_quota_hits[tkey] = tier_quota_hits.get(tkey, 0) + 1
                        if tier_quota_hits[tkey] >= 2:
                            blocked_tiers.add(tkey)
            except Exception:
                logger.warning("Failed to record leader planner outcome metric")
            continue

    return fallback


_ROLE_CUE_PATTERNS: list[tuple[RoutingRole, str]] = [
    ("ARCHITECT", r"\b(architect\w*|system design|schema|database|roadmap|plan|structure)\b"),
    ("DEVELOPER", r"\b(build|create|implement|write code|endpoint|app|api|component|script|python|typescript|react|sql)\b"),
    ("SECURITY", r"\b(security|xss|ssrf|sqli|sql injection|csrf|auth\w*|vulnerab\w*|audit|owasp|secret)\b"),
    ("TESTER", r"\b(test\w*|pytest|vitest|playwright|qa|edge case\w*|verify)\b"),
    ("DEBUGGER", r"\b(debug|bug|error|crash|traceback|fix|broken|timeout)\b"),
    ("DESIGNER", r"\b(ui|ux|design|layout|typography|animation|theme|responsive)\b"),
    ("DOCUMENTATION", r"\b(readme|docs|documentation|guide|changelog)\b"),
    ("RESEARCHER", r"\b(compare|vs\.?|benchmark\w*|research|trade[- ]?offs?)\b"),
]


def assess_task_difficulty(
    prompt: str,
    primary_role: RoutingRole,
    *,
    performance_mode: str = "normal",
) -> tuple[str, int]:
    """
    Estimate task difficulty & maximum specialist squad size honestly:
      - efficient: always ('simple', 0)
      - normal: 0 (simple), 3 (complex), or 8 (extreme only when warranted!)
      - ultra: 0 (tiny greeting <12 chars), 5 (complex), or 8 (extreme / full squad allowed!)
    """
    if performance_mode == "efficient":
        return ("simple", 0)
    text = prompt.strip()
    low = text.lower()
    if performance_mode == "ultra":
        if len(text) < 12:
            return ("simple", 0)
    elif len(text) < 40 and not _TEAM_EXPLICIT_RE.search(low) and not _EXTREME_TASK_RE.search(low):
        return ("simple", 0)

    cues = sum(1 for _rid, pat in _ROLE_CUE_PATTERNS if re.search(pat, low))
    explicit = bool(_TEAM_EXPLICIT_RE.search(low))
    extreme = bool(_EXTREME_TASK_RE.search(low)) or cues >= 4 or (len(text) >= 420 and cues >= 3)

    if extreme:
        return ("extreme", len(ROLE_SPECS))  # All 8 specialists available in controlled waves!
    if performance_mode == "ultra":
        return ("complex", 5)
    if explicit or cues >= 2 or (len(text) >= 180 and primary_role != "CHAT"):
        return ("complex", 3)
    return ("simple", 0)


def select_team_roles(
    prompt: str,
    primary_role: RoutingRole,
    discovered: list[ModelInfo],
    *,
    max_roles: int = 3,
    include_all_on_extreme: bool = False,
) -> list[RoutingRole]:
    """Decide whether a request warrants FRIDAY's parallel team and choose 2..8 specialist roles."""
    if not discovered:
        return []
    text = prompt.strip()
    low = text.lower()
    extreme = bool(_EXTREME_TASK_RE.search(low))
    if len(text) < 40 and not _TEAM_EXPLICIT_RE.search(low) and not extreme:
        return []

    explicit = bool(_TEAM_EXPLICIT_RE.search(low))
    cues: list[RoutingRole] = [rid for rid, pat in _ROLE_CUE_PATTERNS if re.search(pat, low)]
    is_extreme = extreme or len(cues) >= 4 or (len(text) >= 420 and len(cues) >= 3)

    should_delegate = explicit or is_extreme or len(cues) >= 2 or (len(text) >= 180 and primary_role != "CHAT")
    if not should_delegate:
        return []

    chosen_roles: list[RoutingRole] = []
    if primary_role in ROLE_SPECS:
        chosen_roles.append(primary_role)
    for rid in cues:
        if rid not in chosen_roles and rid in ROLE_SPECS:
            chosen_roles.append(rid)

    if is_extreme and include_all_on_extreme:
        for rid in ROLE_SPECS:
            if rid not in chosen_roles:
                chosen_roles.append(rid)
        return chosen_roles[: len(ROLE_SPECS)]

    if "DEVELOPER" not in chosen_roles and any(r in chosen_roles for r in ("ARCHITECT", "TESTER", "SECURITY", "DEBUGGER")):
        chosen_roles.append("DEVELOPER")
    if len(chosen_roles) < 2:
        chosen_roles.append("SECURITY" if primary_role == "DEVELOPER" else "ARCHITECT")
    if not any(r in chosen_roles for r in ("SECURITY", "TESTER", "DEBUGGER")):
        chosen_roles.append("TESTER" if "DEVELOPER" in chosen_roles else "SECURITY")
    return chosen_roles[: max(2, min(8, max_roles))]


def select_team_plan(
    prompt: str,
    primary_role: RoutingRole,
    discovered: list[ModelInfo],
    db: Session,
    *,
    mode: RoutingMode,
    role_overrides: dict[str, tuple[str, str]],
) -> list[tuple[RoutingRole, list[RankedModel]]]:
    """Backwards-compatible helper returning (role, candidate_models) pairs."""
    roles = select_team_roles(prompt, primary_role, discovered)
    if not roles:
        return []
    assignments = [(r, _default_subtask_for_role(r, prompt)) for r in roles]
    assigned = assign_models_to_subtasks(assignments, discovered, db, mode=mode, role_overrides=role_overrides)
    return [(r, cands) for r, _sub, cands in assigned] if len(assigned) >= 2 else []


async def run_team_drafts(
    team_plan: list[tuple[RoutingRole, list[RankedModel]]] | list[tuple[RoutingRole, str, list[RankedModel]]],
    user_prompt: str,
    history_messages: list[dict[str, str]],
    adapters: dict[str, ProviderAdapter],
    sf: sessionmaker[Session],
    settings: Settings,
    personality: str,
) -> list[dict[str, Any]]:
    """Run selected specialist bots in controlled parallel waves of 3 with failover & budget guard."""
    sem = asyncio.Semaphore(3)
    wave_start = time.monotonic()
    max_wave_seconds = 26.0 if settings.is_vercel else 42.0
    tail_ctx = "\n".join(
        f"{m['role'].upper()}: {m['content'][:600]}"
        for m in history_messages[-4:-1]
    )

    normalized: list[tuple[RoutingRole, str, list[RankedModel]]] = []
    for item in team_plan:
        if len(item) == 3:
            normalized.append(item)  # type: ignore[arg-type]
        else:
            rid, cands = item  # type: ignore[misc]
            normalized.append((rid, _default_subtask_for_role(rid, user_prompt), cands))

    async def run_one(role_id: RoutingRole, subtask: str, candidates: list[RankedModel]) -> dict[str, Any]:
        spec = ROLE_SPECS[role_id]
        with sf() as rdb:
            pack = rdb.query(RoleBrainPack).filter(RoleBrainPack.role == role_id).first()
            base_dir = (
                f"You are contributing as the {spec.label} specialist under FRIDAY (the Lead AI). "
                f"Focus: {spec.tagline}. Complete ONLY your assigned subtask concisely with high technical "
                "signal (working code, threats, edge cases, or exact steps — no fluff, no greetings, never fabricate test results)."
            )
            directive = format_brain_pack_directive(base_dir, pack)
        sys_p = build_system_prompt(personality, role_directive=directive)
        msg_text = (
            (f"Recent Context:\n{tail_ctx}\n\n" if tail_ctx else "")
            + f"Overall Goal from Sir:\n{user_prompt}\n\n"
            + f"YOUR ASSIGNED SUBTASK (from FRIDAY):\n{subtask}"
        )

        last_err = "no candidate available"
        for cand in candidates:
            ad = adapters.get(cand.provider)
            if not ad:
                continue
            t0 = time.monotonic()
            chunks: list[str] = []
            async with sem:
                if time.monotonic() - wave_start > max_wave_seconds:
                    last_err = f"skipped (wave time budget {int(max_wave_seconds)}s reached)"
                    break
                try:
                    async def _collect(a: ProviderAdapter = ad, mid: str = cand.id, buf: list[str] = chunks) -> None:
                        async for ch in a.stream_chat(
                            ChatPayload(
                                model=mid,
                                messages=[{"role": "user", "content": msg_text}],
                                system_prompt=sys_p,
                                temperature=0.3,
                                max_tokens=1024,
                                extra={"fast_chat": True},
                            )
                        ):
                            if ch.error:
                                raise ProviderError(ch.error, provider=a.id)
                            if ch.delta:
                                buf.append(ch.delta)

                    await asyncio.wait_for(_collect(), timeout=min(18.0, settings.nexora_provider_timeout_seconds))
                    dur = int((time.monotonic() - t0) * 1000)
                    out_text = "".join(chunks).strip()
                    if not out_text:
                        raise ProviderError("empty specialist output", provider=cand.provider)
                    with sf() as mdb:
                        record_model_outcome(mdb, cand.provider, cand.id, success=True, latency_ms=dur)
                    return {
                        "role": role_id,
                        "subtask": subtask,
                        "provider": cand.provider,
                        "model": cand.id,
                        "status": "complete",
                        "content": out_text[:3500],
                        "latency_ms": dur,
                        "error": None,
                    }
                except Exception as exc:
                    dur = int((time.monotonic() - t0) * 1000)
                    last_err = redact_string(str(exc))[:240]
                    try:
                        with sf() as mdb:
                            record_model_outcome(mdb, cand.provider, cand.id, success=False, latency_ms=dur, error_message=last_err)
                    except Exception:
                        logger.warning("Failed to record specialist outcome metric")
                    continue

        return {
            "role": role_id,
            "subtask": subtask,
            "provider": None,
            "model": None,
            "status": "failed",
            "content": "",
            "latency_ms": None,
            "error": last_err,
        }

    return list(await asyncio.gather(*(run_one(rid, sub, cands) for rid, sub, cands in normalized)))


def format_team_brief_for_supervisor(drafts: list[dict[str, Any]]) -> str:
    """Format real specialist subtasks & outputs for FRIDAY Leader's judgement and final synthesis."""
    lines = [
        "=== REAL SPECIALIST TEAM OUTPUTS (YOU ARE THE LEAD JUDGE — CHECK, FIX, SYNTHESIZE) ===",
        "Audit every worker's deliverable against its assigned subtask and Sir's goal:",
        "1. Verify logic, APIs, edge cases, and security — catch and fix any bugs or gaps.",
        "2. Resolve any contradictions between workers.",
        "3. Deliver ONE complete, polished final answer in FRIDAY's voice.",
        "4. Be strictly honest: code review is NOT executing tests — never claim tests ran/passed.",
    ]
    for d in drafts:
        sub = d.get("subtask", "")
        if d["status"] == "complete":
            lines.append(
                f"\n--- {d['role']} (model: {d['provider']}/{d['model']}, {d['latency_ms']}ms) ---\n"
                + (f"Assigned subtask: {sub}\n" if sub else "")
                + d["content"]
            )
        else:
            lines.append(
                f"\n--- {d['role']} (FAILED: {d['error']}) ---"
                + (f"\nAssigned subtask: {sub}" if sub else "")
            )
    lines.append("\n=== END TEAM OUTPUTS ===")
    return "\n".join(lines)


def sanitize_role_overrides(raw: Any) -> dict[str, tuple[str, str]]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, tuple[str, str]] = {}
    for k, v in raw.items():
        if str(k).upper() in ALL_ROUTING_ROLES and isinstance(v, list) and len(v) == 2:
            out[str(k).upper()] = (str(v[0]), str(v[1]))
    return out
