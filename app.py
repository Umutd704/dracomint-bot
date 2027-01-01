import hashlib
import hmac
import json
import os
import re
import sqlite3
import time
import secrets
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
                vip_tickets INTEGER DEFAULT 0,
                last_daily INTEGER NOT NULL DEFAULT 0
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
                with get_db() as conn:
            try:
               conn.execute("ALTER TABLE users ADD COLUMN vip_tickets INTEGER DEFAULT 0")
            except Exception:
                pass
            
        


def verify_init_data(init_data: str, max_age_sec: int = 86400) -> dict | None:
    if not BOT_TOKEN or not init_data:
        return None
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = pairs.pop("hash", None)
    if not received_hash:
        return None

    auth_date = int(pairs.get("auth_date", "0") or "0")
    if time.time() - auth_date > max_age_sec:
        return None

    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret_key = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    computed_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()

    if not hmac.compare_digest(computed_hash, received_hash):
        return None

    user_raw = pairs.get("user")
    if not user_raw:
        return None
    return json.loads(user_raw)


def get_or_create_user(tg_id: int, username: str = "") -> sqlite3.Row:
    now = int(time.time())
    with get_db() as conn:
        row = conn.execute("SELECT * FROM users WHERE tg_id = ?", (tg_id,)).fetchone()
        if not row:
            conn.execute(
                "INSERT INTO users (tg_id, username, balance, owned_json, last_collect) VALUES (?, ?, 1000, '{}', ?)",
                (tg_id, username, now),
            )
            row = conn.execute("SELECT * FROM users WHERE tg_id = ?", (tg_id,)).fetchone()
    return row


def hourly_rate(owned: dict) -> int:
    return sum(int(owned.get(k, 0)) * v["rate"] for k, v in DRAGONS.items())


def send_message(chat_id: int, text: str) -> None:
    if not BOT_TOKEN:
        return
    requests.post(
        f"{TELEGRAM_API}/sendMessage",
        json={"chat_id": chat_id, "text": text},
        timeout=10,
    )


def send_webapp_button(chat_id: int) -> None:
    if not BOT_TOKEN:
        return
    payload = {
        "chat_id": chat_id,
        "text": "DracoMint hazır! Ejderhanı beslemek için Mini App'i aç:",
        "reply_markup": {
            "inline_keyboard": [
                [{"text": "🐉 DracoMint'i Aç", "web_app": {"url": WEB_APP_URL}}]
            ]
        },
    }
    requests.post(f"{TELEGRAM_API}/sendMessage", json=payload, timeout=10)


def handle_admin_command(chat_id: int, user_id: int, text: str) -> bool:
    parts = text.split()
    cmd = parts[0].lower() if parts else ""
    if cmd not in {"/withdrawals", "/approve", "/reject"}:
        return False

    if user_id not in ADMIN_TG_IDS:
        send_message(chat_id, "Bu komut yalnızca yetkili yöneticiye açıktır.")
        return True

    if cmd == "/withdrawals":
        with get_db() as conn:
            rows = conn.execute(
                """
                SELECT id, tg_id, dc_amount, usdt_amount, trc20_address
                FROM withdrawals
                WHERE status = 'pending'
                ORDER BY id ASC
                LIMIT 20
                """
            ).fetchall()
        if not rows:
            send_message(chat_id, "Bekleyen çekim talebi yok.")
            return True
        lines = ["Bekleyen Çekim Talepleri:"]
        for r in rows:
            lines.append(
                f"#{r['id']} • tg:{r['tg_id']} • {r['dc_amount']} DC ({r['usdt_amount']} USDT) • {r['trc20_address']}"
            )
        lines.append("Onay: /approve <id> | Red: /reject <id>")
        send_message(chat_id, "\n".join(lines))
        return True

    if len(parts) < 2 or not parts[1].isdigit():
        send_message(chat_id, f"Kullanım: {cmd} <id>")
        return True

    req_id = int(parts[1])
    with get_db() as conn:
        row = conn.execute(
            "SELECT id, tg_id, dc_amount, usdt_amount, trc20_address, status FROM withdrawals WHERE id = ?",
            (req_id,),
        ).fetchone()
        if not row:
            send_message(chat_id, f"#{req_id} numaralı talep bulunamadı.")
            return True
        if row["status"] != "pending":
            send_message(chat_id, f"#{req_id} zaten '{row['status']}' durumunda.")
            return True

        if cmd == "/approve":
            conn.execute(
                "UPDATE withdrawals SET status = 'approved' WHERE id = ? AND status = 'pending'",
                (req_id,),
            )
            send_message(
                chat_id,
                f"#{req_id} onaylandı. Manuel gönderim: {row['usdt_amount']} USDT -> {row['trc20_address']}",
            )
            send_message(
                row["tg_id"],
                f"✅ Çekim talebin #{req_id} onaylandı ({row['usdt_amount']} USDT).",
            )
        else:
            cur = conn.execute(
                "UPDATE withdrawals SET status = 'rejected' WHERE id = ? AND status = 'pending'",
                (req_id,),
            )
            if cur.rowcount > 0:
                conn.execute(
                    "UPDATE users SET balance = balance + ? WHERE tg_id = ?",
                    (row["dc_amount"], row["tg_id"]),
                )
            send_message(chat_id, f"#{req_id} reddedildi ve {row['dc_amount']} DC iade edildi.")
            send_message(
                row["tg_id"],
                f"❌ Çekim talebin #{req_id} reddedildi ve {row['dc_amount']} DC bakiyene iade edildi.",
            )
    return True


def auth_user():
    init_data = request.headers.get("X-Telegram-Init-Data", "")
    tg_user = verify_init_data(init_data)
    if not tg_user:
        return None, (jsonify({"error": "invalid_init_data"}), 401)
    user = get_or_create_user(int(tg_user["id"]), tg_user.get("username", ""))
    return user, None


@app.get("/")
def health():
    return "ok", 200


@app.post("/webhook")
def webhook():
    data = request.get_json(silent=True) or {}
    message = data.get("message") or data.get("edited_message")
    if message:
        chat_id = message["chat"]["id"]
        user_id = (message.get("from") or {}).get("id", 0)
        text = (message.get("text") or "").strip()
        if handle_admin_command(chat_id, user_id, text):
            return "ok", 200
        if text == "/start" or text.startswith("/start "):
            send_webapp_button(chat_id)
    return "ok", 200


@app.get("/api/state")
def api_state():
    user, err = auth_user()
    if err:
        return err
    owned = json.loads(user["owned_json"] or "{}")
    with get_db() as conn:
        withdrawals = [
            dict(r)
            for r in conn.execute(
                "SELECT id, dc_amount, usdt_amount, trc20_address, status, created_at FROM withdrawals WHERE tg_id = ? ORDER BY id DESC LIMIT 10",
                (user["tg_id"],),
            ).fetchall()
        ]
    return jsonify(
        {
            "tg_id": user["tg_id"],
            "balance": user["balance"],
            "hourly": hourly_rate(owned),
            "owned": owned,
            "last_collect": user["last_collect"],
            "last_spin": user["last_spin"],
            "last_daily": user["last_daily"],
            "withdrawals": withdrawals,
        }
    )


@app.post("/api/buy")
def api_buy():
    user, err = auth_user()
    if err:
        return err
    dragon_id = (request.get_json(silent=True) or {}).get("dragon_id")
    if dragon_id not in DRAGONS:
        return jsonify({"error": "invalid_dragon"}), 400
    cost = DRAGONS[dragon_id]["cost"]
    owned = json.loads(user["owned_json"] or "{}")

    with get_db() as conn:
        cur = conn.execute(
            "UPDATE users SET balance = balance - ?, owned_json = ? WHERE tg_id = ? AND balance >= ?",
            (cost, json.dumps({**owned, dragon_id: int(owned.get(dragon_id, 0)) + 1}), user["tg_id"], cost),
        )
        if cur.rowcount == 0:
            return jsonify({"error": "insufficient_balance"}), 400
    return api_state()


@app.post("/api/claim")
def api_claim():
    user, err = auth_user()
    if err:
        return err
    now = int(time.time())
    owned = json.loads(user["owned_json"] or "{}")
    hours = (now - int(user["last_collect"])) // 3600
    if hours <= 0:
        return jsonify({"error": "too_early"}), 400
    gain = hours * hourly_rate(owned)
    new_last = int(user["last_collect"]) + hours * 3600
    with get_db() as conn:
        conn.execute(
            "UPDATE users SET balance = balance + ?, last_collect = ? WHERE tg_id = ?",
            (gain, new_last, user["tg_id"]),
        )
    return api_state()


@app.post("/api/spin")
def api_spin():
    user, err = auth_user()
    if err:
        return err
    now = int(time.time())
    if now - int(user["last_spin"]) < 86400:
        return jsonify({"error": "cooldown"}), 400
    prizes = [100, 300, 500, 0]
    gain = prizes[secrets.randbelow(len(prizes))]
    with get_db() as conn:
        conn.execute(
            "UPDATE users SET balance = balance + ?, last_spin = ? WHERE tg_id = ?",
            (gain, now, user["tg_id"]),
        )
    return api_state()


@app.post("/api/withdraw")
def api_withdraw():
    user, err = auth_user()
    if err:
        return err
    body = request.get_json(silent=True) or {}
    dc_amount = int(body.get("dc_amount", 0) or 0)
    address = (body.get("trc20_address") or "").strip()

    if dc_amount < MIN_WITHDRAW_DC:
        return jsonify({"error": "min_withdraw_1000"}), 400
    if not TRC20_REGEX.match(address):
        return jsonify({"error": "invalid_trc20"}), 400

    usdt_amount = round(dc_amount / RATE_DC_PER_USDT, 4)
    now = int(time.time())

    with get_db() as conn:
        cur = conn.execute(
            "UPDATE users SET balance = balance - ? WHERE tg_id = ? AND balance >= ?",
            (dc_amount, user["tg_id"], dc_amount),
        )
        if cur.rowcount == 0:
            return jsonify({"error": "insufficient_balance"}), 400
        conn.execute(
            "INSERT INTO withdrawals (tg_id, dc_amount, usdt_amount, trc20_address, status, created_at) VALUES (?, ?, ?, ?, 'pending', ?)",
            (user["tg_id"], dc_amount, usdt_amount, address, now),
        )
    return api_state()


init_db()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
