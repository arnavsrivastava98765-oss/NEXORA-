from __future__ import annotations

import ast
import asyncio
import json
import random
import re
import time
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import redact_string
from app.integrations.providers import ChatPayload, ProviderAdapter, ProviderError
from app.models.entities import ModelBenchmark
from app.services.model_ranker import (
    RankedModel,
    classify_error_kind,
    error_kind_label,
    is_reasoning_model,
    model_tier_for_id,
    record_model_outcome,
    select_cascade_candidates,
)

SUITE_VERSION = 2

_INFRA_ABORT_KINDS = frozenset(
    {"quota_429", "auth_401", "billing_402", "forbidden_403", "not_found_404", "timeout", "server_5xx", "empty"}
)
_PER_MODEL_429_PROVIDERS = frozenset({"gemini", "gemini_cloud", "openai", "nvidia", "groq"})
_PROVIDER_STOP_KINDS = frozenset({"auth_401", "forbidden_403"})


def build_benchmark_tasks(seed: int | None = None) -> list[dict[str, Any]]:
    """Generate 6 dynamic, deterministic micro-eval tasks (immune to static memorization)."""
    rng = random.Random(seed)  # noqa: S311 — non-crypto eval randomization
    a = rng.randint(14, 49)
    b = rng.randint(18, 47)
    ball = rng.randint(6, 29)
    diff = rng.randint(40, 120)
    if diff % 2 != 0:
        diff += 1
    total = 2 * ball + diff

    return [
        {
            "id": "json_math",
            "label": "JSON + Math",
            "expected": a + b,
            "prompt": (
                "Return ONLY a valid JSON object (no markdown fences, no commentary) with exact keys: "
                f'{{"sum": <integer>, "status": "ok", "items": ["a", "b"]}} where "sum" equals {a} + {b}.'
            ),
        },
        {
            "id": "logic_dynamic",
            "label": "Dynamic Logic",
            "expected": ball,
            "prompt": (
                f"A notebook and a pen together cost {total}. The notebook costs {diff} more than the pen. "
                "How much does the pen cost? End your reply with ONLY the exact integer on the last line."
            ),
        },
        {
            "id": "coding_fn",
            "label": "Python AST",
            "expected": None,
            "prompt": (
                "Write a clean Python function `def is_palindrome(s: str) -> bool:` that ignores case and "
                "non-alphanumeric characters. Reply with ONLY the Python code."
            ),
        },
        {
            "id": "bug_fix",
            "label": "Bug Fix",
            "expected": None,
            "prompt": (
                "Fix the IndexError bug in this Python function and reply with ONLY the fixed function:\n"
                "def first_even(nums):\n"
                "    i = 0\n"
                "    while i <= len(nums):\n"
                "        if nums[i] % 2 == 0:\n"
                "            return nums[i]\n"
                "        i += 1\n"
                "    return None"
            ),
        },
        {
            "id": "strict_format",
            "label": "Strict Format",
            "expected": None,
            "prompt": "List exactly 3 primary HTTP idempotent methods, one per line, uppercase, no bullets, no extra text.",
        },
        {
            "id": "concise_qa",
            "label": "Concise Tech",
            "expected": None,
            "prompt": (
                "In ONE short sentence (max 25 words), explain what HTTP 429 means. "
                "No preamble, no emojis, no bullet list."
            ),
        },
    ]


# Backward-compatible export for tests/readers referencing BENCHMARK_TASKS
BENCHMARK_TASKS: list[dict[str, Any]] = build_benchmark_tasks(seed=42)


def _strip_fences(raw: str) -> str:
    return re.sub(r"^```[a-zA-Z0-9_-]*\s*|\s*```$", "", raw.strip(), flags=re.DOTALL).strip()


def grade_task(task: dict[str, Any] | str, output: str) -> tuple[bool, float, str]:
    """Deterministic local grader. Accepts task dict (v2) or task_id str (v1 compat)."""
    if isinstance(task, str):
        task_id = task
        expected = 42 if task_id == "json_strict" else (5 if task_id == "logic_trap" else None)
    else:
        task_id = str(task.get("id", ""))
        expected = task.get("expected")

    raw = (output or "").strip()
    if not raw:
        return False, 0.0, "empty output"

    if task_id in {"json_math", "json_strict"}:
        cleaned = _strip_fences(raw)
        try:
            obj = json.loads(cleaned)
        except json.JSONDecodeError:
            return False, 0.0, "invalid JSON"
        if not isinstance(obj, dict):
            return False, 0.0, "not a JSON object"
        ok = obj.get("sum") == expected and obj.get("status") == "ok" and obj.get("items") == ["a", "b"]
        exact_keys = set(obj.keys()) == {"sum", "status", "items"}
        if ok and exact_keys:
            return True, 1.0, "exact schema & math match"
        return False, 0.5 if ok else 0.0, "keys/values mismatch"

    if task_id in {"logic_dynamic", "logic_trap"}:
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        last = lines[-1] if lines else ""
        nums = re.findall(r"\b(\d+)\b", last)
        target = str(expected)
        if nums and nums[-1] == target:
            return True, 1.0, f"solved ({target})"
        return False, 0.0, f"expected {target} on last line, got '{last[:40]}'"

    if task_id == "coding_fn":
        cleaned = _strip_fences(raw)
        try:
            tree = ast.parse(cleaned)
        except SyntaxError as exc:
            return False, 0.0, f"SyntaxError: {exc.msg}"
        unsafe = any(
            isinstance(n, (ast.Import, ast.ImportFrom))
            or (isinstance(n, ast.Name) and n.id in {"eval", "exec", "open", "__import__"})
            for n in ast.walk(tree)
        )
        if unsafe and "import re" not in cleaned:
            return False, 0.0, "unsafe call/import in snippet"
        fn_names = [n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]
        if "is_palindrome" not in fn_names:
            return False, 0.25, "missing def is_palindrome"
        has_norm = any(tok in cleaned for tok in ("isalnum", "isalpha", "re.sub", "lower"))
        has_rev = "[::-1]" in cleaned or "reversed(" in cleaned or "while " in cleaned
        if has_norm and has_rev:
            return True, 1.0, "valid AST + normalization + reverse"
        return False, 0.6, "valid AST, incomplete edge-case handling"

    if task_id == "bug_fix":
        cleaned = _strip_fences(raw)
        try:
            tree = ast.parse(cleaned)
        except SyntaxError as exc:
            return False, 0.0, f"SyntaxError: {exc.msg}"
        fn_names = [n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]
        if "first_even" not in fn_names:
            return False, 0.2, "missing def first_even"
        fixed_while = "while i < len(nums)" in cleaned or "for " in cleaned
        no_bug = "while i <= len(nums)" not in cleaned
        if fixed_while and no_bug and "% 2 == 0" in cleaned:
            return True, 1.0, "fixed off-by-one boundary"
        return False, 0.3, "boundary bug still present"

    if task_id in {"strict_format", "concise_qa"} and (
        task_id == "strict_format" or isinstance(task, str)
    ):
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        valid_idemp = {"GET", "PUT", "DELETE", "HEAD", "OPTIONS", "TRACE"}
        if len(lines) == 3 and all(ln in valid_idemp for ln in lines) and len(set(lines)) == 3:
            return True, 1.0, "exact 3 idempotent methods"
        return False, 0.0, f"format mismatch ({len(lines)} lines)"

    if task_id == "concise_qa":
        words = raw.split()
        low = raw.lower()
        has_meaning = any(k in low for k in ("rate", "limit", "too many", "request", "quota"))
        if has_meaning and len(words) <= 32 and "\n" not in raw:
            return True, 1.0, f"concise accurate ({len(words)} words)"
        if has_meaning:
            return False, 0.5, f"accurate but verbose ({len(words)} words)"
        return False, 0.0, "missing rate-limit meaning"

    return False, 0.0, "unknown task"


async def probe_single_model(
    adapter: ProviderAdapter,
    model_id: str,
    *,
    timeout_s: float | None = None,
) -> dict[str, Any]:
    """Liveness ping preserving real errors, proper Timeout detection, and reasoning headroom."""
    low = model_id.lower()
    is_reas = is_reasoning_model(model_id)
    eff_timeout = timeout_s if timeout_s is not None else (25.0 if is_reas else 15.0)
    max_tok = 1536 if is_reas else (256 if "inkling" in low else 64)

    for attempt in range(2):
        t0 = time.monotonic()
        ttft: int | None = None
        chunks: list[str] = []
        try:
            async def _ping(start_t: float = t0, buf: list[str] = chunks) -> None:
                nonlocal ttft
                async for ch in adapter.stream_chat(
                    ChatPayload(
                        model=model_id,
                        messages=[{"role": "user", "content": "Reply with OK only."}],
                        system_prompt="Reply with the single word OK.",
                        temperature=0.0,
                        max_tokens=max_tok,
                        extra={"fast_chat": True, "read_timeout_s": eff_timeout},
                    )
                ):
                    if ch.error:
                        raise ProviderError(ch.error, provider=adapter.id)
                    if ch.delta:
                        if ttft is None:
                            ttft = int((time.monotonic() - start_t) * 1000)
                        buf.append(ch.delta)

            await asyncio.wait_for(_ping(), timeout=eff_timeout)
            dur = int((time.monotonic() - t0) * 1000)
            text = "".join(chunks).strip()
            if not text:
                if attempt == 0:
                    await asyncio.sleep(0.8)
                    continue
                return {
                    "provider": adapter.id,
                    "model": model_id,
                    "ok": False,
                    "health_state": "cooldown",
                    "error_kind": "empty",
                    "latency_ms": dur,
                    "ttft_ms": ttft,
                    "tps": None,
                    "detail": "Empty response",
                }
            est_tokens = max(1, len(text) / 4.0)
            gen_s = max(0.05, (dur - (ttft or 0)) / 1000.0)
            tps = round(est_tokens / gen_s, 1) if dur > (ttft or 0) else None
            return {
                "provider": adapter.id,
                "model": model_id,
                "ok": True,
                "health_state": "live",
                "error_kind": None,
                "latency_ms": dur,
                "ttft_ms": ttft or dur,
                "tps": tps,
                "detail": f"LIVE ({ttft or dur}ms)",
            }
        except TimeoutError:
            dur = int((time.monotonic() - t0) * 1000)
            return {
                "provider": adapter.id,
                "model": model_id,
                "ok": False,
                "health_state": "cooldown",
                "error_kind": "timeout",
                "latency_ms": dur,
                "ttft_ms": None,
                "tps": None,
                "detail": f"Timed out after {int(eff_timeout)}s",
            }
        except Exception as exc:
            dur = int((time.monotonic() - t0) * 1000)
            raw_txt = str(exc).strip() or type(exc).__name__
            safe_err = redact_string(raw_txt)[:220]
            err_kind, _code, _cd = classify_error_kind(safe_err)
            if attempt == 0 and (
                err_kind == "server_5xx"
                or (err_kind == "quota_429" and adapter.id in _PER_MODEL_429_PROVIDERS)
            ):
                await asyncio.sleep(2.5 if err_kind == "quota_429" else 1.2)
                continue
            # Always preserve the exact raw error text when generic or informative!
            lbl = error_kind_label(err_kind)
            detail = safe_err if err_kind == "error" else (f"{lbl}: {safe_err[:140]}" if safe_err else lbl)
            return {
                "provider": adapter.id,
                "model": model_id,
                "ok": False,
                "health_state": (
                    "dead"
                    if err_kind in {"not_found_404", "auth_401", "billing_402", "forbidden_403"}
                    else "cooldown"
                ),
                "error_kind": err_kind,
                "latency_ms": dur,
                "ttft_ms": None,
                "tps": None,
                "detail": detail,
            }
    return {
        "provider": adapter.id,
        "model": model_id,
        "ok": False,
        "health_state": "cooldown",
        "error_kind": "error",
        "latency_ms": 0,
        "ttft_ms": None,
        "tps": None,
        "detail": "Probe retry exhausted",
    }


async def probe_all_providers(
    candidates: list[RankedModel],
    adapters: dict[str, ProviderAdapter],
    sf: sessionmaker[Session],
    *,
    per_provider: int = 3,
    max_total: int = 24,
    exclude_keys: set[str] | None = None,
    blocked_buckets: set[str] | None = None,
    include_live: bool = False,
    timeout_s: float | None = None,
) -> dict[str, Any]:
    """
    Wave-based full-catalog sweeper (works cleanly for 200..1000+ models without Vercel timeouts):
    - Parallel across (provider, tier) buckets; paced 1-at-a-time inside each bucket.
    - Short-circuits a bucket immediately on 401/402/403 or 2x quota 429 and marks remaining
      models in that bucket skipped so 95 dead models clear in <1 second.
    """
    excluded = set(exclude_keys or ())
    blocked = set(blocked_buckets or ())
    non_utility = [c for c in candidates if not c.is_utility]
    total_catalog = len(non_utility)

    buckets: dict[tuple[str, str], list[RankedModel]] = {}
    skipped_keys: list[str] = []
    for c in non_utility:
        ckey = f"{c.provider}:{c.id}"
        tier = model_tier_for_id(c.provider, c.id)
        bkey = f"{c.provider}:{tier}"
        if ckey in excluded:
            continue
        if bkey in blocked:
            skipped_keys.append(ckey)
            continue
        if c.health_state == "dead" and not include_live:
            skipped_keys.append(ckey)
            continue
        buckets.setdefault((c.provider, tier), []).append(c)

    # Pick free/fast-tier friendly models FIRST on Gemini/OpenAI so working models go LIVE in Wave 1
    def _probe_priority(item: RankedModel) -> tuple[int, float]:
        low = item.id.lower()
        if item.provider == "gemini":
            if any(t in low for t in ("hydrogen", "helium", "flash-lite", "3-flash", "2.5-flash")):
                return (0, -item.heuristic_score)
            if "flash" in low:
                return (1, -item.heuristic_score)
            return (2, -item.heuristic_score)
        if item.provider == "openai":
            if any(t in low for t in ("luna", "mini", "nano")):
                return (0, -item.heuristic_score)
            return (1, -item.heuristic_score)
        return (0, -item.heuristic_score)

    per_bucket_cap = max(1, min(10, per_provider))
    selected_buckets: dict[tuple[str, str], list[RankedModel]] = {}
    total_planned = 0
    sorted_keys = sorted(buckets.keys(), key=lambda k: (0 if k[1] == "free" else 1, k[0], k[1]))
    for key in sorted_keys:
        if total_planned >= max_total:
            break
        items = buckets[key]
        unverified = sorted([x for x in items if x.health_state == "unverified"], key=_probe_priority)
        cooldown = sorted([x for x in items if x.health_state == "cooldown"], key=_probe_priority)
        live_items = [x for x in items if x.health_state == "live"] if include_live else []
        ordered = unverified + live_items + cooldown
        picked = ordered[: min(per_bucket_cap, max_total - total_planned)]
        if picked:
            selected_buckets[key] = picked
            total_planned += len(picked)

    async def _sweep_bucket(
        key: tuple[str, str], items: list[RankedModel]
    ) -> tuple[list[dict[str, Any]], list[str], list[str], bool]:
        pid, tier = key
        bkey = f"{pid}:{tier}"
        ad = adapters.get(pid)
        if not ad:
            return [], [], [f"{pid}:{x.id}" for x in buckets.get(key, [])], True
        bucket_results: list[dict[str, Any]] = []
        scanned_local: list[str] = []
        skipped_local: list[str] = []
        tripped = False
        quota_hits = 0
        billing_hits = 0
        forbidden_hits = 0
        for item in items:
            res = await probe_single_model(ad, item.id, timeout_s=timeout_s)
            bucket_results.append(res)
            scanned_local.append(f"{pid}:{item.id}")
            with sf() as db:
                err_kind = record_model_outcome(
                    db,
                    pid,
                    item.id,
                    success=bool(res["ok"]),
                    latency_ms=int(res["latency_ms"]) if res["ok"] else None,
                    ttft_ms=int(res["ttft_ms"]) if res.get("ttft_ms") is not None else None,
                    tps=res.get("tps"),
                    error_message=None if res["ok"] else str(res["detail"]),
                    is_probe=True,
                )
            if not res["ok"]:
                if err_kind == "auth_401":
                    tripped = True
                    break
                if err_kind == "forbidden_403":
                    forbidden_hits += 1
                    # Vertex Express Mode returns 403 on individual gated models while flagships are LIVE
                    if pid != "gemini_cloud" or forbidden_hits >= 2:
                        tripped = True
                        break
                if err_kind == "billing_402":
                    billing_hits += 1
                    # Require 2 hits on Sarvam so one billed model doesn't block unbilled ones
                    if pid != "sarvam" or billing_hits >= 2:
                        tripped = True
                        break
                if err_kind == "quota_429" and pid not in _PER_MODEL_429_PROVIDERS:
                    quota_hits += 1
                    if quota_hits >= 2:
                        tripped = True
                        break
        if tripped:
            blocked.add(bkey)
            scanned_set = set(scanned_local)
            for rem in buckets.get(key, []):
                rk = f"{pid}:{rem.id}"
                if rk not in scanned_set:
                    skipped_local.append(rk)
        return bucket_results, scanned_local, skipped_local, tripped

    grouped = await asyncio.gather(*(_sweep_bucket(k, v) for k, v in selected_buckets.items()))
    flat: list[dict[str, Any]] = []
    scanned_keys: list[str] = []
    for res_list, sc_list, sk_list, _tripped in grouped:
        flat.extend(res_list)
        scanned_keys.extend(sc_list)
        skipped_keys.extend(sk_list)

    done_set = excluded | set(scanned_keys) | set(skipped_keys)
    remaining = sum(
        1
        for c in non_utility
        if f"{c.provider}:{c.id}" not in done_set
        and f"{c.provider}:{model_tier_for_id(c.provider, c.id)}" not in blocked
    )
    return {
        "probed_count": len(flat),
        "live_count": sum(1 for r in flat if r["ok"]),
        "cooldown_count": sum(1 for r in flat if r["health_state"] == "cooldown"),
        "dead_count": sum(1 for r in flat if r["health_state"] == "dead"),
        "scanned_keys": scanned_keys,
        "skipped_keys": list(dict.fromkeys(skipped_keys)),
        "blocked_buckets": sorted(blocked),
        "total_catalog": total_catalog,
        "remaining_count": remaining,
        "results": flat,
    }


async def benchmark_single_model(
    adapter: ProviderAdapter,
    model_id: str,
    *,
    timeout_s: float = 20.0,
) -> dict[str, Any]:
    tasks = build_benchmark_tasks()
    results: list[dict[str, Any]] = []
    total_score = 0.0
    ttfts: list[int] = []
    lats: list[int] = []
    tps_list: list[float] = []
    max_tok = 1024 if is_reasoning_model(model_id) else 384

    for task in tasks:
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
                        max_tokens=max_tok,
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
        if err:
            err_kind, _code, _cd = classify_error_kind(err)
            results.append(
                {
                    "task": task["id"],
                    "label": task["label"],
                    "passed": False,
                    "score": 0.0,
                    "latency_ms": dur,
                    "error_kind": err_kind,
                    "detail": err,
                }
            )
            # NEVER waste Tasks 2..6 or falsely mark a 429/404 as 0% intelligence!
            if err_kind in _INFRA_ABORT_KINDS:
                return {
                    "provider": adapter.id,
                    "model": model_id,
                    "score_pct": 0.0,
                    "passed_count": 0,
                    "total_tasks": len(tasks),
                    "avg_latency_ms": None,
                    "avg_ttft_ms": None,
                    "avg_tps": None,
                    "infra_error": True,
                    "error_kind": err_kind,
                    "error_label": error_kind_label(err_kind),
                    "suite_version": SUITE_VERSION,
                    "tasks": results,
                }
            continue

        out_text = "".join(chunks)
        lats.append(dur)
        if ttft is not None:
            ttfts.append(ttft)
            gen_s = max(0.05, (dur - ttft) / 1000.0)
            tps_list.append(max(1.0, len(out_text) / 4.0) / gen_s)
        passed, score, detail = grade_task(task, out_text)
        total_score += score
        results.append(
            {
                "task": task["id"],
                "label": task["label"],
                "passed": passed,
                "score": score,
                "latency_ms": dur,
                "ttft_ms": ttft,
                "detail": detail,
            }
        )

    avg_score = round((total_score / len(tasks)) * 100.0, 1)
    avg_lat = round(sum(lats) / len(lats), 1) if lats else None
    avg_ttft = round(sum(ttfts) / len(ttfts), 1) if ttfts else None
    avg_tps = round(sum(tps_list) / len(tps_list), 1) if tps_list else None
    passed_count = sum(1 for r in results if r["passed"])

    return {
        "provider": adapter.id,
        "model": model_id,
        "score_pct": avg_score,
        "passed_count": passed_count,
        "total_tasks": len(tasks),
        "avg_latency_ms": avg_lat,
        "avg_ttft_ms": avg_ttft,
        "avg_tps": avg_tps,
        "infra_error": False,
        "error_kind": None,
        "error_label": None,
        "suite_version": SUITE_VERSION,
        "tasks": results,
    }


async def run_benchmark_suite(
    candidates: list[RankedModel],
    adapters: dict[str, ProviderAdapter],
    sf: sessionmaker[Session],
    *,
    max_models: int = 6,
) -> list[dict[str, Any]]:
    """
    Benchmark up to max_models selected round-robin across distinct (provider, tier) buckets
    (LIVE first). Infra errors never get graded as 0% intelligence or pollute latencies.
    """
    sem = asyncio.Semaphore(3)
    selected = select_cascade_candidates(candidates, max_total=max(1, min(12, max_models)))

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
            row.infra_error = bool(res["infra_error"])
            row.error_kind = res["error_kind"]
            row.suite_version = SUITE_VERSION
            row.details_json = json.dumps(res["tasks"])
            db.commit()
            if res["infra_error"]:
                first_detail = str(res["tasks"][0]["detail"]) if res["tasks"] else str(res["error_kind"] or "")
                record_model_outcome(
                    db,
                    cand.provider,
                    cand.id,
                    success=False,
                    error_message=first_detail,
                )
            else:
                record_model_outcome(
                    db,
                    cand.provider,
                    cand.id,
                    success=True,
                    latency_ms=int(res["avg_latency_ms"]) if res["avg_latency_ms"] is not None else None,
                    ttft_ms=int(res["avg_ttft_ms"]) if res["avg_ttft_ms"] is not None else None,
                    tps=res.get("avg_tps"),
                )
        return res

    raw = await asyncio.gather(*(_one(c) for c in selected))
    out = [r for r in raw if r is not None]
    out.sort(
        key=lambda x: (
            1 if x["infra_error"] else 0,
            -float(x["score_pct"]),
            float(x["avg_latency_ms"] or 99999.0),
        )
    )
    return out


def list_benchmarks(db: Session) -> list[dict[str, Any]]:
    rows = (
        db.query(ModelBenchmark)
        .order_by(
            ModelBenchmark.infra_error.asc(),
            ModelBenchmark.score_pct.desc(),
            ModelBenchmark.avg_latency_ms.asc(),
        )
        .limit(80)
        .all()
    )
    out = []
    for r in rows:
        is_infra = bool(getattr(r, "infra_error", False))
        ek = getattr(r, "error_kind", None)
        raw_det = (r.details_json or "").lower()
        if not is_infra and r.score_pct == 0.0 and any(
            tok in raw_det
            for tok in ("http 429", "rate limit", "http 404", "http 403", "http 402", "http 401")
        ):
            is_infra = True
            ek, _lc, _lcd = classify_error_kind(raw_det)
        out.append(
            {
                "provider": r.provider,
                "model": r.model,
                "score_pct": r.score_pct,
                "passed_count": r.passed_count,
                "total_tasks": r.total_tasks,
                "avg_latency_ms": None if is_infra else r.avg_latency_ms,
                "avg_ttft_ms": None if is_infra else r.avg_ttft_ms,
                "infra_error": is_infra,
                "error_kind": ek,
                "error_label": error_kind_label(ek) if is_infra else None,
                "suite_version": int(getattr(r, "suite_version", 1) or 1),
                "tasks": json.loads(r.details_json or "[]"),
                "updated_at": r.updated_at.isoformat() if r.updated_at else "",
            }
        )
    out.sort(key=lambda x: (1 if x["infra_error"] else 0, -float(x["score_pct"]), float(x["avg_latency_ms"] or 99999.0)))
    return out
