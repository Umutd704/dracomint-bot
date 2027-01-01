import os
import requests
from flask import Flask, request

BOT_TOKEN = os.environ["BOT_TOKEN"]
GAME_URL = "https://umutd704.github.io/dracomint-game2/"
API = f"https://api.telegram.org/bot{BOT_TOKEN}"

app = Flask(__name__)

@app.get("/")
def home():
    return "ok", 200

@app.post("/webhook")
def webhook():
    data = request.get_json(silent=True) or {}

    msg = data.get("message") or {}
    text = (msg.get("text") or "").strip()
    if text.startswith("/start"):
        requests.post(
            f"{API}/sendMessage",
            json={
                "chat_id": msg["chat"]["id"],
                "text": "DracoMint hazır. Oyunu açmak için butona bas:",
                "reply_markup": {
                    "inline_keyboard": [
                        [{"text": "DracoMint Oyna", "web_app": {"url": GAME_URL}}]
                    ]
                },
            },
            timeout=10,
        )

    cq = data.get("callback_query")
    if cq:
        r = requests.post(
            f"{API}/answerCallbackQuery",
            json={"callback_query_id": cq["id"], "url": GAME_URL},
            timeout=10,
        )
        print("ANSWER_CB:", r.status_code, r.text, flush=True)

    return "ok", 200
