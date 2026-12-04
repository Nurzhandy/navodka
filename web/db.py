"""База кабинета: SQLite локально и в тестах, Postgres (DATABASE_URL) на Vercel. SQL один и тот же.

Каждое агентство видит только свои строки: все запросы к лидам и поискам фильтруются по agency_id.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

STATUSES = ("new", "contacted", "replied", "call", "won", "lost")

# SQL пишется для SQLite; для Postgres меняются только типы ключей и чисел (см. _pg_schema)
SCHEMA = """
CREATE TABLE IF NOT EXISTS agencies (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    pw_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    agency_id INTEGER NOT NULL REFERENCES agencies(id) ON DELETE CASCADE,
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS searches (
    id INTEGER PRIMARY KEY,
    agency_id INTEGER NOT NULL REFERENCES agencies(id) ON DELETE CASCADE,
    city TEXT NOT NULL,
    niche TEXT NOT NULL,
    place_limit INTEGER NOT NULL,
    status TEXT NOT NULL,            -- queued | places | reviews | done | error
    demo INTEGER NOT NULL DEFAULT 0,
    found INTEGER NOT NULL DEFAULT 0,
    leads INTEGER NOT NULL DEFAULT 0,
    added INTEGER NOT NULL DEFAULT 0,
    duplicates INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    created_at TEXT NOT NULL,
    finished_at TEXT
);
CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY,
    agency_id INTEGER NOT NULL REFERENCES agencies(id) ON DELETE CASCADE,
    plan TEXT NOT NULL,
    amount INTEGER NOT NULL,         -- ₸
    payer TEXT NOT NULL,             -- как отправитель подписан в Kaspi
    status TEXT NOT NULL,            -- pending | approved | rejected
    created_at TEXT NOT NULL,
    decided_at TEXT
);
CREATE TABLE IF NOT EXISTS leads (
    id INTEGER PRIMARY KEY,
    agency_id INTEGER NOT NULL REFERENCES agencies(id) ON DELETE CASCADE,
    search_id INTEGER REFERENCES searches(id) ON DELETE SET NULL,
    place_id TEXT NOT NULL,
    score INTEGER NOT NULL DEFAULT 0,
    name TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT '',
    city TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    whatsapp TEXT NOT NULL DEFAULT '',
    instagram TEXT NOT NULL DEFAULT '',
    site TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    rating REAL,
    reviews INTEGER NOT NULL DEFAULT 0,
    twogis_url TEXT NOT NULL DEFAULT '',
    niche TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'new',
    note TEXT NOT NULL DEFAULT '',
    found_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    base_score INTEGER,
    pain TEXT NOT NULL DEFAULT '',
    pain_quotes TEXT NOT NULL DEFAULT '[]',
    reviews_checked INTEGER,
    unanswered_negative INTEGER NOT NULL DEFAULT 0,
    service TEXT NOT NULL DEFAULT 'site',
    contacted_at TEXT,               -- когда написали первым сообщением
    remind_at TEXT,                  -- когда напомнить дожать (NULL — не напоминать)
    followups INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS leads_by_agency ON leads (agency_id, status);
CREATE INDEX IF NOT EXISTS searches_by_agency ON searches (agency_id, id);
"""

# колонки, добавленные позже: дописываются в уже существующие базы
COLUMNS = (
    ("searches", "places_run", "TEXT"),
    ("searches", "reviews_run", "TEXT"),
    ("searches", "payload", "TEXT"),
    ("searches", "claimed_at", "TEXT"),
    ("searches", "reviews_checked", "INTEGER NOT NULL DEFAULT 0"),
    ("searches", "reviews_failed", "INTEGER NOT NULL DEFAULT 0"),
    ("leads", "base_score", "INTEGER"),
    ("leads", "pain", "TEXT NOT NULL DEFAULT ''"),
    ("leads", "pain_quotes", "TEXT NOT NULL DEFAULT '[]'"),
    ("leads", "reviews_checked", "INTEGER"),
    ("leads", "unanswered_negative", "INTEGER NOT NULL DEFAULT 0"),
    ("searches", "service", "TEXT NOT NULL DEFAULT 'site'"),
    ("leads", "service", "TEXT NOT NULL DEFAULT 'site'"),
    # продажа лиду: рынок ниши поиска, личный отчёт для бизнеса и его просмотры
    ("searches", "market", "TEXT"),
    ("leads", "report_token", "TEXT"),
    ("leads", "report_views", "INTEGER NOT NULL DEFAULT 0"),
    ("leads", "report_seen_at", "TEXT"),
    ("leads", "interest_at", "TEXT"),
    ("agencies", "plan", "TEXT"),
    ("agencies", "subscription_status", "TEXT"),
    ("agencies", "current_period_end", "INTEGER"),
    ("leads", "contacted_at", "TEXT"),
    ("leads", "remind_at", "TEXT"),
    ("leads", "followups", "INTEGER NOT NULL DEFAULT 0"),
)

# одно место — один лид на каждую услугу агентства (сайт и чат-бот для одной клиники — две разные продажи)
UNIQUE_LEAD = "CREATE UNIQUE INDEX IF NOT EXISTS leads_one_per_service ON leads (agency_id, place_id, service)"
REPORT_INDEX = "CREATE UNIQUE INDEX IF NOT EXISTS leads_report_token ON leads (report_token)"
_OLD_UNIQUE = "UNIQUE (agency_id, place_id)"
_LEADS_START = SCHEMA.index("CREATE TABLE IF NOT EXISTS leads")
_LEADS_DDL = SCHEMA[_LEADS_START:SCHEMA.index(");", _LEADS_START) + 2]


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def ago(seconds: float) -> str:
    return (datetime.now(UTC) - timedelta(seconds=seconds)).isoformat(timespec="seconds")


def _pg_schema() -> str:
    return SCHEMA.replace(
        "id INTEGER PRIMARY KEY", "id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY"
    ).replace("REAL", "DOUBLE PRECISION").replace("INTEGER", "BIGINT")


class Conn:
    """Одинаковый интерфейс поверх sqlite3 и psycopg: execute с «?», строки с доступом по имени, tx()."""

    def __init__(self, raw: Any, pg: bool) -> None:
        self.raw, self.pg = raw, pg

    def execute(self, sql: str, params: Sequence[Any] = ()) -> Any:
        if self.pg:
            sql = sql.replace("?", "%s")
        return self.raw.execute(sql, tuple(params))

    @contextmanager
    def tx(self) -> Iterator[Conn]:
        if self.pg:
            with self.raw.transaction():
                yield self
        else:
            with self.raw:
                yield self

    def close(self) -> None:
        self.raw.close()


class Database:
    def __init__(self, url: str | Path) -> None:
        self.url = str(url)
        self.pg = self.url.startswith(("postgres://", "postgresql://"))
        if self.pg:
            import psycopg

            self.integrity_errors: tuple[type[Exception], ...] = (sqlite3.IntegrityError, psycopg.IntegrityError)
        else:
            self.integrity_errors = (sqlite3.IntegrityError,)

    def connect(self) -> Conn:
        if self.pg:
            import psycopg
            from psycopg.rows import dict_row

            # prepare_threshold=None: пулер Supabase в режиме транзакций не держит подготовленные запросы
            raw = psycopg.connect(self.url, autocommit=True, row_factory=dict_row, prepare_threshold=None,
                                  connect_timeout=10)
            return Conn(raw, pg=True)
        # FastAPI открывает зависимость и выполняет обработчик в разных потоках пула;
        # соединение при этом одно на запрос и используется последовательно — это безопасно
        raw = sqlite3.connect(self.url, timeout=15, check_same_thread=False)
        raw.row_factory = sqlite3.Row
        raw.execute("PRAGMA foreign_keys = ON")
        # встроенный lower() в SQLite не знает кириллицу — подменяем питоновским
        raw.create_function("lower", 1, lambda s: s.lower() if isinstance(s, str) else s, deterministic=True)
        return Conn(raw, pg=False)

    @contextmanager
    def session(self) -> Iterator[Conn]:
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()

    def init(self) -> None:
        if not self.pg:
            Path(self.url).parent.mkdir(parents=True, exist_ok=True)
        with self.session() as c:
            if self.pg:
                with c.tx():
                    c.raw.execute(_pg_schema())
                    for table, column, kind in COLUMNS:
                        kind = kind.replace("INTEGER", "BIGINT")
                        c.raw.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {kind}")
                    c.raw.execute("ALTER TABLE leads DROP CONSTRAINT IF EXISTS leads_agency_id_place_id_key")
                    c.raw.execute(UNIQUE_LEAD)
                    c.raw.execute(REPORT_INDEX)
            else:
                c.raw.execute("PRAGMA journal_mode = WAL")
                c.raw.executescript(SCHEMA)
                with c.tx():
                    ddl = c.raw.execute("SELECT sql FROM sqlite_master WHERE name = 'leads'").fetchone()["sql"]
                    if _OLD_UNIQUE in ddl:  # в SQLite ограничение не снять — пересобираем таблицу
                        cols = [r["name"] for r in c.raw.execute("PRAGMA table_info(leads)")]
                        c.raw.execute("ALTER TABLE leads RENAME TO leads_old")
                        c.raw.execute(_LEADS_DDL)
                        names = ", ".join(cols)
                        c.raw.execute(f"INSERT INTO leads ({names}) SELECT {names} FROM leads_old")
                        c.raw.execute("DROP TABLE leads_old")
                        c.raw.execute("CREATE INDEX IF NOT EXISTS leads_by_agency ON leads (agency_id, status)")
                    # после пересборки: новые колонки дописываются уже в новую таблицу
                    for table, column, kind in COLUMNS:
                        have = {r["name"] for r in c.raw.execute(f"PRAGMA table_info({table})")}
                        if column not in have:
                            c.raw.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
                    c.raw.execute(UNIQUE_LEAD)
                    c.raw.execute(REPORT_INDEX)
