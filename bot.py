import asyncio
import hashlib
import html
import json
import logging
import os
import re
import sqlite3
import time
import urllib.error
import urllib.request
from typing import Any

from dotenv import load_dotenv
from groq import Groq
from telethon import TelegramClient, events
from telethon.sessions import StringSession

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
logger = logging.getLogger("yolda_saralovchi")


def parse_target_channel(raw: str) -> int | str:
    cleaned = (raw or "").strip()
    if not cleaned:
        return 0
    if cleaned.startswith("@"):
        return cleaned
    if re.fullmatch(r"t\.me/[A-Za-z0-9_]+", cleaned):
        return "@" + cleaned.split("/", 1)[1]
    while cleaned.startswith("--"):
        cleaned = "-" + cleaned[2:].lstrip("-")
    if cleaned.isdigit() and not cleaned.startswith("-100"):
        return int(f"-100{cleaned}")
    try:
        return int(cleaned)
    except ValueError:
        return cleaned


# --- SOZLAMALAR ---
API_ID: int = int((os.getenv("API_ID", "0").strip() or "0"))
API_HASH: str = os.getenv("API_HASH", "").strip()
SESSION_STRING: str = os.getenv("SESSION_STRING", "").strip()

BOT_TOKEN: str = os.getenv("BOT_TOKEN", "").strip()
TARGET_CHANNEL_ID: int | str = parse_target_channel(
    os.getenv("TARGET_CHANNEL_ID", "0")
)
TARGET_CHANNEL_TITLE: str = (
    os.getenv("TARGET_CHANNEL_TITLE", "YO'LDA PREMIUM").strip()
    or "YO'LDA PREMIUM"
)

GROQ_API_KEY: str = os.getenv("GROQ_API_KEY", "").strip()
MODEL_NAME: str = os.getenv("GROQ_MODEL", "allam-2-7b").strip() or "allam-2-7b"

default_db = "/tmp/yuk_posts.db" if os.name != "nt" else "yuk_posts.db"
DB_PATH: str = os.getenv("DB_PATH", default_db).strip() or default_db

if not API_ID or not API_HASH:
    raise RuntimeError("API_ID yoki API_HASH sozlamalarda ko'rsatilmagan!")
if not SESSION_STRING:
    raise RuntimeError("SESSION_STRING sozlamalarda ko'rsatilmagan!")
if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN Environment Variables ga qo'shilmagan!")
if not TARGET_CHANNEL_ID:
    raise RuntimeError("TARGET_CHANNEL_ID noto'g'ri yoki bo'sh!")

user_client = TelegramClient(StringSession(SESSION_STRING), API_ID, API_HASH)
groq_client = Groq(api_key=GROQ_API_KEY, max_retries=0) if GROQ_API_KEY else None

# Yo'lda Saralovchi bot navbatlari
BOT_INBOX: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=5000)
CHANNEL_OUTBOX: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=5000)

_ai_semaphore = asyncio.Semaphore(1)
_ai_cooldown_until: float = 0.0
_bg_tasks: set[asyncio.Task] = set()


# --- BAZA (SQLite) ---
def init_db() -> None:
    db_dir = os.path.dirname(DB_PATH)
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS seen_posts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            msg_hash TEXT UNIQUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.commit()
    conn.close()


def is_duplicate(text: str) -> bool:
    normalized = re.sub(r"\s+", " ", text.lower()).strip()
    msg_hash = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT 1 FROM seen_posts WHERE msg_hash = ?", (msg_hash,))
    row = cur.fetchone()
    conn.close()
    return row is not None


def mark_seen(text: str) -> None:
    normalized = re.sub(r"\s+", " ", text.lower()).strip()
    msg_hash = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        "INSERT OR IGNORE INTO seen_posts (msg_hash) VALUES (?)",
        (msg_hash,),
    )
    conn.commit()
    conn.close()


# --- SARALASH (SORTIROVKA) LUG'ATLARI ---
SPAM_MARKERS: tuple[str, ...] = (
    "aksiya",
    "kredit",
    "sotiladi",
    "ijaraga",
    "ishga taklif",
)

INTERNATIONAL_TITLE_MARKERS: tuple[str, ...] = (
    "international",
    "xalqaro",
    "международ",
    "европа",
    "evropa",
    "снг",
    "sng",
    "россия",
    "rossiya",
    "казахстан",
    "qozog",
    "турция",
    "turkiya",
    "китай",
    "xitoy",
    "мировые",
    "tir park",
    "tirpark",
)

CARGO_KEYWORDS: tuple[str, ...] = (
    "yuk",
    "юк",
    "mashina",
    "машина",
    "fura",
    "фура",
    "isuzu",
    "исузу",
    "labo",
    "лабо",
    "damas",
    "дамас",
    "bongo",
    "бонго",
    "gazel",
    "газель",
    "sprinter",
    "man",
    "kamaz",
    "камаз",
    "howo",
    "tent",
    "ref",
    "tonna",
    "тонна",
    "kg",
    "кг",
    "kub",
    "куб",
    "dogruz",
    "догруз",
    "reys",
    "рейс",
    "qatnov",
    "қатнов",
    "доставка",
    "перевоз",
)

FOREIGN_PLACES: tuple[str, ...] = (
    "rossiya",
    "россия",
    "москва",
    "moskva",
    "spb",
    "питер",
    "sankt-peterburg",
    "пермь",
    "perm",
    "екатеринбург",
    "yekaterinburg",
    "барнаул",
    "barnaul",
    "новосибирск",
    "novosibirsk",
    "qozog'iston",
    "qozogiston",
    "казахстан",
    "olmaota",
    "алматы",
    "astana",
    "астана",
    "shimkent",
    "шымкент",
    "turkiya",
    "турция",
    "istanbul",
    "стамбул",
    "xitoy",
    "китай",
    "pekin",
    "urumchi",
    "qirg'iziston",
    "qirgiziston",
    "кыргызстан",
    "bishkek",
    "бишкек",
    "osh",
    "ош",
    "tojikiston",
    "таджикистан",
    "dushanbe",
    "душанбе",
    "xo'jand",
    "turkmaniston",
    "туркменистан",
    "ashxobod",
    "ozarbayjon",
    "азербайджан",
    "boku",
    "баку",
    "belarus",
    "беларусь",
    "minsk",
    "минск",
    "yevropa",
    "европа",
    "polsha",
    "germaniya",
    "evraziya",
    "евразия",
    "xalqaro",
    "международн",
    "sng",
    "снг",
    "international",
)

UZ_CITY_ALIASES: dict[str, str] = {
    "toshkent": "Toshkent",
    "toshken": "Toshkent",
    "ташкент": "Toshkent",
    "тошкент": "Toshkent",
    "тошкен": "Toshkent",
    "chirchiq": "Chirchiq",
    "чирчик": "Chirchiq",
    "olmaliq": "Olmaliq",
    "олмалик": "Olmaliq",
    "angren": "Angren",
    "ангрен": "Angren",
    "bekobod": "Bekobod",
    "бекобод": "Bekobod",
    "yangiyo'l": "Yangiyo'l",
    "янгиюль": "Yangiyo'l",
    "samarqand": "Samarqand",
    "самарканд": "Samarqand",
    "самарқанд": "Samarqand",
    "urgut": "Urgut",
    "ургут": "Urgut",
    "kattaqo'rg'on": "Kattaqo'rg'on",
    "каттакурган": "Kattaqo'rg'on",
    "buxoro": "Buxoro",
    "бухара": "Buxoro",
    "бухоро": "Buxoro",
    "andijon": "Andijon",
    "андижан": "Andijon",
    "андижон": "Andijon",
    "asaka": "Asaka",
    "асака": "Asaka",
    "farg'ona": "Farg'ona",
    "fargona": "Farg'ona",
    "фергана": "Farg'ona",
    "фарғона": "Farg'ona",
    "namangan": "Namangan",
    "наманган": "Namangan",
    "navoiy": "Navoiy",
    "навои": "Navoiy",
    "навоий": "Navoiy",
    "qarshi": "Qarshi",
    "карши": "Qarshi",
    "қарши": "Qarshi",
    "termiz": "Termiz",
    "термез": "Termiz",
    "термиз": "Termiz",
    "jizzax": "Jizzax",
    "джизак": "Jizzax",
    "жиззах": "Jizzax",
    "guliston": "Guliston",
    "гулистан": "Guliston",
    "urganch": "Urganch",
    "ургенч": "Urganch",
    "урганч": "Urganch",
    "xiva": "Xiva",
    "хива": "Xiva",
    "nukus": "Nukus",
    "нукус": "Nukus",
    "xorazm": "Xorazm",
    "хоразм": "Xorazm",
    "qo'qon": "Qo'qon",
    "коканд": "Qo'qon",
    "қўқон": "Qo'qon",
    "marg'ilon": "Marg'ilon",
    "маргилан": "Marg'ilon",
    "марғилон": "Marg'ilon",
    "denov": "Denov",
    "денов": "Denov",
    "sariosiyo": "Sariosiyo",
    "sarosiyo": "Sariosiyo",
    "саросийо": "Sariosiyo",
    "сариосиё": "Sariosiyo",
    "sho'rchi": "Sho'rchi",
    "shurchi": "Sho'rchi",
    "шўрчи": "Sho'rchi",
    "oltintsoy": "Oltinsoy",
    "oltinsoy": "Oltinsoy",
    "олтинсой": "Oltinsoy",
    "oltinko'l": "Oltinko'l",
    "oltinkol": "Oltinko'l",
    "shahrisabz": "Shahrisabz",
    "шаҳрисабз": "Shahrisabz",
    "zarafshon": "Zarafshon",
    "зарафшон": "Zarafshon",
    "qashqadaryo": "Qashqadaryo",
    "қашқадарё": "Qashqadaryo",
    "surxondaryo": "Surxondaryo",
    "сурхондарё": "Surxondaryo",
    "sirdaryo": "Sirdaryo",
    "сирдарё": "Sirdaryo",
    "vodiy": "Vodiy",
    "водий": "Vodiy",
    "o'zbekiston": "O'zbekiston",
    "узбекистан": "O'zbekiston",
    "ўзбекистон": "O'zbekiston",
}

UZ_CITIES_KM: dict[tuple[str, str], int] = {
    ("toshkent", "samarqand"): 300,
    ("toshkent", "buxoro"): 580,
    ("toshkent", "andijon"): 350,
    ("toshkent", "farg'ona"): 320,
    ("toshkent", "namangan"): 248,
    ("toshkent", "qarshi"): 520,
    ("toshkent", "termiz"): 680,
    ("toshkent", "jizzax"): 200,
    ("toshkent", "guliston"): 120,
    ("toshkent", "navoiy"): 480,
    ("toshkent", "urganch"): 1050,
    ("toshkent", "nukus"): 1200,
    ("toshkent", "xorazm"): 1050,
    ("namangan", "xorazm"): 1250,
    ("namangan", "denov"): 850,
    ("namangan", "sariosiyo"): 880,
    ("namangan", "sho'rchi"): 830,
    ("namangan", "oltinsoy"): 840,
    ("samarqand", "buxoro"): 280,
    ("samarqand", "qarshi"): 170,
    ("samarqand", "navoiy"): 175,
    ("andijon", "samarqand"): 560,
    ("oltinko'l", "samarqand"): 563,
}


def has_foreign_place(text: str) -> str | None:
    lower = text.lower()
    for place in FOREIGN_PLACES:
        if re.search(rf"(?<![a-zа-яёўқғҳ]){re.escape(place)}(?![a-zа-яёўқғҳ])", lower):
            return place
    return None


def extract_phone(text: str) -> str:
    digits = re.sub(r"\D", "", text)
    m = re.search(r"(998\d{9})", digits)
    if m:
        return f"+{m.group(1)}"
    m2 = re.search(
        r"\b(33|50|55|77|88|90|91|93|94|95|97|98|99)(\d{7})\b", digits
    )
    if m2:
        return f"+998{m2.group(1)}{m2.group(2)}"
    return ""


def extract_weight(text: str) -> str:
    m = re.search(
        r"(\d+(?:[.,]\d+)?)\s*(t|tonna|т|тонна|kg|кг|kub|куб)\b",
        text.lower(),
    )
    if not m:
        return ""
    val = m.group(1).replace(",", ".")
    unit = m.group(2)
    if unit in ("t", "tonna", "т", "тонна"):
        return f"{val} t"
    if unit in ("kg", "кг"):
        return f"{val} kg"
    return f"{val} kub"


def estimate_uz_distance(from_city: str, to_city: str, ai_km: int = 0) -> int:
    if ai_km and ai_km > 0:
        return ai_km
    a = from_city.lower().strip()
    b = to_city.lower().strip()
    if (a, b) in UZ_CITIES_KM:
        return UZ_CITIES_KM[(a, b)]
    if (b, a) in UZ_CITIES_KM:
        return UZ_CITIES_KM[(b, a)]
    for (c1, c2), km in UZ_CITIES_KM.items():
        if (c1 in a or a in c1) and (c2 in b or b in c2):
            return km
        if (c1 in b or b in c1) and (c2 in a or a in c2):
            return km
    return 0


def local_sort_uz_cargo(text: str) -> dict[str, Any] | None:
    clean = text.strip()
    if len(clean) < 4:
        return None

    lower = clean.lower()
    if any(m in lower for m in SPAM_MARKERS):
        return None
    if has_foreign_place(clean):
        return None

    found_cities: list[tuple[int, str]] = []
    for alias, canonical in UZ_CITY_ALIASES.items():
        if alias in lower:
            found_cities.append((lower.find(alias), canonical))

    if not found_cities:
        return None

    has_cargo_word = any(kw in lower for kw in CARGO_KEYWORDS)
    if not has_cargo_word and len(found_cities) < 2:
        return None

    found_cities.sort(key=lambda x: x[0])
    ordered: list[str] = []
    for _, c in found_cities:
        if c not in ordered:
            ordered.append(c)

    from_city = ordered[0]
    to_city = ordered[1] if len(ordered) >= 2 else "O'zbekiston"

    return {
        "from_city": from_city,
        "to_city": to_city,
        "weight": extract_weight(clean),
        "distance_km": estimate_uz_distance(from_city, to_city),
        "phone": extract_phone(clean),
    }


async def ai_sort_uz_cargo(raw_text: str) -> dict[str, Any] | None:
    global _ai_cooldown_until
    if not groq_client:
        return None
    if time.monotonic() < _ai_cooldown_until:
        return None

    prompt = f"""Sen "Yo'lda Saralovchi" botining yordamchisisan.
Berilgan matn O'zbekiston ichidagi yuk/qatnov e'loni bo'lsa "is_uz_cargo": true, aks holda false qaytar.
Chet el/xorij/xalqaro yuk bo'lsa "is_uz_cargo": false qil!

Faqat JSON qaytar:
{{
  "is_uz_cargo": true,
  "from_city": "Toshkent",
  "to_city": "Samarqand",
  "weight": "",
  "distance_km": 300,
  "phone": ""
}}

Matn:
\"\"\"{raw_text[:500]}\"\"\""""

    async with _ai_semaphore:
        if time.monotonic() < _ai_cooldown_until:
            return None
        try:
            resp = await asyncio.to_thread(
                groq_client.chat.completions.create,
                model=MODEL_NAME,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.1,
                max_tokens=200,
            )
            content = (resp.choices[0].message.content or "").strip()
            m = re.search(r"\{.*\}", content, re.DOTALL)
            if not m:
                return None
            data = json.loads(m.group(0))
            if not data.get("is_uz_cargo"):
                return None
            from_c = str(data.get("from_city", "")).strip()
            to_c = str(data.get("to_city", "")).strip()
            if not from_c or not to_c:
                return None
            if has_foreign_place(f"{from_c} {to_c} {raw_text}"):
                return None
            return {
                "from_city": from_c,
                "to_city": to_c,
                "weight": str(data.get("weight", "")).strip() or extract_weight(raw_text),
                "distance_km": estimate_uz_distance(
                    from_c, to_c, int(data.get("distance_km") or 0)
                ),
                "phone": str(data.get("phone", "")).strip() or extract_phone(raw_text),
            }
        except Exception as e:
            if "429" in str(e):
                _ai_cooldown_until = time.monotonic() + 20.0
                logger.warning("⏳ AI limit vaqtincha to'ldi, bot lokal saralash bilan davom etadi.")
            return None


# --- KANAL POST FORMATI ---
def format_post(data: dict[str, Any], raw_text: str, source_link: str = "") -> str:
    from_city = html.escape(str(data.get("from_city", "")).strip())
    to_city = html.escape(str(data.get("to_city", "")).strip())
    weight = html.escape(str(data.get("weight", "")).strip())
    distance = int(data.get("distance_km") or 0)
    phone = html.escape(str(data.get("phone", "")).strip())
    clean_raw = html.escape(raw_text.strip())

    lines = [
        f"🚛 🅿️ <b>{html.escape(TARGET_CHANNEL_TITLE)} · ✅</b>",
        "<b>BIRINCHI QO'L YUK</b>",
        "",
        f"🧭 <b>{from_city} ➡️ {to_city}</b>",
    ]

    if weight:
        lines.append(f"⚖️ Vazn: <b>{weight}</b>")
    if distance > 0:
        lines.append(f"🛣 Masofa: <b>{distance} km</b>")
    if phone:
        lines.append(f"☎️ Aloqa: <b>{phone}</b>")

    lines.extend([
        "",
        "📝 <b>E'lon:</b>",
        f"<blockquote>{clean_raw}</blockquote>",
        "━━━━━━━━━━━━━━━━━━━━",
    ])

    if source_link:
        lines.append(f'🔗 <a href="{source_link}">Manbani ochish »</a>')

    return "\n".join(lines)


def build_source_link(event: events.NewMessage.Event) -> str:
    chat = getattr(event, "chat", None)
    username = getattr(chat, "username", None)
    if username:
        return f"https://t.me/{username}/{event.message.id}"
    chat_id = event.chat_id
    if chat_id:
        raw_id = str(chat_id)
        if raw_id.startswith("-100"):
            return f"https://t.me/c/{raw_id[4:]}/{event.message.id}"
    return ""


# --- BOT API (YO'LDA SARALOVCHI BOT) ---
def _bot_api_post(method: str, payload: dict[str, Any]) -> tuple[bool, int, str]:
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    data_bytes = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data_bytes,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            if body.get("ok"):
                return True, 0, "ok"
            return False, 0, str(body)
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="ignore")
        try:
            parsed = json.loads(err_body)
            retry_after = int(parsed.get("parameters", {}).get("retry_after", 0))
            return False, retry_after, parsed.get("description", err_body)
        except Exception:
            return False, 0, err_body
    except Exception as e:
        return False, 0, str(e)


async def send_via_sorter_bot(chat_id: int | str, text: str) -> bool:
    while True:
        ok, retry_after, desc = await asyncio.to_thread(
            _bot_api_post,
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": text,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
        )
        if ok:
            return True
        if retry_after > 0:
            logger.warning(f"⏳ Bot Flood kutish: {retry_after}s...")
            await asyncio.sleep(retry_after + 1)
        else:
            logger.error(f"❌ Bot yuborish xatosi: {desc}")
            return False


# --- YO'LDA SARALOVCHI BOT ISHLOVCHILARI ---
async def yolda_saralovchi_worker() -> None:
    """Userbotdan kelgan xabarlarni saralab, faqat O'zbekiston yuklarini navbatga qo'yadi."""
    while True:
        item = await BOT_INBOX.get()
        try:
            raw_text: str = item["text"]
            chat_title: str = item["chat_title"]
            source_link: str = item["source_link"]

            if is_duplicate(raw_text):
                continue

            sorted_data = local_sort_uz_cargo(raw_text)
            if not sorted_data:
                sorted_data = await ai_sort_uz_cargo(raw_text)

            if not sorted_data:
                continue

            post_text = format_post(sorted_data, raw_text, source_link=source_link)
            mark_seen(raw_text)

            if not CHANNEL_OUTBOX.full():
                await CHANNEL_OUTBOX.put({
                    "text": post_text,
                    "chat_title": chat_title,
                })
        finally:
            BOT_INBOX.task_done()


async def channel_sender_worker() -> None:
    """Saralangan O'zbekiston yuklarini kanalga yuboradi."""
    while True:
        item = await CHANNEL_OUTBOX.get()
        try:
            sent = await send_via_sorter_bot(TARGET_CHANNEL_ID, item["text"])
            if sent:
                logger.info(f"✅ YO'LDA SARALOVCHI KANALGA TASHLADI [{item['chat_title']}]")
            await asyncio.sleep(0.5)
        finally:
            CHANNEL_OUTBOX.task_done()


async def forward_to_sorter_bot(raw_text: str, chat_title: str, source_link: str) -> None:
    if not BOT_INBOX.full():
        await BOT_INBOX.put({
            "text": raw_text,
            "chat_title": chat_title,
            "source_link": source_link,
        })


@user_client.on(events.NewMessage(incoming=True))
async def new_msg_handler(event: events.NewMessage.Event) -> None:
    if not event.is_group and not event.is_channel:
        return

    chat_title = str(event.chat_id)
    try:
        chat = await event.get_chat()
        if chat:
            chat_title = getattr(chat, "title", None) or chat_title
    except Exception:
        pass

    title_lower = chat_title.lower()
    if any(m in title_lower for m in INTERNATIONAL_TITLE_MARKERS):
        return

    text = (event.message.message or "").strip()
    if not text:
        return

    source_link = build_source_link(event)
    task = asyncio.create_task(forward_to_sorter_bot(text, chat_title, source_link))
    _bg_tasks.add(task)
    task.add_done_callback(_bg_tasks.discard)


async def main() -> None:
    init_db()
    await user_client.start()
    asyncio.create_task(yolda_saralovchi_worker())
    asyncio.create_task(channel_sender_worker())
    print("🚀 Yo'lda Saralovchi (@yolda_saralovchi_bot) + Userbot ishga tushdi")
    await user_client.run_until_disconnected()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("🛑 To'xtatildi.")