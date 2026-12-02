"""Shared request reservations for automatic jobs, before an HTTP request."""
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import time

STATE = Path(__file__).resolve().parents[1]/'data'/'automatic_protocol.sqlite'


def reserve():
    STATE.parent.mkdir(exist_ok=True)
    while True:
        now = time.time()
        day = datetime.now(timezone.utc).date().isoformat()
        with sqlite3.connect(STATE, timeout=30) as db:
            db.execute('CREATE TABLE IF NOT EXISTS api_requests (day TEXT, at REAL)')
            db.execute('BEGIN IMMEDIATE')
            used = db.execute('SELECT count(*) FROM api_requests WHERE day=?', (day,)).fetchone()[0]
            if used >= 1200:
                raise RuntimeError('Presupuesto automático diario agotado; no continuar consultando')
            recent = db.execute('SELECT count(*) FROM api_requests WHERE at>?', (now-60,)).fetchone()[0]
            if recent < 20:
                db.execute('INSERT INTO api_requests VALUES(?,?)', (day, now))
                return
        time.sleep(3)
