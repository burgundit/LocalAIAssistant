"""Durable SQLite queue and conservative, transactional cloud token ledger."""
from __future__ import annotations

import base64
import hashlib
import os
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

MAX_ENVELOPE = 512_000
MAX_JOBS = 10_000


def home() -> Path:
    path = Path(os.environ.get("LUMI_HOME", str(Path.home() / ".lumi"))).expanduser().resolve()
    if any((parent/".git").exists() or (parent/".git").is_symlink() for parent in (path,*path.parents)):
        raise ValueError("LUMI_HOME must be outside Git worktrees")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name != "nt":
        path.chmod(0o700)
    return path


def valid_id(value):
    if not isinstance(value, str) or str(uuid.UUID(value)) != value:
        raise ValueError("Invalid job id")
    return value


def envelope(value):
    if not isinstance(value, str) or not value or len(value) > MAX_ENVELOPE:
        raise ValueError("Invalid envelope size")
    try:
        raw=base64.b64decode(value,altchars=b"-_",validate=True)
    except (ValueError,TypeError) as error:
        raise ValueError("Invalid envelope encoding") from error
    if len(raw)<28:
        raise ValueError("Invalid envelope length")
    return value


class Storage:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Create with restrictive permissions before sqlite opens it.
        fd = os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600)
        os.close(fd)
        if os.name != "nt":
            self.path.chmod(0o600)
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
            CREATE TABLE IF NOT EXISTS jobs(
                id TEXT PRIMARY KEY, payload TEXT NOT NULL, digest TEXT NOT NULL,
                state TEXT NOT NULL, created REAL NOT NULL, available REAL NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL,
                lease TEXT, lease_until REAL, result TEXT, error TEXT);
            CREATE INDEX IF NOT EXISTS job_state ON jobs(state,available,created);
            CREATE TABLE IF NOT EXISTS budget(
                period TEXT PRIMARY KEY, cap INTEGER NOT NULL CHECK(cap>=0));
            CREATE TABLE IF NOT EXISTS reservations(
                id TEXT PRIMARY KEY, period TEXT NOT NULL REFERENCES budget(period),
                reserved INTEGER NOT NULL, actual INTEGER, state TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS heartbeat(id INTEGER PRIMARY KEY CHECK(id=1), seen REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS metrics(
                created REAL NOT NULL, mode TEXT NOT NULL, baseline INTEGER,
                delivered INTEGER, input_tokens INTEGER, output_tokens INTEGER,
                cache_hit INTEGER);
            CREATE TABLE IF NOT EXISTS operations(
                created REAL NOT NULL, kind TEXT NOT NULL, status TEXT NOT NULL,
                seconds REAL NOT NULL, items INTEGER NOT NULL);
            """)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            yield db
        finally:
            db.close()

    @contextmanager
    def transaction(self):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
            except BaseException:
                db.rollback()
                raise
            else:
                db.commit()

    def submit(self, job_id, payload, max_attempts=3):
        valid_id(job_id)
        envelope(payload)
        if type(max_attempts) is not int or not 1 <= max_attempts <= 5:
            raise ValueError("Invalid retry count")
        digest = hashlib.sha256(payload.encode()).hexdigest()
        with self.transaction() as db:
            old = db.execute("SELECT digest,state,max_attempts FROM jobs WHERE id=?", (job_id,)).fetchone()
            if old:
                if old["digest"] != digest or old["max_attempts"] != max_attempts:
                    raise ValueError("Job id already used")
                return old["state"]
            if db.execute("SELECT count(*) FROM jobs").fetchone()[0] >= MAX_JOBS:
                raise ValueError("Queue capacity reached; prune terminal jobs")
            now = time.time()
            db.execute("INSERT INTO jobs(id,payload,digest,state,created,available,max_attempts) "
                       "VALUES(?,?,?,'pending',?,?,?)", (job_id,payload,digest,now,now,max_attempts))
            return "pending"

    def health(self):
        with self.connection() as db:
            row=db.execute("SELECT seen FROM heartbeat WHERE id=1").fetchone()
            age=max(0,round(time.time()-row["seen"],1)) if row else None
            return {"worker_recent":age is not None and age<=120,"heartbeat_age_seconds":age}

    def claim(self, lease_seconds=90):
        if type(lease_seconds) is not int or not 15 <= lease_seconds <= 600:
            raise ValueError("Invalid lease")
        now = time.time()
        with self.transaction() as db:
            db.execute("INSERT INTO heartbeat VALUES(1,?) ON CONFLICT(id) DO UPDATE SET seen=excluded.seen",(now,))
            db.execute("UPDATE jobs SET state='failed',error='retry_exhausted',lease=NULL "
                       "WHERE state='running' AND lease_until<=? AND attempts>=max_attempts", (now,))
            db.execute("UPDATE jobs SET state='pending',lease=NULL,available=? "
                       "WHERE state='running' AND lease_until<=? AND attempts<max_attempts", (now,now))
            row = db.execute("SELECT id,payload,attempts FROM jobs WHERE state='pending' "
                             "AND available<=? ORDER BY created,id LIMIT 1", (now,)).fetchone()
            if not row:
                return None
            lease = secrets.token_urlsafe(32)
            db.execute("UPDATE jobs SET state='running',attempts=attempts+1,lease=?,lease_until=? "
                       "WHERE id=?", (lease,now+lease_seconds,row["id"]))
            return {"id":row["id"],"payload":row["payload"],"lease":lease,
                    "attempt":row["attempts"]+1}

    def renew(self, job_id, lease, lease_seconds=90):
        valid_id(job_id)
        if type(lease_seconds) is not int or not 15 <= lease_seconds <= 600:
            raise ValueError("Invalid lease")
        now = time.time()
        with self.transaction() as db:
            db.execute("INSERT INTO heartbeat VALUES(1,?) ON CONFLICT(id) DO UPDATE SET seen=excluded.seen",(now,))
            return db.execute("UPDATE jobs SET lease_until=? WHERE id=? AND state='running' "
                              "AND lease=? AND lease_until>?", (now+lease_seconds,job_id,lease,now)).rowcount == 1

    def finish(self, job_id, lease, *, result=None, retry=False, failed=False):
        valid_id(job_id)
        if result is not None:
            envelope(result)
        if type(retry) is not bool or type(failed) is not bool or (result is not None and retry) or (retry and failed):
            raise ValueError("Invalid finish request")
        now = time.time()
        with self.transaction() as db:
            row = db.execute("SELECT attempts,max_attempts FROM jobs WHERE id=? AND state='running' "
                             "AND lease=? AND lease_until>?", (job_id,lease,now)).fetchone()
            if not row:
                return False
            if result is not None:
                state,error,available = ("failed","job_rejected",now) if failed else ("done",None,now)
            elif retry and row["attempts"] < row["max_attempts"]:
                state,error,available = "pending","retry",now+min(60,2**row["attempts"])
            else:
                state,error,available = "failed","worker_failed",now
            db.execute("UPDATE jobs SET state=?,error=?,available=?,result=?,lease=NULL WHERE id=?",
                       (state,error,available,result,job_id))
            return True

    def status(self, job_id):
        valid_id(job_id)
        with self.connection() as db:
            r = db.execute("SELECT id,state,attempts,result,error FROM jobs WHERE id=?", (job_id,)).fetchone()
            return dict(r) if r else None

    def prune(self, days=30):
        if type(days) is not int or not 1 <= days <= 365:
            raise ValueError("Days must be 1..365")
        with self.transaction() as db:
            return db.execute("DELETE FROM jobs WHERE state IN ('done','failed') AND created<?",
                              (time.time()-days*86400,)).rowcount

    def budget_set(self, period, cap):
        if type(cap) is not int or cap < 0:
            raise ValueError("Invalid budget")
        with self.transaction() as db:
            db.execute("INSERT INTO budget VALUES(?,?) ON CONFLICT(period) DO UPDATE SET cap=excluded.cap",
                       (period,cap))

    def budget_status(self, period):
        with self.connection() as db:
            row = db.execute("SELECT cap FROM budget WHERE period=?", (period,)).fetchone()
            used = db.execute("SELECT COALESCE(SUM(CASE WHEN state='settled' THEN actual ELSE reserved END),0) "
                              "FROM reservations WHERE period=?", (period,)).fetchone()[0]
            cap = row["cap"] if row else 0
            return {"period":period,"cap":cap,"used_or_reserved":used,"remaining":max(0,cap-used)}

    def reserve(self, reservation_id, period, tokens):
        valid_id(reservation_id)
        if type(tokens) is not int or tokens <= 0:
            raise ValueError("Invalid reservation")
        with self.transaction() as db:
            if db.execute("SELECT 1 FROM reservations WHERE id=?", (reservation_id,)).fetchone():
                return False
            row = db.execute("SELECT cap FROM budget WHERE period=?", (period,)).fetchone()
            used = db.execute("SELECT COALESCE(SUM(CASE WHEN state='settled' THEN actual ELSE reserved END),0) "
                              "FROM reservations WHERE period=?", (period,)).fetchone()[0]
            if not row or used+tokens > row["cap"]:
                return False
            db.execute("INSERT INTO reservations VALUES(?,?,?,NULL,'reserved')",
                       (reservation_id,period,tokens))
            return True

    def settle(self, reservation_id, actual):
        valid_id(reservation_id)
        if type(actual) is not int or actual < 0:
            raise ValueError("Invalid actual token usage")
        with self.transaction() as db:
            # If actual exceeds conservative reservation, record the overage and
            # block subsequent calls instead of concealing it.
            return db.execute("UPDATE reservations SET actual=?,state='settled' "
                              "WHERE id=? AND state='reserved'", (actual,reservation_id)).rowcount == 1

    def record(self, mode, baseline=None, delivered=None, input_tokens=None, output_tokens=None, cache_hit=False):
        if mode not in {"local_model","extract_requested","extract_offline",
                        "extract_after_local_error","cloud","local_ask","live_benchmark"}:
            raise ValueError("Unknown metric mode")
        values = (baseline, delivered, input_tokens, output_tokens)
        if any(x is not None and (type(x) is not int or x < 0) for x in values):
            raise ValueError("Invalid metric")
        with self.transaction() as db:
            db.execute("INSERT INTO metrics VALUES(?,?,?,?,?,?,?)",
                       (time.time(),mode,*values,int(cache_hit)))

    def metrics(self):
        with self.connection() as db:
            return [dict(r) for r in db.execute(
                "SELECT mode,count(*) AS runs,sum(baseline) AS baseline,sum(delivered) AS delivered,"
                "sum(input_tokens) AS input_tokens,sum(output_tokens) AS output_tokens,"
                "sum(cache_hit) AS cache_hits FROM metrics GROUP BY mode ORDER BY mode")]

    def record_operation(self,kind,status,seconds,items=0):
        import math
        if kind not in {"test","security","index","locator"} or status not in {"passed","failed","skip","partial","completed"}:
            raise ValueError("Invalid operation type")
        if (type(seconds) not in (int,float) or not math.isfinite(seconds) or seconds<0
                or type(items) is not int or items<0):
            raise ValueError("Invalid operation metric")
        with self.transaction() as db:
            db.execute("INSERT INTO operations VALUES(?,?,?,?,?)",(time.time(),kind,status,seconds,items))
            db.execute("DELETE FROM operations WHERE created<?",(time.time()-90*86400,))

    def operations(self):
        with self.connection() as db:
            return [dict(r) for r in db.execute(
                "SELECT kind,status,count(*) AS runs,round(sum(seconds),3) AS seconds,"
                "sum(items) AS items FROM operations WHERE created>? GROUP BY kind,status ORDER BY kind,status",
                (time.time()-30*86400,))]
