import threading
from psycopg_pool import ConnectionPool
from config import DATABASE_URL

STATEMENTS = [
    # paste your existing CREATE TABLE / CREATE INDEX strings here
    """
    CREATE TABLE IF NOT EXISTS tutors (
        tutor_id TEXT PRIMARY KEY,
        username TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        is_active BOOLEAN NOT NULL DEFAULT TRUE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS sessions (
        session_id TEXT PRIMARY KEY,
        token_hash TEXT UNIQUE NOT NULL,
        tutor_id TEXT NOT NULL
        REFERENCES tutors(tutor_id)
        ON DELETE CASCADE,
        created_at TIMESTAMPTZ NOT NULL,
        expires_at TIMESTAMPTZ NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS invitation_codes (
        code_hash TEXT PRIMARY KEY,
        created_at TIMESTAMPTZ NOT NULL,
        expires_at TIMESTAMPTZ NOT NULL,
        used_at TIMESTAMPTZ
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS markschemes (
        id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL
            REFERENCES sessions(session_id)
            ON DELETE CASCADE,
        name TEXT,
        data TEXT NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS marking_statistics (
        statistic_id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL
            REFERENCES sessions(session_id)
            ON DELETE CASCADE,
        filename TEXT,
        total_marks DOUBLE PRECISION,
        possible_marks DOUBLE PRECISION,
        percentage DOUBLE PRECISION,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_sessions_tutor
    ON sessions(tutor_id)
    """,

    """
    CREATE INDEX IF NOT EXISTS idx_markschemes_session
    ON markschemes(session_id)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_statistics_session
    ON marking_statistics(session_id)
    """
]

_pool, _lock = None, threading.Lock()

def get_pool() -> ConnectionPool:
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is missing from Streamlit secrets.")
    global _pool
    with _lock:
        if _pool is None:
            p = ConnectionPool(
                DATABASE_URL, min_size=1, max_size=10, open=True,
                kwargs={"prepare_threshold": None},          # safe with Neon's pooler
                check=ConnectionPool.check_connection,       # survives Neon auto-suspend
            )
            with p.connection() as conn:
                for s in STATEMENTS:
                    conn.execute(s)
            _pool = p
        return _pool

def sql(query, params=()):
    """Use %s placeholders. Commits on success."""
    with get_pool().connection() as conn:
        cur = conn.execute(query, params)
        return cur.fetchall() if cur.description else []