from __future__ import annotations

import json
import math
import re
from collections import Counter
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.logging import redact_string
from app.core.secrets import get_secret
from app.models.entities import MemoryItem

_TOKEN_RE = re.compile(r"[a-z0-9_]{2,32}")
_STOPWORDS = frozenset(
    {
        "the", "and", "for", "that", "this", "with", "from", "have", "what",
        "your", "about", "into", "when", "then", "them", "they", "will", "would",
        "could", "should", "there", "their", "been", "being", "were", "also",
        "just", "like", "know", "make", "need", "help", "please", "tell",
    }
)
_REMEMBER_CUE_RE = re.compile(
    r"^\s*(?:please\s+)?(?:remember(?:\s+that)?|save\s+to\s+memory|don'?t\s+forget(?:\s+that)?|note\s+that)\s+[:,-]?\s*(.{6,400})",
    re.IGNORECASE,
)


def tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN_RE.findall((text or "").lower()) if t not in _STOPWORDS]


def cosine_sim_sparse(a: Counter[str], b: Counter[str]) -> float:
    if not a or not b:
        return 0.0
    common = set(a) & set(b)
    if not common:
        return 0.0
    dot = sum(a[k] * b[k] for k in common)
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def cosine_sim_dense(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def extract_remember_fact(user_text: str) -> str | None:
    """Detect explicit 'Remember that ...' instructions cleanly without guessing."""
    m = _REMEMBER_CUE_RE.match(user_text or "")
    if not m:
        return None
    fact = redact_string(m.group(1).strip().rstrip("."))[:400]
    return fact if len(fact) >= 6 else None


def store_memory(
    db: Session,
    owner_id: str,
    content: str,
    *,
    category: str = "fact",
    source: str = "user",
    tags: list[str] | None = None,
    embedding: list[float] | None = None,
) -> MemoryItem:
    clean = redact_string(content.strip())[:1500]
    if len(clean) < 3:
        raise ValueError("Memory content must be at least 3 characters.")
    # Deduplicate exact case-insensitive matches for this owner
    existing = (
        db.query(MemoryItem)
        .filter(MemoryItem.owner_id == owner_id)
        .all()
    )
    low = clean.lower()
    for row in existing:
        if row.content.strip().lower() == low:
            if embedding and not row.embedding_json:
                row.embedding_json = json.dumps(embedding[:1536])
                db.commit()
                db.refresh(row)
            return row
    item = MemoryItem(
        owner_id=owner_id,
        category=(category or "fact")[:40],
        source=(source or "user")[:40],
        content=clean,
        tags_json=json.dumps([t.strip()[:40] for t in (tags or []) if t.strip()][:8]),
        embedding_json=json.dumps(embedding[:1536]) if embedding else None,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


def search_memories(
    db: Session,
    owner_id: str,
    query: str,
    *,
    query_embedding: list[float] | None = None,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """
    Hybrid owner-isolated retrieval:
    - Uses dense cosine similarity whenever both query & item have embeddings
    - Otherwise falls back cleanly to zero-dependency TF-IDF / token overlap cosine similarity
    """
    rows = (
        db.query(MemoryItem)
        .filter(MemoryItem.owner_id == owner_id)
        .order_by(MemoryItem.updated_at.desc())
        .limit(150)
        .all()
    )
    if not rows:
        return []
    q_tokens = Counter(tokenize(query))
    scored: list[tuple[float, MemoryItem]] = []
    for row in rows:
        score = 0.0
        if query_embedding and row.embedding_json:
            try:
                emb = json.loads(row.embedding_json)
                if isinstance(emb, list) and emb:
                    score = max(score, cosine_sim_dense(query_embedding, emb))
            except (json.JSONDecodeError, TypeError, ValueError):
                pass
        if q_tokens:
            r_tokens = Counter(tokenize(row.content + " " + (row.tags_json or "")))
            score = max(score, cosine_sim_sparse(q_tokens, r_tokens))
        # Always allow high-priority preferences/recent facts even on broad queries
        if row.category == "preference":
            score += 0.12
        if score > 0.05 or not query.strip():
            scored.append((score, row))
    scored.sort(key=lambda pair: (-pair[0], pair[1].updated_at.timestamp() if pair[1].updated_at else 0.0))
    return [
        {
            "id": r.id,
            "category": r.category,
            "source": r.source,
            "content": r.content,
            "tags": json.loads(r.tags_json or "[]"),
            "score": round(s, 3),
            "has_vector": bool(r.embedding_json),
            "updated_at": r.updated_at.isoformat() if r.updated_at else "",
        }
        for s, r in scored[: max(1, min(12, limit))]
    ]


def format_memories_for_prompt(memories: list[dict[str, Any]]) -> str:
    if not memories:
        return ""
    lines = [
        "=== PERSISTENT MEMORY FOR THIS USER (USE NATURALLY; NEVER QUOTE SYSTEM TAGS) ==="
    ]
    for m in memories[:6]:
        lines.append(f"- [{m['category']}] {m['content'][:400]}")
    lines.append("=== END MEMORY ===")
    return "\n".join(lines)


async def fetch_embedding(text: str, settings: Settings) -> list[float] | None:
    """
    Generate a dense embedding vector using any configured cloud provider key
    (OpenAI -> Gemini -> NVIDIA NIM). Fails soft to None so TF-IDF recall always works.
    """
    cleaned = (text or "").strip()[:2000]
    if len(cleaned) < 3:
        return None
    timeout = httpx.Timeout(6.0, connect=3.5)
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            openai_key, _ = get_secret("openai", settings)
            if openai_key:
                r = await client.post(
                    f"{settings.openai_base_url.rstrip('/')}/embeddings",
                    headers={"Authorization": f"Bearer {openai_key}"},
                    json={"model": "text-embedding-3-small", "input": cleaned},
                )
                if r.status_code == 200:
                    vec = ((r.json().get("data") or [{}])[0]).get("embedding")
                    if isinstance(vec, list) and vec:
                        return [float(x) for x in vec[:1536]]

            gemini_key, _ = get_secret("gemini", settings)
            if gemini_key:
                r = await client.post(
                    f"{settings.gemini_base_url.rstrip('/')}/models/text-embedding-004:embedContent",
                    headers={"x-goog-api-key": gemini_key},
                    json={"content": {"parts": [{"text": cleaned}]}},
                )
                if r.status_code == 200:
                    vec = (r.json().get("embedding") or {}).get("values")
                    if isinstance(vec, list) and vec:
                        return [float(x) for x in vec[:1536]]

            nvidia_key, _ = get_secret("nvidia", settings)
            if nvidia_key:
                r = await client.post(
                    f"{settings.nvidia_base_url.rstrip('/')}/embeddings",
                    headers={"Authorization": f"Bearer {nvidia_key}"},
                    json={
                        "model": "nvidia/nv-embedqa-e5-v5",
                        "input": [cleaned],
                        "input_type": "passage",
                    },
                )
                if r.status_code == 200:
                    vec = ((r.json().get("data") or [{}])[0]).get("embedding")
                    if isinstance(vec, list) and vec:
                        return [float(x) for x in vec[:1536]]
    except Exception:
        return None
    return None
