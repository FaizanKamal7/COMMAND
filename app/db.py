import json
import sqlite3
from contextlib import contextmanager

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS products (sku TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, flow TEXT NOT NULL, title TEXT NOT NULL,
  status TEXT NOT NULL, ctx TEXT NOT NULL, steps TEXT NOT NULL,
  created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS outbox (
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER NOT NULL, channel TEXT NOT NULL,
  title TEXT NOT NULL, body TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0,
  created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
"""

# Example records only. Replace them with your real products.
SAMPLES = [
    dict(sku="STRAP-01", name="Engraved leather strap", keywords="strap, leather, armband, leder, riemen",
         material="Leather, stainless steel buckle", description="Leather strap engraved with your own text.",
         price=24.90, min_price=21.00, cost=6.50, stock=20, max_chars=18, max_lines=1,
         production_days=2, shipping_days="2-4", supplier="Example supplier A",
         manufacturer_contact="EXAMPLE: manufacturer name, address, email",
         safety_docs="EXAMPLE: chromium VI test report", approved_claims="personalised", sample=True),
    dict(sku="NECK-01", name="Engraved necklace", keywords="necklace, pendant, kette, halskette",
         material="Stainless steel", description="Pendant necklace engraved with a name or date.",
         price=29.90, min_price=25.00, cost=5.20, stock=15, max_chars=12, max_lines=2,
         production_days=2, shipping_days="2-4", supplier="Example supplier B",
         manufacturer_contact="EXAMPLE: manufacturer name, address, email",
         safety_docs="", approved_claims="personalised", sample=True),
    dict(sku="BRAC-01", name="Engraved bracelet", keywords="bracelet, armreif, armkette",
         material="Stainless steel", description="Bracelet engraved with a short message.",
         price=22.90, min_price=19.00, cost=4.80, stock=12, max_chars=20, max_lines=1,
         production_days=2, shipping_days="2-4", supplier="Example supplier B",
         manufacturer_contact="EXAMPLE: manufacturer name, address, email",
         safety_docs="EXAMPLE: nickel release test report", approved_claims="personalised", sample=True),
]


@contextmanager
def connect():
    con = sqlite3.connect(config.DB_PATH, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        with con:
            yield con
    finally:
        con.close()


def init() -> None:
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with connect() as con:
        con.executescript(SCHEMA)
        if not con.execute("SELECT 1 FROM products LIMIT 1").fetchone():
            con.executemany("INSERT INTO products VALUES (?,?)", [(p["sku"], json.dumps(p)) for p in SAMPLES])
        # A run that was mid-step when the server stopped cannot continue safely.
        con.execute("UPDATE runs SET status='failed' WHERE status='running'")


def products() -> list[dict]:
    with connect() as con:
        return [json.loads(r["data"]) for r in con.execute("SELECT data FROM products ORDER BY sku")]


def product(sku: str) -> dict | None:
    with connect() as con:
        row = con.execute("SELECT data FROM products WHERE sku=?", (sku,)).fetchone()
    return json.loads(row["data"]) if row else None


def save_product(p: dict) -> None:
    with connect() as con:
        con.execute("INSERT INTO products VALUES (?,?) ON CONFLICT(sku) DO UPDATE SET data=excluded.data",
                    (p["sku"], json.dumps(p)))


def take_stock(sku: str) -> int:
    """Remove one unit in a single transaction. Returns what is left."""
    with connect() as con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT data FROM products WHERE sku=?", (sku,)).fetchone()
        p = json.loads(row["data"]) if row else {"stock": 0}
        if p["stock"] < 1:
            raise ValueError("This product went out of stock before the job was created.")
        p["stock"] -= 1
        con.execute("UPDATE products SET data=? WHERE sku=?", (json.dumps(p), sku))
        return p["stock"]


def create_run(flow: str, title: str, ctx: dict, steps: dict) -> int:
    with connect() as con:
        return con.execute("INSERT INTO runs (flow,title,status,ctx,steps) VALUES (?,?,'running',?,?)",
                           (flow, title, json.dumps(ctx), json.dumps(steps))).lastrowid


def get_run(run_id: int) -> dict | None:
    with connect() as con:
        row = con.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
    return _run(row) if row else None


def list_runs(status: str | None = None, limit: int = 30) -> list[dict]:
    sql, args = "SELECT * FROM runs", []
    if status:
        sql, args = sql + " WHERE status=?", [status]
    with connect() as con:
        return [_run(r) for r in con.execute(sql + " ORDER BY id DESC LIMIT ?", (*args, limit))]


def _run(row) -> dict:
    return {**dict(row), "ctx": json.loads(row["ctx"]), "steps": json.loads(row["steps"])}


def update_run(run_id: int, status: str, ctx: dict, steps: dict) -> None:
    with connect() as con:
        con.execute("UPDATE runs SET status=?, ctx=?, steps=? WHERE id=?",
                    (status, json.dumps(ctx), json.dumps(steps), run_id))


def claim_waiting(run_id: int) -> bool:
    """Only one click can resume a waiting run."""
    with connect() as con:
        return con.execute("UPDATE runs SET status='running' WHERE id=? AND status='waiting'", (run_id,)).rowcount == 1


def add_outbox(run_id: int, channel: str, title: str, body: str) -> None:
    with connect() as con:
        con.execute("INSERT INTO outbox (run_id,channel,title,body) VALUES (?,?,?,?)", (run_id, channel, title, body))


def outbox() -> list[dict]:
    with connect() as con:
        return [dict(r) for r in con.execute("SELECT * FROM outbox ORDER BY done, id DESC LIMIT 100")]


def outbox_done(item_id: int, done: bool) -> None:
    with connect() as con:
        con.execute("UPDATE outbox SET done=? WHERE id=?", (int(done), item_id))
