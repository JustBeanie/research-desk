import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import uuid4


class Busy(Exception):
    pass


class Store:
    def __init__(self, path, day_limit, month_limit):
        self.path = path
        self.day_limit = day_limit
        self.month_limit = month_limit

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=3)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    owner TEXT NOT NULL,
                    request_id TEXT NOT NULL,
                    query TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    created TEXT NOT NULL,
                    status TEXT NOT NULL,
                    result TEXT,
                    error TEXT,
                    UNIQUE (owner, request_id)
                );
                CREATE INDEX IF NOT EXISTS jobs_queue ON jobs(status, created);
                CREATE INDEX IF NOT EXISTS jobs_owner_created ON jobs(owner, created);
            """)
            db.execute("""
                UPDATE jobs SET status='interrupted', error='Generation was interrupted. Start another brief to retry.'
                WHERE status='running'
            """)

    def submit(self, owner, request_id, query, provider):
        now = datetime.now(UTC).isoformat()
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT id, query, provider FROM jobs WHERE owner=? AND request_id=?", (owner, request_id),
            ).fetchone()
            if existing:
                if (existing["query"], existing["provider"]) != (query, provider):
                    raise ValueError("That request ID already belongs to a different brief")
                return existing["id"]
            if db.execute("SELECT COUNT(*) FROM jobs WHERE status='queued'").fetchone()[0] >= 20:
                raise Busy("The queue is full. Try again after a brief finishes.")
            counts = db.execute("""
                SELECT COUNT(*), COUNT(CASE WHEN created >= ? THEN 1 END)
                FROM jobs WHERE owner=? AND created >= ?
            """, (now[:10], owner, now[:7])).fetchone()
            if counts[0] >= self.month_limit or counts[1] >= self.day_limit:
                raise Busy("Your brief limit has been reached.")
            job = uuid4().hex
            db.execute("""
                INSERT INTO jobs (id, owner, request_id, query, provider, created, status)
                VALUES (?, ?, ?, ?, ?, ?, 'queued')
            """, (job, owner, request_id, query, provider, now))
            return job

    def claim(self):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM jobs WHERE status='running' LIMIT 1").fetchone():
                return None
            return db.execute("""
                UPDATE jobs SET status='running' WHERE id=(
                    SELECT id FROM jobs WHERE status='queued' ORDER BY created, id LIMIT 1
                ) RETURNING id, query, provider
            """).fetchone()

    def finish(self, job, result=None, error=None):
        with self.connection() as db:
            db.execute("""
                UPDATE jobs SET status=?, result=?, error=? WHERE id=? AND status='running'
            """, ("failed" if error else "complete", json.dumps(result) if result else None, error, job))

    def get(self, owner, job):
        with self.connection() as db:
            row = db.execute(
                "SELECT id, query, provider, created, status, result, error FROM jobs WHERE id=? AND owner=?",
                (job, owner),
            ).fetchone()
        if row is None:
            return None
        brief = dict(row)
        brief["result"] = json.loads(brief["result"]) if brief["result"] else None
        return brief

    def recent(self, owner):
        with self.connection() as db:
            return db.execute("""
                SELECT id, query, status FROM jobs WHERE owner=? ORDER BY created DESC, id LIMIT 20
            """, (owner,)).fetchall()
