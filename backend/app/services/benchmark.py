from __future__ import annotations

import ast
import asyncio
import json
import re
import time
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import redact_string
from app.integrations.providers import ChatPayload, ProviderAdapter, ProviderError
from app.models.entities import ModelBenchmark
from app.services.model_ranker import RankedModel, record_model_outcome

# Four fast, deterministic, zero-network micro-evals measuring real model quality.
BENCHMARK_TASKS: list[dict[str, str]] = [
    {
        "id": "json_strict",
        "label": "Strict JSON",
        "prompt": (
            'Return ONLY a valid JSON object (no markdown fences, no commentary) with exact keys: '
            '{"sum": 42, "status": "ok", "items": ["a", "b"]}. Compute 17 + 25 for "sum".'
        ),
    },
    {
        "id": "logic_trap",
        "label": "Logic Trap",
        "prompt": (
            "A bat and a ball together cost 110. The bat costs 100 more than the ball. "
            "How much does the ball cost? End your reply with the exact integer number only on the last line."
        ),
    },
    {
        "id": "coding_fn",
        "label": "Python AST",
        "prompt": (
            "Write a clean Python function `def is_palindrome(s: str) -> bool:` that ignores case and "
            "non-alphanumeric characters. Reply with ONLY the Python code."
        ),
    },
    {
        "id": "concise_qa",
        "label": "Instruction Follow",
        "prompt": "List exactly 3 primary HTTP idempotent methods, one per line, uppercase, no bullets, no extra text.",
    },
]


def grade_task(task_id: str, output: str) -> tuple[bool, float, str]:
    """Deterministic local grader. Returns (passed, score_0_to_1, detail)."""
    raw = (output or "").strip()
    if not raw:
        return False, 0.0, "empty output"

    if task_id == "json_strict":
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE | re.DOTALL).strip()
        try:
            obj = json.loads(cleaned)
        except json.JSONDecodeError:
            return False, 0.0, "invalid JSON"
        if not isinstance(obj, dict):
            return False, 0.0, "not a JSON object"
        ok = obj.get("sum") == 42 and obj.get("status") == "ok" and obj.get("items") == ["a", "b"]
        exact_keys = set(obj.keys()) == {"sum", "status", "items"}
        if ok and exact_keys:
            return True, 1.0, "exact schema & math match"
        return False, 0.5 if ok else 0.0, "keys/values mismatch"

    if task_id == "logic_trap":
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        last = lines[-1] if lines else ""
        nums = re.findall(r"\b(\d+)\b", last)
        if nums and nums[-1] == "5":
            return True, 1.0, "solved (5)"
        return False, 0.0, f"expected 5 on last line, got '{last[:40]}'"

    if task_id == "coding_fn":
        cleaned = re.sub(r"^```(?:python)?\s*|\s*```$", "", raw, flags=re.IGNORECASE | re.DOTALL).strip()
        try:
            tree = ast.parse(cleaned)
        except SyntaxError as exc:
            return False, 0.0, f"SyntaxError: {exc.msg}"
        fn_names = [n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]
        if "is_palindrome" not in fn_names:
            return False, 0.25, "missing def is_palindrome"
        has_norm = any(tok in cleaned for tok in ("isalnum", "isalpha", "re.sub", "lower"))
        has_rev = "[::-1]" in cleaned or "reversed(" in cleaned or "while " in cleaned
        if has_norm and has_rev:
            return True, 1.0, "valid AST + normalization + reverse check"
        return False, 0.6, "valid AST, incomplete edge-case handling"

    if task_id == "concise_qa":
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        valid_idemp = {"GET", "PUT", "DELETE", "HEAD", "OPTIONS", "TRACE"}
        if len(lines) == 3 and all(ln in valid_idemp for ln in lines) and len(set(lines)) == 3:
            return True, 1.0, "exact 3 idempotent methods"
        return False, 0.0, f"format mismatch ({len(lines)} lines)"

    return False, 0.0, "unknown task"


async def benchmark_single_model(
    adapter: ProviderAdapter,
    model_id: str,
    *,
    timeout_s: float = 16.0,
) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    total_score = 0.0
    ttfts: list[int] = []
    lats: list[int] = []

    for task in BENCHMARK_TASKS:
        t0 = time.monotonic()
        ttft: int | None = None
        chunks: list[str] = []
        err: str | None = None
        try:
            async def _run(
                t_prompt: str = task["prompt"],
                buf: list[str] = chunks,
                start_t: float = t0,
            ) -> None:
                nonlocal ttft
                async for ch in adapter.stream_chat(
                    ChatPayload(
                        model=model_id,
                        messages=[{"role": "user", "content": t_prompt}],
                        system_prompt="Follow instructions strictly and concisely.",
                        temperature=0.0,
                        max_tokens=220,
                        extra={"fast_chat": True},
                    )
                ):
                    if ch.error:
                        raise ProviderError(ch.error, provider=adapter.id)
                    if ch.delta:
                        if ttft is None:
                            ttft = int((time.monotonic() - start_t) * 1000)
                        buf.append(ch.delta)

            await asyncio.wait_for(_run(), timeout=timeout_s)
        except Exception as exc:
            err = redact_string(str(exc))[:180]
        dur = int((time.monotonic() - t0) * 1000)
        lats.append(dur)
        if ttft is not None:
            ttfts.append(ttft)
        if err:
            results.append(
                {"task": task["id"], "label": task["label"], "passed": False, "score": 0.0, "latency_ms": dur, "detail": err}
            )
            continue
        passed, score, detail = grade_task(task["id"], "".join(chunks))
        total_score += score
        results.append(
            {"task": task["id"], "label": task["label"], "passed": passed, "score": score, "latency_ms": dur, "ttft_ms": ttft, "detail": detail}
        )

    avg_score = round((total_score / len(BENCHMARK_TASKS)) * 100.0, 1)
    avg_lat = round(sum(lats) / len(lats), 1) if lats else None
    avg_ttft = round(sum(ttfts) / len(ttfts), 1) if ttfts else None
    passed_count = sum(1 for r in results if r["passed"])

    return {
        "provider": adapter.id,
        "model": model_id,
        "score_pct": avg_score,
        "passed_count": passed_count,
        "total_tasks": len(BENCHMARK_TASKS),
        "avg_latency_ms": avg_lat,
        "avg_ttft_ms": avg_ttft,
        "tasks": results,
    }


async def run_benchmark_suite(
    candidates: list[RankedModel],
    adapters: dict[str, ProviderAdapter],
    sf: sessionmaker[Session],
    *,
    max_models: int = 4,
) -> list[dict[str, Any]]:
    """Benchmark up to max_models concurrently (sem=2) and persist real measured results."""
    sem = asyncio.Semaphore(2)
    selected = candidates[: max(1, min(8, max_models))]

    async def _one(cand: RankedModel) -> dict[str, Any] | None:
        ad = adapters.get(cand.provider)
        if not ad:
            return None
        async with sem:
            res = await benchmark_single_model(ad, cand.id)
        with sf() as db:
            row = (
                db.query(ModelBenchmark)
                .filter(ModelBenchmark.provider == cand.provider, ModelBenchmark.model == cand.id)
                .first()
            )
            if row is None:
                row = ModelBenchmark(provider=cand.provider, model=cand.id)
                db.add(row)
            row.score_pct = float(res["score_pct"])
            row.passed_count = int(res["passed_count"])
            row.total_tasks = int(res["total_tasks"])
            row.avg_latency_ms = res["avg_latency_ms"]
            row.avg_ttft_ms = res["avg_ttft_ms"]
            row.details_json = json.dumps(res["tasks"])
            db.commit()
            record_model_outcome(
                db,
                cand.provider,
                cand.id,
                success=res["passed_count"] >= 2,
                latency_ms=int(res["avg_latency_ms"]) if res["avg_latency_ms"] is not None else None,
            )
        return res

    raw = await asyncio.gather(*(_one(c) for c in selected))
    out = [r for r in raw if r is not None]
    out.sort(key=lambda x: (-float(x["score_pct"]), float(x["avg_latency_ms"] or 99999.0)))
    return out


def list_benchmarks(db: Session) -> list[dict[str, Any]]:
    rows = (
        db.query(ModelBenchmark)
        .order_by(ModelBenchmark.score_pct.desc(), ModelBenchmark.avg_latency_ms.asc())
        .limit(60)
        .all()
    )
    return [
        {
            "provider": r.provider,
            "model": r.model,
            "score_pct": r.score_pct,
            "passed_count": r.passed_count,
            "total_tasks": r.total_tasks,
            "avg_latency_ms": r.avg_latency_ms,
            "avg_ttft_ms": r.avg_ttft_ms,
            "tasks": json.loads(r.details_json or "[]"),
            "updated_at": r.updated_at.isoformat() if r.updated_at else "",
        }
        for r in rows
    ]
