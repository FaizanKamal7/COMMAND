"""Storage. Every workspace has its own database file, so workspaces cannot see each other's data."""
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS products (sku TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, bot TEXT NOT NULL, title TEXT NOT NULL, parent INTEGER,
  status TEXT NOT NULL, ctx TEXT NOT NULL, steps TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS outbox (
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER NOT NULL, bot TEXT NOT NULL, channel TEXT NOT NULL,
  title TEXT NOT NULL, body TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS usage (
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER NOT NULL, bot TEXT NOT NULL, model TEXT NOT NULL,
  tokens_in INTEGER NOT NULL, tokens_out INTEGER NOT NULL, cost REAL NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS settings (bot TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS profile (id INTEGER PRIMARY KEY CHECK (id=1), data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS custom_bots (id TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS media (
  file TEXT PRIMARY KEY, run_id INTEGER NOT NULL, bot TEXT NOT NULL, kind TEXT NOT NULL, prompt TEXT NOT NULL DEFAULT '',
  cost REAL NOT NULL DEFAULT 0, rating INTEGER NOT NULL DEFAULT 0, note TEXT NOT NULL DEFAULT '',
  created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS lessons (
  id INTEGER PRIMARY KEY AUTOINCREMENT, area TEXT NOT NULL, text TEXT NOT NULL, source TEXT NOT NULL DEFAULT '',
  created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
"""
AREAS = ("story", "picture", "video")

# Each entry is one schema version, applied once, in order, inside one transaction. Never edit an entry that has
# shipped; add a new one. PRAGMA user_version remembers how far a database file is.
MIGRATIONS = [
    [  # 1: video styles, experiments, cast library, cost ledger by call type
        "ALTER TABLE usage ADD COLUMN kind TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE usage ADD COLUMN style TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE usage ADD COLUMN scene TEXT NOT NULL DEFAULT ''",
        "UPDATE usage SET style='single_take' WHERE bot='videos'",
        "ALTER TABLE media ADD COLUMN style TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE media ADD COLUMN scene_role TEXT NOT NULL DEFAULT ''",
        "UPDATE media SET style='single_take' WHERE bot='videos'",
        "ALTER TABLE lessons ADD COLUMN style TEXT NOT NULL DEFAULT 'single_take'",
        "ALTER TABLE lessons ADD COLUMN role TEXT NOT NULL DEFAULT ''",
        """CREATE TABLE videos (
             run_id INTEGER PRIMARY KEY, style TEXT NOT NULL, angle TEXT NOT NULL DEFAULT '', hook_type TEXT NOT NULL DEFAULT '',
             engraving_tone TEXT NOT NULL DEFAULT '', occasion TEXT NOT NULL DEFAULT '', cast_id TEXT NOT NULL DEFAULT '',
             product_id TEXT NOT NULL DEFAULT '', cost_mode TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '',
             engraving TEXT NOT NULL DEFAULT '', hook_text TEXT NOT NULL DEFAULT '', chosen_by TEXT NOT NULL DEFAULT '',
             posted_at TEXT, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""",
        """CREATE TABLE video_stats (
             run_id INTEGER PRIMARY KEY, views INTEGER NOT NULL, avg_watch_pct REAL NOT NULL, likes INTEGER NOT NULL,
             comments INTEGER NOT NULL, shares INTEGER NOT NULL, saves INTEGER NOT NULL,
             entered TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""",
        """CREATE TABLE casts (
             id TEXT PRIMARY KEY, data TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""",
    ],
    [  # 2: clips from different video services: jobs that survive a restart, real or estimated cost, comparisons
        "ALTER TABLE usage ADD COLUMN estimated INTEGER NOT NULL DEFAULT 0",
        """CREATE TABLE video_jobs (
             key TEXT PRIMARY KEY, run_id INTEGER NOT NULL, scene TEXT NOT NULL, model TEXT NOT NULL, asked TEXT NOT NULL,
             ref TEXT NOT NULL DEFAULT '', estimate REAL NOT NULL, booked INTEGER NOT NULL DEFAULT 0,
             status TEXT NOT NULL DEFAULT 'open', created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""",
        "CREATE TABLE comparisons (id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)",
    ],
    [  # 3: styles with several story templates (ugc_story)
        "ALTER TABLE videos ADD COLUMN template TEXT NOT NULL DEFAULT ''",
    ],
]
VARIANT_KEYS = ("template", "angle", "hook_type", "engraving_tone", "occasion", "cast_id", "product_id")
STATS_KEYS = ("views", "avg_watch_pct", "likes", "comments", "shares", "saves")
MONTH = "strftime('%Y-%m',created,'localtime')=strftime('%Y-%m','now','localtime')"


@contextmanager
def connect(path: Path):
    con = sqlite3.connect(path, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        with con:
            yield con
    finally:
        con.close()


class Store:
    """All data of one workspace."""

    def __init__(self, workspace: str):
        self.path = config.DATA / f"{workspace}.db"
        self.files = config.DATA / "files" / workspace
        (self.files / "photos").mkdir(parents=True, exist_ok=True)
        with self.con() as con:
            con.executescript(SCHEMA)
            if "file" not in [c["name"] for c in con.execute("PRAGMA table_info(outbox)")]:
                con.execute("ALTER TABLE outbox ADD COLUMN file TEXT")
            version = con.execute("PRAGMA user_version").fetchone()[0]
            for number, statements in enumerate(MIGRATIONS[version:], version + 1):
                for sql in statements:
                    con.execute(sql)
                con.execute(f"PRAGMA user_version={number}")
            # A run that was mid-step when the app stopped cannot continue safely.
            con.execute("UPDATE runs SET status='failed' WHERE status='running'")

    def con(self):
        return connect(self.path)

    # business information
    def profile(self) -> dict:
        with self.con() as con:
            row = con.execute("SELECT data FROM profile").fetchone()
        return json.loads(row["data"]) if row else {}

    def save_profile(self, data: dict) -> None:
        with self.con() as con:
            con.execute("INSERT INTO profile VALUES (1,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data", (json.dumps(data),))

    def photos(self) -> list[Path]:
        return sorted((self.files / "photos").glob("*.jpg"))

    # products
    def products(self) -> list[dict]:
        with self.con() as con:
            return [json.loads(r["data"]) for r in con.execute("SELECT data FROM products ORDER BY sku")]

    def product(self, sku: str) -> dict | None:
        with self.con() as con:
            row = con.execute("SELECT data FROM products WHERE sku=?", (sku,)).fetchone()
        return json.loads(row["data"]) if row else None

    def save_product(self, p: dict) -> None:
        with self.con() as con:
            con.execute("INSERT INTO products VALUES (?,?) ON CONFLICT(sku) DO UPDATE SET data=excluded.data",
                        (p["sku"], json.dumps(p)))

    def take_stock(self, sku: str) -> int:
        """Remove one unit in a single transaction. Returns what is left."""
        with self.con() as con:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute("SELECT data FROM products WHERE sku=?", (sku,)).fetchone()
            p = json.loads(row["data"]) if row else {"stock": 0}
            if p["stock"] < 1:
                raise ValueError("This product went out of stock before the job was created.")
            p["stock"] -= 1
            con.execute("UPDATE products SET data=? WHERE sku=?", (json.dumps(p), sku))
            return p["stock"]

    # runs
    def create_run(self, bot: str, title: str, ctx: dict, steps: dict, parent: int | None, daily_limit: int) -> int:
        with self.con() as con:
            con.execute("BEGIN IMMEDIATE")
            if self._runs_today(con, bot) >= daily_limit:
                raise ValueError(f"This bot has used its limit of {daily_limit} runs today.")
            return con.execute("INSERT INTO runs (bot,title,parent,status,ctx,steps) VALUES (?,?,?,'running',?,?)",
                               (bot, title, parent, json.dumps(ctx), json.dumps(steps))).lastrowid

    @staticmethod
    def _runs_today(con, bot: str) -> int:
        return con.execute("SELECT COUNT(*) FROM runs WHERE bot=? AND date(created,'localtime')=date('now','localtime')",
                           (bot,)).fetchone()[0]

    def run(self, run_id: int) -> dict | None:
        with self.con() as con:
            row = con.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        return self._row(row) if row else None

    def runs(self, status: str | None = None, limit: int = 40) -> list[dict]:
        where, args = (" WHERE status=?", [status]) if status else ("", [])
        with self.con() as con:
            return [self._row(r) for r in con.execute(f"SELECT * FROM runs{where} ORDER BY id DESC LIMIT ?", (*args, limit))]

    @staticmethod
    def _row(row) -> dict:
        return {**dict(row), "ctx": json.loads(row["ctx"]), "steps": json.loads(row["steps"])}

    def update_run(self, run_id: int, status: str, ctx: dict, steps: dict) -> None:
        with self.con() as con:
            con.execute("UPDATE runs SET status=?, ctx=?, steps=? WHERE id=?",
                        (status, json.dumps(ctx), json.dumps(steps), run_id))

    def due(self, bot: str, days: int) -> bool:
        """True if the bot has nothing open and did not start in the last few days."""
        with self.con() as con:
            return not con.execute("SELECT 1 FROM runs WHERE bot=? AND (status IN ('running','waiting') OR "
                                   "date(created,'localtime') > date('now','localtime',?))", (bot, f"-{days} days")).fetchone()

    def claim(self, run_id: int, status: str = "waiting") -> bool:
        """Only one click can resume a run."""
        with self.con() as con:
            return con.execute("UPDATE runs SET status='running' WHERE id=? AND status=?", (run_id, status)).rowcount == 1

    # outbox
    def add_outbox(self, run_id: int, bot: str, channel: str, title: str, body: str, file: str | None) -> None:
        with self.con() as con:
            con.execute("INSERT INTO outbox (run_id,bot,channel,title,body,file) VALUES (?,?,?,?,?,?)",
                        (run_id, bot, channel, title, body, file))

    def outbox(self) -> list[dict]:
        with self.con() as con:
            return [dict(r) for r in con.execute("SELECT * FROM outbox ORDER BY done, id DESC LIMIT 100")]

    def outbox_done(self, item_id: int, done: bool) -> None:
        with self.con() as con:
            con.execute("UPDATE outbox SET done=? WHERE id=?", (int(done), item_id))

    # bot settings, use and cost
    def settings(self, bot: str) -> dict:
        with self.con() as con:
            row = con.execute("SELECT data FROM settings WHERE bot=?", (bot,)).fetchone()
        return json.loads(row["data"]) if row else {}

    def save_settings(self, bot: str, data: dict) -> None:
        with self.con() as con:
            con.execute("INSERT INTO settings VALUES (?,?) ON CONFLICT(bot) DO UPDATE SET data=excluded.data",
                        (bot, json.dumps(data)))

    def add_usage(self, run_id: int, bot: str, model: str, tokens_in: int, tokens_out: int, cost: float,
                  kind: str = "", style: str = "", scene: str = "", estimated: bool = False) -> None:
        """One row of the cost ledger. kind: idea, image, vision, tts, clip, compare, lesson or text. estimated: the service did
        not say what a clip cost."""
        with self.con() as con:
            con.execute("INSERT INTO usage (run_id,bot,model,tokens_in,tokens_out,cost,kind,style,scene,estimated) VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (run_id, bot, model, tokens_in, tokens_out, cost, kind, style, scene, int(estimated)))

    # clips that are being made at OpenRouter or fal
    def open_job(self, run_id: int, scene: str, model: str, asked: str) -> dict | None:
        """The unfinished job for exactly this clip, if there is one."""
        with self.con() as con:
            row = con.execute("SELECT * FROM video_jobs WHERE run_id=? AND scene=? AND model=? AND asked=? AND status='open' "
                              "ORDER BY created DESC LIMIT 1", (run_id, scene, model, asked)).fetchone()
        return dict(row) if row else None

    def add_job(self, key: str, run_id: int, scene: str, model: str, asked: str, estimate: float) -> None:
        with self.con() as con:
            con.execute("INSERT INTO video_jobs (key,run_id,scene,model,asked,estimate) VALUES (?,?,?,?,?,?)",
                        (key, run_id, scene, model, asked, estimate))

    def update_job(self, key: str, **fields) -> None:
        cols = {k: v for k, v in fields.items() if k in ("ref", "booked", "status")}
        with self.con() as con:
            con.execute(f"UPDATE video_jobs SET {','.join(f'{k}=?' for k in cols)} WHERE key=?", (*cols.values(), key))

    def video_pending(self) -> float:
        """What the clips that were sent this month but are not booked yet will cost, by estimate."""
        with self.con() as con:
            return con.execute(f"SELECT COALESCE(SUM(estimate),0) FROM video_jobs WHERE status='open' AND booked=0 AND {MONTH}").fetchone()[0]

    # one picture made into clips by several models
    def add_comparison(self, data: dict) -> int:
        with self.con() as con:
            return con.execute("INSERT INTO comparisons (data) VALUES (?)", (json.dumps(data),)).lastrowid

    def comparison(self, cid: int) -> dict | None:
        with self.con() as con:
            row = con.execute("SELECT * FROM comparisons WHERE id=?", (cid,)).fetchone()
        return {**json.loads(row["data"]), "id": row["id"], "created": row["created"]} if row else None

    def comparisons(self, limit: int = 10) -> list[dict]:
        with self.con() as con:
            ids = [r[0] for r in con.execute("SELECT id FROM comparisons ORDER BY id DESC LIMIT ?", (limit,))]
        return [self.comparison(i) for i in ids]

    def update_result(self, cid: int, index: int, **fields) -> None:
        """Change one result of a comparison. One transaction, because several models finish at about the same time."""
        with self.con() as con:
            con.execute("BEGIN IMMEDIATE")
            data = json.loads(con.execute("SELECT data FROM comparisons WHERE id=?", (cid,)).fetchone()[0])
            data["results"][index].update(fields)
            con.execute("UPDATE comparisons SET data=? WHERE id=?", (json.dumps(data), cid))

    def video_spent(self) -> float:
        """What every video style together cost this month. They share one budget."""
        with self.con() as con:
            return con.execute(f"SELECT COALESCE(SUM(cost),0) FROM usage WHERE style!='' AND {MONTH}").fetchone()[0]

    def ledger(self, limit: int = 300) -> dict:
        with self.con() as con:
            kinds = [dict(r) for r in con.execute(
                f"SELECT kind, style, COUNT(*) calls, COALESCE(SUM(cost),0) cost, SUM(estimated) estimated FROM usage WHERE style!='' AND {MONTH} "
                "GROUP BY kind, style ORDER BY style, kind")]
            rows = [dict(r) for r in con.execute("SELECT * FROM usage WHERE style!='' ORDER BY id DESC LIMIT ?", (limit,))]
        return {"by_kind": kinds, "rows": rows}

    def run_cost(self, run_id: int) -> float:
        with self.con() as con:
            return con.execute("SELECT COALESCE(SUM(cost),0) FROM usage WHERE run_id=?", (run_id,)).fetchone()[0]

    def stats(self, bot: str) -> dict:
        with self.con() as con:
            use = con.execute("SELECT COUNT(*) calls, COALESCE(SUM(tokens_in+tokens_out),0) tokens, COALESCE(SUM(cost),0) cost "
                              "FROM usage WHERE bot=? AND strftime('%Y-%m',created,'localtime')=strftime('%Y-%m','now','localtime')",
                              (bot,)).fetchone()
            active = dict(con.execute("SELECT status, COUNT(*) FROM runs WHERE bot=? AND status IN ('running','waiting') "
                                      "GROUP BY status", (bot,)).fetchall())
            return {**dict(use), "runs_today": self._runs_today(con, bot),
                    "running": active.get("running", 0), "waiting": active.get("waiting", 0)}

    # every picture and video made, with the prompt, the cost and your feedback
    def add_media(self, file: str, run_id: int, bot: str, kind: str, prompt: str, cost: float,
                  style: str = "", scene_role: str = "") -> None:
        with self.con() as con:
            con.execute("INSERT OR REPLACE INTO media (file,run_id,bot,kind,prompt,cost,style,scene_role) VALUES (?,?,?,?,?,?,?,?)",
                        (file, run_id, bot, kind, prompt, cost, style, scene_role))

    def media(self, limit: int = 200) -> list[dict]:
        self._find_old_media()
        with self.con() as con:
            rows = con.execute("SELECT m.*, r.title FROM media m LEFT JOIN runs r ON r.id=m.run_id "
                               "ORDER BY m.created DESC, m.rowid DESC LIMIT ?", (limit,))
            return [dict(r) for r in rows]

    def _find_old_media(self) -> None:
        """Files made before this list existed are added once, so nothing you paid for is missing."""
        with self.con() as con:
            known = {r[0] for r in con.execute("SELECT file FROM media")}
            for path in sorted(self.files.glob("run*-*.*")):
                m = re.fullmatch(r"run(\d+)-[0-9a-f]+\.(jpg|mp4)", path.name)
                if not m or path.name in known:
                    continue
                row = con.execute("SELECT bot, ctx FROM runs WHERE id=?", (int(m[1]),)).fetchone()
                ctx = json.loads(row["ctx"]) if row else {}
                kind = "picture" if m[2] == "jpg" else "video" if ctx.get("video") == path.name else "clip"
                when = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
                con.execute("INSERT INTO media (file,run_id,bot,kind,created) VALUES (?,?,?,?,?)",
                            (path.name, int(m[1]), row["bot"] if row else "", kind, when))

    def rate_media(self, file: str, rating: int, note: str) -> dict:
        with self.con() as con:
            if not con.execute("UPDATE media SET rating=?, note=? WHERE file=?", (rating, note, file)).rowcount:
                raise LookupError("This picture or video is not in the history.")
            return dict(con.execute("SELECT * FROM media WHERE file=?", (file,)).fetchone())

    def liked(self, kind: str, limit: int = 3, style: str = "single_take", role: str | None = None) -> list[str]:
        """Prompts of pictures or videos you liked in this style (and scene role), as examples for the next idea."""
        where, args = "kind=? AND rating>0 AND prompt!='' AND style IN (?,?)", [kind, style, "" if style == "single_take" else style]
        if role is not None:
            where, args = where + " AND scene_role=?", [*args, role]
        with self.con() as con:
            return [r[0] for r in con.execute(f"SELECT prompt FROM media WHERE {where} ORDER BY created DESC LIMIT ?",
                                              (*args, limit))]

    # lessons the bots follow, learned from your feedback
    def lessons(self, style: str | None = None) -> list[dict]:
        where, args = (" WHERE style=?", (style,)) if style else ("", ())
        with self.con() as con:
            return [dict(r) for r in con.execute(f"SELECT * FROM lessons{where} ORDER BY style, area, id", args)]

    def add_lesson(self, area: str, text: str, source: str = "", style: str = "single_take", role: str = "") -> int:
        """A lesson counts only for its style, and with a role (a scene such as engraving) only for that scene."""
        if area not in AREAS:
            raise ValueError("Unknown area.")
        with self.con() as con:
            if con.execute("SELECT COUNT(*) FROM lessons WHERE style=?", (style,)).fetchone()[0] >= 60:
                raise ValueError("There are 60 lessons for this style already. Remove old ones first, so the important ones stay clear.")
            return con.execute("INSERT INTO lessons (area,text,source,style,role) VALUES (?,?,?,?,?)",
                               (area, text, source, style, role)).lastrowid

    def remove_lesson(self, lesson_id: int) -> None:
        with self.con() as con:
            con.execute("DELETE FROM lessons WHERE id=?", (lesson_id,))

    # videos as experiments: which variant each one used, and how it did on TikTok
    def save_video(self, run_id: int, style: str, **fields) -> None:
        cols = {k: v for k, v in fields.items() if k in (*VARIANT_KEYS, "cost_mode", "title", "engraving", "hook_text",
                                                          "chosen_by", "posted_at")}
        with self.con() as con:
            con.execute("INSERT INTO videos (run_id,style) VALUES (?,?) ON CONFLICT(run_id) DO NOTHING", (run_id, style))
            for key, value in cols.items():
                con.execute(f"UPDATE videos SET {key}=? WHERE run_id=?", (value, run_id))

    def videos(self, style: str | None = None, limit: int = 500) -> list[dict]:
        where, args = (" WHERE v.style=?", (style,)) if style else ("", ())
        with self.con() as con:
            rows = con.execute(f"SELECT v.*, r.status, s.views, s.avg_watch_pct, s.likes, s.comments, s.shares, s.saves, "
                               f"s.entered FROM videos v LEFT JOIN runs r ON r.id=v.run_id LEFT JOIN video_stats s "
                               f"ON s.run_id=v.run_id{where} ORDER BY v.run_id DESC LIMIT ?", (*args, limit))
            return [dict(r) for r in rows]

    def save_stats(self, run_id: int, stats: dict) -> None:
        with self.con() as con:
            if not con.execute("SELECT 1 FROM videos WHERE run_id=?", (run_id,)).fetchone():
                raise LookupError("This video is not in the experiment list.")
            con.execute("INSERT INTO video_stats (run_id,views,avg_watch_pct,likes,comments,shares,saves) VALUES (?,?,?,?,?,?,?) "
                        "ON CONFLICT(run_id) DO UPDATE SET views=excluded.views, avg_watch_pct=excluded.avg_watch_pct, "
                        "likes=excluded.likes, comments=excluded.comments, shares=excluded.shares, saves=excluded.saves, "
                        "entered=CURRENT_TIMESTAMP", (run_id, *(stats[k] for k in STATS_KEYS)))

    # cast library: the same people in every scene
    def casts(self) -> list[dict]:
        with self.con() as con:
            return [json.loads(r["data"]) for r in con.execute("SELECT data FROM casts ORDER BY id")]

    def cast(self, cast_id: str) -> dict | None:
        with self.con() as con:
            row = con.execute("SELECT data FROM casts WHERE id=?", (cast_id,)).fetchone()
        return json.loads(row["data"]) if row else None

    def save_cast(self, cast: dict) -> None:
        with self.con() as con:
            con.execute("INSERT INTO casts (id,data) VALUES (?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                        (cast["id"], json.dumps(cast)))

    def remove_cast(self, cast_id: str) -> None:
        with self.con() as con:
            con.execute("DELETE FROM casts WHERE id=?", (cast_id,))

    # bots made on the screen
    def custom_bots(self) -> list[dict]:
        with self.con() as con:
            return [json.loads(r["data"]) for r in con.execute("SELECT data FROM custom_bots ORDER BY rowid")]

    def save_custom_bot(self, bot: dict) -> None:
        with self.con() as con:
            con.execute("INSERT INTO custom_bots VALUES (?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                        (bot["id"], json.dumps(bot)))


def _system():
    config.DATA.mkdir(parents=True, exist_ok=True)
    return connect(config.DATA / "_system.db")


def workspaces() -> list[dict]:
    with _system() as con:
        con.execute("CREATE TABLE IF NOT EXISTS workspaces (id TEXT PRIMARY KEY, name TEXT, description TEXT)")
        return [dict(r) for r in con.execute("SELECT * FROM workspaces ORDER BY rowid")]


def add_workspace(id: str, name: str, description: str) -> None:
    workspaces()
    with _system() as con:
        con.execute("INSERT INTO workspaces VALUES (?,?,?)", (id, name, description))
