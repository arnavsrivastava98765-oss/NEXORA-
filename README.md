# NEXORA — FRIDAY Edition

A local-first, privacy-focused AI assistant and supervised development workspace built with **FastAPI + SQLAlchemy + Alembic** on the backend and **React + TypeScript + Vite + Tailwind CSS v4 + Monaco Editor** on the frontend.

## Quick Start (Windows PowerShell)

### 1. Backend (Python 3.13 via `uv`)
```powershell
cd backend
uv venv --python 3.13 .venv
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
.venv\Scripts\alembic.exe upgrade head
.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000
```

### 2. Frontend (React + Vite + Monaco)
```powershell
cd frontend
npm install
npm run dev
```

Or launch both in loopback dev windows via:
```powershell
.\start-nexora.ps1
```

Open **http://127.0.0.1:5173**. By default, mutable SQLite data and file-revision backups live in **`%LOCALAPPDATA%\Nexora`** (outside OneDrive sync to prevent WAL corruption).

## Connecting Models (Zero-Mess Defaults)

1. **NVIDIA NIM (recommended · 1 free key, zero downloads, no credit card):**
   - Get a free key at [build.nvidia.com](https://build.nvidia.com), open **Settings → NVIDIA NIM**, paste the key, and click **Save & Discover**.
   - Stored in **Windows Credential Manager** (never SQLite or browser storage). One key unlocks Llama, DeepSeek, Mistral, Gemma, Qwen, and Nemotron models; non-chat utility models are filtered out automatically, `fast_chat` disables hidden reasoning tokens on interactive chat turns for sub-second–2s replies, and HTTP 404 / `ReadTimeout` models drop to the bottom automatically.
2. **Additional Cloud Providers (optional, zero downloads):**
   - **GroqCloud**, **Google Gemini**, **Cloudflare Workers AI** (10k free Neurons/day, with Account ID), **OpenRouter** (OAuth PKCE or API key), **OpenAI**, **Anthropic**, or any **Custom HTTPS OpenAI-compatible Base URL** configurable right in Settings.
3. **Ollama (optional · 100% local, offline, no keys):**
   - Install Ollama from [ollama.com](https://ollama.com), pull a model (e.g. `ollama pull qwen2.5-coder:7b`), then click **Settings → Ollama → Discover**.

### Smart Role Router, Auto-Failover & Specialist Brain Packs
FRIDAY automatically routes each chat turn to the best specialist bot (`CHAT`, `ARCHITECT`, `DEVELOPER`, `DEBUGGER`, `RESEARCHER`, `SECURITY`, `TESTER`, `DESIGNER`, `DOCUMENTATION`) and #1 live ranked model, injecting that bot's locally saved **Specialist Brain Pack** (`custom_instructions`, golden `examples`, persistent `lessons` via the **Teach** button in **Agents**). Chat streams fail over across up to 5 ranked candidates and supervised role runs fail over across up to 4 on `429`/timeout errors. Ranking uses **only observable signals** (reported metadata, filter mode, real observed success rate/latency, and ID tier suffixes) — never fabricated benchmark scores.

## Safe Command Sandbox (Docker Required)
Command execution is **disabled by default** (`NEXORA_SANDBOX_ENABLED=false`) and **never falls back to host shell execution**. To enable isolated testing/builds:
1. Install Docker Desktop (WSL2).
2. Set `NEXORA_SANDBOX_ENABLED=true` in `.env`.
3. Every command still requires explicit user approval and runs on a **staged read-only copy** with `--network none`, `--cap-drop ALL`, `--security-opt no-new-privileges`, non-root `65534:65534`, PID/CPU/memory/timeout/output limits.

## Optional Integrations & Environment Variables
Copy `.env.example` to `.env` (never commit `.env`). Supported optional settings:
- **Web Research:** `SEARXNG_BASE_URL` or `BRAVE_SEARCH_API_KEY` (SSRF-hardened; exports Markdown & PDF via `fpdf2`).
- **Media Generation:** `OPENAI_API_KEY` (`OPENAI_IMAGE_MODEL`), or `VIDEO_PROVIDER_ENDPOINT` + `VIDEO_PROVIDER_API_KEY`.
- **GitHub / Deploy:** `GITHUB_TOKEN`, `VERCEL_TOKEN`, `NETLIFY_TOKEN` (least-privilege server-side tokens only).
- **MCP Registry:** `NEXORA_MCP_SERVERS_JSON` (explicit descriptors only; never auto-launched).
- **PostgreSQL (optional):** `NEXORA_DATABASE_URL=postgresql+psycopg://user:pass@localhost/nexora` (install `.[postgres]`).

## Running Tests & Checks
```powershell
# Backend
cd backend
.venv\Scripts\pytest.exe -v
.venv\Scripts\ruff.exe check app tests
.venv\Scripts\alembic.exe upgrade head

# Frontend
cd frontend
npm test
npm run build
```

## Backup & Troubleshooting
- **Backup local DB/revisions:** back up `%LOCALAPPDATA%\Nexora\nexora.db` or use **Settings → Export JSON** (exports never contain API secrets).
- **Stale-edit 409 error:** a file changed on disk after opening; reload the file before saving or approving agent edits.
- **Hosted-provider 409 prompt:** expected privacy gate before sending messages, attachments, or workspace files off your PC.
- **Public bind refusal:** intentional fail-closed guard — `NEXORA_HOST=0.0.0.0` requires `NEXORA_ALLOW_PUBLIC_BIND=true` and `NEXORA_AUTH_TOKEN` (≥ 24 chars).

See [SECURITY.md](./SECURITY.md) for the full threat model and known limitations, and [IMPLEMENTATION_STATUS.md](./IMPLEMENTATION_STATUS.md) for verified build status.
