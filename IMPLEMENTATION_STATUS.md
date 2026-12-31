# NEXORA — FRIDAY Edition · Implementation Status

Updated with verified observed checks only.

## Environment Probe (2026-12-31)
- Workspace: `C:\Users\arnav\OneDrive\PROJECT NEXORA`
- Backend runtime: Python `3.13.18` via `uv 0.14.0` (locked in `backend/requirements.lock`)
- Frontend runtime: Node `v24.20.0`, npm `11.19.0`, React `19`, Vite `6.4.6`, Tailwind CSS `v4`, Monaco Editor, Three.js WebGL shader core
- Docker: **NOT installed** on this host → sandbox runner implemented cleanly and **fail-closed / unavailable**
- Ollama: **NOT installed** on this host → adapter implemented with fast-fail (`2.5s`, `0` retries); live local Ollama unverified
- Default mutable data dir: `%LOCALAPPDATA%\Nexora` (outside OneDrive sync to avoid SQLite WAL corruption)
- GitHub Models note: retired by GitHub on July 30, 2026 (not added).

## Completed Stages
- [x] **Stage 1:** Repo scaffold, FastAPI core, security boundary (`CORSMiddleware` outermost, `Host` port/userinfo check, `Origin` + `X-Nexora-CSRF` + optional Bearer auth, fail-closed public bind, rate limiting), secret store (`.env` + OS Credential Manager via `keyring`), redacting structured JSON logs (incl. `uvicorn.access`, `nvapi-`, `gsk_`), SQLAlchemy 2.0 + Alembic `0001_initial` & `0002_role_brain_packs`, health & session endpoints.
- [x] **Stage 2:** FRIDAY conversations CRUD/search/delete/export, unified `Signature (All Traits)` default + 8 selectable personalities + saved user prefs, bounded validated text attachments, SSE streaming with cancel/thinking status/auto-failover (up to 5 ranked candidates in chat, 4 in roles)/honest `unknown` usage & hosted disclosure `409` gate (with `"Always allow"` toggle), **9 hardened provider adapters**: `nvidia` (recommended 1-key multi-model hub with non-chat filtering + `fast_chat` `enable_thinking: False` for tested families), `ollama` (loopback fast-fail), `openrouter` (fixed top-level PKCE `state` + API key), `groq`, `cloudflare` (Account ID validated), `openai`, `anthropic`, `gemini`, `custom_openai` (editable HTTPS Base URL stored non-secret in preferences). Transparent heuristic Auto-Ranker & Role Router with HTTP 404 (`-20`) & `ReadTimeout` (`-15`) demotion.
- [x] **Stage 3:** Workspace root validation (rejects symlinks, NTFS junctions, sensitive dirs, data dir, filesystem root), file tree, safe text search, Monaco Editor tabs, SHA-256 stale-edit detection, atomic temp-file writes, revision history, inert sandboxed HTML preview (`sandbox="allow-scripts"`, no `allow-same-origin`), and 8-step Supervised Coding Agent with atomic single-use approval claiming + pre-validation + rollback on write failure.
- [x] **Stage 4:** Hardened Docker sandbox runner (`os.walk(followlinks=False)`, junction/sensitive pruning, `--pull never`, `--name` cleanup on timeout, `--network none`, `--cap-drop ALL`, `--read-only`, `65534:65534`, single-use consumed approval, config-drift check, zero host fallback), FRIDAY supervisor + 8 distinct role agents with isolated DB sessions per concurrent coroutine, canonical NTFS-safe conflict detection, 429/transient auto-failover across top 4 ranked models, **chat-level deterministic specialist role routing (`select_chat_role`) with Specialist Brain Pack injection**, and **editable Specialist Brain Packs** (`custom_instructions`, golden `examples`, persistent `lessons` via `"Teach"` button in Agents UI).
- [x] **Stage 5:** SSRF-hardened web research (off-loop DNS check, CGNAT/NAT64/IPv4-mapped IPv6 blocking, HTTPS-downgrade block, peer-IP re-check, SearXNG/Brave adapters, tied citations, Markdown + `fpdf2` PDF export), honestly gated media jobs (`disabled` / `not_implemented`), manual push-to-talk Web Speech API, read-only hardened Git inspection, GitHub repo lookup validation, Vercel/Netlify status honesty, explicit MCP registry (no auto-launch, secret-in-URL rejection).
- [x] **Stage 6:** Porcelain & Graphite Studio theme (dark `#15171c` navigation rail + warm porcelain `#f4f3ef` / stone-slate main stage, `#ffffff` cards/composer, `#15171c` code islands & primary CTAs, `Bricolage Grotesque` + `Inter` + `JetBrains Mono` for code/commands), movie-accurate molten-gold Three.js **FRIDAY** holographic neural sphere (`Hi, I'm FRIDAY.`, hollow dark center iris, 3,800 clustered golden particles, 54 pulsing neural tendrils, 4 intersecting volumetric meridian bands, continuous slow motion, feathered smoky halo, ambient mini iris everywhere), 6-layer collectible 3D gummy-glass `<JellyOrb />` companions (bright candy OKLCH hues, colored caustic shadows, drifting air bubbles, ear hollows, glass-marble eyes, airbrushed cheeks, unobstructed work props for all 8 specialist bots), origin-aware frosted Model Picker popover (golden-angle color variety, zero hero shift), quiet first-person FRIDAY answers, and full-pool orchestrator (`select_leader_candidates()` + `decompose_task_with_leader()`).
- [x] **Stage 7 (Cloud Deploy):** Deployed on Vercel (`vercel.json` pinning `vite` + `fastapi` services) with GitHub `main` auto-deploy, `POSTGRES_URL`/`DATABASE_URL` → `postgresql+psycopg://` normalization, ephemeral `/tmp/nexora` SQLite fallback, cloud-aware Settings UI, and optional `NEXORA_AUTH_TOKEN` Access Gate.

## Verified Checks (Actual Observed Outcomes)
- `alembic upgrade head` (temp SQLite DB): **exit 0** (`0001_initial` → `0002_role_brain_packs`)
- `ruff check --ignore E501,S104,S105,S106,S108 app tests` (commit `ac39be7`): **exit 0** (`All checks passed!`)
- `pytest -q` (current hue sync): **39 passed, 1 warning** (`2.68s`, incl. `test_orchestrator.py`, `test_nvidia_and_brain_packs.py`, and `test_security_regressions.py`)
- `npm test` (Vitest, current Porcelain & molten-gold FRIDAY build): **2 passed** (`MarkdownView` XSS sanitization + accessible `JellyOrb` & `FridayAvatar`)
- `npm run build` (`tsc -b && vite build`, current build): **exit 0** (`dist/index.html` 2.00 kB, CSS 40.64 kB, JS 1,102.68 kB, `6.34s`)
- **Playwright + headless Chromium visual verification (`2026-12-31`):** Verified `1440×900` Chat Home (`Hi, I'm FRIDAY.` + molten-gold neural sphere), frosted white Model Picker popover (golden-angle candy variety, `heroYBefore === heroYAfter === 440`), `Agents` squad (all 8 geared-up 3D bots, unobstructed glass-marble eyes), cursor-tracking eye parallax, and `390×844` mobile layout (`overflowCount: 0`, full hero + composer + `4×2` jelly shelf above the fold).
- **Live NVIDIA NIM end-to-end checks** (against real user key in Windows Credential Manager; 8 of 16 filtered chat models responded live in `706–2425 ms`):
  - Casual chat (`ROLE=CHAT`, `poolside/laguna-xs-2.1`): `HTTP 200`, `TTFT=1853 ms`, `TOTAL=2194 ms`, `DONE=complete`
  - Security chat (`ROLE=SECURITY`, `nvidia/nemotron-3.5-super-vl-120b-a12b`, `fast_chat=True`): `HTTP 200`, `TTFT=1774 ms`, `TOTAL=3649 ms`, `DONE=complete`
- **Adversarial Security Critic audit (earlier pass):** All 7 blockers and critical majors fixed with 8 targeted regression tests.

## Still Requiring User Credentials / External Services
- Cloud models (zero downloads): add your own free **NVIDIA NIM** key (`build.nvidia.com`, no credit card) in **Settings → NVIDIA NIM → Save & Discover**. Optional backups: **GroqCloud**, **Google Gemini**, **Cloudflare Workers AI**, or **OpenRouter**.
- Local chat (optional): install **Ollama** and pull a model.
- Safe sandboxed execution: install **Docker Desktop (WSL2)** and set `NEXORA_SANDBOX_ENABLED=true`, or run tests in GitHub Actions CI.
- Web research: set `SEARXNG_BASE_URL` or `BRAVE_SEARCH_API_KEY` (Brave requires a card for its monthly free credit).
- Media generation execution (`image`/`video`), GitHub write/PR/push actions, and Vercel/Netlify deployment execution: currently marked `disabled` / `not_configured` / `not_implemented` honestly.
- Optional PostgreSQL: install `.[postgres]` and set `NEXORA_DATABASE_URL`.
