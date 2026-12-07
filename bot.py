import asyncio
import hashlib
import json
import os
import re
from dotenv import load_dotenv
import httpx
from telethon import TelegramClient, events
from telethon.errors import FloodWaitError
from telethon.sessions import StringSession

load_dotenv()

API_ID = int(os.getenv("API_ID", "0"))
API_HASH = os.getenv("API_HASH", "")
SESSION_STRING = os.getenv("SESSION_STRING", "").strip()
TARGET_CHANNEL_ID = int(os.getenv("TARGET_CHANNEL_ID", "-1005620503243"))
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()

# Faqat qisqa, tirik e'lonlar (uzun matnlar o'tkazib yuboriladi)
MIN_TEXT_LEN = 12
MAX_TEXT_LEN = 220

client = TelegramClient(StringSession(SESSION_STRING), API_ID, API_HASH)
cargo_queue = asyncio.Queue()
seen_hashes = set()

CARGO_WORDS = {
    "yuk", "mashina", "fura", "tent", "ref", "izoterma", "labo", "damas",
    "gazel", "kamaz", "isuzu", "chakman", "howo", "bongo", "kiya", "kia",
    "tonna", "kg", "kub", "bor", "kerak", "yo'nalish", "yonalish",
    "trassa", "reys", "ketadi", "keladi", "olamiz", "olib"
}

UZ_REGIONS = {
    "o'zbekiston", "ozbekiston", "uzbekistan", "uzb",
    "toshkent", "tashkent", "chirchiq", "olmaliq", "angren", "bekobod",
    "yangiyo'l", "yangiyol", "zangiota", "qibray",
    "samarqand", "samarkand", "kattaqo'rg'on", "kattaqorgon", "urgut",
    "bulung'ur", "bulungur", "jomboy", "ishtixon",
    "buxoro", "bukhara", "g'ijduvon", "gijduvon", "kogon", "qorako'l", "qorakol", "romitan",
    "navoiy", "navoi", "zarafshon", "uchquduq", "karmana", "qiziltepa",
    "andijon", "andijan", "oltinko'l", "oltinkol", "asaka", "shahrixon", "xonobod", "marhamat",
    "qo'rg'ontepa", "qorgontepa",
    "farg'ona", "fargona", "fergana", "qo'qon", "qoqon", "marg'ilon", "margilon",
    "quva", "rishton", "beshariq",
    "namangan", "chust", "pop", "kosonsoy", "to'raqo'rg'on", "toraqorgon",
    "uchqo'rg'on", "uchqorgon",
    "jizzax", "zomin", "g'allaorol", "gallaorol", "paxtakor", "do'stlik", "dostlik",
    "sirdaryo", "guliston", "yangiyer", "shirin", "baxt",
    "qashqadaryo", "qarshi", "shahrisabz", "kitob", "koson", "muborak",
    "g'uzor", "guzor", "chiroqchi",
    "surxondaryo", "termiz", "denov", "sherobod", "boysun", "jarqo'rg'on", "jarqorgon",
    "qumqo'rg'on", "qumqorgon",
    "xorazm", "urganch", "xiva", "xonqa", "hazorasp", "shovot", "gurlan",
    "qoraqalpog'iston", "qoraqalpogiston", "nukus", "qo'ng'irot", "qongirot",
    "beruniy", "to'rtko'l", "tortkol", "xo'jayli", "xojayli"
}

SPAM_OR_AD_MARKERS = {
    "t.me/", "http://", "https://", "telegram.me", "открыть группу",
    "группаси", "канали", "kanalimiz", "guruhimiz", "reklama", "obuna",
    "dispetcher", "диспетчер", "aksiya", "skidka", "kredit", "stavka"
}

FOREIGN_MARKERS = {
    "германия", "таджикистан", "худжанд", "россия", "москва", "казахстан",
    "чимкент", "алматы", "бишкек", "кыргызстан", "турция", "китай",
    "germaniya", "tojikiston", "xo'jand", "rossiya", "moskva",
    "qozog'iston", "qozogiston"
}


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip())


def extract_phone(text: str) -> str:
    m = re.search(r"(?:\+?998[\s\-()]*)?\d{2}[\s\-()]*\d{3}[\s\-()]*\d{2}[\s\-()]*\d{2}", text)
    if not m:
        return ""
    digits = re.sub(r"\D", "", m.group(0))
    if len(digits) == 9:
        return f"+998{digits}"
    if len(digits) == 12 and digits.startswith("998"):
        return f"+{digits}"
    return m.group(0).strip()


def is_short_first_hand_uz_cargo(text: str) -> bool:
    clean = normalize_text(text)
    if len(clean) < MIN_TEXT_LEN or len(clean) > MAX_TEXT_LEN:
        return False

    lower = clean.lower()

    # Reklama, havola, guruh targ'iboti yoki ko'p qatorli shablonlarni chiqarib tashlash
    if any(bad in lower for bad in SPAM_OR_AD_MARKERS):
        return False
    if text.count("\n") > 5:
        return False

    words = set(re.findall(r"[a-zа-яёўғқҳ'‘]+", lower))

    has_cargo = bool(words & CARGO_WORDS) or any(w in lower for w in ("tonna", "fura", "mashina", "yuk"))
    if not has_cargo:
        return False

    has_uz_region = bool(words & UZ_REGIONS) or any(reg in lower for reg in UZ_REGIONS)
    if not has_uz_region:
        return False

    if (words & FOREIGN_MARKERS) and not any(
        uz in lower for uz in (
            "toshkent", "samarqand", "buxoro", "farg'ona", "fargona", "andijon",
            "namangan", "navoiy", "xorazm", "qashqadaryo", "surxondaryo", "jizzax",
            "sirdaryo", "nukus", "o'zbekiston", "ozbekiston"
        )
    ):
        return False

    return True


def make_dedup_key(text: str) -> str:
    lower = normalize_text(text).lower()
    stripped = re.sub(r"[^a-zа-яёўғқҳ0-9]+", "", lower)[:160]
    return hashlib.md5(stripped.encode("utf-8")).hexdigest()


def fallback_format(raw_text: str) -> str:
    phone = extract_phone(raw_text)
    lines = ["BIRINCHI QO'L YUK", ""]
    if phone:
        lines.append(f"📞 **Aloqa:** {phone}")
    lines.extend(["", "📝 **E'lon:**", raw_text])
    return "\n".join(lines)


async def format_with_ai(raw_text: str) -> str:
    if not GROQ_API_KEY:
        return fallback_format(raw_text)

    prompt = (
        "Quyidagi qisqa O'zbekiston ichidagi yuk e'lonidan ma'lumotlarni ajratib, "
        "faqat JSON qaytaring: {\"route\": \"...\", \"weight\": \"...\", \"phone\": \"...\"}.\n"
        "Qoidalar:\n"
        "- Matnda yo'q ma'lumotni o'ylab topmang (bo'lmasa bo'sh satr \"\" qoldiring).\n"
        "- Yo'nalishni qisqa yozing, masalan: \"Oltinko'l ➔ Samarqand\" yoki \"Toshkent ➔ Namangan\".\n"
        "- Vazn bo'lsa \"2 t\" yoki \"500 kg\" ko'rinishida yozing.\n"
        "- Telefon bo'lsa \"+998...\" ko'rinishida yozing.\n\n"
        f"E'lon: {raw_text}"
    )

    try:
        async with httpx.AsyncClient(timeout=10.0) as http:
            resp = await http.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {GROQ_API_KEY}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": "llama-3.3-70b-versatile",
                    "temperature": 0.1,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": "Siz faqat aniq JSON qaytaruvchi yordamchisiz."},
                        {"role": "user", "content": prompt},
                    ],
                },
            )
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"]
            data = json.loads(content)
    except Exception:
        return fallback_format(raw_text)

    route = str(data.get("route") or "").strip()
    weight = str(data.get("weight") or "").strip()
    phone = str(data.get("phone") or "").strip() or extract_phone(raw_text)

    parts = ["BIRINCHI QO'L YUK", ""]
    if route:
        parts.append(f"🎯 {route}")
    if weight:
        parts.append(f"⚖️ **Vazn:** {weight}")
    if phone:
        parts.append(f"📞 **Aloqa:** {phone}")
    parts.extend(["", "📝 **E'lon:**", raw_text])
    return "\n".join(parts)


@client.on(events.NewMessage(incoming=True))
async def handle_all_chats(event):
    if not (event.is_channel or event.is_group):
        return
    if event.chat_id == TARGET_CHANNEL_ID:
        return

    raw = event.raw_text or ""
    if not is_short_first_hand_uz_cargo(raw):
        return

    clean = normalize_text(raw)
    msg_hash = make_dedup_key(clean)
    if msg_hash in seen_hashes:
        return

    seen_hashes.add(msg_hash)
    if len(seen_hashes) > 5000:
        seen_hashes.clear()

    await cargo_queue.put(clean)


async def queue_sender():
    while True:
        raw_text = await cargo_queue.get()
        try:
            formatted_post = await format_with_ai(raw_text)
            await client.send_message(TARGET_CHANNEL_ID, formatted_post)
            await asyncio.sleep(1.5)
        except FloodWaitError as e:
            await asyncio.sleep(e.seconds + 2)
        except Exception as e:
            print("Kanalga yuborishda xato:", e)
        finally:
            cargo_queue.task_done()


async def main():
    await client.start()
    await client.get_dialogs()
    asyncio.create_task(queue_sender())
    await client.run_until_disconnected()


if __name__ == "__main__":
    asyncio.run(main())