"""Veri katmanı: SQLite veritabanının oluşturulması ve sorgulanması.

Bu katman yalnızca veriyi okur/yazar; iş kuralı içermez.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Iterator

from .config import PROJECT_ROOT

SEED_PATH = PROJECT_ROOT / "data" / "seed.json"

SCHEMA = """
CREATE TABLE IF NOT EXISTS customers (
    customer_id TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    city        TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS products (
    sku        TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    category   TEXT NOT NULL,
    price      REAL NOT NULL,
    stock      INTEGER NOT NULL,
    returnable INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS orders (
    order_id     TEXT PRIMARY KEY,
    customer_id  TEXT NOT NULL REFERENCES customers(customer_id),
    sku          TEXT NOT NULL REFERENCES products(sku),
    quantity     INTEGER NOT NULL,
    status       TEXT NOT NULL,
    ordered_at   TEXT NOT NULL,
    delivered_at TEXT,
    carrier      TEXT,
    tracking_no  TEXT,
    opened       INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS return_requests (
    request_id  TEXT PRIMARY KEY,
    order_id    TEXT NOT NULL UNIQUE REFERENCES orders(order_id),
    customer_id TEXT NOT NULL,
    reason      TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    status      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS support_tickets (
    ticket_id   TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL,
    order_id    TEXT,
    summary     TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
"""


class Database:
    def __init__(self, path: Path | str):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        # Streamlit farklı thread'lerden erişebildiği için check_same_thread=False.
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.executescript(SCHEMA)

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        try:
            yield self._conn
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise

    def query(self, sql: str, params: tuple = ()) -> list[dict]:
        return [dict(row) for row in self._conn.execute(sql, params).fetchall()]

    def query_one(self, sql: str, params: tuple = ()) -> dict | None:
        row = self._conn.execute(sql, params).fetchone()
        return dict(row) if row else None

    def is_empty(self) -> bool:
        return self.query_one("SELECT COUNT(*) AS n FROM customers")["n"] == 0

    def reset(self, seed_path: Path = SEED_PATH, today: date | None = None) -> None:
        """Tüm tabloları boşaltıp örnek veriyi yeniden yükler."""
        today = today or date.today()
        seed = json.loads(Path(seed_path).read_text(encoding="utf-8"))

        def days_ago(n: int | None) -> str | None:
            return None if n is None else (today - timedelta(days=n)).isoformat()

        with self.transaction() as conn:
            for table in ("support_tickets", "return_requests", "orders", "products", "customers"):
                conn.execute(f"DELETE FROM {table}")
            conn.executemany(
                "INSERT INTO customers VALUES (:customer_id, :name, :city)",
                seed["customers"],
            )
            conn.executemany(
                "INSERT INTO products VALUES (:sku, :name, :category, :price, :stock, :returnable)",
                seed["products"],
            )
            conn.executemany(
                "INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        o["order_id"], o["customer_id"], o["sku"], o["quantity"], o["status"],
                        days_ago(o["ordered_days_ago"]), days_ago(o["delivered_days_ago"]),
                        o["carrier"], o["tracking_no"], int(o["opened"]),
                    )
                    for o in seed["orders"]
                ],
            )


def open_database(path: Path | str, reset: bool = False) -> Database:
    db = Database(path)
    if reset or db.is_empty():
        db.reset()
    return db
