import asyncio
import hashlib
import os
import re
from dotenv import load_dotenv
from telethon import TelegramClient, events
from telethon.errors import FloodWaitError

load_dotenv()

API_ID = int(os.getenv("API_ID", "0"))
API_HASH = os.getenv("API_HASH", "")
SESSION_NAME = os.getenv("SESSION_NAME", "yuk_top_session")

# TRASSA | 1-QO'L YUKLAR kanalining -100 bilan boshlanadigan ID'si
TARGET_CHANNEL_ID = int(os.getenv("TARGET_CHANNEL_ID", "-1005620503243"))

# Qisqa e'lon chegarasi (uzun matnlar o'tkazib yuboriladi)
MIN_TEXT_LEN = 12
MAX_TEXT_LEN = 320

client = TelegramClient(SESSION_NAME, API_ID, API_HASH)
cargo_queue = asyncio.Queue()
seen_hashes = set()

CARGO_WORDS = {
    "yuk", "mashina", "fura", "tent", "ref", "izoterma", "labo", "damas",
    "gazel", "kamaz", "isuzu", "chakman", "howo", "tonna", "kg", "kub",
    "bor", "kerak", "yo'nalish", "yonalish", "trassa", "trrassa", "reys", "ketadi", "keladi"
}

# O'zbekiston hududlari
UZ_REGIONS = {
    "o'zbekiston", "ozbekiston", "uzbekistan", "uzb",
    "toshkent", "tashkent", "chirchiq", "olmaliq", "angren", "bekobod",
    "yangiyo'l", "yangiyol", "zangiota", "qibray",
    "samarqand", "samarkand", "kattaqo'rg'on", "kattaqorgon", "urgut",
    "bulung'ur", "bulungur", "jomboy", "ishtixon",
    "buxoro", "bukhara", "g'ijduvon", "gijduvon", "kogon", "qorako'l", "qorakol", "romitan",
    "navoiy", "navoi", "zarafshon", "uchquduq", "karmana", "qiziltepa",
    "andijon", "andijan", "asaka", "shahrixon", "xonobod", "marhamat",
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

# Chet el / begona yo'nalishlar (O'zbekiston nomi qatnashmasa, kesib tashlanadi)
FOREIGN_MARKERS = {
    "германия", "таджикистан", "худжанд", "россия", "москва", "казахстан",
    "чимкент", "алматы", "бишкек", "кыргызстан", "турция", "китай",
    "germaniya", "tojikiston", "xo'jand", "rossiya", "moskva", "qozog'iston", "qozogiston"
}


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip())


def is_short_uzbekistan_cargo(text: str) -> bool:
    clean = normalize_text(text)
    if len(clean) < MIN_TEXT_LEN or len(clean) > MAX_TEXT_LEN:
        return False

    lower = clean.lower()
    words = set(re.findall(r"[a-zа-яёўғқҳ'‘]+", lower))

    has_cargo = bool(words & CARGO_WORDS) or any(w in lower for w in ("tonna", "fura", "mashina", "yuk"))
    if not has_cargo:
        return False

    has_uz_region = bool(words & UZ_REGIONS) or any(reg in lower for reg in UZ_REGIONS)
    if not has_uz_region:
        return False

    # Agar matnda begona davlat so'zi bo'lsa va faqat tashqi yo'nalish bo'lsa, o'tkazib yuboramiz
    if (words & FOREIGN_MARKERS) and not any(
        uz in lower for uz in ("toshkent", "samarqand", "buxoro", "farg'ona", "fargona", "andijon", "namangan", "navoiy", "xorazm", "qashqadaryo", "surxondaryo", "jizzax", "sirdaryo", "nukus", "o'zbekiston", "ozbekiston")
    ):
        return False

    return True


def make_dedup_key(text: str) -> str:
    # Raqam/bo'shliq farqlaridan qat'i nazar takroriy e'lonlarni ushlash uchun kalit
    lower = normalize_text(text).lower()
    stripped = re.sub(r"[^a-zа-яёўғқҳ0-9]+", "", lower)[:160]
    return hashlib.md5(stripped.encode("utf-8")).hexdigest()


@client.on(events.NewMessage(incoming=True))
async def handle_all_chats(event):
    # Akkauntdagi barcha kanal va guruhlardan (TRASSA kanalining o'zidan tashqari)
    if not (event.is_channel or event.is_group):
        return
    if event.chat_id == TARGET_CHANNEL_ID:
        return

    raw = event.raw_text or ""
    if not is_short_uzbekistan_cargo(raw):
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
        text = await cargo_queue.get()
        try:
            await client.send_message(TARGET_CHANNEL_ID, text)
            await asyncio.sleep(1.5)
        except FloodWaitError as e:
            await asyncio.sleep(e.seconds + 2)
        except Exception as e:
            print("Kanalga yuborishda xato:", e)
        finally:
            cargo_queue.task_done()


async def main():
    await client.start()
    await client.get_dialogs()  # Akkauntdagi hamma kanallar va guruhlarni yuklaydi
    asyncio.create_task(queue_sender())
    await client.run_until_disconnected()


if __name__ == "__main__":
    asyncio.run(main())