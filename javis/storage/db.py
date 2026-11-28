"""SQLite 저장소. 계좌·주문·봇·체결·평가금액·로그를 보관한다."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS accounts (
    broker TEXT PRIMARY KEY,
    cash REAL NOT NULL,
    initial_cash REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS positions (
    broker TEXT NOT NULL,
    symbol TEXT NOT NULL,
    qty REAL NOT NULL,
    avg_price REAL NOT NULL,
    PRIMARY KEY (broker, symbol)
);
CREATE TABLE IF NOT EXISTS orders (
    id TEXT PRIMARY KEY,
    broker TEXT NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    type TEXT NOT NULL,
    qty REAL NOT NULL,
    price REAL,
    status TEXT NOT NULL,
    filled_qty REAL NOT NULL DEFAULT 0,
    avg_fill_price REAL,
    fee REAL NOT NULL DEFAULT 0,
    tax REAL NOT NULL DEFAULT 0,
    created_ts INTEGER NOT NULL,
    updated_ts INTEGER NOT NULL,
    bot_id TEXT,
    reason TEXT,
    message TEXT,
    last_idx INTEGER
);
CREATE INDEX IF NOT EXISTS idx_orders_status ON orders (broker, status);
CREATE INDEX IF NOT EXISTS idx_orders_created ON orders (created_ts);
CREATE TABLE IF NOT EXISTS bots (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    broker TEXT NOT NULL,
    strategy_id TEXT NOT NULL,
    strategy_json TEXT NOT NULL,
    params_json TEXT NOT NULL,
    symbols_json TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    capital REAL NOT NULL,
    cash REAL NOT NULL,
    realized_pnl REAL NOT NULL DEFAULT 0,
    fees REAL NOT NULL DEFAULT 0,
    n_trades INTEGER NOT NULL DEFAULT 0,
    n_wins INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    created_ts INTEGER NOT NULL,
    started_ts INTEGER,
    last_eval_ts INTEGER,
    state_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS bot_positions (
    bot_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    qty REAL NOT NULL,
    cost REAL NOT NULL,
    entry_price REAL NOT NULL,
    entry_ts INTEGER NOT NULL,
    highest REAL NOT NULL,
    stop_price REAL NOT NULL DEFAULT 0,
    take_price REAL NOT NULL DEFAULT 0,
    bars_held INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (bot_id, symbol)
);
CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts INTEGER NOT NULL,
    broker TEXT NOT NULL,
    bot_id TEXT,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    qty REAL NOT NULL,
    price REAL NOT NULL,
    amount REAL NOT NULL,
    fee REAL NOT NULL DEFAULT 0,
    tax REAL NOT NULL DEFAULT 0,
    pnl REAL,
    pnl_pct REAL,
    reason TEXT,
    order_id TEXT,
    detail_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_trades_ts ON trades (ts);
CREATE INDEX IF NOT EXISTS idx_trades_bot ON trades (bot_id, ts);
CREATE TABLE IF NOT EXISTS equity (
    ts INTEGER NOT NULL,
    scope TEXT NOT NULL,
    value REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_equity_scope ON equity (scope, ts);
CREATE TABLE IF NOT EXISTS logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts INTEGER NOT NULL,
    real_ts INTEGER NOT NULL,
    level TEXT NOT NULL,
    source TEXT NOT NULL,
    message TEXT NOT NULL,
    data_json TEXT
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    created REAL NOT NULL,
    updated REAL NOT NULL,
    progress REAL NOT NULL DEFAULT 0,
    message TEXT,
    request_json TEXT,
    result_json TEXT,
    error TEXT
);
"""

# 가상 계좌 초기화 때 비우는 거래 관련 테이블
TRADING_TABLES = ("accounts", "positions", "orders", "bots", "bot_positions", "trades", "equity", "logs")


class Database:
    def __init__(self, path: Path | str):
        self.path = str(path)
        self._lock = threading.RLock()
        self._tx_depth = 0
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            if self.path != ":memory:":
                self._conn.execute("PRAGMA journal_mode=WAL")
                self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.executescript(SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # --- 기본 연산 ---------------------------------------------------------
    def execute(self, sql: str, params: tuple | list = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, params)

    def query(self, sql: str, params: tuple | list = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    def one(self, sql: str, params: tuple | list = ()) -> dict | None:
        with self._lock:
            row = self._conn.execute(sql, params).fetchone()
            return dict(row) if row is not None else None

    def transaction(self):
        return _Transaction(self)

    # --- key-value ---------------------------------------------------------
    def kv_get(self, key: str, default=None):
        row = self.one("SELECT value FROM kv WHERE key = ?", (key,))
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except json.JSONDecodeError:
            return default

    def kv_set(self, key: str, value) -> None:
        self.execute(
            "INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value, ensure_ascii=False)),
        )

    # --- 로그 --------------------------------------------------------------
    def log(self, ts: int, level: str, source: str, message: str, data: dict | None = None) -> dict:
        row = {
            "ts": int(ts), "real_ts": int(time.time()), "level": level, "source": source,
            "message": message, "data": data,
        }
        cur = self.execute(
            "INSERT INTO logs (ts, real_ts, level, source, message, data_json) VALUES (?, ?, ?, ?, ?, ?)",
            (row["ts"], row["real_ts"], level, source, message,
             json.dumps(data, ensure_ascii=False) if data is not None else None),
        )
        row["id"] = cur.lastrowid
        if row["id"] and row["id"] % 500 == 0:
            self.execute("DELETE FROM logs WHERE id <= ?", (row["id"] - 5000,))
        return row

    def reset_trading(self) -> None:
        with self.transaction():
            for table in TRADING_TABLES:
                self.execute(f"DELETE FROM {table}")
            self.execute("DELETE FROM kv WHERE key LIKE 'engine.%' OR key LIKE 'clock.%' OR key LIKE 'risk.state%'")


class _Transaction:
    def __init__(self, db: Database):
        self.db = db

    def __enter__(self):
        self.db._lock.acquire()
        if self.db._tx_depth == 0:
            self.db._conn.execute("BEGIN")
        self.db._tx_depth += 1
        return self.db

    def __exit__(self, exc_type, exc, tb):
        try:
            self.db._tx_depth -= 1
            if self.db._tx_depth == 0:
                self.db._conn.execute("ROLLBACK" if exc_type else "COMMIT")
        finally:
            self.db._lock.release()
        return False
