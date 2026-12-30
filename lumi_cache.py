"""Bounded, local, per-Git-repository context summary cache shared by worktrees."""
from __future__ import annotations

import hashlib
import os
import sqlite3
import subprocess
import time
from contextlib import closing
from pathlib import Path
from lumi_queue import home

TTL=7*24*3600
MAX_ENTRIES=256
MAX_BYTES=8*1024*1024
MAX_ITEM=128*1024


def namespace(root: Path):
    root=root.resolve()
    if (root/".git").exists():
        try:
            result=subprocess.run(["git","-C",str(root),"rev-parse","--path-format=absolute","--git-common-dir"],
                                  capture_output=True,check=True,timeout=10)
            identity=str(Path(os.fsdecode(result.stdout).strip()).resolve())
        except (OSError,subprocess.SubprocessError):
            identity=str(root)
    else:
        identity=str(root)
    return hashlib.sha256(os.path.normcase(identity).encode()).hexdigest()


class SummaryCache:
    def __init__(self,root):
        directory=home()/"context-cache"
        directory.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.path=directory/(namespace(root)+".sqlite")
        fd=os.open(self.path,os.O_CREAT|os.O_WRONLY,0o600);os.close(fd)
        if os.name!="nt": self.path.chmod(0o600)

    def connect(self):
        db=sqlite3.connect(self.path,timeout=10)
        db.execute("CREATE TABLE IF NOT EXISTS entries(k TEXT PRIMARY KEY,body TEXT NOT NULL,bytes INT NOT NULL,touched REAL NOT NULL)")
        return db

    def get(self,key):
        with closing(self.connect()) as db, db:
            row=db.execute("SELECT body FROM entries WHERE k=? AND touched>?",(key,time.time()-TTL)).fetchone()
            if row:
                db.execute("UPDATE entries SET touched=? WHERE k=?",(time.time(),key))
                return row[0]

    def put(self,key,body):
        size=len(body.encode())
        if size>MAX_ITEM:
            return
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO entries VALUES(?,?,?,?)",(key,body,size,time.time()))
            db.execute("DELETE FROM entries WHERE touched<=?",(time.time()-TTL,))
            db.execute("DELETE FROM entries WHERE k IN (SELECT k FROM entries ORDER BY touched DESC,k LIMIT -1 OFFSET ?)",(MAX_ENTRIES,))
            # Bounded even when many large entries; oldest summaries leave first.
            total=db.execute("SELECT COALESCE(SUM(bytes),0) FROM entries").fetchone()[0]
            if total>MAX_BYTES:
                for k,size in db.execute("SELECT k,bytes FROM entries ORDER BY touched,k").fetchall():
                    db.execute("DELETE FROM entries WHERE k=?",(k,))
                    total-=size
                    if total<=MAX_BYTES: break
