import hashlib, hmac, json, os, re, secrets, sqlite3, time
from datetime import datetime
from urllib.parse import parse_qsl
import requests
from flask import Flask, g, jsonify, request
from flask_cors import CORS

app = Flask(__name__)
CORS(app, resources={r"/api/*": {"origins": "https://umutd704.github.io"}})

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
BOT_USERNAME = os.environ.get("BOT_USERNAME", "DracoMintbot").strip().lstrip("@")
CHANNEL_USERNAME = os.environ.get("CHANNEL_USERNAME", "@DracoMintTurkiye").strip()
WEB_APP_URL = "https://umutd704.github.io/dracomint-game2/"
TELEGRAM_API = f"https://api.telegram.org/bot{BOT_TOKEN}"
DB_PATH = os.environ.get("DB_PATH", "dracomint.db")
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
IS_PG = DATABASE_URL.startswith("postgres")
if IS_PG:
    import psycopg2
    from psycopg2.extras import DictCursor

DEPOSIT_TRC20 = os.environ.get("DEPOSIT_TRC20", "TN6kwoyrf3KD8HRUP6ikZA92eSXpa4CpFR").strip()
ADMIN_TG_IDS = {int(x.strip()) for x in os.environ.get("ADMIN_TG_IDS", "").split(",") if x.strip().isdigit()}
SUPPORT_TG_IDS = {int(x.strip()) for x in os.environ.get("SUPPORT_TG_IDS", "").split(",") if x.strip().isdigit()}
SUPPORT_DAILY_CAP = 50000.0
RATE_DC_PER_USDT, MIN_DEPOSIT_USDT, MIN_WITHDRAW_DC = 1000.0, 10.0, 25000.0
EGG_COST_DC, MAX_DRAGON_LEVEL = 15000.0, 5
TRC20_REGEX = re.compile(r"^T[1-9A-HJ-NP-Za-km-z]{33}$")

DRAGONS = {
    "common": {"name": "Alev Kanat", "cost": 5000.0, "rate": 5.0, "power": 15},
    "rare": {"name": "Buzul Pençe", "cost": 25000.0, "rate": 25.0, "power": 75},
    "epic": {"name": "Yıldırım Lordu", "cost": 100000.0, "rate": 95.0, "power": 300},
    "mythic": {"name": "Gölge Anka", "cost": 250000.0, "rate": 235.0, "power": 750},
    "legendary": {"name": "Altın Solaris", "cost": 500000.0, "rate": 465.0, "power": 1600},
    "celestial": {"name": "Kozmik Leviathan", "cost": 1000000.0, "rate": 930.0, "power": 3500},
}
EGG_POOL = [("common", 550), ("rare", 320), ("epic", 95), ("mythic", 25), ("legendary", 8), ("celestial", 2)]
VIP_LEVELS = [
    {"lv": 1, "min_dep": 10, "boost": 2, "dc": 1000, "vip": 0, "dragon": None},
    {"lv": 2, "min_dep": 25, "boost": 4, "dc": 2000, "vip": 0, "dragon": None},
    {"lv": 3, "min_dep": 50, "boost": 6, "dc": 3500, "vip": 1, "dragon": None},
    {"lv": 4, "min_dep": 100, "boost": 8, "dc": 5000, "vip": 1, "dragon": None},
    {"lv": 5, "min_dep": 200, "boost": 10, "dc": 8000, "vip": 2, "dragon": None},
    {"lv": 6, "min_dep": 350, "boost": 13, "dc": 12000, "vip": 2, "dragon": "rare"},
    {"lv": 7, "min_dep": 500, "boost": 16, "dc": 18000, "vip": 3, "dragon": None},
    {"lv": 8, "min_dep": 750, "boost": 19, "dc": 25000, "vip": 3, "dragon": None},
    {"lv": 9, "min_dep": 1000, "boost": 22, "dc": 35000, "vip": 4, "dragon": "epic"},
    {"lv": 10, "min_dep": 1500, "boost": 26, "dc": 50000, "vip": 5, "dragon": "mythic"},
    {"lv": 11, "min_dep": 2500, "boost": 30, "dc": 75000, "vip": 6, "dragon": None},
    {"lv": 12, "min_dep": 4000, "boost": 35, "dc": 120000, "vip": 8, "dragon": "legendary"},
    {"lv": 13, "min_dep": 6000, "boost": 42, "dc": 200000, "vip": 12, "dragon": "celestial"},
]
VIP_SLICES = [
    {"label": "+1.000 DC", "dc": 1000, "dragon": None, "weight": 440},
    {"label": "+2.500 DC", "dc": 2500, "dragon": None, "weight": 280},
    {"label": "+5.000 DC", "dc": 5000, "dragon": None, "weight": 150},
    {"label": "+10.000 DC", "dc": 10000, "dragon": None, "weight": 85},
    {"label": "Buzul Pençe", "dc": 0, "dragon": "rare", "weight": 25},
    {"label": "Yıldırım Lordu", "dc": 0, "dragon": "epic", "weight": 15},
    {"label": "Altın Solaris", "dc": 0, "dragon": "legendary", "weight": 5},
]
STREAK_REWARDS = [100, 200, 350, 500, 750, 1000, 2000]

class DBWrap:
    def __init__(self):
        self.in_req = False
        try:
            self.conn = getattr(g, "_db_conn", None)
            self.in_req = True
        except RuntimeError:
            self.conn = None
        if self.conn is None or getattr(self.conn, "closed", 0):
            if IS_PG:
                self.conn = psycopg2.connect(DATABASE_URL)
            else:
                self.conn = sqlite3.connect(DB_PATH)
                self.conn.row_factory = sqlite3.Row
            if self.in_req:
                g._db_conn = self.conn

    def __enter__(self): return self
    def __exit__(self, exc_type, exc, tb):
        if exc_type: self.conn.rollback()
        else: self.conn.commit()
        if not self.in_req:
            self.conn.close()

    def execute(self, sql, params=()):
        if IS_PG:
            sql = sql.replace("?", "%s")
            sql = sql.replace("INSERT OR IGNORE INTO settings(k,v) VALUES(%s,%s)", "INSERT INTO settings(k,v) VALUES(%s,%s) ON CONFLICT (k) DO NOTHING")
            sql = sql.replace("INSERT OR REPLACE INTO settings(k,v) VALUES(%s,%s)", "INSERT INTO settings(k,v) VALUES(%s,%s) ON CONFLICT (k) DO UPDATE SET v=EXCLUDED.v")
            cur = self.conn.cursor(cursor_factory=DictCursor)
            cur.execute(sql, params)
            return cur
        return self.conn.execute(sql, params)

@app.teardown_appcontext
def close_req_db(exc=None):
    conn = g.pop("_db_conn", None)
    if conn is not None and not getattr(conn, "closed", 0):
        conn.close()

def get_db(): return DBWrap()
def cur_month(): return datetime.utcnow().strftime("%Y-%m")
def cur_day(): return datetime.utcnow().strftime("%Y-%m-%d")
def cur_week(): return datetime.utcnow().strftime("%Y-W%W")

def init_db():
    pk = "SERIAL PRIMARY KEY" if IS_PG else "INTEGER PRIMARY KEY AUTOINCREMENT"
    uid_t = "BIGINT" if IS_PG else "INTEGER"
    with get_db() as c:
        c.execute(f"""CREATE TABLE IF NOT EXISTS users(
            tg_id {uid_t} PRIMARY KEY, username TEXT, balance REAL NOT NULL DEFAULT 5000,
            owned_json TEXT NOT NULL DEFAULT '{{}}', levels_json TEXT NOT NULL DEFAULT '{{}}',
            last_collect INTEGER NOT NULL, last_spin INTEGER NOT NULL DEFAULT 0,
            last_boss INTEGER NOT NULL DEFAULT 0, vip_tickets INTEGER NOT NULL DEFAULT 0,
            total_deposited REAL NOT NULL DEFAULT 0, referrer_id {uid_t} DEFAULT NULL,
            ref_bonus_claimed INTEGER NOT NULL DEFAULT 0, ref_earnings REAL NOT NULL DEFAULT 0,
            streak_day INTEGER NOT NULL DEFAULT 0, last_streak INTEGER NOT NULL DEFAULT 0,
            weekly_claimed INTEGER NOT NULL DEFAULT 0, frozen INTEGER NOT NULL DEFAULT 0,
            vip_claimed_json TEXT NOT NULL DEFAULT '[]', last_ip TEXT DEFAULT '',
            created_at INTEGER NOT NULL DEFAULT 0, last_active INTEGER NOT NULL DEFAULT 0,
            monthly_earned REAL NOT NULL DEFAULT 0, month_key TEXT DEFAULT '',
            quests_json TEXT NOT NULL DEFAULT '{{}}',
            clan_id INTEGER NOT NULL DEFAULT 0, arena_pts INTEGER NOT NULL DEFAULT 0,
            pvp_day TEXT DEFAULT '', pvp_used INTEGER NOT NULL DEFAULT 0,
            farm_level INTEGER NOT NULL DEFAULT 1, chests_pending INTEGER NOT NULL DEFAULT 0,
            avatar_data TEXT DEFAULT '', tg_task_claimed INTEGER NOT NULL DEFAULT 0)""")
        c.execute(f"""CREATE TABLE IF NOT EXISTS clans(
            id {pk}, name TEXT UNIQUE NOT NULL, leader_id {uid_t} NOT NULL, created_at INTEGER NOT NULL)""")
        c.execute(f"""CREATE TABLE IF NOT EXISTS withdrawals(
            id {pk}, tg_id {uid_t} NOT NULL, dc_amount REAL NOT NULL,
            usdt_amount REAL NOT NULL, trc20_address TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
            created_at INTEGER NOT NULL)""")
        c.execute(f"""CREATE TABLE IF NOT EXISTS deposits(
            id {pk}, tg_id {uid_t} NOT NULL, usdt_amount REAL NOT NULL,
            txid TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', created_at INTEGER NOT NULL)""")
        c.execute("""CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT NOT NULL)""")
        c.execute(f"""CREATE TABLE IF NOT EXISTS econ_logs(
            id {pk}, kind TEXT NOT NULL, amount REAL NOT NULL, created_at INTEGER NOT NULL)""")
        c.execute(f"""CREATE TABLE IF NOT EXISTS admin_logs(
            id {pk}, admin_id {uid_t} NOT NULL, role TEXT NOT NULL,
            action TEXT NOT NULL, target_id {uid_t} DEFAULT 0, amount REAL DEFAULT 0,
            reason TEXT DEFAULT '', created_at INTEGER NOT NULL)""")
        defaults = {
            "festival_mult": "1.15", "festival_active": "1", "bonus_active": "1",
            "season_start": "2027-01-01", "season_end": "2027-01-31",
            "announcement": "Ejderha Sezonu aktif! Yumurta aç, ejderhanı yükselt ve Günlük Boss'u yen.",
            "daily_wheel_dc": "0,25,50,100,200,500",
            "q_daily_claim": "250", "q_daily_spin": "200", "q_weekly_buy": "1500",
        }
        for k, v in defaults.items():
            c.execute("INSERT OR IGNORE INTO settings(k,v) VALUES(?,?)", (k, v))
    for col in [
        "ALTER TABLE users ADD COLUMN clan_id INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE users ADD COLUMN arena_pts INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE users ADD COLUMN pvp_day TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN pvp_used INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE users ADD COLUMN farm_level INTEGER NOT NULL DEFAULT 1",
        "ALTER TABLE users ADD COLUMN chests_pending INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE users ADD COLUMN avatar_data TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN tg_task_claimed INTEGER NOT NULL DEFAULT 0",
    ]:
        try:
            with get_db() as c: c.execute(col)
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

def get_role(tid):
    if tid in ADMIN_TG_IDS: return "owner"
    if tid in SUPPORT_TG_IDS: return "support"
    return "player"

def log_econ(conn, kind, amount):
    if amount > 0:
        conn.execute("INSERT INTO econ_logs(kind,amount,created_at) VALUES(?,?,?)", (kind, float(amount), int(time.time())))

def log_admin(conn, admin_id, role, action, target_id=0, amount=0, reason=""):
    conn.execute("INSERT INTO admin_logs(admin_id,role,action,target_id,amount,reason,created_at) VALUES(?,?,?,?,?,?,?)",
                 (admin_id, role, action, target_id, float(amount), reason[:180], int(time.time())))

def add_monthly_gain(conn, tid, amount):
    if amount <= 0: return
    mk = cur_month()
    r = conn.execute("SELECT month_key,monthly_earned FROM users WHERE tg_id=?", (tid,)).fetchone()
    prev = float(r["monthly_earned"] or 0) if (r and r["month_key"] == mk) else 0.0
    conn.execute("UPDATE users SET monthly_earned=?, month_key=? WHERE tg_id=?", (round(prev + amount, 2), mk, tid))

def get_settings():
    with get_db() as c:
        d = {r["k"]: r["v"] for r in c.execute("SELECT k,v FROM settings").fetchall()}
    vals = [int(x.strip()) for x in d.get("daily_wheel_dc", "0,25,50,100,200,500").split(",") if x.strip().isdigit()]
    while len(vals) < 6: vals.append(50)
    return {
        "festival_active": d.get("festival_active", "1") == "1",
        "festival_mult": float(d.get("festival_mult", "1.15") or 1.15),
        "bonus_active": d.get("bonus_active", "1") == "1",
        "season_start": d.get("season_start", "2027-01-01"),
        "season_end": d.get("season_end", "2027-01-31"),
        "announcement": d.get("announcement", ""),
        "daily_wheel_dc": vals[:6],
        "q_daily_claim": int(d.get("q_daily_claim", "250") or 250),
        "q_daily_spin": int(d.get("q_daily_spin", "200") or 200),
        "q_weekly_buy": int(d.get("q_weekly_buy", "1500") or 1500),
    }

def verify_init_data(init_data, max_age=86400):
    if not BOT_TOKEN or not init_data: return None
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    rh = pairs.pop("hash", None)
    if not rh or time.time() - int(pairs.get("auth_date", "0") or 0) > max_age: return None
    dc = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    sk = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    if not hmac.compare_digest(hmac.new(sk, dc.encode(), hashlib.sha256).hexdigest(), rh): return None
    try: return json.loads(pairs.get("user", "{}"))
    except Exception: return None

def get_vip_info(total_dep):
    lv, boost = 0, 0
    for v in VIP_LEVELS:
        if total_dep >= v["min_dep"]: lv, boost = v["lv"], v["boost"]
    return lv, boost

def calc_hourly_and_power(owned, levels, total_dep, cfg):
    base_h, total_p = 0.0, 0
    for k, v in DRAGONS.items():
        cnt = int(owned.get(k, 0))
        if cnt <= 0: continue
        lv = max(1, min(MAX_DRAGON_LEVEL, int(levels.get(k, 1))))
        base_h += cnt * v["rate"] * (1.0 + (lv - 1) * 0.15)
        total_p += int(cnt * v["power"] * (1.0 + (lv - 1) * 0.25))
    _, vb = get_vip_info(total_dep)
    pct = (15 if all(int(owned.get(k, 0)) > 0 for k in DRAGONS) else 0) + vb if cfg["bonus_active"] else 0
    mult = cfg["festival_mult"] if cfg["festival_active"] else 1.0
    return round(base_h * (1.0 + pct / 100.0) * mult, 2), pct, mult, total_p

def ensure_user(u, ip=""):
    tid = int(u["id"]); un = u.get("username", ""); now = int(time.time())
    with get_db() as c:
        if not c.execute("SELECT tg_id FROM users WHERE tg_id=?", (tid,)).fetchone():
            c.execute("INSERT INTO users(tg_id,username,balance,owned_json,levels_json,last_collect,last_ip,created_at,last_active,month_key) VALUES(?,?,5000,'{}','{}',?,?,?,?,?)",
                      (tid, un, now, ip, now, now, cur_month()))
        else:
            c.execute("UPDATE users SET last_ip=?, username=?, last_active=? WHERE tg_id=?", (ip, un, now, tid))
    return tid

def auth_user():
    u = verify_init_data(request.headers.get("X-Telegram-Init-Data", ""))
    return ensure_user(u, get_client_ip()) if u and "id" in u else None

def build_state(tid):
    cfg = get_settings(); mk = cur_month(); now = int(time.time())
    staff_ids = ADMIN_TG_IDS | SUPPORT_TG_IDS
    with get_db() as c:
        r = c.execute("SELECT * FROM users WHERE tg_id=?", (tid,)).fetchone()
        owned = json.loads(r["owned_json"] or "{}")
        levels = json.loads(r["levels_json"] or "{}")
        tot_dep = float(r["total_deposited"] or 0)
        hourly, pct, mult, total_power = calc_hourly_and_power(owned, levels, tot_dep, cfg)
        all_clans = c.execute("""
            SELECT cl.id, cl.name, cl.leader_id, COUNT(u.tg_id) as mcnt
            FROM clans cl LEFT JOIN users u ON u.clan_id = cl.id
            GROUP BY cl.id, cl.name, cl.leader_id""").fetchall()
        clan_list = []
        for cl in all_clans:
            ms = c.execute("SELECT owned_json, levels_json, total_deposited FROM users WHERE clan_id=?", (cl["id"],)).fetchall()
            cp = sum(calc_hourly_and_power(json.loads(m["owned_json"] or "{}"), json.loads(m["levels_json"] or "{}"), float(m["total_deposited"] or 0), cfg)[3] for m in ms)
            clan_list.append({"id": cl["id"], "name": cl["name"], "leader_id": cl["leader_id"], "members": cl["mcnt"], "power": cp})
        clan_list.sort(key=lambda x: x["power"], reverse=True)
        top3_ids = {x["id"] for x in clan_list[:3]}
        my_clan_id = int(r["clan_id"] or 0)
        if my_clan_id in top3_ids:
            pct += 10
            hourly = round(hourly * 1.10, 2)
        my_clan = next((x for x in clan_list if x["id"] == my_clan_id), None)
        el = min(now - int(r["last_collect"]), 259200)
        auto_gain = round((el / 3600.0) * hourly, 2) if (el >= 60 and hourly > 0 and not r["frozen"]) else 0.0
        if auto_gain > 0:
            q_tmp = json.loads(r["quests_json"] or "{}")
            q_tmp["d_claim_done"] = cur_day()
            c.execute("UPDATE users SET balance=balance+?, last_collect=?, quests_json=? WHERE tg_id=?", (auto_gain, now, json.dumps(q_tmp), tid))
            log_econ(c, "mint", auto_gain); add_monthly_gain(c, tid, auto_gain)
            r = c.execute("SELECT * FROM users WHERE tg_id=?", (tid,)).fetchone()
        ref_cnt = c.execute("SELECT COUNT(*) FROM users WHERE referrer_id=?", (tid,)).fetchone()[0]
        wds = c.execute("SELECT id,dc_amount,usdt_amount,trc20_address,status FROM withdrawals WHERE tg_id=? ORDER BY id DESC LIMIT 10", (tid,)).fetchall()
        deps = c.execute("SELECT id,usdt_amount,txid,status FROM deposits WHERE tg_id=? ORDER BY id DESC LIMIT 10", (tid,)).fetchall()
        lb_raw = c.execute("SELECT username,tg_id,monthly_earned,total_deposited FROM users WHERE month_key=? ORDER BY monthly_earned DESC LIMIT 30", (mk,)).fetchall()
        lb = [x for x in lb_raw if int(x["tg_id"]) not in staff_ids][:15]
        arena_raw = c.execute("SELECT username, tg_id, arena_pts FROM users WHERE arena_pts > 0 ORDER BY arena_pts DESC LIMIT 25").fetchall()
        arena_lb = [x for x in arena_raw if int(x["tg_id"]) not in staff_ids][:10]
    vip_lv, vip_boost = get_vip_info(tot_dep)
    fl = max(1, int(r["farm_level"] or 1))
    q = json.loads(r["quests_json"] or "{}"); dkey, wkey = cur_day(), cur_week()
    quests = [
        {"id": "d_claim", "type": "Günlük", "title": "Çiftlikten üretim kazan", "reward": cfg["q_daily_claim"], "done": q.get("d_claim_done") == dkey, "claimed": q.get("d_claim_clm") == dkey},
        {"id": "d_spin", "type": "Günlük", "title": "Ücretsiz çarkı çevir", "reward": cfg["q_daily_spin"], "done": q.get("d_spin_done") == dkey, "claimed": q.get("d_spin_clm") == dkey},
        {"id": "w_buy", "type": "Haftalık", "title": "Ejderha al veya yumurta aç", "reward": cfg["q_weekly_buy"], "done": q.get("w_buy_done") == wkey, "claimed": q.get("w_buy_clm") == wkey},
    ]
    return {
        "tg_id": tid, "username": r["username"] or f"Oyuncu_{tid}", "role": get_role(tid),
        "balance": round(float(r["balance"]), 2), "hourly": hourly, "boost_pct": pct, "auto_gain": auto_gain,
        "total_power": total_power, "owned": owned, "levels": levels, "egg_cost": EGG_COST_DC,
        "farm_level": fl, "farm_cap": fl * 5, "expand_cost": fl * 15000,
        "chests_pending": int(r["chests_pending"] or 0), "avatar_data": r["avatar_data"] or "",
        "tg_task_claimed": bool(r["tg_task_claimed"]), "channel_username": CHANNEL_USERNAME,
        "last_collect": int(r["last_collect"]), "last_spin": int(r["last_spin"]), "last_boss": int(r["last_boss"] or 0),
        "vip_tickets": int(r["vip_tickets"] or 0), "total_deposited": round(tot_dep, 2),
        "vip_level": vip_lv, "vip_boost": vip_boost, "vip_claimed": json.loads(r["vip_claimed_json"] or "[]"),
        "ref_link": f"https://t.me/{BOT_USERNAME}?start=ref_{tid}", "ref_count": ref_cnt,
        "ref_earnings": round(float(r["ref_earnings"] or 0), 2), "streak_day": int(r["streak_day"] or 0),
        "last_streak": int(r["last_streak"] or 0), "announcement": cfg["announcement"],
        "season_start": cfg["season_start"], "season_end": cfg["season_end"],
        "daily_wheel_dc": cfg["daily_wheel_dc"], "quests": quests,
        "leaderboard": [{"name": x["username"] or f"ID_{x['tg_id']}", "earned": round(float(x["monthly_earned"] or 0), 2), "vip": get_vip_info(float(x["total_deposited"] or 0))[0]} for x in lb],
        "my_clan": my_clan, "clan_bonus": my_clan_id in top3_ids, "top_clans": clan_list[:10],
        "arena_pts": int(r["arena_pts"] or 0),
        "pvp_left": max(0, 3 - (int(r["pvp_used"] or 0) if r["pvp_day"] == dkey else 0)),
        "arena_lb": [{"name": x["username"] or f"ID_{x['tg_id']}", "pts": int(x["arena_pts"] or 0)} for x in arena_lb],
        "deposit_address": DEPOSIT_TRC20, "min_deposit": MIN_DEPOSIT_USDT,
        "withdrawals": [dict(x) for x in wds], "deposits": [dict(x) for x in deps],
    }
@app.route("/")
def health(): return "ok", 200

@app.route("/api/state")
def api_state():
    tid = auth_user()
    return (jsonify({"error": "unauthorized"}), 401) if not tid else jsonify(build_state(tid))

@app.route("/api/buy", methods=["POST"])
def api_buy():
    tid = auth_user()
    if not tid: return jsonify({"error": "unauthorized"}), 401
    did = (request.get_json(silent=True) or {}).get("dragon_id", "")
    if did not in DRAGONS: return jsonify({"error": "invalid_dragon"}), 400
    cost = DRAGONS[did]["cost"]
    with get_db() as c:
        r = c.execute("SELECT balance,owned_json,quests_json,frozen,farm_level FROM users WHERE tg_id=?", (tid,)).fetchone()
        if r["frozen"]: return jsonify({"error": "frozen"}), 403
        if float(r["balance"]) < cost: return jsonify({"error": "insufficient_balance"}), 400
        owned = json.loads(r["owned_json"] or "{}")
        if sum(int(v) for v in owned.values()) >= max(1, int(r["farm_level"] or 1)) * 5:
            return jsonify({"error": "Çiftlik dolu! Önce çiftliğini büyüt."}), 400
        owned[did] = int(owned.get(did, 0)) + 1
        q = json.loads(r["quests_json"] or "{}"); q["w_buy_done"] = cur_week()
        c.execute("UPDATE users SET balance=balance-?, owned_json=?, quests_json=? WHERE tg_id=?", (cost, json.dumps(owned), json.dumps(q), tid))
        log_econ(c, "spend", cost)
    return jsonify(build_state(tid))

@app.route("/api/expand_farm", methods=["POST"])
def api_expand_farm():
    tid = auth_user()
    if not tid: return jsonify({"error": "unauthorized"}), 401
    with get_db() as c:
        r = c.execute("SELECT balance,farm_level,frozen FROM users WHERE tg_id=?", (tid,)).fetchone()
        if r["frozen"]: return jsonify({"error": "frozen"}), 403
        fl = max(1, int(r["farm_level"] or 1))
        cost = fl * 15000
        if float(r["balance"]) < cost: return jsonify({"error": "insufficient_balance"}), 400
        c.execute("UPDATE users SET balance=balance-?, farm_level=? WHERE tg_id=?", (cost, fl + 1, tid))
        log_econ(c, "spend", cost)
    return jsonify(build_state(tid))

@app.route("/api/open_chest", methods=["POST"])
def api_open_chest():
    tid = auth_user()
    if not tid: return jsonify({"error": "unauthorized"}), 401
    with get_db() as c:
        r = c.execute("SELECT chests_pending,owned_json,frozen FROM users WHERE tg_id=?", (tid,)).fetchone()
        if r["frozen"] or int(r["chests_pending"] or 0) < 1: return jsonify({"error": "Sandık yok"}), 400
        owned = json.loads(r["owned_json"] or "{}")
        owned["common"] = int(owned.get("common", 0)) + 1
        c.execute("UPDATE users SET balance=balance+10000, chests_pending=chests_pending-1, owned_json=? WHERE tg_id=?", (json.dumps(owned), tid))
        log_econ(c, "mint", 10000); add_monthly_gain(c, tid, 10000)
    st = build_state(tid); st["chest_opened"] = True; return jsonify(st)

@app.route("/api/set_avatar", methods=["POST"])
def api_set_avatar():
    tid = auth_user()
    if not tid: return jsonify({"error": "unauthorized"}), 401
    av = str((request.get_json(silent=True) or {}).get("avatar") or "").strip()
    if len(av) > 65000: return jsonify({"error": "Görsel çok büyük"}), 400
    with get_db() as c:
        c.execute("UPDATE users SET avatar_data=? WHERE tg_id=?", (av, tid))
    return jsonify(build_state(tid))

@app.route("/api/verify_channel", methods=["POST"])
def api_verify_channel():
    tid = auth_user()
    if not tid: return jsonify({"error": "unauthorized"}), 401
    with get_db() as c:
        r = c.execute("SELECT tg_task_claimed,frozen FROM users WHERE tg_id=?", (tid,)).fetchone()
        if r["frozen"]: return jsonify({"error": "frozen"}), 403
        if int(r["tg_task_claimed"] or 0) == 1: return jsonify({"error": "Ödül zaten alındı"}), 400
    try:
        resp = requests.get(f"{TELEGRAM_API}/getChatMember", params={"chat_id": CHANNEL_USERNAME, "user_id": tid}, timeout=8).json()
        status = (resp.get("result") or {}).get("status", "")
        if status not in ("member", "administrator", "creator"):
            return jsonify({"error": f"Önce {CHANNEL_USERNAME} kanalına katılmalısın!"}), 400
    except Exception:
        return jsonify({"error": "Kanal doğrulanamadı, biraz sonra tekrar dene."}), 400
    with get_db() as c:
        c.execute("UPDATE users SET balance=balance+2500, tg_task_claimed=1 WHERE tg_id=?", (tid,))
        log_econ(c, "mint", 2500); add_monthly_gain(c, tid, 2500)
    return jsonify(build_state(tid))

@app.route("/api/upgrade", methods=["POST"])
def api_upgrade():
    tid = auth_user()
    if not tid: return jsonify({"error": "unauthorized"}), 401
    did = (request.get_json(silent=True) or {}).get("dragon_id", "")
    if did not in DRAGONS: return jsonify({"error": "invalid_dragon"}), 400
    with get_db() as c:
        r = c.execute("SELECT balance,owned_json,levels_json,frozen FROM users WHERE tg_id=?", (tid,)).fetchone()
        if r["frozen"]: return jsonify({"error": "frozen"}), 403
        owned = json.loads(r["owned_json"] or "{}")
        if int(owned.get(did, 0)) < 1: return jsonify({"error": "not_owned"}), 400
        levels = json.loads(r["levels_json"] or "{}")
        cur_lv = max(1, int(levels.get(did, 1)))
        if cur_lv >= MAX_DRAGON_LEVEL: return jsonify({"error": "max_level"}), 400
        up_cost = round(DRAGONS[did]["cost"] * 0.4 * cur_lv)
        if float(r["balance"]) < up_cost: return jsonify({"error": "insufficient_balance"}), 400
        levels[did] = cur_lv + 1
        c.execute("UPDATE users SET balance=balance-?, levels_json=? WHERE tg_id=?", (up_cost, json.dumps(levels), tid))
        log_econ(c, "spend", up_cost)
    st = build_state(tid); st["upgraded"] = f"{DRAGONS[did]['name']} Sv.{cur_lv + 1}"; return jsonify(st)

@app.route("/api/hatch_egg", methods=["POST"])
def api_hatch_egg():
    tid = auth_user()
    if not tid: return jsonify({"error": "unauthorized"}), 401
    with get_db() as c:
        r = c.execute("SELECT balance,owned_json,quests_json,frozen,farm_level FROM users WHERE tg_id=?", (tid,)).fetchone()
        if r["frozen"]: return jsonify({"error": "frozen"}), 403
        if float(r["balance"]) < EGG_COST_DC: return jsonify({"error": "insufficient_balance"}), 400
        owned = json.loads(r["owned_json"] or "{}")
        if sum(int(v) for v in owned.values()) >= max(1, int(r["farm_level"] or 1)) * 5:
            return jsonify({"error": "Çiftlik dolu! Önce çiftliğini büyüt."}), 400
        roll = secrets.randbelow(sum(w for _, w in EGG_POOL)); acc, won_id = 0, "common"
        for k, w in EGG_POOL:
            acc += w
            if roll < acc: won_id = k; break
        owned[won_id] = int(owned.get(won_id, 0)) + 1
        q = json.loads(r["quests_json"] or "{}"); q["w_buy_done"] = cur_week()
        c.execute("UPDATE users SET balance=balance-?, owned_json=?, quests_json=? WHERE tg_id=?", (EGG_COST_DC, json.dumps(owned), json.dumps(q), tid))
        log_econ(c, "spend", EGG_COST_DC)
    st = build_state(tid); st["egg_dragon_id"] = won_id; st["egg_dragon_name"] = DRAGONS[won_id]["name"]; return jsonify(st)

@app.route("/api/boss_attack", methods=["POST"])
def api_boss_attack():
    tid = auth_user()
    if not tid: return jsonify({"error": "unauthorized"}), 401
    now = int(time.time()); cfg = get_settings()
    with get_db() as c:
        r = c.execute("SELECT owned_json,levels_json,total_deposited,last_boss,frozen FROM users WHERE tg_id=?", (tid,)).fetchone()
        if r["frozen"]: return jsonify({"error": "frozen"}), 403
        if now - int(r["last_boss"] or 0) < 86400: return jsonify({"error": "boss_cooldown"}), 400
        _, _, _, power = calc_hourly_and_power(json.loads(r["owned_json"] or "{}"), json.loads(r["levels_json"] or "{}"), float(r["total_deposited"] or 0), cfg)
        if power <= 0: return jsonify({"error": "no_dragons"}), 400
        dmg = int(power * (0.9 + secrets.randbelow(31) / 100.0))
        dc_rew = min(20000, max(150, int(dmg * 2.0)))
        vip_won = 1 if (dmg >= 600 and secrets.randbelow(100) < 15) else 0
        c.execute("UPDATE users SET balance=balance+?, vip_tickets=vip_tickets+?, last_boss=? WHERE tg_id=?", (dc_rew, vip_won, now, tid))
        log_econ(c, "mint", dc_rew); add_monthly_gain(c, tid, dc_rew)
    st = build_state(tid); st["boss_result"] = {"damage": dmg, "dc": dc_rew, "vip": vip_won}; return jsonify(st)

@app.route("/api/clan/create", methods=["POST"])
def api_clan_create():
    tid = auth_user()
    if not tid: return jsonify({"error": "unauthorized"}), 401
    name = str((request.get_json(silent=True) or {}).get("name") or "").strip()[:20]
    if len(name) < 3: return jsonify({"error": "Klan adı en az 3 karakter olmalı"}), 400
    with get_db() as c:
        r = c.execute("SELECT balance, clan_id, frozen FROM users WHERE tg_id=?", (tid,)).fetchone()
        if r["frozen"] or int(r["clan_id"] or 0) > 0: return jsonify({"error": "Zaten bir klandasın"}), 400
        if float(r["balance"]) < 10000: return jsonify({"error": "10.000 DC gerekli"}), 400
        if c.execute("SELECT id FROM clans WHERE LOWER(name)=LOWER(?)", (name,)).fetchone():
            return jsonify({"error": "Bu klan adı alınmış"}), 400
        sql = "INSERT INTO clans(name,leader_id,created_at) VALUES(?,?,?)" + (" RETURNING id" if IS_PG else "")
        cur = c.execute(sql, (name, tid, int(time.time())))
        cid = cur.fetchone()[0] if IS_PG else cur.lastrowid
        c.execute("UPDATE users SET balance=balance-10000, clan_id=? WHERE tg_id=?", (cid, tid))
        log_econ(c, "spend", 10000)
    return jsonify(build_state(tid))

@app.route("/api/clan/join", methods=["POST"])
def api_clan_join():
    tid = auth_user()
    if not tid: return jsonify({"error": "unauthorized"}), 401
    cid = int((request.get_json(silent=True) or {}).get("clan_id") or 0)
    with get_db() as c:
        r = c.execute("SELECT clan_id, frozen FROM users WHERE tg_id=?", (tid,)).fetchone()
        if r["frozen"] or int(r["clan_id"] or 0) > 0: return jsonify({"error": "Önce mevcut klandan çık"}), 400
        if not c.execute("SELECT id FROM clans WHERE id=?", (cid,)).fetchone(): return jsonify({"error": "Klan bulunamadı"}), 404
        cnt = c.execute("SELECT COUNT(*) FROM users WHERE clan_id=?", (cid,)).fetchone()[0]
        if cnt >= 10: return jsonify({"error": "Klan dolu (Max 10 üye)"}), 400
        c.execute("UPDATE users SET clan_id=? WHERE tg_id=?", (cid, tid))
    return jsonify(build_state(tid))

@app.route("/api/clan/leave", methods=["POST"])
def api_clan_leave():
    tid = auth_user()
    if not tid: return jsonify({"error": "unauthorized"}), 401
    with get_db() as c:
        r = c.execute("SELECT clan_id FROM users WHERE tg_id=?", (tid,)).fetchone()
        cid = int(r["clan_id"] or 0)
        if not cid: return jsonify({"error": "Bir klanda değilsin"}), 400
        c.execute("UPDATE users SET clan_id=0 WHERE tg_id=?", (tid,))
        rem = c.execute("SELECT tg_id FROM users WHERE clan_id=? LIMIT 1", (cid,)).fetchone()
        if not rem: c.execute("DELETE FROM clans WHERE id=?", (cid,))
        else: c.execute("UPDATE clans SET leader_id=? WHERE id=? AND leader_id=?", (rem["tg_id"], cid, tid))
    return jsonify(build_state(tid))

@app.route("/api/pvp/fight", methods=["POST"])
def api_pvp_fight():
    tid = auth_user()
    if not tid: return jsonify({"error": "unauthorized"}), 401
    cfg = get_settings(); dkey = cur_day()
    with get_db() as c:
        r = c.execute("SELECT owned_json,levels_json,total_deposited,pvp_day,pvp_used,frozen FROM users WHERE tg_id=?", (tid,)).fetchone()
        if r["frozen"]: return jsonify({"error": "frozen"}), 403
        used = int(r["pvp_used"] or 0) if r["pvp_day"] == dkey else 0
        if used >= 3: return jsonify({"error": "Günlük 3 Arena hakkın bitti"}), 400
        _, _, _, my_p = calc_hourly_and_power(json.loads(r["owned_json"] or "{}"), json.loads(r["levels_json"] or "{}"), float(r["total_deposited"] or 0), cfg)
        if my_p <= 0: return jsonify({"error": "Savaşmak için en az 1 ejderhan olmalı"}), 400
        opp = c.execute("SELECT tg_id,username,owned_json,levels_json,total_deposited FROM users WHERE tg_id!=? ORDER BY RANDOM() LIMIT 1", (tid,)).fetchone()
        if opp:
            opp_name = opp["username"] or f"Oyuncu_{opp['tg_id']}"
            _, _, _, opp_p = calc_hourly_and_power(json.loads(opp["owned_json"] or "{}"), json.loads(opp["levels_json"] or "{}"), float(opp["total_deposited"] or 0), cfg)
            opp_p = max(15, opp_p)
        else:
            opp_name, opp_p = "Gölge Muhafızı", max(15, int(my_p * 0.9))
        win = (my_p * (0.85 + secrets.randbelow(31) / 100.0)) >= (opp_p * (0.85 + secrets.randbelow(31) / 100.0))
        dc_rew = min(2500, max(200, int(my_p * 0.5))) if win else 50
        pts_rew = 25 if win else 5
        c.execute("UPDATE users SET balance=balance+?, arena_pts=arena_pts+?, pvp_day=?, pvp_used=? WHERE tg_id=?", (dc_rew, pts_rew, dkey, used + 1, tid))
        log_econ(c, "mint", dc_rew); add_monthly_gain(c, tid, dc_rew)
    st = build_state(tid)
    st["pvp_result"] = {"win": win, "opp": opp_name, "opp_power": opp_p, "dc": dc_rew, "pts": pts_rew}
    return jsonify(st)
@app.route("/api/quest_claim", methods=["POST"])
def api_quest_claim():
    tid = auth_user()
    if not tid: return jsonify({"error": "unauthorized"}), 401
    qid = (request.get_json(silent=True) or {}).get("quest_id", "")
    cfg = get_settings(); dkey, wkey = cur_day(), cur_week()
    meta = {"d_claim": (dkey, cfg["q_daily_claim"]), "d_spin": (dkey, cfg["q_daily_spin"]), "w_buy": (wkey, cfg["q_weekly_buy"])}
    if qid not in meta: return jsonify({"error": "invalid_quest"}), 400
    k, rew = meta[qid]
    with get_db() as c:
        r = c.execute("SELECT quests_json,frozen FROM users WHERE tg_id=?", (tid,)).fetchone()
        if r["frozen"]: return jsonify({"error": "frozen"}), 403
        q = json.loads(r["quests_json"] or "{}")
        if q.get(f"{qid}_done") != k or q.get(f"{qid}_clm") == k: return jsonify({"error": "not_ready"}), 400
        q[f"{qid}_clm"] = k
        c.execute("UPDATE users SET balance=balance+?, quests_json=? WHERE tg_id=?", (rew, json.dumps(q), tid))
        log_econ(c, "mint", rew); add_monthly_gain(c, tid, rew)
    st = build_state(tid); st["quest_reward"] = rew; return jsonify(st)

@app.route("/api/spin", methods=["POST"])
def api_spin():
    tid = auth_user()
    if not tid: return jsonify({"error": "unauthorized"}), 401
    now = int(time.time()); vals = get_settings()["daily_wheel_dc"]
    with get_db() as c:
        r = c.execute("SELECT last_spin,quests_json,frozen FROM users WHERE tg_id=?", (tid,)).fetchone()
        if r["frozen"] or now - int(r["last_spin"]) < 86400: return jsonify({"error": "cooldown"}), 400
        idx = secrets.randbelow(len(vals)); prize = vals[idx]
        q = json.loads(r["quests_json"] or "{}"); q["d_spin_done"] = cur_day()
        c.execute("UPDATE users SET balance=balance+?, last_spin=?, quests_json=? WHERE tg_id=?", (prize, now, json.dumps(q), tid))
        log_econ(c, "mint", prize); add_monthly_gain(c, tid, prize)
    st = build_state(tid); st["spin_index"] = idx; st["spin_label"] = f"+{prize} DC" if prize else "BOŞ"; return jsonify(st)

@app.route("/api/vip_spin", methods=["POST"])
def api_vip_spin():
    tid = auth_user()
    if not tid: return jsonify({"error": "unauthorized"}), 401
    with get_db() as c:
        r = c.execute("SELECT vip_tickets,owned_json,frozen FROM users WHERE tg_id=?", (tid,)).fetchone()
        if r["frozen"] or int(r["vip_tickets"] or 0) < 1: return jsonify({"error": "no_vip_ticket"}), 400
        roll = secrets.randbelow(sum(s["weight"] for s in VIP_SLICES)); acc, idx = 0, 0
        for i, s in enumerate(VIP_SLICES):
            acc += s["weight"]
            if roll < acc: idx = i; break
        sl = VIP_SLICES[idx]; owned = json.loads(r["owned_json"] or "{}")
        if sl["dragon"]: owned[sl["dragon"]] = int(owned.get(sl["dragon"], 0)) + 1
        c.execute("UPDATE users SET balance=balance+?, vip_tickets=vip_tickets-1, owned_json=? WHERE tg_id=?", (sl["dc"], json.dumps(owned), tid))
        log_econ(c, "mint", sl["dc"]); add_monthly_gain(c, tid, sl["dc"])
    st = build_state(tid); st["vip_index"] = idx; st["vip_reward"] = sl["label"]; return jsonify(st)

@app.route("/api/vip_claim", methods=["POST"])
def api_vip_claim():
    tid = auth_user()
    if not tid: return jsonify({"error": "unauthorized"}), 401
    lv = int((request.get_json(silent=True) or {}).get("level") or 0)
    cfg = next((v for v in VIP_LEVELS if v["lv"] == lv), None)
    if not cfg: return jsonify({"error": "invalid_level"}), 400
    with get_db() as c:
        r = c.execute("SELECT total_deposited,vip_claimed_json,owned_json,frozen FROM users WHERE tg_id=?", (tid,)).fetchone()
        if r["frozen"] or float(r["total_deposited"] or 0) < cfg["min_dep"]: return jsonify({"error": "vip_locked"}), 400
        clm = json.loads(r["vip_claimed_json"] or "[]")
        if lv in clm: return jsonify({"error": "already_claimed"}), 400
        clm.append(lv); owned = json.loads(r["owned_json"] or "{}")
        if cfg["dragon"]: owned[cfg["dragon"]] = int(owned.get(cfg["dragon"], 0)) + 1
        c.execute("UPDATE users SET balance=balance+?, vip_tickets=vip_tickets+?, owned_json=?, vip_claimed_json=? WHERE tg_id=?",
                  (cfg["dc"], cfg["vip"], json.dumps(owned), json.dumps(clm), tid))
        log_econ(c, "mint", cfg["dc"]); add_monthly_gain(c, tid, cfg["dc"])
    return jsonify(build_state(tid))

@app.route("/api/streak", methods=["POST"])
def api_streak():
    tid = auth_user()
    if not tid: return jsonify({"error": "unauthorized"}), 401
    now = int(time.time())
    with get_db() as c:
        r = c.execute("SELECT streak_day,last_streak,frozen FROM users WHERE tg_id=?", (tid,)).fetchone()
        if r["frozen"] or now - int(r["last_streak"] or 0) < 86400: return jsonify({"error": "cooldown"}), 400
        nd = (int(r["streak_day"] or 0) % 7) + 1; rew = STREAK_REWARDS[nd - 1]
        c.execute("UPDATE users SET balance=balance+?, streak_day=?, last_streak=? WHERE tg_id=?", (rew, nd, now, tid))
        log_econ(c, "mint", rew); add_monthly_gain(c, tid, rew)
    st = build_state(tid); st["streak_reward"] = rew; return jsonify(st)

@app.route("/api/deposit", methods=["POST"])
def api_deposit():
    tid = auth_user()
    if not tid: return jsonify({"error": "unauthorized"}), 401
    d = request.get_json(silent=True) or {}; usdt = float(d.get("usdt_amount") or 0); txid = str(d.get("txid") or "").strip()
    if usdt < MIN_DEPOSIT_USDT or len(txid) < 10: return jsonify({"error": "invalid_deposit"}), 400
    with get_db() as c:
        sql = "INSERT INTO deposits(tg_id,usdt_amount,txid,status,created_at) VALUES(?,?,?,'pending',?)" + (" RETURNING id" if IS_PG else "")
        cur = c.execute(sql, (tid, usdt, txid, int(time.time())))
        dep_id = cur.fetchone()[0] if IS_PG else cur.lastrowid
    notify_admins(f"Yeni Yatırım #{dep_id} | {tid} | {usdt} USDT | {txid}")
    return jsonify(build_state(tid))

@app.route("/api/withdraw", methods=["POST"])
def api_withdraw():
    tid = auth_user()
    if not tid: return jsonify({"error": "unauthorized"}), 401
    d = request.get_json(silent=True) or {}; dc = float(d.get("dc_amount") or 0); addr = str(d.get("trc20_address") or "").strip()
    if dc < MIN_WITHDRAW_DC or not TRC20_REGEX.match(addr): return jsonify({"error": "Min 25.000 DC (25 USDT) ve geçerli TRC20 gerekli"}), 400
    usdt = round(dc / RATE_DC_PER_USDT, 2)
    with get_db() as c:
        r = c.execute("SELECT balance,frozen FROM users WHERE tg_id=?", (tid,)).fetchone()
        if r["frozen"] or float(r["balance"]) < dc: return jsonify({"error": "insufficient_balance"}), 400
        c.execute("UPDATE users SET balance=balance-? WHERE tg_id=?", (dc, tid))
        sql = "INSERT INTO withdrawals(tg_id,dc_amount,usdt_amount,trc20_address,status,created_at) VALUES(?,?,?,?,'pending',?)" + (" RETURNING id" if IS_PG else "")
        cur = c.execute(sql, (tid, dc, usdt, addr, int(time.time())))
        wd_id = cur.fetchone()[0] if IS_PG else cur.lastrowid
        log_econ(c, "spend", dc)
    notify_admins(f"Yeni Çekim #{wd_id} | {tid} | {usdt} USDT | {addr}")
    return jsonify(build_state(tid))

@app.route("/api/admin/overview")
def api_admin_overview():
    tid = auth_user(); role = get_role(tid) if tid else "player"
    if role not in ("owner", "support"): return jsonify({"error": "forbidden"}), 403
    q = f"%{(request.args.get('q') or '').strip()}%"; day_ago = int(time.time()) - 86400
    with get_db() as c:
        u_cnt = c.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        dau = c.execute("SELECT COUNT(*) FROM users WHERE last_active>=?", (day_ago,)).fetchone()[0]
        new_24h = c.execute("SELECT COUNT(*) FROM users WHERE created_at>=?", (day_ago,)).fetchone()[0]
        mint_24h = c.execute("SELECT COALESCE(SUM(amount),0) FROM econ_logs WHERE kind='mint' AND created_at>=?", (day_ago,)).fetchone()[0]
        spend_24h = c.execute("SELECT COALESCE(SUM(amount),0) FROM econ_logs WHERE kind='spend' AND created_at>=?", (day_ago,)).fetchone()[0]
        tot_dep = c.execute("SELECT COALESCE(SUM(total_deposited),0) FROM users").fetchone()[0]
        deps = c.execute("SELECT * FROM deposits WHERE status='pending' ORDER BY id ASC").fetchall()
        wds = c.execute("SELECT * FROM withdrawals WHERE status='pending' ORDER BY id ASC").fetchall()
        users = c.execute("SELECT tg_id,username,balance,vip_tickets,total_deposited,frozen,last_ip FROM users WHERE CAST(tg_id AS TEXT) LIKE ? OR username LIKE ? OR last_ip LIKE ? ORDER BY total_deposited DESC LIMIT 40", (q, q, q)).fetchall()
        logs = c.execute("SELECT * FROM admin_logs ORDER BY id DESC LIMIT 20").fetchall()
    return jsonify({
        "role": role, "users_count": u_cnt, "dau": dau, "new_24h": new_24h,
        "mint_24h": round(float(mint_24h), 2), "spend_24h": round(float(spend_24h), 2),
        "total_deposited": round(float(tot_dep), 2), "settings": get_settings(),
        "deposits": [dict(x) for x in deps], "withdrawals": [dict(x) for x in wds],
        "users": [dict(x) for x in users], "logs": [dict(x) for x in logs],
    })

@app.route("/api/admin/action", methods=["POST"])
def api_admin_action():
    tid = auth_user(); role = get_role(tid) if tid else "player"
    if role not in ("owner", "support"): return jsonify({"error": "forbidden"}), 403
    d = request.get_json(silent=True) or {}; act = d.get("action", ""); iid = int(d.get("id") or 0)
    with get_db() as c:
        if act == "compensate":
            target = int(d.get("target_id") or 0); dc = float(d.get("dc") or 0); reason = str(d.get("reason") or "").strip()
            if not target or dc == 0 or len(reason) < 4: return jsonify({"error": "reason_and_amount_required"}), 400
            if dc < 0 and role != "owner": return jsonify({"error": "owner_only"}), 403
            if role == "support":
                used = c.execute("SELECT COALESCE(SUM(amount),0) FROM admin_logs WHERE admin_id=? AND action='compensate' AND created_at>=?", (tid, int(time.time()) - 86400)).fetchone()[0]
                if float(used) + dc > SUPPORT_DAILY_CAP: return jsonify({"error": "support_daily_limit_exceeded"}), 403
            c.execute("UPDATE users SET balance=CASE WHEN balance+? < 0 THEN 0 ELSE balance+? END WHERE tg_id=?", (dc, dc, target))
            if dc > 0: log_econ(c, "mint", dc)
            log_admin(c, tid, role, "compensate", target, dc, reason)
            return jsonify({"ok": True})
        if role != "owner": return jsonify({"error": "owner_only"}), 403
        if act == "send_chest":
            t = int(d.get("target_id") or 0)
            if not t: return jsonify({"error": "target_required"}), 400
            c.execute("UPDATE users SET chests_pending=chests_pending+1 WHERE tg_id=?", (t,))
            log_admin(c, tid, role, "send_chest", t, 1, "draco_chest")
        elif act == "approve_dep":
            r = c.execute("SELECT tg_id,usdt_amount FROM deposits WHERE id=? AND status='pending'", (iid,)).fetchone()
            if r:
                usdt = float(r["usdt_amount"]); u = c.execute("SELECT referrer_id,ref_bonus_claimed FROM users WHERE tg_id=?", (r["tg_id"],)).fetchone()
                c.execute("UPDATE deposits SET status='approved' WHERE id=?", (iid,))
                c.execute("UPDATE users SET balance=balance+?, vip_tickets=vip_tickets+?, total_deposited=total_deposited+? WHERE tg_id=?", (usdt * RATE_DC_PER_USDT, int(usdt // 100), usdt, r["tg_id"]))
                if u and u["referrer_id"] and not u["ref_bonus_claimed"]:
                    comm = round(usdt * 0.30 * RATE_DC_PER_USDT, 2)
                    c.execute("UPDATE users SET balance=balance+?, ref_earnings=ref_earnings+? WHERE tg_id=?", (comm, usdt * 0.30, u["referrer_id"]))
                    c.execute("UPDATE users SET balance=balance+2500, ref_bonus_claimed=1 WHERE tg_id=?", (r["tg_id"],))
                log_admin(c, tid, role, "approve_dep", r["tg_id"], usdt, f"dep#{iid}")
        elif act == "reject_dep":
            c.execute("UPDATE deposits SET status='rejected' WHERE id=? AND status='pending'", (iid,))
            log_admin(c, tid, role, "reject_dep", 0, 0, f"dep#{iid}")
        elif act == "approve_w":
            c.execute("UPDATE withdrawals SET status='approved' WHERE id=? AND status='pending'", (iid,))
            log_admin(c, tid, role, "approve_w", 0, 0, f"w#{iid}")
        elif act == "reject_w":
            r = c.execute("SELECT tg_id,dc_amount FROM withdrawals WHERE id=? AND status='pending'", (iid,)).fetchone()
            if r:
                c.execute("UPDATE withdrawals SET status='rejected' WHERE id=?", (iid,))
                c.execute("UPDATE users SET balance=balance+? WHERE tg_id=?", (r["dc_amount"], r["tg_id"]))
                log_admin(c, tid, role, "reject_w", r["tg_id"], r["dc_amount"], f"w#{iid}")
        elif act == "toggle_freeze":
            t = int(d.get("target_id") or 0)
            c.execute("UPDATE users SET frozen=CASE WHEN frozen=1 THEN 0 ELSE 1 END WHERE tg_id=?", (t,))
            log_admin(c, tid, role, "toggle_freeze", t, 0, "freeze_toggle")
        elif act == "reset_user":
            t = int(d.get("target_id") or 0)
            c.execute("""UPDATE users SET balance=5000, owned_json='{}', levels_json='{}',
                vip_tickets=0, total_deposited=0, vip_claimed_json='[]', monthly_earned=0,
                arena_pts=0, clan_id=0, farm_level=1, chests_pending=0, tg_task_claimed=0, last_collect=? WHERE tg_id=?""", (int(time.time()), t))
            log_admin(c, tid, role, "reset_user", t, 0, "account_reset")
        elif act == "settings":
            for k in ("festival_mult", "season_start", "season_end", "announcement", "daily_wheel_dc", "q_daily_claim", "q_daily_spin", "q_weekly_buy"):
                if k in d: c.execute("INSERT OR REPLACE INTO settings(k,v) VALUES(?,?)", (k, str(d[k])))
            log_admin(c, tid, role, "update_settings", 0, 0, "config_updated")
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
