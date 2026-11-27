"""SQLite ledger.

Everything the agent saw, decided and refused is written down. That is what lets
the dashboard answer "why did it not trade at 03:10" instead of showing a line
that goes flat, and what makes a paper result checkable by someone else.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from contextlib import closing
from typing import Any, Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS observations (
    ts REAL, symbol TEXT, block INTEGER, gross_bps REAL, net_bps REAL,
    krw_price REAL, fair_usd REAL, dex_mid_usd REAL, dex_ask_usd REAL,
    usdt_krw REAL, fx_usd_krw REAL, depth_usd REAL
);
CREATE INDEX IF NOT EXISTS idx_obs_ts ON observations(ts);
CREATE TABLE IF NOT EXISTS decisions (
    ts REAL, symbol TEXT, action TEXT, size_usd REAL, confidence REAL,
    net_bps REAL, price_usd REAL, approved INTEGER, reasons TEXT
);
CREATE TABLE IF NOT EXISTS fills (
    ts REAL, symbol TEXT, side TEXT, qty REAL, price_usd REAL, usd REAL,
    gas_usd REAL, fee_usd REAL, realized_usd REAL, mode TEXT
);
CREATE TABLE IF NOT EXISTS events (
    ts REAL, level TEXT, kind TEXT, message TEXT
);
CREATE TABLE IF NOT EXISTS state (
    key TEXT PRIMARY KEY, value TEXT
);
CREATE TABLE IF NOT EXISTS equity (
    ts REAL, equity_usd REAL, cash_usd REAL, position_usd REAL
);
"""


class Store:
    def __init__(self, path: str = "basis.sqlite3"):
        directory = os.path.dirname(os.path.abspath(path))
        if directory:
            os.makedirs(directory, exist_ok=True)
        self.path = path
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with closing(self.db.cursor()) as cur:
            cur.executescript(SCHEMA)
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    # ------------------------------------------------------------------- writes
    def insert_observation(self, row: dict[str, Any]) -> None:
        self.db.execute(
            """INSERT INTO observations (ts, symbol, block, gross_bps, net_bps, krw_price,
               fair_usd, dex_mid_usd, dex_ask_usd, usdt_krw, fx_usd_krw, depth_usd)
               VALUES (:ts, :symbol, :block, :gross_bps, :net_bps, :krw_price, :fair_usd,
               :dex_mid_usd, :dex_ask_usd, :usdt_krw, :fx_usd_krw, :depth_usd)""",
            row,
        )
        self.db.commit()

    def insert_decision(self, row: dict[str, Any]) -> None:
        data = dict(row)
        data["reasons"] = json.dumps(data.get("reasons", []))
        self.db.execute(
            """INSERT INTO decisions (ts, symbol, action, size_usd, confidence, net_bps,
               price_usd, approved, reasons) VALUES (:ts, :symbol, :action, :size_usd,
               :confidence, :net_bps, :price_usd, :approved, :reasons)""",
            data,
        )
        self.db.commit()

    def insert_fill(self, row: dict[str, Any]) -> None:
        self.db.execute(
            """INSERT INTO fills (ts, symbol, side, qty, price_usd, usd, gas_usd, fee_usd,
               realized_usd, mode) VALUES (:ts, :symbol, :side, :qty, :price_usd, :usd,
               :gas_usd, :fee_usd, :realized_usd, :mode)""",
            row,
        )
        self.db.commit()

    def event(self, kind: str, message: str, level: str = "info", ts: float | None = None) -> None:
        self.db.execute("INSERT INTO events (ts, level, kind, message) VALUES (?, ?, ?, ?)",
                        (ts if ts is not None else time.time(), level, kind, message))
        self.db.commit()

    def insert_equity(self, ts: float, equity_usd: float, cash_usd: float, position_usd: float) -> None:
        self.db.execute("INSERT INTO equity (ts, equity_usd, cash_usd, position_usd) VALUES (?, ?, ?, ?)",
                        (ts, equity_usd, cash_usd, position_usd))
        self.db.commit()

    def equity_since(self, since: float, limit: int = 2000) -> list[dict]:
        rows = self.rows("SELECT * FROM equity WHERE ts>=? ORDER BY ts DESC LIMIT ?", (since, limit))
        return list(reversed(rows))

    def set_state(self, key: str, value: Any) -> None:
        self.db.execute("INSERT INTO state (key, value) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (key, json.dumps(value)))
        self.db.commit()

    def get_state(self, key: str, default: Any = None) -> Any:
        row = self.db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    # -------------------------------------------------------------------- reads
    def rows(self, sql: str, params: Iterable[Any] = ()) -> list[dict]:
        return [dict(r) for r in self.db.execute(sql, tuple(params)).fetchall()]

    def recent_decisions(self, limit: int = 40) -> list[dict]:
        out = self.rows("SELECT * FROM decisions ORDER BY ts DESC LIMIT ?", (limit,))
        for row in out:
            row["reasons"] = json.loads(row["reasons"]) if row.get("reasons") else []
        return out

    def recent_fills(self, limit: int = 50) -> list[dict]:
        return self.rows("SELECT * FROM fills ORDER BY ts DESC LIMIT ?", (limit,))

    def observations_since(self, since: float, symbol: str | None = None) -> list[dict]:
        if symbol:
            return self.rows("SELECT * FROM observations WHERE ts>=? AND symbol=? ORDER BY ts",
                             (since, symbol))
        return self.rows("SELECT * FROM observations WHERE ts>=? ORDER BY ts", (since,))

    def fills_since(self, since: float = 0.0) -> list[dict]:
        return self.rows("SELECT * FROM fills WHERE ts>=? ORDER BY ts", (since,))

    def realized_since(self, since: float) -> float:
        row = self.db.execute("SELECT COALESCE(SUM(realized_usd), 0) AS s FROM fills WHERE ts>=?",
                              (since,)).fetchone()
        return float(row["s"] or 0.0)

    def events(self, limit: int = 40) -> list[dict]:
        return self.rows("SELECT * FROM events ORDER BY ts DESC LIMIT ?", (limit,))
