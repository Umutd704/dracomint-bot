import hashlib, hmac, json, os, re, secrets, sqlite3, time
from urllib.parse import parse_qsl
import requests
from flask import Flask, jsonify, request
from flask_cors import CORS

app = Flask(__name__)
CORS(app, resources={r"/api/*": {"origins": "https://umutd704.github.io"}})

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
BOT_USERNAME = os.environ.get("BOT_USERNAME", "DracoMintbot").strip().lstrip("@")
WEB_APP_URL = "https://umutd704.github.io/dracomint-game2/"
TELEGRAM_API = f"https://api.telegram.org/bot{BOT_TOKEN}"
DB_PATH = os.environ.get("DB_PATH", "dracomint.db")
DEPOSIT_TRC20 = os.environ.get("DEPOSIT_TRC20", "TN6kwoyrf3KD8HRUP6ikZA92eSXpa4CpFR").strip()

ADMIN_TG_IDS = {int(x.strip()) for x in os.environ.get("ADMIN_TG_IDS", "").split(",") if x.strip().isdigit()}
RATE_DC_PER_USDT = 1000.0
MIN_DEPOSIT_USDT = 10.0
MIN_WITHDRAW_DC = 1000.0
TRC20_REGEX = re.compile(r"^T[1-9A-HJ-NP-Za-km-z]{33}$")

DRAGONS = {
    "common": {"cost": 5000.0, "rate": 3.47},
    "rare": {"cost": 25000.0, "rate": 17.36},
    "epic": {"cost": 100000.0, "rate": 69.44},
    "legendary": {"cost": 500000.0, "rate": 347.22},
}
VIP_LEVELS = [
    {"lv": 1, "min_dep": 10, "boost": 2, "dc": 1000, "vip": 0, "dragon": None, "name": "Bronz Çırak"},
    {"lv": 2, "min_dep": 25, "boost": 4, "dc": 2000, "vip": 0, "dragon": None, "name": "Gümüş Muhafız"},
    {"lv": 3, "min_dep": 50, "boost": 6, "dc": 3500, "vip": 1, "dragon": None, "name": "Altın Avcı"},
    {"lv": 4, "min_dep": 100, "boost": 8, "dc": 5000, "vip": 1, "dragon": None, "name": "Zümrüt Şövalye"},
    {"lv": 5, "min_dep": 200, "boost": 10, "dc": 8000, "vip": 2, "dragon": None, "name": "Safir Komutan"},
    {"lv": 6, "min_dep": 350, "boost": 13, "dc": 12000, "vip": 2, "dragon": "rare", "name": "Yakut Lordu"},
    {"lv": 7, "min_dep": 500, "boost": 16, "dc": 18000, "vip": 3, "dragon": None, "name": "Ametist Baron"},
    {"lv": 8, "min_dep": 750, "boost": 19, "dc": 25000, "vip": 3, "dragon": None, "name": "Obsidyen Dük"},
    {"lv": 9, "min_dep": 1000, "boost": 22, "dc": 35000, "vip": 4, "dragon": "epic", "name": "Güneş Prensi"},
    {"lv": 10, "min_dep": 1500, "boost": 26, "dc": 50000, "vip": 5, "dragon": None, "name": "Kozmik Kral"},
    {"lv": 11, "min_dep": 2500, "boost": 30, "dc": 75000, "vip": 6, "dragon": None, "name": "Efsanevi İmparator"},
    {"lv": 12, "min_dep": 4000, "boost": 35, "dc": 120000, "vip": 8, "dragon": "legendary", "name": "Ejderha Tanrısı"},
    {"lv": 13, "min_dep": 6000, "boost": 42, "dc": 200000, "vip": 12, "dragon": "legendary", "name": "Kadim Hükümdar"},
]
DAILY_SLICES = [
    {"label": "Boş", "dc": 0}, {"label": "+25 DC", "dc": 25}, {"label": "+50 DC", "dc": 50},
    {"label": "+100 DC", "dc": 100}, {"label": "+200 DC", "dc": 200}, {"label": "+500 DC", "dc": 500},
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
STREAK_REWARDS = [100, 200, 350, 500, 750, 1000, 2000]

def get_db():
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    return c

def init_db():
    with get_db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS users(
            tg_id INTEGER PRIMARY KEY, username TEXT, balance REAL NOT NULL DEFAULT 5000,
            owned_json TEXT NOT NULL DEFAULT '{}', last_collect INTEGER NOT NULL,
            last_spin INTEGER NOT NULL DEFAULT 0, vip_tickets INTEGER NOT NULL DEFAULT 0,
            total_deposited REAL NOT NULL DEFAULT 0, referrer_id INTEGER DEFAULT NULL,
            ref_bonus_claimed INTEGER NOT NULL DEFAULT 0, ref_earnings REAL NOT NULL DEFAULT 0,
            streak_day INTEGER NOT NULL DEFAULT 0, last_streak INTEGER NOT NULL DEFAULT 0,
            weekly_claimed INTEGER NOT NULL DEFAULT 0, frozen INTEGER NOT NULL DEFAULT 0,
            vip_claimed_json TEXT NOT NULL DEFAULT '[]', last_ip TEXT DEFAULT '')""")
        c.execute("""CREATE TABLE IF NOT EXISTS withdrawals(
            id INTEGER PRIMARY KEY AUTOINCREMENT, tg_id INTEGER NOT NULL, dc_amount REAL NOT NULL,
            usdt_amount REAL NOT NULL, trc20_address TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
            created_at INTEGER NOT NULL)""")
        c.execute("""CREATE TABLE IF NOT EXISTS deposits(
            id INTEGER PRIMARY KEY AUTOINCREMENT, tg_id INTEGER NOT NULL, usdt_amount REAL NOT NULL,
            txid TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', created_at INTEGER NOT NULL)""")
        c.execute("""CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT NOT NULL)""")
        for k, v in [("festival_mult", "1.25"), ("festival_active", "1"), ("bonus_active", "1")]:
            c.execute("INSERT OR IGNORE INTO settings(k,v) VALUES(?,?)", (k, v))
        for col in [
            "ALTER TABLE users ADD COLUMN vip_claimed_json TEXT NOT NULL DEFAULT '[]'",
            "ALTER TABLE users ADD COLUMN last_ip TEXT DEFAULT ''",
        ]:
            try: c.execute(col)
            except Exception: pass
def send_msg(chat_id, text, kb=None):
    if not BOT_TOKEN: return
    p = {"chat_id": chat_id, "text": text}
    if kb: p["reply_markup"] = kb
    try: requests.post(f"{TELEGRAM_API}/sendMessage", json=p, timeout=8)
    except Exception: pass

def notify_admins(text):
    for aid in ADMIN_TG_IDS: send_msg(aid, text)

def get_client_ip():
    xff = request.headers.get("X-Forwarded-For", "")
    return xff.split(",")[0].strip() if xff else (request.remote_addr or "")

def get_vip_info(total_dep):
    lv, boost = 0, 0
    for v in VIP_LEVELS:
        if total_dep >= v["min_dep"]:
            lv, boost = v["lv"], v["boost"]
    return lv, boost

def get_settings():
    with get_db() as c:
        rows = c.execute("SELECT k,v FROM settings").fetchall()
    d = {r["k"]: r["v"] for r in rows}
    return {
        "festival_active": d.get("festival_active", "1") == "1",
        "festival_mult": float(d.get("festival_mult", "1.25") or 1.25),
        "bonus_active": d.get("bonus_active", "1") == "1",
    }

def verify_init_data(init_data, max_age=86400):
    if not BOT_TOKEN or not init_data: return None
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    rh = pairs.pop("hash", None)
    if not rh: return None
    if time.time() - int(pairs.get("auth_date", "0") or 0) > max_age: return None
    dc = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    sk = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    if not hmac.compare_digest(hmac.new(sk, dc.encode(), hashlib.sha256).hexdigest(), rh): return None
    try: return json.loads(pairs.get("user", "{}"))
    except Exception: return None

def calc_hourly(owned, total_dep, cfg):
    base = sum(int(owned.get(k, 0)) * v["rate"] for k, v in DRAGONS.items())
    _, vip_boost = get_vip_info(total_dep)
    pct = 0
    if cfg["bonus_active"]:
        if all(int(owned.get(k, 0)) > 0 for k in DRAGONS): pct += 15
        pct += vip_boost
    mult = cfg["festival_mult"] if cfg["festival_active"] else 1.0
    return round(base * (1.0 + pct / 100.0) * mult, 2), pct, mult

def ensure_user(u, ip=""):
    tid = int(u["id"]); un = u.get("username", ""); now = int(time.time())
    with get_db() as c:
        row = c.execute("SELECT tg_id FROM users WHERE tg_id=?", (tid,)).fetchone()
        if not row:
            c.execute("INSERT INTO users(tg_id,username,balance,owned_json,last_collect,last_ip) VALUES(?,?,5000,'{}',?,?)", (tid, un, now, ip))
        elif ip:
            c.execute("UPDATE users SET last_ip=?, username=? WHERE tg_id=?", (ip, un, tid))
    return tid

def auth_user():
    u = verify_init_data(request.headers.get("X-Telegram-Init-Data", ""))
    return ensure_user(u, get_client_ip()) if u and "id" in u else None

def build_state(tid):
    cfg = get_settings()
    with get_db() as c:
        r = c.execute("SELECT * FROM users WHERE tg_id=?", (tid,)).fetchone()
        ref_cnt = c.execute("SELECT COUNT(*) FROM users WHERE referrer_id=?", (tid,)).fetchone()[0]
        wds = c.execute("SELECT id,dc_amount,usdt_amount,trc20_address,status FROM withdrawals WHERE tg_id=? ORDER BY id DESC LIMIT 10", (tid,)).fetchall()
        deps = c.execute("SELECT id,usdt_amount,txid,status FROM deposits WHERE tg_id=? ORDER BY id DESC LIMIT 10", (tid,)).fetchall()
    owned = json.loads(r["owned_json"] or "{}")
    tot_dep = float(r["total_deposited"] or 0)
    vip_lv, vip_boost = get_vip_info(tot_dep)
    hourly, pct, mult = calc_hourly(owned, tot_dep, cfg)
    return {
        "tg_id": tid, "username": r["username"] or f"Oyuncu_{tid}",
        "balance": round(float(r["balance"]), 2), "hourly": hourly, "boost_pct": pct,
        "festival_mult": mult if cfg["festival_active"] else 1.0, "owned": owned,
        "last_collect": int(r["last_collect"]), "last_spin": int(r["last_spin"]),
        "vip_tickets": int(r["vip_tickets"] or 0), "total_deposited": round(tot_dep, 2),
        "vip_level": vip_lv, "vip_boost": vip_boost,
        "vip_claimed": json.loads(r["vip_claimed_json"] or "[]"),
        "ref_link": f"https://t.me/{BOT_USERNAME}?start=ref_{tid}", "ref_count": ref_cnt,
        "ref_earnings": round(float(r["ref_earnings"] or 0), 2), "streak_day": int(r["streak_day"] or 0),
        "last_streak": int(r["last_streak"] or 0), "weekly_claimed": int(r["weekly_claimed"] or 0),
        "frozen": int(r["frozen"] or 0), "is_admin": tid in ADMIN_TG_IDS,
        "deposit_address": DEPOSIT_TRC20, "min_deposit": MIN_DEPOSIT_USDT,
        "withdrawals": [dict(x) for x in wds], "deposits": [dict(x) for x in deps],
    }

@app.route("/")
def health(): return "ok", 200

@app.route("/api/state")
def api_state():
    tid = auth_user()
    return (jsonify({"error": "unauthorized"}), 401) if not tid else jsonify(build_state(tid))
@app.route("/api/vip_claim", methods=["POST"])
def api_vip_claim():
    tid = auth_user()
    if not tid: return jsonify({"error": "unauthorized"}), 401
    lv = int((request.get_json(silent=True) or {}).get("level") or 0)
    cfg = next((v for v in VIP_LEVELS if v["lv"] == lv), None)
    if not cfg: return jsonify({"error": "invalid_level"}), 400
    with get_db() as c:
        r = c.execute("SELECT total_deposited,vip_claimed_json,owned_json,frozen FROM users WHERE tg_id=?", (tid,)).fetchone()
        if r["frozen"]: return jsonify({"error": "frozen"}), 403
        if float(r["total_deposited"] or 0) < cfg["min_dep"]: return jsonify({"error": "vip_locked"}), 400
        claimed = json.loads(r["vip_claimed_json"] or "[]")
        if lv in claimed: return jsonify({"error": "already_claimed"}), 400
        claimed.append(lv)
        owned = json.loads(r["owned_json"] or "{}")
        if cfg["dragon"]: owned[cfg["dragon"]] = int(owned.get(cfg["dragon"], 0)) + 1
        c.execute("UPDATE users SET balance=balance+?, vip_tickets=vip_tickets+?, owned_json=?, vip_claimed_json=? WHERE tg_id=?",
                  (cfg["dc"], cfg["vip"], json.dumps(owned), json.dumps(claimed), tid))
    return jsonify(build_state(tid))

@app.route("/api/buy", methods=["POST"])
def api_buy():
    tid = auth_user()
    if not tid: return jsonify({"error": "unauthorized"}), 401
    did = (request.get_json(silent=True) or {}).get("dragon_id", "")
    if did not in DRAGONS: return jsonify({"error": "invalid_dragon"}), 400
    cost = DRAGONS[did]["cost"]
    with get_db() as c:
        r = c.execute("SELECT balance,owned_json,frozen FROM users WHERE tg_id=?", (tid,)).fetchone()
        if r["frozen"]: return jsonify({"error": "frozen"}), 403
        if float(r["balance"]) < cost: return jsonify({"error": "insufficient_balance"}), 400
        owned = json.loads(r["owned_json"] or "{}")
        owned[did] = int(owned.get(did, 0)) + 1
        c.execute("UPDATE users SET balance=balance-?, owned_json=? WHERE tg_id=?", (cost, json.dumps(owned), tid))
    return jsonify(build_state(tid))

@app.route("/api/claim", methods=["POST"])
def api_claim():
    tid = auth_user()
    if not tid: return jsonify({"error": "unauthorized"}), 401
    now = int(time.time()); cfg = get_settings()
    with get_db() as c:
        r = c.execute("SELECT owned_json,last_collect,total_deposited,frozen FROM users WHERE tg_id=?", (tid,)).fetchone()
        if r["frozen"]: return jsonify({"error": "frozen"}), 403
        el = now - int(r["last_collect"])
        if el < 3600: return jsonify({"error": "cooldown"}), 400
        h, _, _ = calc_hourly(json.loads(r["owned_json"] or "{}"), float(r["total_deposited"] or 0), cfg)
        gain = round(min(24, el // 3600) * h, 2)
        c.execute("UPDATE users SET balance=balance+?, last_collect=? WHERE tg_id=?", (gain, now, tid))
    st = build_state(tid); st["claimed"] = gain; return jsonify(st)

@app.route("/api/streak", methods=["POST"])
def api_streak():
    tid = auth_user()
    if not tid: return jsonify({"error": "unauthorized"}), 401
    now = int(time.time())
    with get_db() as c:
        r = c.execute("SELECT streak_day,last_streak,frozen FROM users WHERE tg_id=?", (tid,)).fetchone()
        if r["frozen"]: return jsonify({"error": "frozen"}), 403
        if now - int(r["last_streak"] or 0) < 86400: return jsonify({"error": "cooldown"}), 400
        nd = (int(r["streak_day"] or 0) % 7) + 1; rew = STREAK_REWARDS[nd - 1]
        c.execute("UPDATE users SET balance=balance+?, streak_day=?, last_streak=? WHERE tg_id=?", (rew, nd, now, tid))
    st = build_state(tid); st["streak_reward"] = rew; return jsonify(st)

@app.route("/api/weekly_claim", methods=["POST"])
def api_weekly():
    tid = auth_user()
    if not tid: return jsonify({"error": "unauthorized"}), 401
    with get_db() as c:
        r = c.execute("SELECT total_deposited,weekly_claimed,frozen FROM users WHERE tg_id=?", (tid,)).fetchone()
        if r["frozen"]: return jsonify({"error": "frozen"}), 403
        if float(r["total_deposited"] or 0) < 100 or r["weekly_claimed"]: return jsonify({"error": "not_eligible"}), 400
        c.execute("UPDATE users SET vip_tickets=vip_tickets+1, weekly_claimed=1 WHERE tg_id=?", (tid,))
    return jsonify(build_state(tid))

@app.route("/api/spin", methods=["POST"])
def api_spin():
    tid = auth_user()
    if not tid: return jsonify({"error": "unauthorized"}), 401
    now = int(time.time())
    with get_db() as c:
        r = c.execute("SELECT last_spin,frozen FROM users WHERE tg_id=?", (tid,)).fetchone()
        if r["frozen"]: return jsonify({"error": "frozen"}), 403
        if now - int(r["last_spin"]) < 86400: return jsonify({"error": "cooldown"}), 400
        idx = secrets.randbelow(len(DAILY_SLICES)); sl = DAILY_SLICES[idx]
        c.execute("UPDATE users SET balance=balance+?, last_spin=? WHERE tg_id=?", (sl["dc"], now, tid))
    st = build_state(tid); st["spin_index"] = idx; st["spin_label"] = sl["label"]; return jsonify(st)

@app.route("/api/vip_spin", methods=["POST"])
def api_vip_spin():
    tid = auth_user()
    if not tid: return jsonify({"error": "unauthorized"}), 401
    with get_db() as c:
        r = c.execute("SELECT vip_tickets,owned_json,frozen FROM users WHERE tg_id=?", (tid,)).fetchone()
        if r["frozen"]: return jsonify({"error": "frozen"}), 403
        if int(r["vip_tickets"] or 0) < 1: return jsonify({"error": "no_vip_ticket"}), 400
        roll = secrets.randbelow(sum(s["weight"] for s in VIP_SLICES))
        acc, idx = 0, 0
        for i, s in enumerate(VIP_SLICES):
            acc += s["weight"]
            if roll < acc: idx = i; break
        sl = VIP_SLICES[idx]; owned = json.loads(r["owned_json"] or "{}")
        if sl["dragon"]: owned[sl["dragon"]] = int(owned.get(sl["dragon"], 0)) + 1
        c.execute("UPDATE users SET balance=balance+?, vip_tickets=vip_tickets-1, owned_json=? WHERE tg_id=?", (sl["dc"], json.dumps(owned), tid))
    st = build_state(tid); st["vip_index"] = idx; st["vip_reward"] = sl["label"]; return jsonify(st)

@app.route("/api/deposit", methods=["POST"])
def api_deposit():
    tid = auth_user()
    if not tid: return jsonify({"error": "unauthorized"}), 401
    d = request.get_json(silent=True) or {}
    usdt = float(d.get("usdt_amount") or 0); txid = str(d.get("txid") or "").strip()
    if usdt < MIN_DEPOSIT_USDT or len(txid) < 10: return jsonify({"error": "invalid_deposit"}), 400
    with get_db() as c:
        cur = c.execute("INSERT INTO deposits(tg_id,usdt_amount,txid,status,created_at) VALUES(?,?,?,'pending',?)", (tid, usdt, txid, int(time.time())))
    notify_admins(f"Yeni Yatırım #{cur.lastrowid} | {tid} | {usdt} USDT | {txid}")
    return jsonify(build_state(tid))

@app.route("/api/withdraw", methods=["POST"])
def api_withdraw():
    tid = auth_user()
    if not tid: return jsonify({"error": "unauthorized"}), 401
    d = request.get_json(silent=True) or {}
    dc = float(d.get("dc_amount") or 0); addr = str(d.get("trc20_address") or "").strip()
    if dc < MIN_WITHDRAW_DC or not TRC20_REGEX.match(addr): return jsonify({"error": "invalid_withdraw"}), 400
    usdt = round(dc / RATE_DC_PER_USDT, 2)
    with get_db() as c:
        r = c.execute("SELECT balance,frozen FROM users WHERE tg_id=?", (tid,)).fetchone()
        if r["frozen"]: return jsonify({"error": "frozen"}), 403
        if float(r["balance"]) < dc: return jsonify({"error": "insufficient_balance"}), 400
        c.execute("UPDATE users SET balance=balance-? WHERE tg_id=?", (dc, tid))
        cur = c.execute("INSERT INTO withdrawals(tg_id,dc_amount,usdt_amount,trc20_address,status,created_at) VALUES(?,?,?,?,'pending',?)", (tid, dc, usdt, addr, int(time.time())))
    notify_admins(f"Yeni Çekim #{cur.lastrowid} | {tid} | {usdt} USDT | {addr}")
    return jsonify(build_state(tid))

@app.route("/api/admin/overview")
def api_admin_overview():
    tid = auth_user()
    if not tid or tid not in ADMIN_TG_IDS: return jsonify({"error": "forbidden"}), 403
    q = f"%{(request.args.get('q') or '').strip()}%"
    with get_db() as c:
        u_cnt = c.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        tot_dep = c.execute("SELECT COALESCE(SUM(total_deposited),0) FROM users").fetchone()[0]
        tot_bal = c.execute("SELECT COALESCE(SUM(balance),0) FROM users").fetchone()[0]
        deps = c.execute("SELECT * FROM deposits WHERE status='pending' ORDER BY id ASC").fetchall()
        wds = c.execute("SELECT * FROM withdrawals WHERE status='pending' ORDER BY id ASC").fetchall()
        users = c.execute("SELECT tg_id,username,balance,vip_tickets,total_deposited,owned_json,frozen,last_ip FROM users WHERE CAST(tg_id AS TEXT) LIKE ? OR username LIKE ? OR last_ip LIKE ? ORDER BY total_deposited DESC LIMIT 50", (q, q, q)).fetchall()
    return jsonify({
        "users_count": u_cnt, "total_deposited": round(float(tot_dep), 2), "total_balance": round(float(tot_bal), 2),
        "settings": get_settings(), "deposits": [dict(x) for x in deps], "withdrawals": [dict(x) for x in wds],
        "users": [dict(x) for x in users],
    })

@app.route("/api/admin/action", methods=["POST"])
def api_admin_action():
    tid = auth_user()
    if not tid or tid not in ADMIN_TG_IDS: return jsonify({"error": "forbidden"}), 403
    d = request.get_json(silent=True) or {}; act = d.get("action", ""); iid = int(d.get("id") or 0)
    with get_db() as c:
        if act == "approve_dep":
            r = c.execute("SELECT tg_id,usdt_amount FROM deposits WHERE id=? AND status='pending'", (iid,)).fetchone()
            if r:
                usdt = float(r["usdt_amount"]); u = c.execute("SELECT referrer_id,ref_bonus_claimed FROM users WHERE tg_id=?", (r["tg_id"],)).fetchone()
                c.execute("UPDATE deposits SET status='approved' WHERE id=?", (iid,))
                c.execute("UPDATE users SET balance=balance+?, vip_tickets=vip_tickets+?, total_deposited=total_deposited+? WHERE tg_id=?", (usdt * RATE_DC_PER_USDT, int(usdt // 100), usdt, r["tg_id"]))
                if u and u["referrer_id"] and not u["ref_bonus_claimed"]:
                    comm = round(usdt * 0.30 * RATE_DC_PER_USDT, 2)
                    c.execute("UPDATE users SET balance=balance+?, ref_earnings=ref_earnings+? WHERE tg_id=?", (comm, usdt * 0.30, u["referrer_id"]))
                    c.execute("UPDATE users SET balance=balance+2500, ref_bonus_claimed=1 WHERE tg_id=?", (r["tg_id"],))
        elif act == "reject_dep":
            c.execute("UPDATE deposits SET status='rejected' WHERE id=? AND status='pending'", (iid,))
        elif act == "approve_w":
            c.execute("UPDATE withdrawals SET status='approved' WHERE id=? AND status='pending'", (iid,))
        elif act == "reject_w":
            r = c.execute("SELECT tg_id,dc_amount FROM withdrawals WHERE id=? AND status='pending'", (iid,)).fetchone()
            if r:
                c.execute("UPDATE withdrawals SET status='rejected' WHERE id=?", (iid,))
                c.execute("UPDATE users SET balance=balance+? WHERE tg_id=?", (r["dc_amount"], r["tg_id"]))
        elif act == "user_edit":
            t = int(d.get("target_id") or 0)
            if t:
                owned = json.loads((c.execute("SELECT owned_json FROM users WHERE tg_id=?", (t,)).fetchone() or {"owned_json": "{}"})["owned_json"] or "{}")
                if d.get("dragon"): owned[d["dragon"]] = int(owned.get(d["dragon"], 0)) + 1
                c.execute("UPDATE users SET balance=balance+?, vip_tickets=vip_tickets+?, total_deposited=total_deposited+?, owned_json=? WHERE tg_id=?",
                          (float(d.get("dc") or 0), int(d.get("vip") or 0), float(d.get("dep") or 0), json.dumps(owned), t))
        elif act == "toggle_freeze":
            c.execute("UPDATE users SET frozen=CASE WHEN frozen=1 THEN 0 ELSE 1 END WHERE tg_id=?", (int(d.get("target_id") or 0),))
        elif act == "settings":
            for k in ("festival_active", "bonus_active"):
                if k in d: c.execute("INSERT OR REPLACE INTO settings(k,v) VALUES(?,?)", (k, "1" if d[k] else "0"))
            if "festival_mult" in d: c.execute("INSERT OR REPLACE INTO settings(k,v) VALUES('festival_mult',?)", (str(float(d["festival_mult"])),))
    return jsonify({"ok": True})

@app.route("/webhook", methods=["POST"])
def webhook():
    upd = request.get_json(silent=True) or {}; msg = upd.get("message") or {}
    text = (msg.get("text") or "").strip(); cid = (msg.get("chat") or {}).get("id"); fid = (msg.get("from") or {}).get("id")
    if cid and text.startswith("/start"):
        parts = text.split()
        if len(parts) > 1 and parts[1].startswith("ref_") and fid:
            try:
                ref_id = int(parts[1].replace("ref_", ""))
                if ref_id != fid:
                    with get_db() as c:
                        ensure_user({"id": fid, "username": (msg.get("from") or {}).get("username", "")})
                        c.execute("UPDATE users SET referrer_id=? WHERE tg_id=? AND referrer_id IS NULL", (ref_id, fid))
            except Exception: pass
        kb = {"inline_keyboard": [[{"text": "DracoMint Çiftliği", "web_app": {"url": WEB_APP_URL}}]]}
        send_msg(cid, "DracoMint Ejderha Çiftliğine hoş geldin!", kb)
    return "ok", 200

init_db()
if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
