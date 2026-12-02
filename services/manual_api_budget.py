"""Fail closed on the shared manual batch budget; cache hits cost no requests."""
from datetime import datetime, timezone
from pathlib import Path
import os
import sqlite3
import time

STATE=Path(__file__).resolve().parents[1]/'data/manual_request_budget.sqlite'


class ManualBudgetExhausted(BaseException):
    """Must not be swallowed as missing sports data by permissive API adapters."""


def reserve():
    limit=int(os.environ['APUESTAS_MANUAL_REQUEST_LIMIT'])
    while True:
        now=time.time();day=datetime.now(timezone.utc).date().isoformat()
        STATE.parent.mkdir(exist_ok=True)
        with sqlite3.connect(STATE,timeout=30) as db:
            db.execute('CREATE TABLE IF NOT EXISTS requests (day TEXT, at REAL)')
            db.execute('BEGIN IMMEDIATE')
            total=db.execute('SELECT count(*) FROM requests WHERE day=?',(day,)).fetchone()[0]
            if total>=limit:
                raise ManualBudgetExhausted('Presupuesto manual alcanzado; detener, no sustituir datos faltantes')
            if db.execute('SELECT count(*) FROM requests WHERE at>?',(now-60,)).fetchone()[0]<200:
                db.execute('INSERT INTO requests VALUES(?,?)',(day,now))
                return
        time.sleep(1)
