# NEXORA — FRIDAY Edition

[![NEXORA CI](https://github.com/arnavsrivastava98765-oss/NEXORA-/actions/workflows/ci.yml/badge.svg)](https://github.com/arnavsrivastava98765-oss/NEXORA-/actions/workflows/ci.yml)

A cloud-ready, privacy-first **multi-agent AI command center and supervised workspace** created by **Arnav Srivastava (`Arnavvv`)**. One leader AI (**FRIDAY**) commands a ranked pool of connected models and **8 specialist bots** in controlled parallel waves — paired with a real-time **WebGL2/GLSL cinema sculpture**, **Live Artifact Canvas**, **two-way voice**, **vision uploads**, **measured model benchmarking**, **hybrid Memory/RAG**, and **strict security isolation**.

## Architecture

```mermaid
flowchart LR
    U["User Browser (React 19 + WebGL2 + Artifact Canvas)"] -->|HTTPS + HttpOnly Cookie + CSRF| API["FastAPI Backend (Vercel / Local)"]
    API --> AUTH["Guest Cookie / scrypt Accounts + Fernet BYOK ContextVar"]
    API --> TOOLS["Bounded Chat Tools (Memory RAG, Web Search, Workspace, MCP)"]
    API --> ORCH["FRIDAY Orchestrator (Normal / Efficient / Ultra)"]
    ORCH --> BENCH["Measured 4-Task Model Ranker"]
    ORCH --> SQUAD["8 Specialist Bots (Waves of 3 + Brain Packs)"]
    SQUAD --> PROV["9 Provider Adapters (NVIDIA, OpenRouter, Groq, Gemini, OpenAI, Anthropic, Cloudflare, Custom, Ollama)"]
    API --> DB[("PostgreSQL / SQLite (Alembic 0001–0004)")]
    API --> SBX["Fail-Closed Sandbox (E2B / Custom Cloud / Docker)"]
```

## Key Features

- **FRIDAY Multi-Agent Orchestration**
  - **Real `Normal` / `Efficient` / `Ultra` modes** with adaptive difficulty scaling: `Efficient` picks the fastest healthy model for crisp single-pass replies; `Normal` dispatches 2–3 specialists when helpful; `Ultra` pins the strongest deep/large leader and authorizes up to **all 8 specialist roles** in controlled waves of 3 with wall-clock budget guards.
  - **8 Specialist Bots** (`Architect`, `Developer`, `Debugger`, `Researcher`, `Security`, `Tester`, `Designer`, `Documentation`) with editable **Brain Packs** (`Teach` lessons persisted per role).
  - **Optional `View work` timeline:** replies stay clean and direct (no noisy model badges, no facial reaction emotes), with a collapsible **`View work`** pill whenever tools or specialists run.
- **Measured Model Leaderboard**
  - Runs a deterministic 4-task suite (**Strict JSON**, **Logic Trap**, **Python AST**, **Instruction Follow**) across connected models, recording real pass rate, TTFT, and latency directly into the model ranker.
- **Live Artifact Canvas**
  - Slide-over studio panel beside Chat with sandboxed HTML/SVG previews (`sandbox="allow-scripts"`, no `allow-same-origin`), offline zero-dependency Mermaid flowchart rendering, source code view, copy, download, reload, and desktop/mobile preview toggle.
- **Two-Way Live Voice & Vision**
  - Built-in browser speech recognition + personality-tuned speech synthesis (`useFridayVoice`) pulsing the 3D crystal core live — zero downloads or extra keys required.
  - Paperclip, drag-and-drop, and `Ctrl+V` screenshot paste (`PNG`/`JPEG`/`WebP`, ≤ 4 MB, Pillow magic-byte verified), auto-routed to vision-capable models across OpenAI-compatible, Anthropic, and Gemini APIs.
- **Hybrid Persistent Memory & RAG**
  - Owner-isolated memories with `"Remember that..."` auto-capture, CRUD UI in **Settings**, and hybrid **dense vector cosine + TF-IDF** retrieval (auto-generates embeddings via OpenAI, Gemini, or NVIDIA NIM when available; falls back cleanly to TF-IDF).
- **Porcelain & Graphite Studio UI**
  - Full-bleed cyclorama stage with custom raymarched WebGL2/GLSL **FRIDAY sculpture** (softbox crystal reflections, obsidian singularity, velocity-stretched spark streaks, floor caustics, 3 orbiting `Ultra` satellites), DPR caps, tab/visibility pausing, and a rolling 24-frame adaptive FPS eco governor.
  - Lazy-loaded routes + vendor chunk splitting (`403.78 kB` initial JS / `127.85 kB` gzip).
- **Supervised Workspace & Fail-Closed Sandboxes**
  - Local Monaco Editor IDE with SHA-256 stale-edit detection, atomic temp-file writes, revision backups, and explicit single-use approval gates for diffs and commands.
  - Cloud code sandbox adapter (`E2B_API_KEY` full REST lifecycle `create → execute → delete`, or `CLOUD_SANDBOX_URL`) + local hardened Docker sandbox (`--network none`, `--cap-drop ALL`, `--read-only`, zero host shell fallback).
- **Security & Per-Browser Isolation**
  - Random 128-bit `nexora_visitor_id` cookie (`HttpOnly; SameSite=Lax; Secure`) isolates chats, searches, attachments, memories, research, and exports per browser in cloud mode.
  - Optional `scrypt` + HMAC signed accounts and **Fernet AEAD** encrypted per-user BYOK API keys injected via request-scoped `ContextVar` (never mutating `os.environ` or leaking across users).
  - Strict Host, Origin, CSRF, rate-limit, SSRF, DOMPurify, and secret-redaction guards across the API and logger.

## Cloud Deploy (Vercel — Zero Downloads)

Push to `main` to trigger **GitHub Actions CI** and **Vercel** auto-deploy (`vercel.json` pins `frontend` Vite + `backend` FastAPI services).

| Env Variable | Purpose | Required? |
| :--- | :--- | :--- |
| `NVIDIA_API_KEY` | Free 1-key multi-model hub (`build.nvidia.com`, no card) — unlocks chat, vision, benchmarks & embeddings | Recommended |
| `POSTGRES_URL` / `DATABASE_URL` | Attach free Neon/Supabase Postgres in Vercel Storage for permanent cloud chats, memory & accounts | Recommended |
| `NEXORA_KEY_SECRET` | 16–32+ random chars enabling signed cross-device sessions & encrypted Fernet BYOK vault | Optional |
| `BRAVE_SEARCH_API_KEY` or `SEARXNG_BASE_URL` | Turns on SSRF-hardened live web search in Chat & Research | Optional |
| `E2B_API_KEY` *(or `CLOUD_SANDBOX_URL` + `CLOUD_SANDBOX_API_KEY`)* | Enables isolated cloud Python/JS code execution | Optional |
| `GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `CLOUDFLARE_API_TOKEN` | Additional connected providers | Optional |

## Local Development (Optional)

```powershell
# Backend (Python 3.13 via uv)
cd backend
uv venv --python 3.13 .venv
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
.venv\Scripts\alembic.exe upgrade head
.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000

# Frontend (React 19 + Vite)
cd frontend
npm install
npm run dev
```

Or run `.\start-nexora.ps1`. Mutable local SQLite files and backups default to `%LOCALAPPDATA%\Nexora` (outside OneDrive sync). See [`.env.example`](./.env.example) for all options.

## Verification & Honest Limits

GitHub Actions CI ([`.github/workflows/ci.yml`](./.github/workflows/ci.yml)) runs `ruff`, `alembic upgrade head`, `pytest`, `tsc --noEmit`, `vitest`, and `vite build` on every push to `main`.

- **Honest boundaries:** Media image/video generation execution remains intentionally disabled until wired; live web search and cloud code execution stay fail-closed until their optional env vars are set; local Workspace disk browsing is disabled on Vercel serverless.

See [SECURITY.md](./SECURITY.md) for the threat model and [IMPLEMENTATION_STATUS.md](./IMPLEMENTATION_STATUS.md) for detailed status.
