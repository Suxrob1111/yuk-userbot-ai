import asyncio
import os
import sqlite3
from dotenv import load_dotenv
import httpx

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
DB_PATH = "cargo_moderation.db"


def get_post_info(msg_id: int) -> tuple[str, str]:
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT source_url, phone FROM posts WHERE msg_id = ?", (msg_id,))
    row = cur.fetchone()
    conn.close()
    return (row[0] or "", row[1] or "") if row else ("", "")


def mark_post_status(msg_id: int, status: str, phone: str):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("UPDATE posts SET status = ? WHERE msg_id = ?", (status, msg_id))
    if status == "dispatcher" and phone:
        cur.execute("INSERT OR IGNORE INTO dispatchers (phone) VALUES (?)", (phone,))
    conn.commit()
    conn.close()


async def poll_updates():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN kiritilmagan")

    offset = 0
    base_url = f"https://api.telegram.org/bot{BOT_TOKEN}"

    async with httpx.AsyncClient(timeout=35.0) as http:
        while True:
            try:
                resp = await http.get(f"{base_url}/getUpdates", params={"offset": offset, "timeout": 25})
                data = resp.json()
                for upd in data.get("result", []):
                    offset = upd["update_id"] + 1
                    cq = upd.get("callback_query")
                    if not cq:
                        continue

                    cq_id = cq["id"]
                    action = cq.get("data", "")
                    msg = cq.get("message") or {}
                    msg_id = msg.get("message_id")
                    chat_id = (msg.get("chat") or {}).get("id")
                    old_text = msg.get("text") or ""

                    source_url, phone = get_post_info(msg_id or 0)

                    if action == "accept":
                        mark_post_status(msg_id or 0, "accepted", phone)
                        new_text = f"{old_text}\n\n✅ *Qabul qilindi*"
                        await http.post(
                            f"{base_url}/editMessageText",
                            json={"chat_id": chat_id, "message_id": msg_id, "text": new_text, "parse_mode": "Markdown"},
                        )
                        await http.post(f"{base_url}/answerCallbackQuery", json={"callback_query_id": cq_id, "text": "Qabul qilindi!"})

                    elif action == "dispatcher":
                        mark_post_status(msg_id or 0, "dispatcher", phone)
                        new_text = f"{old_text}\n\n🚫 *Bu dispech deb belgilandi*"
                        await http.post(
                            f"{base_url}/editMessageText",
                            json={"chat_id": chat_id, "message_id": msg_id, "text": new_text, "parse_mode": "Markdown"},
                        )
                        await http.post(
                            f"{base_url}/answerCallbackQuery",
                            json={"callback_query_id": cq_id, "text": "Dispecher bazasiga qo'shildi!", "show_alert": True},
                        )

                    elif action == "check_source":
                        info = source_url if source_url else "Yopiq guruh/kanal (havola mavjud emas)"
                        await http.post(
                            f"{base_url}/answerCallbackQuery",
                            json={"callback_query_id": cq_id, "text": f"Manba: {info[:180]}", "show_alert": True},
                        )
            except Exception as e:
                print("Polling xatosi:", e)
                await asyncio.sleep(3)


if __name__ == "__main__":
    asyncio.run(poll_updates())