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

RATE_DC_PER_USDT = 1000
MIN_WITHDRAW_DC = 1000
TRC20_REGEX = re.compile(r"^T[1-9A-HJ-NP-Za-km-z]{33}$")

DRAGONS = {
    "common": {"cost": 500, "rate": 25},
    "rare": {"cost": 2000, "rate": 110},
    "epic": {"cost": 7500, "rate": 450},
    "legendary": {"cost": 25000, "rate": 1650},
}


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
                balance INTEGER NOT NULL DEFAULT 1000,
                owned_json TEXT NOT NULL DEFAULT '{}',
                last_collect INTEGER NOT NULL,
                last_spin INTEGER NOT NULL DEFAULT 0,
                vip_tickets INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS withdrawals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tg_id INTEGER NOT NULL,
                dc_amount INTEGER NOT NULL,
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
        try:
            conn.execute("ALTER TABLE users ADD COLUMN vip_tickets INTEGER NOT NULL DEFAULT 0")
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


def ensure_user(user_obj: dict) -> int:
    tg_id = int(user_obj["id"])
    uname = user_obj.get("username", "")
    now = int(time.time())
    with get_db() as conn:
        row = conn.execute("SELECT tg_id FROM users WHERE tg_id = ?", (tg_id,)).fetchone()
        if not row:
            conn.execute(
                "INSERT INTO users (tg_id, username, balance, owned_json, last_collect) VALUES (?, ?, 1000, '{}', ?)",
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
    hourly = sum(int(owned.get(k, 0)) * v["rate"] for k, v in DRAGONS.items())
    return {
        "balance": int(row["balance"]),
        "hourly": hourly,
        "owned": owned,
        "last_collect": int(row["last_collect"]),
        "last_spin": int(row["last_spin"]),
        "vip_tickets": int(row["vip_tickets"] or 0),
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
        if int(row["balance"]) < cost:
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
        row = conn.execute("SELECT owned_json, last_collect FROM users WHERE tg_id = ?", (tg_id,)).fetchone()
        elapsed = now - int(row["last_collect"])
        if elapsed < 3600:
            return jsonify({"error": "cooldown"}), 400
        hours = min(24, elapsed // 3600)
        owned = json.loads(row["owned_json"] or "{}")
        hourly = sum(int(owned.get(k, 0)) * v["rate"] for k, v in DRAGONS.items())
        gain = hours * hourly
        conn.execute(
            "UPDATE users SET balance = balance + ?, last_collect = ? WHERE tg_id = ?",
            (gain, now, tg_id),
        )
    return jsonify(build_state(tg_id))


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
        rewards = [0, 50, 100, 150, 250, 500]
        prize = secrets.choice(rewards)
        conn.execute(
            "UPDATE users SET balance = balance + ?, last_spin = ? WHERE tg_id = ?",
            (prize, now, tg_id),
        )
    return jsonify(build_state(tg_id))


@app.route("/api/vip_spin", methods=["POST"])
def api_vip_spin():
    tg_id = auth_user()
    if not tg_id:
        return jsonify({"error": "unauthorized"}), 401
    with get_db() as conn:
        row = conn.execute("SELECT vip_tickets, owned_json FROM users WHERE tg_id = ?", (tg_id,)).fetchone()
        if int(row["vip_tickets"] or 0) < 1:
            return jsonify({"error": "no_vip_ticket"}), 400
        roll = secrets.randbelow(1000)
        owned = json.loads(row["owned_json"] or "{}")
        add_dc, reward_text = 0, ""
        if roll < 450:
            add_dc, reward_text = 1000, "+1.000 DC"
        elif roll < 730:
            add_dc, reward_text = 2500, "+2.500 DC"
        elif roll < 880:
            add_dc, reward_text = 5000, "+5.000 DC"
        elif roll < 960:
            add_dc, reward_text = 10000, "+10.000 DC"
        elif roll < 985:
            owned["rare"] = int(owned.get("rare", 0)) + 1
            reward_text = "Buz Kanat (Rare) Ejderha!"
        elif roll < 997:
            owned["epic"] = int(owned.get("epic", 0)) + 1
            reward_text = "Fırtına (Epic) Ejderha!"
        else:
            owned["legendary"] = int(owned.get("legendary", 0)) + 1
            reward_text = "Kadim Draco (Legendary) Ejderha!"
        conn.execute(
            "UPDATE users SET balance = balance + ?, vip_tickets = vip_tickets - 1, owned_json = ? WHERE tg_id = ?",
            (add_dc, json.dumps(owned), tg_id),
        )
    st = build_state(tg_id)
    st["vip_reward"] = reward_text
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
    notify_admins(f"Yeni Yatırım #{dep_id}\nUser: {tg_id}\nTutar: {usdt} USDT\nTXID: {txid}\nOnay: /approve_dep {dep_id}")
    return jsonify(build_state(tg_id))


@app.route("/api/withdraw", methods=["POST"])
def api_withdraw():
    tg_id = auth_user()
    if not tg_id:
        return jsonify({"error": "unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    dc = int(data.get("dc_amount") or 0)
    addr = str(data.get("trc20_address") or "").strip()
    if dc < MIN_WITHDRAW_DC or not TRC20_REGEX.match(addr):
        return jsonify({"error": "invalid_withdraw"}), 400
    usdt = round(dc / RATE_DC_PER_USDT, 2)
    with get_db() as conn:
        row = conn.execute("SELECT balance FROM users WHERE tg_id = ?", (tg_id,)).fetchone()
        if int(row["balance"]) < dc:
            return jsonify({"error": "insufficient_balance"}), 400
        conn.execute("UPDATE users SET balance = balance - ? WHERE tg_id = ?", (dc, tg_id))
        cur = conn.execute(
            "INSERT INTO withdrawals (tg_id, dc_amount, usdt_amount, trc20_address, status, created_at) VALUES (?, ?, ?, ?, 'pending', ?)",
            (tg_id, dc, usdt, addr, int(time.time())),
        )
        w_id = cur.lastrowid
    notify_admins(f"Yeni Çekim #{w_id}\nUser: {tg_id}\n{dc} DC ({usdt} USDT)\nAdres: {addr}\nOnay: /approve {w_id}")
    return jsonify(build_state(tg_id))


@app.route("/webhook", methods=["POST"])
def webhook():
    upd = request.get_json(silent=True) or {}
    msg = upd.get("message") or {}
    text = (msg.get("text") or "").strip()
    chat_id = (msg.get("chat") or {}).get("id")
    from_id = (msg.get("from") or {}).get("id")
    if not chat_id:
        return "ok", 200

    if text.startswith("/start"):
        kb = {"inline_keyboard": [[{"text": "DracoMint Oyna", "web_app": {"url": WEB_APP_URL}}]]}
        send_message(chat_id, "DracoMint Çiftliğine hoş geldin! Aşağıdaki butondan oyunu aç.", kb)
        return "ok", 200

    if from_id in ADMIN_TG_IDS:
        with get_db() as conn:
            if text == "/withdrawals":
                rows = conn.execute("SELECT * FROM withdrawals WHERE status='pending' ORDER BY id ASC").fetchall()
                out = "\n".join(f"#{r['id']} | {r['tg_id']} | {r['usdt_amount']} USDT | {r['trc20_address']}" for r in rows) or "Bekleyen çekim yok."
                send_message(chat_id, out)
            elif text.startswith("/approve "):
                wid = int(text.split()[1])
                conn.execute("UPDATE withdrawals SET status='approved' WHERE id=?", (wid,))
                send_message(chat_id, f"Çekim #{wid} onaylandı.")
            elif text.startswith("/reject "):
                wid = int(text.split()[1])
                r = conn.execute("SELECT tg_id, dc_amount FROM withdrawals WHERE id=? AND status='pending'", (wid,)).fetchone()
                if r:
                    conn.execute("UPDATE withdrawals SET status='rejected' WHERE id=?", (wid,))
                    conn.execute("UPDATE users SET balance=balance+? WHERE tg_id=?", (r["dc_amount"], r["tg_id"]))
                send_message(chat_id, f"Çekim #{wid} reddedildi.")
            elif text == "/deposits":
                rows = conn.execute("SELECT * FROM deposits WHERE status='pending' ORDER BY id ASC").fetchall()
                out = "\n".join(f"#{r['id']} | {r['tg_id']} | {r['usdt_amount']} USDT | {r['txid']}" for r in rows) or "Bekleyen yatırım yok."
                send_message(chat_id, out)
            elif text.startswith("/approve_dep "):
                did = int(text.split()[1])
                r = conn.execute("SELECT tg_id, usdt_amount FROM deposits WHERE id=? AND status='pending'", (did,)).fetchone()
                if r:
                    add_dc = int(float(r["usdt_amount"]) * RATE_DC_PER_USDT)
                    add_vip = int(float(r["usdt_amount"]) // 100)
                    conn.execute("UPDATE deposits SET status='approved' WHERE id=?", (did,))
                    conn.execute("UPDATE users SET balance=balance+?, vip_tickets=vip_tickets+? WHERE tg_id=?", (add_dc, add_vip, r["tg_id"]))
                    send_message(chat_id, f"Yatırım #{did} onaylandı (+{add_dc} DC, +{add_vip} VIP Bilet).")
            elif text.startswith("/reject_dep "):
                did = int(text.split()[1])
                conn.execute("UPDATE deposits SET status='rejected' WHERE id=?", (did,))
                send_message(chat_id, f"Yatırım #{did} reddedildi.")
            elif text.startswith("/addvip "):
                p = text.split()
                if len(p) == 3:
                    conn.execute("UPDATE users SET vip_tickets=vip_tickets+? WHERE tg_id=?", (int(p[2]), int(p[1])))
                    send_message(chat_id, f"{p[1]} kullanıcısına +{p[2]} VIP bilet eklendi.")
    return "ok", 200


init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
