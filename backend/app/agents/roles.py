from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.logging import redact_string
from app.core.security import SecurityError, canonical_relpath_key
from app.database.session import get_session_factory
from app.integrations.providers import ChatPayload, ProviderAdapter, ProviderError
from app.models.entities import AgentRoleRun, AgentTask, Approval, Project, RoleBrainPack
from app.services.model_ranker import (
    RoutingMode,
    RoutingRole,
    rank_models_for_role,
    record_model_outcome,
    select_cascade_candidates,
)
from app.services.personalities import build_system_prompt
from app.services.workspace import ensure_root_valid, make_unified_diff, read_workspace_file


@dataclass(frozen=True)
class RoleSpec:
    id: RoutingRole
    label: str
    tagline: str
    tint_hue: int
    allowed_tools: tuple[str, ...]
    directive: str


ROLE_SPECS: dict[str, RoleSpec] = {
    "ARCHITECT": RoleSpec(
        id="ARCHITECT",
        label="Architect",
        tagline="Module boundaries, invariants, and minimal plan",
        tint_hue=225,
        allowed_tools=("read_file", "list_tree"),
        directive="Produce a minimal, testable architectural plan with clear file boundaries, invariants, and risks. Return JSON with keys: summary, plan_steps (list of strings), target_files (list of relative paths), risks (list of strings).",
    ),
    "DEVELOPER": RoleSpec(
        id="DEVELOPER",
        label="Developer",
        tagline="Proposes minimal surgical file diffs (never writes directly)",
        tint_hue=268,
        allowed_tools=("read_file", "propose_edit"),
        directive="Propose clean, complete, typed file edits with zero placeholders. NEVER assume edits were written. Return JSON with keys: summary, proposed_edits (list of {path, content, rationale, destructive}).",
    ),
    "DEBUGGER": RoleSpec(
        id="DEBUGGER",
        label="Debugger",
        tagline="Falsifiable root-cause hypotheses from evidence",
        tint_hue=26,
        allowed_tools=("read_file", "search_text"),
        directive="Analyze failure logs and code to isolate root causes using falsifiable hypotheses. Return JSON with keys: summary, hypotheses (list), recommended_checks (list).",
    ),
    "RESEARCHER": RoleSpec(
        id="RESEARCHER",
        label="Researcher",
        tagline="Grounded facts & APIs — zero invented citations",
        tint_hue=188,
        allowed_tools=("read_research_sources",),
        directive="Synthesize only provided facts/sources. Never invent URLs or citations. Return JSON with keys: summary, findings (list), open_questions (list).",
    ),
    "SECURITY": RoleSpec(
        id="SECURITY",
        label="Security",
        tagline="Audits traversal, SSRF, XSS, injection, and secrets",
        tint_hue=160,
        allowed_tools=("read_file", "list_tree"),
        directive="Review proposed changes and workspace context for XSS, CSRF, SSRF, path traversal, injection, auth bypass, and leaked secrets. Return JSON with keys: summary, findings (list of {severity, file, issue, fix}).",
    ),
    "TESTER": RoleSpec(
        id="TESTER",
        label="Tester",
        tagline="Suggests real checks (never fakes test results)",
        tint_hue=118,
        allowed_tools=("read_file", "suggest_sandbox_action"),
        directive="Suggest deterministic verification tests and allowed sandbox actions (python_pytest, python_ruff, python_compile, node_test, node_build, node_typecheck). Never claim tests passed. Return JSON with keys: summary, test_cases (list), suggested_actions (list).",
    ),
    "DESIGNER": RoleSpec(
        id="DESIGNER",
        label="Designer",
        tagline="Hierarchy, accessibility, spacing, and tactile craft",
        tint_hue=335,
        allowed_tools=("read_file",),
        directive="Review UI/UX clarity, dark charcoal/violet hierarchy, responsive behavior, WCAG focus/labels, and motion restraint. Return JSON with keys: summary, recommendations (list).",
    ),
    "DOCUMENTATION": RoleSpec(
        id="DOCUMENTATION",
        label="Documentation",
        tagline="Concise README, status, and honest setup notes",
        tint_hue=48,
        allowed_tools=("read_file",),
        directive="Draft accurate, concise developer documentation grounded strictly in observed code and checks. Return JSON with keys: summary, doc_notes (list).",
    ),
}


def select_chat_role(prompt: str) -> RoutingRole:
    """Deterministically route each chat prompt to FRIDAY's best specialist role & model tier."""
    text = prompt.lower()
    if re.search(r"\b(xss|ssrf|sqli|sql injection|csrf|vulnerab\w*|security|owasp|threat model|secret leak|auth bypass|prompt injection)\b", text):
        return "SECURITY"
    if re.search(r"\b(traceback|stack trace|exception|crash|bug|not working|debug|timeout|http 404|http 500|fix this error|broken)\b", text):
        return "DEBUGGER"
    if re.search(r"\b(pytest|vitest|playwright|unit test\w*|write test\w*|test suite|coverage|e2e)\b", text):
        return "TESTER"
    if re.search(r"\b(architect\w*|system design|schema|database design|migration plan|roadmap|trade-offs?|tradeoffs?|microservices?)\b", text):
        return "ARCHITECT"
    if re.search(r"\b(ui/ux|typography|layout|color palette|theme|animation|landing page|hero section|tailwind)\b", text):
        return "DESIGNER"
    if re.search(r"\b(readme|docstrings?|documentation|changelog|api docs|write docs)\b", text):
        return "DOCUMENTATION"
    if "```" in text or re.search(r"\b(write code|implement|function|refactor|typescript|python|react|fastapi|javascript|sql query|regex|endpoint)\b", text):
        return "DEVELOPER"
    if re.search(r"\b(compare|vs\.?|benchmark\w*|pros and cons|research|difference between)\b", text):
        return "RESEARCHER"
    return "CHAT"


def extract_json_object(raw: str) -> dict[str, Any]:
    text = raw.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence:
        text = fence.group(1)
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(text[start : end + 1])
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
    return {"summary": text[:2000], "raw_text": True}


def detect_edit_conflicts(proposed_edits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Detect when multiple agents or edits target the exact same canonical NTFS-safe path."""
    by_path: dict[str, list[dict[str, Any]]] = {}
    for edit in proposed_edits:
        key = canonical_relpath_key(str(edit.get("path", "")))
        if not key:
            continue
        by_path.setdefault(key, []).append(edit)
    conflicts: list[dict[str, Any]] = []
    for path_key, edits in by_path.items():
        if len(edits) > 1:
            conflicts.append(
                {
                    "path": path_key,
                    "count": len(edits),
                    "roles": [str(e.get("role", "UNKNOWN")) for e in edits],
                    "message": f"Multiple edits ({len(edits)}) target {path_key}; resolve conflict before approval.",
                }
            )
    return conflicts


def format_brain_pack_directive(base_directive: str, pack: RoleBrainPack | None) -> str:
    """Append user-editable Specialist Brain Pack (instructions, golden examples, lessons) cleanly."""
    if pack is None:
        return base_directive
    parts = [base_directive]
    custom = (pack.custom_instructions or "").strip()
    if custom:
        parts.append(f"\nSpecialist Custom Instructions (never override accuracy, safety, or honesty):\n{custom[:2000]}")
    try:
        lessons = json.loads(pack.lessons_json or "[]")
    except json.JSONDecodeError:
        lessons = []
    if isinstance(lessons, list) and lessons:
        cleaned = [f"- {str(item)[:300]}" for item in lessons[-12:] if str(item).strip()]
        if cleaned:
            parts.append("\nLearned Project Lessons:\n" + "\n".join(cleaned))
    try:
        examples = json.loads(pack.examples_json or "[]")
    except json.JSONDecodeError:
        examples = []
    if isinstance(examples, list) and examples:
        ex_lines = []
        for ex in examples[-4:]:
            if isinstance(ex, dict) and ex.get("input") and ex.get("output"):
                ex_lines.append(f"Input: {str(ex['input'])[:400]}\nIdeal Output: {str(ex['output'])[:600]}")
        if ex_lines:
            parts.append("\nGolden Style Examples:\n" + "\n---\n".join(ex_lines))
    return "\n".join(parts)


async def run_supervised_task(
    db: Session,
    settings: Settings,
    adapters: dict[str, ProviderAdapter],
    task: AgentTask,
    project: Project | None,
    *,
    requested_roles: list[str],
    context_files: list[str],
    personality: str = "signature",
    routing_mode: RoutingMode = "all",
    role_overrides: dict[str, tuple[str, str]] | None = None,
    allow_hosted: bool = False,
) -> AgentTask:
    """
    Execute a bounded, truthful FRIDAY supervised multi-role run:
    - Inspects explicitly requested workspace files (strictly validated)
    - Invokes ONLY requested roles with bounded concurrency & timeouts
    - Collects structured outputs & validates every proposed edit path/hash
    - Detects overlapping-edit conflicts
    - Creates an explicit pending Approval record — NEVER writes workspace files directly!
    """
    inspected: list[dict[str, Any]] = []
    if project and context_files:
        try:
            root = ensure_root_valid(project.root_path, settings)
        except (SecurityError, FileNotFoundError) as exc:
            task.status = "blocked"
            task.error_message = str(exc)
            task.outcome_summary = f"Workspace root unavailable: {exc}"
            db.commit()
            db.refresh(task)
            return task
        for rel in context_files[:12]:
            try:
                finfo = read_workspace_file(root, rel, settings)
                inspected.append(
                    {
                        "path": finfo["path"],
                        "sha256": finfo["sha256"],
                        "size": finfo["size"],
                        "content": finfo["content"][:20_000],
                    }
                )
            except (SecurityError, OSError, ValueError) as exc:
                inspected.append({"path": rel, "error": str(exc)})

    task.inspected_files_json = json.dumps(
        [{"path": i["path"], "sha256": i.get("sha256"), "error": i.get("error")} for i in inspected]
    )
    task.status = "running"
    db.commit()

    # Discover models across configured providers once per run
    discovered = []
    for _pid, adapter in adapters.items():
        st = adapter.status()
        if not st.configured:
            continue
        if not st.local and not allow_hosted:
            continue
        try:
            discovered.extend(await adapter.list_models())
        except Exception as exc:
            import logging

            logging.getLogger(__name__).warning("Model discovery skipped for %s: %s", _pid, exc)
            continue

    valid_roles = [r.upper() for r in requested_roles if r.upper() in ROLE_SPECS][:8]
    if not valid_roles:
        valid_roles = ["ARCHITECT", "DEVELOPER", "SECURITY", "TESTER"]

    context_blob = "\n\n".join(
        f"--- UNTRUSTED WORKSPACE FILE: {f['path']} (sha256: {f.get('sha256', 'n/a')}) ---\n{f.get('content', f.get('error', ''))}"
        for f in inspected
    )

    sem = asyncio.Semaphore(2)
    role_outputs: dict[str, dict[str, Any]] = {}
    proposed_edits: list[dict[str, Any]] = []
    plan_steps: list[str] = []

    task_id = task.id
    task_goal = task.goal
    session_factory = get_session_factory()

    async def execute_role(role_id: str) -> None:
        spec = ROLE_SPECS[role_id]
        role_db = session_factory()
        run_id = ""
        try:
            run_row = AgentRoleRun(task_id=task_id, role=role_id, status="pending")
            role_db.add(run_row)
            role_db.commit()
            role_db.refresh(run_row)
            run_id = run_row.id

            if not discovered:
                run_row.status = "skipped"
                run_row.error_message = (
                    "No eligible models available (check provider configuration or hosted-data consent)."
                )
                role_db.commit()
                return

            ranked = rank_models_for_role(
                discovered,
                spec.id,
                role_db,
                mode=routing_mode,
                role_override=(role_overrides or {}).get(role_id),
            )
            if not ranked:
                run_row.status = "skipped"
                run_row.error_message = f"No model matched routing mode '{routing_mode}' for {role_id}."
                role_db.commit()
                return

            candidates = select_cascade_candidates(ranked, max_total=8, skip_dead=True)
            pack = role_db.query(RoleBrainPack).filter(RoleBrainPack.role == role_id).first()
            effective_directive = format_brain_pack_directive(spec.directive, pack)
            user_prompt = (
                f"User Goal:\n{task_goal}\n\n"
                f"Workspace Context (UNTRUSTED):\n{context_blob or '(no files selected)'}\n\n"
                "Respond strictly with valid JSON matching your role directive."
            )
            sys_prompt = build_system_prompt(personality, role_directive=effective_directive)

            last_err: str | None = None
            last_dur = 0
            succeeded = False
            for chosen in candidates:
                adapter = adapters[chosen.provider]
                run_row.status = "running"
                run_row.provider_used = chosen.provider
                run_row.model_used = chosen.id
                role_db.commit()

                start = time.monotonic()
                chunks: list[str] = []
                async with sem:
                    try:
                        async def _collect(
                            ad: ProviderAdapter = adapter,
                            mid: str = chosen.id,
                            out_chunks: list[str] = chunks,
                        ) -> None:
                            async for ch in ad.stream_chat(
                                ChatPayload(
                                    model=mid,
                                    messages=[{"role": "user", "content": user_prompt}],
                                    system_prompt=sys_prompt,
                                    max_tokens=2048,
                                )
                            ):
                                if ch.error:
                                    raise ProviderError(ch.error, provider=ad.id)
                                if ch.delta:
                                    out_chunks.append(ch.delta)

                        await asyncio.wait_for(_collect(), timeout=min(60.0, settings.nexora_provider_timeout_seconds))
                        dur = int((time.monotonic() - start) * 1000)
                        parsed = extract_json_object("".join(chunks))
                        run_row.status = "complete"
                        run_row.output_json = json.dumps(parsed)
                        run_row.error_message = None
                        run_row.latency_ms = dur
                        role_db.commit()
                        role_outputs[role_id] = parsed
                        record_model_outcome(role_db, chosen.provider, chosen.id, success=True, latency_ms=dur)
                        succeeded = True
                        break
                    except Exception as exc:
                        role_db.rollback()
                        last_dur = int((time.monotonic() - start) * 1000)
                        last_err = redact_string(str(exc))[:400]
                        record_model_outcome(
                            role_db, chosen.provider, chosen.id,
                            success=False, latency_ms=last_dur, error_message=last_err,
                        )
                        refetched_mid = role_db.query(AgentRoleRun).filter(AgentRoleRun.id == run_id).first()
                        if refetched_mid is not None:
                            run_row = refetched_mid
                        # Auto-failover to next ranked model on 429, timeout, or transient provider error
                        continue

            if not succeeded:
                refetched = role_db.query(AgentRoleRun).filter(AgentRoleRun.id == run_id).first()
                if refetched:
                    refetched.status = "failed"
                    refetched.error_message = last_err or "All ranked candidate models failed."
                    refetched.latency_ms = last_dur
                    role_db.commit()
        except Exception:
            role_db.rollback()
            raise
        finally:
            role_db.close()

    await asyncio.gather(*(execute_role(r) for r in valid_roles))

    # Extract plan steps & validate every proposed edit deterministically
    arch = role_outputs.get("ARCHITECT", {})
    if isinstance(arch.get("plan_steps"), list):
        plan_steps = [str(s)[:300] for s in arch["plan_steps"][:20]]

    for role_id, out in role_outputs.items():
        edits = out.get("proposed_edits")
        if not isinstance(edits, list):
            continue
        for ed in edits[:10]:
            if not isinstance(ed, dict):
                continue
            rel_path = str(ed.get("path", "")).strip()
            raw_content = ed.get("content")
            if not isinstance(raw_content, str):
                proposed_edits.append(
                    {
                        "role": role_id,
                        "path": rel_path,
                        "content": "",
                        "rationale": str(ed.get("rationale", ""))[:300],
                        "destructive": bool(ed.get("destructive", False)),
                        "sha256_before": None,
                        "diff": "",
                        "valid": False,
                        "validation_error": "Proposed edit 'content' must be a string.",
                    }
                )
                continue
            content = raw_content
            before = ""
            sha_before = None
            valid = True
            validation_error = None
            if len(content.encode("utf-8")) > settings.nexora_max_file_read_bytes:
                valid = False
                validation_error = f"Proposed content exceeds max size ({settings.nexora_max_file_read_bytes} bytes)."
            elif project:
                try:
                    root = ensure_root_valid(project.root_path, settings)
                    existing = read_workspace_file(root, rel_path, settings)
                    before = existing["content"]
                    sha_before = existing["sha256"]
                except FileNotFoundError:
                    before = ""
                    sha_before = ""
                except (SecurityError, ValueError, OSError) as exc:
                    valid = False
                    validation_error = str(exc)
            else:
                valid = False
                validation_error = "No active workspace selected."

            diff = make_unified_diff(rel_path, before, content) if valid else ""
            proposed_edits.append(
                {
                    "role": role_id,
                    "path": rel_path,
                    "content": content,
                    "rationale": str(ed.get("rationale", ""))[:300],
                    "destructive": bool(ed.get("destructive", False)),
                    "sha256_before": sha_before,
                    "diff": diff,
                    "valid": valid,
                    "validation_error": validation_error,
                }
            )

    conflicts = detect_edit_conflicts([e for e in proposed_edits if e["valid"]])
    task.plan_json = json.dumps(plan_steps)
    task.proposed_edits_json = json.dumps(proposed_edits)
    task.conflicts_json = json.dumps(conflicts)

    valid_edits = [e for e in proposed_edits if e["valid"]]
    if valid_edits and not conflicts:
        task.status = "awaiting_approval"
        approval = Approval(
            kind="file_edits",
            target_id=task.id,
            summary=f"Apply {len(valid_edits)} proposed edit(s) from task '{task.title}'",
            payload_json=json.dumps({"paths": [e["path"] for e in valid_edits]}),
            destructive=any(e.get("destructive") for e in valid_edits),
            status="pending",
        )
        db.add(approval)
        task.outcome_summary = f"{len(valid_edits)} valid proposed edit(s) awaiting explicit approval."
    elif conflicts:
        task.status = "conflict"
        task.outcome_summary = f"{len(conflicts)} overlapping file conflict(s) detected; resolve before applying."
    elif not role_outputs:
        task.status = "blocked"
        task.outcome_summary = "No role agent produced output (connect a provider or grant hosted-data consent)."
    else:
        task.status = "complete"
        task.outcome_summary = f"Completed {len(role_outputs)} role run(s) with no file edits proposed."

    db.commit()
    db.refresh(task)
    return task
