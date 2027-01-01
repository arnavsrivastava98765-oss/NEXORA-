from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import Engine, create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import Settings, get_settings


class Base(DeclarativeBase):
    pass


def build_engine(database_url: str) -> Engine:
    is_sqlite = database_url.startswith("sqlite:")
    connect_args = {"check_same_thread": False, "timeout": 15} if is_sqlite else {}
    engine = create_engine(
        database_url,
        connect_args=connect_args,
        future=True,
        pool_pre_ping=not is_sqlite,
    )
    if is_sqlite:
        @event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_conn, _connection_record):  # type: ignore[no-untyped-def]
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.close()
    return engine


_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


_schema_verified_urls: set[str] = set()


def ensure_owner_columns(engine: Engine) -> None:
    """Idempotently add owner_id columns + indexes once per engine URL per process."""
    cache_key = str(engine.url)
    if cache_key in _schema_verified_urls:
        return
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    targets = ("conversations", "research_runs", "media_jobs")
    with engine.begin() as conn:
        for table in targets:
            if table not in existing_tables:
                continue
            cols = {c["name"] for c in inspector.get_columns(table)}
            if "owner_id" not in cols:
                conn.execute(
                    text(
                        f"ALTER TABLE {table} "
                        "ADD COLUMN owner_id VARCHAR(64) NOT NULL DEFAULT 'local'"
                    )
                )
            conn.execute(
                text(f"CREATE INDEX IF NOT EXISTS ix_{table}_owner_id ON {table} (owner_id)")
            )
        bool_default = "FALSE" if engine.dialect.name == "postgresql" else "0"
        extra_cols = (
            ("messages", "work_trace_json", "TEXT"),
            ("attachments", "image_data_b64", "TEXT"),
            ("model_metrics", "health_state", "VARCHAR(20) NOT NULL DEFAULT 'unverified'"),
            ("model_metrics", "consecutive_failures", "INTEGER NOT NULL DEFAULT 0"),
            ("model_metrics", "cooldown_until", "TIMESTAMP"),
            ("model_metrics", "last_http_status", "INTEGER"),
            ("model_metrics", "last_error_kind", "VARCHAR(40)"),
            ("model_metrics", "ttft_ms_ewma", "FLOAT"),
            ("model_metrics", "tps_ewma", "FLOAT"),
            ("model_metrics", "success_ewma", "FLOAT"),
            ("model_metrics", "last_probed_at", "TIMESTAMP"),
            ("model_benchmarks", "infra_error", f"BOOLEAN NOT NULL DEFAULT {bool_default}"),
            ("model_benchmarks", "error_kind", "VARCHAR(40)"),
            ("model_benchmarks", "suite_version", "INTEGER NOT NULL DEFAULT 2"),
        )
        for tbl, col, col_type in extra_cols:
            if tbl not in existing_tables:
                continue
            cols = {c["name"] for c in inspector.get_columns(tbl)}
            if col not in cols:
                conn.execute(text(f"ALTER TABLE {tbl} ADD COLUMN {col} {col_type}"))
    if (
        ":memory:" not in cache_key
        and cache_key != "sqlite://"
        and all(
            t in existing_tables
            for t in (*targets, "messages", "attachments", "model_metrics", "model_benchmarks")
        )
    ):
        _schema_verified_urls.add(cache_key)


def init_db(settings: Settings | None = None) -> tuple[Engine, sessionmaker[Session]]:
    global _engine, _session_factory
    cfg = settings or get_settings()
    _engine = build_engine(cfg.resolved_database_url)
    _session_factory = sessionmaker(bind=_engine, autoflush=False, autocommit=False, expire_on_commit=False)
    if cfg.is_vercel:
        from app.models import entities  # noqa: F401
        Base.metadata.create_all(bind=_engine)
        ensure_owner_columns(_engine)
    return _engine, _session_factory


def get_session_factory() -> sessionmaker[Session]:
    global _session_factory
    if _session_factory is None:
        init_db()
    assert _session_factory is not None
    return _session_factory


def get_db() -> Generator[Session, None, None]:
    db = get_session_factory()()
    try:
        yield db
    finally:
        db.close()
