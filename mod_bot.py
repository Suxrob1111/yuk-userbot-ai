import asyncio
import os
import sqlite3

import httpx
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
DB_PATH = "cargo_moderation.db"


def get_post_info(chat_id, msg_id):
    with sqlite3.connect(DB_PATH) as c:
        row = c.execute("SELECT source_url, phone FROM posts WHERE chat_id=? AND msg_id=?",
                        (chat_id, msg_id)).fetchone()
    return (row[0] or "", row[1] or "") if row else ("", "")


def mark_post_status(chat_id, msg_id, status, phone):
    with sqlite3.connect(DB_PATH) as c:
        c.execute("UPDATE posts SET status=? WHERE chat_id=? AND msg_id=?",
                  (status, chat_id, msg_id))
        if status == "dispatcher" and phone:
            c.execute("INSERT OR IGNORE INTO dispatchers(phone) VALUES(?)", (phone,))


async def poll_updates():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN kiritilmagan")

    offset = 0
    base = f"https://api.telegram.org/bot{BOT_TOKEN}"

    async with httpx.AsyncClient(timeout=35.0) as http:
        while True:
            try:
                resp = await http.get(
                    f"{base}/getUpdates",
                    params={"offset": offset, "timeout": 25,
                            "allowed_updates": '["callback_query"]'},
                )
                for upd in resp.json().get("result", []):
                    offset = upd["update_id"] + 1
                    cq = upd.get("callback_query")
                    if not cq:
                        continue

                    action = cq.get("data", "")
                    msg = cq.get("message") or {}
                    msg_id = msg.get("message_id") or 0
                    chat_id = (msg.get("chat") or {}).get("id") or 0
                    source_url, phone = get_post_info(chat_id, msg_id)

                    async def set_status(label):
                        rows = []
                        if source_url:
                            rows.append([{"text": "🔗 Manbani ochish", "url": source_url}])
                        rows.append([{"text": label, "callback_data": "done"}])
                        await http.post(
                            f"{base}/editMessageReplyMarkup",
                            json={"chat_id": chat_id, "message_id": msg_id,
                                  "reply_markup": {"inline_keyboard": rows}},
                        )

                    if action == "accept":
                        mark_post_status(chat_id, msg_id, "accepted", phone)
                        await set_status("✅ Qabul qilindi")
                        await http.post(f"{base}/answerCallbackQuery",
                                        json={"callback_query_id": cq["id"],
                                              "text": "Qabul qilindi!"})
                    elif action == "dispatcher":
                        mark_post_status(chat_id, msg_id, "dispatcher", phone)
                        await set_status("🚫 Dispech deb belgilandi")
                        await http.post(f"{base}/answerCallbackQuery",
                                        json={"callback_query_id": cq["id"],
                                              "text": "Dispecher bazasiga qo'shildi!",
                                              "show_alert": True})
                    else:
                        await http.post(f"{base}/answerCallbackQuery",
                                        json={"callback_query_id": cq["id"]})
            except Exception as e:
                print("Polling xatosi:", e)
                await asyncio.sleep(3)


if __name__ == "__main__":
    asyncio.run(poll_updates())