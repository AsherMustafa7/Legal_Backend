"""SQLAlchemy engine and session factory."""
from pathlib import Path
from typing import Generator

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import settings


class Base(DeclarativeBase):
    pass


def _ensure_sqlite_dir(url: str) -> None:
    if url.startswith("sqlite:///"):
        db_path = Path(url.replace("sqlite:///", "", 1))
        db_path.parent.mkdir(parents=True, exist_ok=True)


_db_url = settings.normalized_database_url
_ensure_sqlite_dir(_db_url)

connect_args = {"check_same_thread": False} if _db_url.startswith("sqlite") else {}
engine = create_engine(_db_url, connect_args=connect_args, pool_pre_ping=True, future=True)

if _db_url.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA synchronous=NORMAL;")
        cursor.execute("PRAGMA temp_store=MEMORY;")
        cursor.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def _run_sqlite_migrations() -> None:
    """Safely add newer dedup/batch columns & indexes to existing SQLite databases."""
    if not settings.database_url.startswith("sqlite"):
        return
    with engine.begin() as conn:
        cols = {row[1] for row in conn.execute(text("PRAGMA table_info(legal_cases)")).all()}
        migrations = [
            ("file_hash", "ALTER TABLE legal_cases ADD COLUMN file_hash VARCHAR(64)"),
            ("content_fingerprint", "ALTER TABLE legal_cases ADD COLUMN content_fingerprint VARCHAR(64)"),
            ("legal_key", "ALTER TABLE legal_cases ADD COLUMN legal_key VARCHAR(255)"),
            ("batch_id", "ALTER TABLE legal_cases ADD COLUMN batch_id INTEGER"),
        ]
        for col_name, ddl in migrations:
            if col_name not in cols:
                conn.execute(text(ddl))

        index_ddls = [
            "CREATE INDEX IF NOT EXISTS ix_legal_cases_file_hash ON legal_cases (file_hash)",
            "CREATE INDEX IF NOT EXISTS ix_legal_cases_content_fingerprint ON legal_cases (content_fingerprint)",
            "CREATE INDEX IF NOT EXISTS ix_legal_cases_legal_key ON legal_cases (legal_key)",
            "CREATE INDEX IF NOT EXISTS ix_legal_cases_batch_id ON legal_cases (batch_id)",
            "CREATE INDEX IF NOT EXISTS ix_cases_lat_lon ON legal_cases (latitude, longitude)",
        ]
        for idx_ddl in index_ddls:
            conn.execute(text(idx_ddl))


def init_db() -> None:
    from app.db import models  # noqa: F401
    Base.metadata.create_all(bind=engine)
    _run_sqlite_migrations()


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
