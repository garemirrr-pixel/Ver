"""SQLite: рынки, сделки, состояние опроса, отправленные алерты. Один файл, ставить ничего не надо."""
import json
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS markets (
    condition_id TEXT PRIMARY KEY, question TEXT, slug TEXT, event_slug TEXT,
    token_ids TEXT, outcomes TEXT, volume REAL, volume24hr REAL,
    start_date TEXT, closed INTEGER, updated_at INTEGER
);
CREATE TABLE IF NOT EXISTS trades (
    id TEXT PRIMARY KEY, condition_id TEXT, token_id TEXT, wallet TEXT, side TEXT,
    size REAL, price REAL, usd REAL, ts INTEGER, outcome TEXT, name TEXT
);
CREATE INDEX IF NOT EXISTS trades_token_ts ON trades(token_id, ts);
CREATE TABLE IF NOT EXISTS market_state (condition_id TEXT PRIMARY KEY, last_ts INTEGER);
CREATE TABLE IF NOT EXISTS alerts (
    wallet TEXT, token_id TEXT, ts INTEGER, score INTEGER, usd REAL, text TEXT
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


def connect(path):
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def save_markets(con, markets, now):
    for m in markets:
        con.execute(
            "INSERT OR REPLACE INTO markets VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (m["condition_id"], m["question"], m["slug"], m["event_slug"],
             json.dumps(m["token_ids"]), json.dumps(m["outcomes"]), m["volume"],
             m["volume24hr"], m["start_date"], int(m["closed"]), now))
    con.commit()


def open_markets(con, max_age_s, now):
    rows = con.execute("SELECT * FROM markets WHERE closed=0 AND updated_at>=?",
                       (now - max_age_s,)).fetchall()
    out = []
    for r in rows:
        m = dict(r)
        m["token_ids"] = json.loads(m["token_ids"])
        m["outcomes"] = json.loads(m["outcomes"])
        out.append(m)
    return out


def trade_id(t):
    return f'{t["transaction_hash"]}:{t["proxy_wallet"]}:{t["token_id"]}:{t["side"]}:{t["size"]}'


def save_trade(con, t):
    """True, если сделка новая."""
    cur = con.execute(
        "INSERT OR IGNORE INTO trades VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (trade_id(t), t["condition_id"], t["token_id"], t["proxy_wallet"], t["side"],
         t["size"], t["price"], t["size"] * t["price"], t["timestamp"],
         t.get("outcome"), t.get("name") or t.get("pseudonym")))
    return cur.rowcount == 1


def get_last_ts(con, cid):
    r = con.execute("SELECT last_ts FROM market_state WHERE condition_id=?", (cid,)).fetchone()
    return r["last_ts"] if r else None


def set_last_ts(con, cid, ts):
    con.execute("INSERT OR REPLACE INTO market_state VALUES (?,?)", (cid, ts))


def other_buyers(con, token_id, t, window_s, min_usd):
    rows = con.execute(
        "SELECT DISTINCT wallet FROM trades WHERE token_id=? AND side='BUY' AND usd>=? AND ts BETWEEN ? AND ?",
        (token_id, min_usd, t - window_s, t)).fetchall()
    return [r["wallet"] for r in rows]


def last_alert(con, wallet, token_id):
    return con.execute(
        "SELECT * FROM alerts WHERE wallet=? AND token_id=? ORDER BY ts DESC LIMIT 1",
        (wallet, token_id)).fetchone()


def save_alert(con, wallet, token_id, ts, score, usd, text):
    con.execute("INSERT INTO alerts VALUES (?,?,?,?,?,?)", (wallet, token_id, ts, score, usd, text))
    con.commit()


def get_meta(con, key):
    r = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return r["value"] if r else None


def set_meta(con, key, value):
    con.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, str(value)))
    con.commit()
