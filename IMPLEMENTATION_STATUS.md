# NEXORA — FRIDAY Edition · Implementation Status

Updated with verified observed checks only (synced with `main` commit `34037b5`, CI passing green).

## Runtime Architecture
- **Frontend:** React 19, TypeScript (strict), Vite `6.4.6`, Tailwind CSS v4, Monaco Editor, Three.js WebGL2/GLSL cinema core, Framer Motion. Lazy-loaded routes + vendor chunk splitting (`403.78 kB` initial JS / `127.85 kB` gzip).
- **Backend:** FastAPI, SQLAlchemy 2.0, Alembic (`0001_initial` → `0002_role_brain_packs` → `0003_owner_isolation` → `0004_ten_upgrades`), httpx, Pillow, cryptography (`Fernet`), `fpdf2`, BeautifulSoup4.
- **Deploy & CI:** Vercel (`vercel.json` pinning `vite` + `fastapi` services) with GitHub `main` auto-deploy + GitHub Actions CI ([`.github/workflows/ci.yml`](./.github/workflows/ci.yml)).

## Completed Stages (All Code Complete)
- [x] **Core Security & Providers:** Security boundary (`CORSMiddleware` outermost, `Host`/`Origin`/`X-Nexora-CSRF`/optional Bearer auth, rate limits, secret redaction), 9 provider adapters (`nvidia`, `openrouter`, `groq`, `cloudflare`, `openai`, `anthropic`, `gemini`, `custom_openai`, `ollama`), per-browser `nexora_visitor_id` cookie isolation.
- [x] **Workspace & Supervised Agents:** Local-only Workspace IDE (Monaco, SHA-256 stale checks, atomic writes, revision backups), 8 specialist roles + editable Brain Packs (`Teach`), approval-gated diffs, hardened fail-closed Docker sandbox runner.
- [x] **FRIDAY 3D Core & Performance (`2a2754f`, `0d6f5bb`):** Full-bleed smoked-slate → porcelain cyclorama, raymarched HDR plasma core, crystal softboxes, velocity streaks, caustics, 3 orbiting `Ultra` satellites, approved mini starburst emblem, 8 gummy-glass companion orbs, `-by Arnavvv` signature, DPR caps (`1.25` / `1.5`), `visibilitychange` + `IntersectionObserver` pause, and 24-frame adaptive FPS eco governor.
- [x] **Personality & Voice Accuracy (`85f37e8`):** All 8 personality modes sharpened with short-reply pacing (`1–3` crisp sentences or tight code/bullets), zero facial reactions/roleplay emotes, recency `ACTIVE VOICE REMINDER`, and `Ultra` mode concise guard.
- [x] **All 10 Platform Upgrades (`1f5fa9e`, `43e25b2`, `34037b5`):**
  1. **GitHub Actions CI** — `ruff`, `alembic upgrade head`, `pytest`, `typecheck`, `vitest`, `vite build` (green on `main`).
  2. **Live Artifact Canvas** — sandboxed HTML/SVG iframe (`sandbox="allow-scripts"`, no `allow-same-origin`), offline Mermaid flowchart renderer, code view, copy, download, reload, desktop/mobile toggle.
  3. **Two-Way Live Voice** — `useFridayVoice` browser TTS synced to FRIDAY core amplitude pulse + auto-speak toggle.
  4. **Optional `View work` Squad Timeline** — structured `squad_event` SSE stream + persisted `work_trace_json`.
  5. **Vision / Screenshot Input** — upload, drag-and-drop, and `Ctrl+V` paste (`PNG`/`JPEG`/`WebP`, ≤ 4 MB, Pillow verified), auto-routed to vision models across OpenAI-compatible, Anthropic, and Gemini.
  6. **Measured Model Benchmark** — 4 deterministic live evals (`Strict JSON`, `Logic Trap`, `Python AST`, `Instruction Follow`) feeding directly into `model_ranker.py`.
  7. **In-Chat Tool Calling** — bounded read-only loop (`memory_recall`, SSRF-safe `web_search` when keyed, local `workspace_list`/`workspace_read`, `mcp_list_tools`).
  8. **Hybrid Persistent Memory & RAG** — owner-isolated CRUD, `"Remember that..."` auto-capture, auto-embeddings (`OpenAI` → `Gemini` → `NVIDIA NIM`) with seamless TF-IDF cosine fallback.
  9. **Cloud Code Sandbox** — fail-closed E2B full REST lifecycle (`create → POST /execute → DELETE`) + custom HTTPS runner (`CLOUD_SANDBOX_URL`), zero host shell fallback.
  10. **Optional Accounts & Encrypted BYOK Vault** — guest flow preserved; optional `scrypt` + HMAC signed session cookies; Fernet AEAD per-user encrypted secrets injected via request-scoped `ContextVar` (`use_request_secrets`) into chat, discovery (cache-bypassed), benchmarks, and embeddings.

## Verified Checks (Actual Observed Outcomes)
- **GitHub Actions CI (`34037b5`):** **GREEN** — Backend (`ruff`, `alembic upgrade head`, `pytest`) + Frontend (`typecheck`, `vitest`, `vite build`).
- **Frontend local checks:** `tsc --noEmit` exit `0`, `vitest run` `2` files / `4` tests passed (incl. `ArtifactCanvas.test.tsx`), `vite build` exit `0` (`403.78 kB` initial JS / `127.85 kB` gzip).
- **Backend local checks:** `ruff check --ignore E501,S104,S105,S106,S108 app tests alembic/versions/0004_ten_upgrades.py` → `All checks passed!`, `py_compile` exit `0`, `PERSONA_CHECK_OK=8/8`, `BENCH_GRADERS_OK=4/4`, `MEMORY_CUE_OK=2/2`, `AUTH_SCRYPT_OK=2/2`, `CTXVAR_OVERRIDE_OK`.
- **Headless Chromium visual checks:** `consoleIssues: 0`, `overflowX: false` (`scrollW: 390`), verified across desktop `1440×900` (`Normal`, `Efficient`, `Ultra`, `Agents`, `Settings`) and mobile `390×844`.

## Optional External Services (User-Supplied Env Vars on Vercel)
- **Permanent cloud persistence:** attach free Neon/Supabase Postgres (`POSTGRES_URL` / `DATABASE_URL`) in Vercel Storage.
- **Cross-device login & BYOK vault:** set `NEXORA_KEY_SECRET` (16–32+ random chars).
- **Live web search:** set `BRAVE_SEARCH_API_KEY` or `SEARXNG_BASE_URL`.
- **Live cloud code runner:** set `E2B_API_KEY` (or `CLOUD_SANDBOX_URL` + `CLOUD_SANDBOX_API_KEY`).
- **Media image/video generation execution:** honestly marked `disabled` / `not_implemented`.
