"""SQLite audit/ledger store (WAL mode). Local only, no secrets stored."""
from __future__ import annotations

import json
import sqlite3
import threading

from .core import DATA_DIR, now_ms


class Store:
    def __init__(self, path=None) -> None:
        self.path = str(path or (DATA_DIR / "yq.sqlite"))
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, timeout=10)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._init()

    def _init(self) -> None:
        with self._lock:
            c = self._conn
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts_ms INTEGER NOT NULL,
                    kind TEXT NOT NULL,
                    data TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS trades (
                    id TEXT PRIMARY KEY,
                    client_order_id TEXT,
                    symbol TEXT, side TEXT, qty REAL,
                    entry REAL, exit REAL, stop REAL, target REAL,
                    opened_at_ms INTEGER, closed_at_ms INTEGER,
                    pnl REAL, pnl_pct REAL, r_multiple REAL, fees REAL,
                    exit_reason TEXT, strategy TEXT, confidence REAL,
                    equity_after REAL, rationale TEXT
                );
                CREATE TABLE IF NOT EXISTS equity_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts_ms INTEGER NOT NULL,
                    equity REAL, cash REAL, open_positions INTEGER, drawdown_pct REAL
                );
                CREATE TABLE IF NOT EXISTS scans (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts_ms INTEGER NOT NULL,
                    summary TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_log(ts_ms);
                CREATE INDEX IF NOT EXISTS idx_eq_ts ON equity_snapshots(ts_ms);
                """
            )
            c.commit()

    def record_audit(self, kind: str, data: dict) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO audit_log(ts_ms, kind, data) VALUES (?,?,?)",
                (now_ms(), kind, json.dumps(data, default=str)),
            )
            self._conn.commit()

    def upsert_trade(self, t: dict) -> None:
        with self._lock:
            self._conn.execute(
                """INSERT OR REPLACE INTO trades
                (id, client_order_id, symbol, side, qty, entry, exit, stop, target,
                 opened_at_ms, closed_at_ms, pnl, pnl_pct, r_multiple, fees, exit_reason,
                 strategy, confidence, equity_after, rationale)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (t["id"], t.get("client_order_id"), t["symbol"], t["side"], t["qty"], t["entry"], t["exit"],
                 t["stop"], t["target"], t["opened_at_ms"], t["closed_at_ms"], t["pnl"], t["pnl_pct"],
                 t["r_multiple"], t["fees"], t["exit_reason"], t["strategy"], t["confidence"], t["equity_after"],
                 json.dumps(t.get("rationale", []))),
            )
            self._conn.commit()

    def record_equity(self, account: dict) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO equity_snapshots(ts_ms, equity, cash, open_positions, drawdown_pct) VALUES (?,?,?,?,?)",
                (now_ms(), account.get("equity"), account.get("cash_balance"),
                 account.get("open_positions"), account.get("drawdown_pct")),
            )
            self._conn.commit()

    def record_scan(self, summary: dict) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO scans(ts_ms, summary) VALUES (?,?)",
                (now_ms(), json.dumps(summary, default=str)),
            )
            self._conn.commit()

    def recent_audits(self, limit: int = 50, kinds: list[str] | None = None) -> list[dict]:
        with self._lock:
            if kinds:
                q = "SELECT ts_ms, kind, data FROM audit_log WHERE kind IN (%s) ORDER BY id DESC LIMIT ?" % ",".join("?" * len(kinds))
                rows = self._conn.execute(q, (*kinds, limit)).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT ts_ms, kind, data FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
        out = []
        for ts, kind, data in rows:
            try:
                payload = json.loads(data)
            except ValueError:
                payload = {}
            out.append({"ts_ms": ts, "kind": kind, "data": payload})
        return out

    def equity_curve(self, limit: int = 500) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT ts_ms, equity, cash, open_positions, drawdown_pct FROM equity_snapshots ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [{"ts_ms": r[0], "equity": r[1], "cash": r[2], "open_positions": r[3], "drawdown_pct": r[4]}
                for r in reversed(rows)]

    def trade_count(self) -> int:
        with self._lock:
            return int(self._conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0])

    def close(self) -> None:
        with self._lock:
            self._conn.close()
