import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
from urllib.parse import parse_qsl

import requests
from flask import Flask, jsonify, request
from flask_cors import CORS

app = Flask(__name__)
CORS(app, resources={r"/api/*": {"origins": "https://umutd704.github.io"}})

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
WEB_APP_URL = "https://umutd704.github.io/dracomint-game2/"
TELEGRAM_API = f"https://api.telegram.org/bot{BOT_TOKEN}"
DB_PATH = os.environ.get("DB_PATH", "dracomint.db")
DEPOSIT_TRC20 = os.environ.get("DEPOSIT_TRC20", "T_BURAYA_TRC20_ADRESINIZI_GIRIN").strip()

ADMIN_TG_IDS = {
    int(x.strip())
    for x in os.environ.get("ADMIN_TG_IDS", "").split(",")
    if x.strip().isdigit()
}

RATE_DC_PER_USDT = 1000.0
MIN_WITHDRAW_DC = 1000.0
TRC20_REGEX = re.compile(r"^T[1-9A-HJ-NP-Za-km-z]{33}$")

DRAGONS = {
    "common": {"cost": 5000.0, "rate": 0.55},
    "rare": {"cost": 25000.0, "rate": 2.90},
    "epic": {"cost": 100000.0, "rate": 12.20},
    "legendary": {"cost": 500000.0, "rate": 65.00},
}

DAILY_SLICES = [
    {"label": "Boş", "dc": 0},
    {"label": "+25 DC", "dc": 25},
    {"label": "+50 DC", "dc": 50},
    {"label": "+100 DC", "dc": 100},
    {"label": "+200 DC", "dc": 200},
    {"label": "+500 DC", "dc": 500},
]

VIP_SLICES = [
    {"label": "+1.000 DC", "dc": 1000, "dragon": None, "weight": 450},
    {"label": "+2.500 DC", "dc": 2500, "dragon": None, "weight": 280},
    {"label": "+5.000 DC", "dc": 5000, "dragon": None, "weight": 150},
    {"label": "+10.000 DC", "dc": 10000, "dragon": None, "weight": 80},
    {"label": "Buzul (Rare)", "dc": 0, "dragon": "rare", "weight": 25},
    {"label": "Fırtına (Epic)", "dc": 0, "dragon": "epic", "weight": 12},
    {"label": "Kadim Draco", "dc": 0, "dragon": "legendary", "weight": 3},
]


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with get_db() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                tg_id INTEGER PRIMARY KEY,
                username TEXT,
                balance REAL NOT NULL DEFAULT 5000,
                owned_json TEXT NOT NULL DEFAULT '{}',
                last_collect INTEGER NOT NULL,
                last_spin INTEGER NOT NULL DEFAULT 0,
                vip_tickets INTEGER NOT NULL DEFAULT 0,
                total_deposited REAL NOT NULL DEFAULT 0
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS withdrawals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tg_id INTEGER NOT NULL,
                dc_amount REAL NOT NULL,
                usdt_amount REAL NOT NULL,
                trc20_address TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS deposits (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tg_id INTEGER NOT NULL,
                usdt_amount REAL NOT NULL,
                txid TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at INTEGER NOT NULL
            )
            """
        )
        for col in [
            "ALTER TABLE users ADD COLUMN vip_tickets INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE users ADD COLUMN total_deposited REAL NOT NULL DEFAULT 0",
        ]:
            try:
                conn.execute(col)
            except Exception:
                pass


def send_message(chat_id: int, text: str, reply_markup: dict | None = None) -> None:
    if not BOT_TOKEN:
        return
    payload = {"chat_id": chat_id, "text": text}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    try:
        requests.post(f"{TELEGRAM_API}/sendMessage", json=payload, timeout=8)
    except Exception:
        pass


def notify_admins(text: str) -> None:
    for aid in ADMIN_TG_IDS:
        send_message(aid, text)


def verify_init_data(init_data: str, max_age: int = 86400) -> dict | None:
    if not BOT_TOKEN or not init_data:
        return None
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = pairs.pop("hash", None)
    if not received_hash:
        return None
    auth_date = int(pairs.get("auth_date", "0") or 0)
    if time.time() - auth_date > max_age:
        return None
    data_check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret_key = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    calc_hash = hmac.new(secret_key, data_check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc_hash, received_hash):
        return None
    try:
        return json.loads(pairs.get("user", "{}"))
    except Exception:
        return None


def calc_hourly_with_boosts(owned: dict, total_dep: float) -> tuple[float, float, int]:
    base = sum(int(owned.get(k, 0)) * v["rate"] for k, v in DRAGONS.items())
    synergy = 15 if all(int(owned.get(k, 0)) > 0 for k in DRAGONS) else 0
    vip_pct = 25 if total_dep >= 1000 else (12 if total_dep >= 250 else (5 if total_dep >= 50 else 0))
    total_pct = synergy + vip_pct
    final_hourly = round(base * (1.0 + total_pct / 100.0), 2)
    return final_hourly, round(base, 2), total_pct


def ensure_user(user_obj: dict) -> int:
    tg_id = int(user_obj["id"])
    uname = user_obj.get("username", "")
    now = int(time.time())
    with get_db() as conn:
        row = conn.execute("SELECT tg_id FROM users WHERE tg_id = ?", (tg_id,)).fetchone()
        if not row:
            conn.execute(
                "INSERT INTO users (tg_id, username, balance, owned_json, last_collect) VALUES (?, ?, 5000, '{}', ?)",
                (tg_id, uname, now),
            )
    return tg_id


def build_state(tg_id: int) -> dict:
    with get_db() as conn:
        row = conn.execute("SELECT * FROM users WHERE tg_id = ?", (tg_id,)).fetchone()
        w_rows = conn.execute(
            "SELECT id, dc_amount, usdt_amount, trc20_address, status FROM withdrawals WHERE tg_id = ? ORDER BY id DESC LIMIT 10",
            (tg_id,),
        ).fetchall()
        d_rows = conn.execute(
            "SELECT id, usdt_amount, txid, status FROM deposits WHERE tg_id = ? ORDER BY id DESC LIMIT 10",
            (tg_id,),
        ).fetchall()
    owned = json.loads(row["owned_json"] or "{}")
    total_dep = float(row["total_deposited"] or 0)
    hourly, base_hourly, boost_pct = calc_hourly_with_boosts(owned, total_dep)
    return {
        "balance": round(float(row["balance"]), 2),
        "hourly": hourly,
        "base_hourly": base_hourly,
        "boost_pct": boost_pct,
        "total_deposited": round(total_dep, 2),
        "owned": owned,
        "last_collect": int(row["last_collect"]),
        "last_spin": int(row["last_spin"]),
        "vip_tickets": int(row["vip_tickets"] or 0),
        "is_admin": tg_id in ADMIN_TG_IDS,
        "deposit_address": DEPOSIT_TRC20,
        "withdrawals": [dict(r) for r in w_rows],
        "deposits": [dict(r) for r in d_rows],
    }
def auth_user() -> int | None:
    u = verify_init_data(request.headers.get("X-Telegram-Init-Data", ""))
    if not u or "id" not in u:
        return None
    return ensure_user(u)


@app.route("/", methods=["GET"])
def health():
    return "ok", 200


@app.route("/api/state", methods=["GET"])
def api_state():
    tg_id = auth_user()
    if not tg_id:
        return jsonify({"error": "unauthorized"}), 401
    return jsonify(build_state(tg_id))


@app.route("/api/buy", methods=["POST"])
def api_buy():
    tg_id = auth_user()
    if not tg_id:
        return jsonify({"error": "unauthorized"}), 401
    d_id = (request.get_json(silent=True) or {}).get("dragon_id", "")
    if d_id not in DRAGONS:
        return jsonify({"error": "invalid_dragon"}), 400
    cost = DRAGONS[d_id]["cost"]
    with get_db() as conn:
        row = conn.execute("SELECT balance, owned_json FROM users WHERE tg_id = ?", (tg_id,)).fetchone()
        if float(row["balance"]) < cost:
            return jsonify({"error": "insufficient_balance"}), 400
        owned = json.loads(row["owned_json"] or "{}")
        owned[d_id] = int(owned.get(d_id, 0)) + 1
        conn.execute(
            "UPDATE users SET balance = balance - ?, owned_json = ? WHERE tg_id = ?",
            (cost, json.dumps(owned), tg_id),
        )
    return jsonify(build_state(tg_id))


@app.route("/api/claim", methods=["POST"])
def api_claim():
    tg_id = auth_user()
    if not tg_id:
        return jsonify({"error": "unauthorized"}), 401
    now = int(time.time())
    with get_db() as conn:
        row = conn.execute("SELECT owned_json, last_collect, total_deposited FROM users WHERE tg_id = ?", (tg_id,)).fetchone()
        elapsed = now - int(row["last_collect"])
        if elapsed < 3600:
            return jsonify({"error": "cooldown"}), 400
        hours = min(24, elapsed // 3600)
        owned = json.loads(row["owned_json"] or "{}")
        hourly, _, _ = calc_hourly_with_boosts(owned, float(row["total_deposited"] or 0))
        gain = round(hours * hourly, 2)
        conn.execute(
            "UPDATE users SET balance = balance + ?, last_collect = ? WHERE tg_id = ?",
            (gain, now, tg_id),
        )
    st = build_state(tg_id)
    st["claimed"] = gain
    return jsonify(st)


@app.route("/api/spin", methods=["POST"])
def api_spin():
    tg_id = auth_user()
    if not tg_id:
        return jsonify({"error": "unauthorized"}), 401
    now = int(time.time())
    with get_db() as conn:
        row = conn.execute("SELECT last_spin FROM users WHERE tg_id = ?", (tg_id,)).fetchone()
        if now - int(row["last_spin"]) < 86400:
            return jsonify({"error": "cooldown"}), 400
        idx = secrets.randbelow(len(DAILY_SLICES))
        sl = DAILY_SLICES[idx]
        conn.execute(
            "UPDATE users SET balance = balance + ?, last_spin = ? WHERE tg_id = ?",
            (sl["dc"], now, tg_id),
        )
    st = build_state(tg_id)
    st["spin_index"] = idx
    st["spin_label"] = sl["label"]
    return jsonify(st)


@app.route("/api/vip_spin", methods=["POST"])
def api_vip_spin():
    tg_id = auth_user()
    if not tg_id:
        return jsonify({"error": "unauthorized"}), 401
    with get_db() as conn:
        row = conn.execute("SELECT vip_tickets, owned_json FROM users WHERE tg_id = ?", (tg_id,)).fetchone()
        if int(row["vip_tickets"] or 0) < 1:
            return jsonify({"error": "no_vip_ticket"}), 400
        roll = secrets.randbelow(sum(s["weight"] for s in VIP_SLICES))
        acc, idx = 0, 0
        for i, s in enumerate(VIP_SLICES):
            acc += s["weight"]
            if roll < acc:
                idx = i
                break
        sl = VIP_SLICES[idx]
        owned = json.loads(row["owned_json"] or "{}")
        if sl["dragon"]:
            owned[sl["dragon"]] = int(owned.get(sl["dragon"], 0)) + 1
        conn.execute(
            "UPDATE users SET balance = balance + ?, vip_tickets = vip_tickets - 1, owned_json = ? WHERE tg_id = ?",
            (sl["dc"], json.dumps(owned), tg_id),
        )
    st = build_state(tg_id)
    st["vip_index"] = idx
    st["vip_reward"] = sl["label"]
    return jsonify(st)


@app.route("/api/deposit", methods=["POST"])
def api_deposit():
    tg_id = auth_user()
    if not tg_id:
        return jsonify({"error": "unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    usdt = float(data.get("usdt_amount") or 0)
    txid = str(data.get("txid") or "").strip()
    if usdt < 1 or len(txid) < 10:
        return jsonify({"error": "invalid_deposit"}), 400
    with get_db() as conn:
        cur = conn.execute(
            "INSERT INTO deposits (tg_id, usdt_amount, txid, status, created_at) VALUES (?, ?, ?, 'pending', ?)",
            (tg_id, usdt, txid, int(time.time())),
        )
        dep_id = cur.lastrowid
    notify_admins(f"Yeni Yatırım #{dep_id}\nUser: {tg_id}\nTutar: {usdt} USDT\nTXID: {txid}")
    return jsonify(build_state(tg_id))


@app.route("/api/withdraw", methods=["POST"])
def api_withdraw():
    tg_id = auth_user()
    if not tg_id:
        return jsonify({"error": "unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    dc = float(data.get("dc_amount") or 0)
    addr = str(data.get("trc20_address") or "").strip()
    if dc < MIN_WITHDRAW_DC or not TRC20_REGEX.match(addr):
        return jsonify({"error": "invalid_withdraw"}), 400
    usdt = round(dc / RATE_DC_PER_USDT, 2)
    with get_db() as conn:
        row = conn.execute("SELECT balance FROM users WHERE tg_id = ?", (tg_id,)).fetchone()
        if float(row["balance"]) < dc:
            return jsonify({"error": "insufficient_balance"}), 400
        conn.execute("UPDATE users SET balance = balance - ? WHERE tg_id = ?", (dc, tg_id))
        cur = conn.execute(
            "INSERT INTO withdrawals (tg_id, dc_amount, usdt_amount, trc20_address, status, created_at) VALUES (?, ?, ?, ?, 'pending', ?)",
            (tg_id, dc, usdt, addr, int(time.time())),
        )
        w_id = cur.lastrowid
    notify_admins(f"Yeni Çekim #{w_id}\nUser: {tg_id}\n{dc} DC ({usdt} USDT)\nAdres: {addr}")
    return jsonify(build_state(tg_id))


@app.route("/api/admin/overview", methods=["GET"])
def api_admin_overview():
    tg_id = auth_user()
    if not tg_id or tg_id not in ADMIN_TG_IDS:
        return jsonify({"error": "forbidden"}), 403
    with get_db() as conn:
        u_cnt = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        tot_dep = conn.execute("SELECT COALESCE(SUM(total_deposited), 0) FROM users").fetchone()[0]
        tot_bal = conn.execute("SELECT COALESCE(SUM(balance), 0) FROM users").fetchone()[0]
        deps = conn.execute("SELECT * FROM deposits WHERE status='pending' ORDER BY id ASC").fetchall()
        wds = conn.execute("SELECT * FROM withdrawals WHERE status='pending' ORDER BY id ASC").fetchall()
    return jsonify({
        "users_count": u_cnt,
        "total_deposited": round(float(tot_dep), 2),
        "total_balance": round(float(tot_bal), 2),
        "deposits": [dict(r) for r in deps],
        "withdrawals": [dict(r) for r in wds],
    })


@app.route("/api/admin/action", methods=["POST"])
def api_admin_action():
    tg_id = auth_user()
    if not tg_id or tg_id not in ADMIN_TG_IDS:
        return jsonify({"error": "forbidden"}), 403
    data = request.get_json(silent=True) or {}
    act = data.get("action", "")
    item_id = int(data.get("id") or 0)
    with get_db() as conn:
        if act == "approve_dep":
            r = conn.execute("SELECT tg_id, usdt_amount FROM deposits WHERE id=? AND status='pending'", (item_id,)).fetchone()
            if r:
                usdt = float(r["usdt_amount"])
                add_dc = round(usdt * RATE_DC_PER_USDT, 2)
                add_vip = int(usdt // 100)
                conn.execute("UPDATE deposits SET status='approved' WHERE id=?", (item_id,))
                conn.execute(
                    "UPDATE users SET balance=balance+?, vip_tickets=vip_tickets+?, total_deposited=total_deposited+? WHERE tg_id=?",
                    (add_dc, add_vip, usdt, r["tg_id"]),
                )
        elif act == "reject_dep":
            conn.execute("UPDATE deposits SET status='rejected' WHERE id=? AND status='pending'", (item_id,))
        elif act == "approve_w":
            conn.execute("UPDATE withdrawals SET status='approved' WHERE id=? AND status='pending'", (item_id,))
        elif act == "reject_w":
            r = conn.execute("SELECT tg_id, dc_amount FROM withdrawals WHERE id=? AND status='pending'", (item_id,)).fetchone()
            if r:
                conn.execute("UPDATE withdrawals SET status='rejected' WHERE id=?", (item_id,))
                conn.execute("UPDATE users SET balance=balance+? WHERE tg_id=?", (r["dc_amount"], r["tg_id"]))
        elif act == "give":
            target = int(data.get("target_id") or 0)
            dc = float(data.get("dc") or 0)
            vip = int(data.get("vip") or 0)
            dep = float(data.get("dep") or 0)
            if target:
                conn.execute(
                    "UPDATE users SET balance=balance+?, vip_tickets=vip_tickets+?, total_deposited=total_deposited+? WHERE tg_id=?",
                    (dc, vip, dep, target),
                )
    return jsonify({"ok": True})


@app.route("/webhook", methods=["POST"])
def webhook():
    upd = request.get_json(silent=True) or {}
    msg = upd.get("message") or {}
    text = (msg.get("text") or "").strip()
    chat_id = (msg.get("chat") or {}).get("id")
    if chat_id and text.startswith("/start"):
        kb = {"inline_keyboard": [[{"text": "DracoMint Ejderha Şehri", "web_app": {"url": WEB_APP_URL}}]]}
        send_message(chat_id, "DracoMint Ejderha Şehrine hoş geldin! Aşağıdan oyunu aç.", kb)
    return "ok", 200


init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
