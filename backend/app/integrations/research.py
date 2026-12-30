from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from io import BytesIO
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from fpdf import FPDF

from app.core.config import Settings
from app.core.logging import redact_string
from app.core.secrets import get_secret
from app.core.security import (
    SecurityError,
    is_ip_blocked,
    validate_public_research_url,
    validate_remote_provider_url,
)

logger = logging.getLogger(__name__)

ALLOWED_CONTENT_TYPES = ("text/html", "text/plain", "application/xhtml+xml")
MAX_REDIRECTS = 3


@dataclass
class SourceRecord:
    url: str
    title: str
    excerpt: str
    fetched_status: str  # fetched | snippet_only | blocked | error
    retrieved_at: str


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


async def fetch_public_page_safe(url: str, settings: Settings) -> tuple[str, str, str]:
    """
    SSRF-hardened fetcher:
    - Runs DNS validation off the event loop per hop & blocks non-public/CGNAT/IPv4-mapped IPs
    - Disables automatic redirects (max 3 hops) and blocks HTTPS -> HTTP downgrades
    - Verifies actual connected socket peer IP (defends against DNS-rebinding TOCTOU)
    - Enforces content-type allowlist, byte cap, and strict timeout
    """
    current_url = url
    prev_scheme = ""
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(settings.nexora_research_timeout_seconds, connect=8.0),
        follow_redirects=False,
        headers={"User-Agent": "NEXORA-FRIDAY-Research/0.1 (local assistant)"},
    ) as client:
        for _hop in range(MAX_REDIRECTS + 1):
            validated_url, verified_ips = await asyncio.to_thread(validate_public_research_url, current_url)
            cur_scheme = urlparse(validated_url).scheme.lower()
            if prev_scheme == "https" and cur_scheme == "http":
                raise SecurityError("Blocked insecure HTTPS-to-HTTP redirect downgrade.")
            prev_scheme = cur_scheme
            async with client.stream("GET", validated_url) as resp:
                # Re-verify actual connected peer IP if exposed by network stream
                net_stream = resp.extensions.get("network_stream")
                if net_stream is not None:
                    try:
                        peer = net_stream.get_extra_info("peername")
                        if peer and isinstance(peer[0], str):
                            if is_ip_blocked(peer[0]) or (verified_ips and peer[0] not in verified_ips):
                                raise SecurityError(f"Blocked peer IP mismatch/rebinding: {peer[0]}")
                    except SecurityError:
                        raise
                    except Exception as exc:
                        logger.debug("Peer IP inspection unavailable on stream: %s", exc)
                if 300 <= resp.status_code < 400:
                    loc = resp.headers.get("location")
                    if not loc:
                        raise SecurityError("Redirect response missing Location header.")
                    current_url = urljoin(validated_url, loc)
                    continue
                if resp.status_code >= 400:
                    raise RuntimeError(f"Source returned HTTP {resp.status_code}.")
                ctype = (resp.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
                if ctype and not any(ctype.startswith(a) for a in ALLOWED_CONTENT_TYPES):
                    raise SecurityError(f"Blocked unsupported content type: {ctype}")
                chunks: list[bytes] = []
                total = 0
                async for part in resp.aiter_bytes():
                    total += len(part)
                    if total > settings.nexora_research_max_bytes:
                        chunks.append(part[: max(0, settings.nexora_research_max_bytes - (total - len(part)))])
                        break
                    chunks.append(part)
                html = b"".join(chunks).decode("utf-8", errors="replace")
                soup = BeautifulSoup(html, "html.parser")
                for tag in soup(["script", "style", "noscript", "svg"]):
                    tag.decompose()
                title = (soup.title.string.strip() if soup.title and soup.title.string else validated_url)[:300]
                text = " ".join(soup.get_text(" ", strip=True).split())
                return validated_url, title, text[:1200]
    raise SecurityError("Too many redirects while fetching research source.")


async def run_web_research(query: str, settings: Settings) -> tuple[str, list[SourceRecord], str | None]:
    """
    Search via explicitly configured SearXNG or Brave Search API.
    If neither is configured, returns ('unconfigured', [], helpful message) — never invents sources.
    """
    cleaned = query.strip()
    if not cleaned:
        raise ValueError("Research query cannot be empty.")

    searxng_raw = settings.searxng_base_url.strip().rstrip("/")
    brave_key, _ = get_secret("brave_search", settings)

    raw_results: list[dict[str, str]] = []
    provider = "unconfigured"

    if searxng_raw:
        provider = "searxng"
        try:
            searxng = validate_remote_provider_url(searxng_raw, allow_loopback_http=True)
            async with httpx.AsyncClient(timeout=settings.nexora_research_timeout_seconds, follow_redirects=False) as client:
                resp = await client.get(f"{searxng}/search", params={"q": cleaned, "format": "json"})
            if 300 <= resp.status_code < 400:
                return provider, [], "SearXNG returned an unexpected redirect; blocked for safety."
            if resp.status_code >= 400:
                return provider, [], f"SearXNG returned HTTP {resp.status_code}."
            data = resp.json()
        except (SecurityError, httpx.HTTPError, ValueError) as exc:
            return provider, [], redact_string(f"SearXNG error: {exc}")[:260]
        for item in (data.get("results") or [])[:6]:
            if item.get("url"):
                raw_results.append(
                    {
                        "url": str(item["url"]),
                        "title": str(item.get("title") or item["url"])[:300],
                        "snippet": str(item.get("content") or "")[:600],
                    }
                )
    elif brave_key:
        provider = "brave"
        try:
            async with httpx.AsyncClient(timeout=settings.nexora_research_timeout_seconds, follow_redirects=False) as client:
                resp = await client.get(
                    "https://api.search.brave.com/res/v1/web/search",
                    params={"q": cleaned, "count": 6},
                    headers={"X-Subscription-Token": brave_key, "Accept": "application/json"},
                )
            if 300 <= resp.status_code < 400:
                return provider, [], "Brave Search returned an unexpected redirect; blocked for safety."
            if resp.status_code >= 400:
                return provider, [], f"Brave Search returned HTTP {resp.status_code}."
            data = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            return provider, [], redact_string(f"Brave Search error: {exc}")[:260]
        for item in ((data.get("web") or {}).get("results") or [])[:6]:
            if item.get("url"):
                raw_results.append(
                    {
                        "url": str(item["url"]),
                        "title": str(item.get("title") or item["url"])[:300],
                        "snippet": str(item.get("description") or "")[:600],
                    }
                )
    else:
        return (
            "unconfigured",
            [],
            "Web research is not configured. Set SEARXNG_BASE_URL or BRAVE_SEARCH_API_KEY in .env (or OS Credential Manager). No sources were fabricated.",
        )

    sources: list[SourceRecord] = []
    for item in raw_results:
        url = item["url"]
        try:
            final_url, title, excerpt = await fetch_public_page_safe(url, settings)
            sources.append(
                SourceRecord(
                    url=final_url,
                    title=title or item["title"],
                    excerpt=excerpt or item["snippet"],
                    fetched_status="fetched",
                    retrieved_at=_now_iso(),
                )
            )
        except SecurityError as exc:
            sources.append(
                SourceRecord(
                    url=url,
                    title=item["title"],
                    excerpt=f"Blocked by SSRF policy: {exc}",
                    fetched_status="blocked",
                    retrieved_at=_now_iso(),
                )
            )
        except Exception:
            sources.append(
                SourceRecord(
                    url=url,
                    title=item["title"],
                    excerpt=item["snippet"],
                    fetched_status="snippet_only",
                    retrieved_at=_now_iso(),
                )
            )
    return provider, sources, None


def validate_citations_against_sources(cited_urls: list[str], sources: list[SourceRecord]) -> dict[str, list[str]]:
    """Reject any URL not present in actual retrieved source records (anti-hallucination guard)."""
    known = {s.url for s in sources}
    valid = [u for u in cited_urls if u in known]
    rejected = [u for u in cited_urls if u not in known]
    return {"valid": valid, "rejected": rejected}


def export_research_markdown(query: str, provider: str, summary: str, sources: list[dict[str, Any]]) -> str:
    lines = [
        f"# Research Report: {query}",
        "",
        f"- **Provider:** `{provider}`",
        f"- **Retrieved Sources:** {len(sources)}",
        "",
        "## Model Summary / Interpretation",
        summary or "_No model synthesis generated._",
        "",
        "## Retrieved Source Evidence",
    ]
    if not sources:
        lines.append("_No sources were retrieved._")
    for idx, s in enumerate(sources, start=1):
        lines.extend(
            [
                f"### [{idx}] {s.get('title', 'Untitled')}",
                f"- **URL:** {s.get('url', '')}",
                f"- **Status:** `{s.get('fetched_status', 'unknown')}`",
                f"- **Retrieved:** `{s.get('retrieved_at', '')}`",
                f"> {s.get('excerpt', '')}",
                "",
            ]
        )
    return "\n".join(lines)


def export_research_pdf(query: str, provider: str, summary: str, sources: list[dict[str, Any]]) -> bytes:
    """Pure-Python PDF export via fpdf2 (works cleanly on Windows without GTK/Pango)."""
    def latin_safe(s: str) -> str:
        return s.encode("latin-1", errors="replace").decode("latin-1")

    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 15)
    pdf.multi_cell(0, 8, latin_safe(f"NEXORA Research: {query}"))
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 6, latin_safe(f"Provider: {provider} | Sources: {len(sources)}"), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(0, 7, "Summary", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    pdf.multi_cell(0, 5.5, latin_safe(summary or "No summary generated."))
    pdf.ln(4)
    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(0, 7, "Retrieved Sources", new_x="LMARGIN", new_y="NEXT")
    for idx, s in enumerate(sources, start=1):
        pdf.set_font("Helvetica", "B", 10)
        pdf.multi_cell(0, 5.5, latin_safe(f"[{idx}] {s.get('title', 'Untitled')}"))
        pdf.set_font("Helvetica", "", 9)
        pdf.multi_cell(0, 4.5, latin_safe(str(s.get("url", ""))))
        pdf.multi_cell(0, 4.5, latin_safe(f"[{s.get('fetched_status', '')}] {s.get('excerpt', '')[:450]}"))
        pdf.ln(2)
    buf = BytesIO()
    pdf.output(buf)
    return buf.getvalue()
