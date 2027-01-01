import os
import requests
from flask import Flask, request

app = Flask(__name__)

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
WEB_APP_URL = "https://umutd704.github.io/dracomint-game2/"
TELEGRAM_API = f"https://api.telegram.org/bot{BOT_TOKEN}"


def send_webapp_button(chat_id: int) -> None:
    if not BOT_TOKEN:
        return
    payload = {
        "chat_id": chat_id,
        "text": "DracoMint hazır! Ejderhanı beslemek için Mini App'i aç:",
        "reply_markup": {
            "inline_keyboard": [
                [
                    {
                        "text": "🐉 DracoMint'i Aç",
                        "web_app": {"url": WEB_APP_URL},
                    }
                ]
            ]
        },
    }
    requests.post(f"{TELEGRAM_API}/sendMessage", json=payload, timeout=10)


@app.get("/")
def health():
    return "ok", 200


@app.post("/webhook")
def webhook():
    data = request.get_json(silent=True) or {}
    message = data.get("message") or data.get("edited_message")
    if message:
        chat_id = message["chat"]["id"]
        text = (message.get("text") or "").strip()
        if text == "/start" or text.startswith("/start "):
            send_webapp_button(chat_id)
    return "ok", 200


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
