import asyncio
import hashlib
import html
import json
import logging
import os
import re
import sqlite3
from typing import Any

from dotenv import load_dotenv
from groq import Groq
from telethon import TelegramClient, events
from telethon.errors import FloodWaitError
from telethon.sessions import StringSession

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
logger = logging.getLogger("yuk_userbot_ai")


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
    try:
        return int(cleaned)
    except ValueError:
        return cleaned


# --- SOZLAMALAR (Environment / .env dan o'qiladi) ---
API_ID: int = int((os.getenv("API_ID", "0").strip() or "0"))
API_HASH: str = os.getenv("API_HASH", "").strip()
SESSION_STRING: str = os.getenv("SESSION_STRING", "").strip()

TARGET_CHANNEL_RAW: int | str = parse_target_channel(
    os.getenv("TARGET_CHANNEL_ID", "0")
)
TARGET_CHANNEL_TITLE: str = (
    os.getenv("TARGET_CHANNEL_TITLE", "YO'LDA | PREMIUM").strip()
    or "YO'LDA | PREMIUM"
)

GROQ_API_KEY: str = os.getenv("GROQ_API_KEY", "").strip()
MODEL_NAME: str = os.getenv("GROQ_MODEL", "allam-2-7b").strip() or "allam-2-7b"

default_db = "/tmp/yuk_posts.db" if os.name != "nt" else "yuk_posts.db"
DB_PATH: str = os.getenv("DB_PATH", default_db).strip() or default_db

if not API_ID or not API_HASH:
    raise RuntimeError("API_ID yoki API_HASH sozlamalarda ko'rsatilmagan!")
if not SESSION_STRING:
    raise RuntimeError("SESSION_STRING sozlamalarda ko'rsatilmagan!")
if not TARGET_CHANNEL_RAW:
    raise RuntimeError("TARGET_CHANNEL_ID noto'g'ri yoki bo'sh!")

client = TelegramClient(StringSession(SESSION_STRING), API_ID, API_HASH)
groq_client = (
    Groq(api_key=GROQ_API_KEY, max_retries=0) if GROQ_API_KEY else None
)

NAVBAT: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=3000)
_ai_semaphore = asyncio.Semaphore(1)
_bg_tasks: set[asyncio.Task] = set()
_resolved_target_entity: Any = None
_resolved_target_id: int | None = None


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
            raw_text TEXT,
            source_link TEXT,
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


def mark_seen(text: str, source_link: str) -> None:
    normalized = re.sub(r"\s+", " ", text.lower()).strip()
    msg_hash = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        """
        INSERT OR IGNORE INTO seen_posts (msg_hash, raw_text, source_link)
        VALUES (?, ?, ?)
        """,
        (msg_hash, text, source_link),
    )
    conn.commit()
    conn.close()


# --- FILTRLAR (FAQAT O'ZBEKISTON ICHIDAGI YUKLAR, CHEKLOVLARSIZ) ---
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
    "toshkent",
    "toshken",
    "samarqand",
    "buxoro",
    "andijon",
    "farg'ona",
    "fargona",
    "namangan",
    "navoiy",
    "qarshi",
    "termiz",
    "jizzax",
    "guliston",
    "urganch",
    "nukus",
    "xorazm",
    "qo'qon",
    "marg'ilon",
    "denov",
    "sariosiyo",
    "sarosiyo",
    "sho'rchi",
    "shurchi",
    "oltinsoy",
    "oltintsoy",
    "oltinko'l",
    "oltinkol",
    "shahrisabz",
    "zarafshon",
    "chirchiq",
    "olmaliq",
    "angren",
    "bekobod",
    "yangiyo'l",
    "urgut",
    "kattaqo'rg'on",
    "xiva",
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
}

UZ_CITIES_KM: dict[tuple[str, str], int] = {
    ("toshkent", "samarqand"): 300,
    ("toshkent", "buxoro"): 580,
    ("toshkent", "andijon"): 350,
    ("toshkent", "farg'ona"): 320,
    ("toshkent", "namangan"): 250,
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


def fast_uz_parse(text: str) -> dict[str, Any] | None:
    lower = text.lower()
    found_cities: list[tuple[int, str]] = []
    for alias, canonical in UZ_CITY_ALIASES.items():
        if alias in lower:
            idx = lower.find(alias)
            found_cities.append((idx, canonical))

    if not found_cities:
        return None

    found_cities.sort(key=lambda x: x[0])
    ordered: list[str] = []
    for _, c in found_cities:
        if c not in ordered:
            ordered.append(c)

    if len(ordered) >= 2:
        from_city = ordered[0]
        to_city = ordered[1]
    else:
        from_city = ordered[0]
        to_city = "O'zbekiston"

    phone = extract_phone(text)
    weight = extract_weight(text)
    km = estimate_uz_distance(from_city, to_city, 0)

    return {
        "is_valid": True,
        "from_city": from_city,
        "to_city": to_city,
        "weight": weight,
        "distance_km": km,
        "phone": phone,
    }


def prefilter_text(text: str, chat_title: str = "") -> tuple[bool, str]:
    clean = text.strip()
    if len(clean) < 3:
        return False, "matn juda qisqa"

    title_lower = chat_title.lower()
    for marker in INTERNATIONAL_TITLE_MARKERS:
        if marker in title_lower:
            return False, f"xalqaro kanal: '{marker}'"

    lower = clean.lower()

    for marker in SPAM_MARKERS:
        if marker in lower:
            return False, f"reklama/boshqa belgi: '{marker}'"

    foreign = has_foreign_place(clean)
    if foreign:
        return False, f"xorijiy manzil/xalqaro belgi: '{foreign}'"

    if not any(kw in lower for kw in CARGO_KEYWORDS):
        return False, "yuk/mashina so'zi topilmadi"

    return True, "ok"


def estimate_uz_distance(from_city: str, to_city: str, ai_km: int) -> int:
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


def is_uzbekistan_only(data: dict[str, Any], raw_text: str) -> bool:
    if not data.get("is_valid"):
        return False

    from_c = str(data.get("from_city", "")).strip()
    to_c = str(data.get("to_city", "")).strip()
    if not from_c or not to_c:
        return False

    if has_foreign_place(f"{from_c} {to_c} {raw_text}"):
        return False

    return True


# --- AI TAHLIL (GROQ - allam-2-7b, kam murojaat va tezkor kutish) ---
def build_ai_prompt(raw_text: str) -> str:
    return f"""Sen O'zbekiston ichidagi yuk tashish e'lonlarini ajratuvchi sun'iy intellektsan.
Vazifang: berilgan e'lon O'zbekiston ichidagi qatnov/yuk ekanini aniqlash va faqat JSON qaytarish.

QOIDALAR:
1. Agar yuk O'zbekistondan tashqariga yoki chet eldan bo'lsa (Rossiya, Moskva, Qozog'iston, Olmaota, Turkiya, Istanbul, Xitoy, Qirg'iziston, Tojikiston, Yevropa, Xalqaro) — "is_valid": false qil!
2. O'zbekiston ichidagi yuk/qatnov/transport e'lonlari ("is_valid": true) o'taversin (telefon raqam shart emas).
3. Faqat reklama/aksiya/kredit/ijara bo'lsa — "is_valid": false qil.
4. "from_city" va "to_city": O'zbekiston manzilini yoz (masalan: "Toshkent", "Namangan", "O'zbekiston").
5. "weight": og'irlik bo'lsa yoz, bo'lmasa "".
6. "distance_km": masofa raqami, noma'lum bo'lsa 0.
7. "phone": telefon raqam bo'lsa +998XXXXXXXXX, bo'lmasa "".

Faqat JSON qaytar:
{{
  "is_valid": true,
  "from_city": "Toshkent",
  "to_city": "Namangan",
  "weight": "",
  "distance_km": 248,
  "phone": ""
}}

Matn:
\"\"\"{raw_text[:800]}\"\"\""""


def parse_ai_json(content: str) -> dict[str, Any] | None:
    try:
        match = re.search(r"\{.*\}", content, re.DOTALL)
        if not match:
            return None
        return json.loads(match.group(0))
    except Exception:
        return None


async def analyze_with_ai(raw_text: str, chat_title: str) -> dict[str, Any] | None:
    if not groq_client:
        return None

    prompt = build_ai_prompt(raw_text)

    async with _ai_semaphore:
        try:
            resp = await asyncio.to_thread(
                groq_client.chat.completions.create,
                model=MODEL_NAME,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.1,
                max_tokens=300,
            )
            content = (resp.choices[0].message.content or "").strip()
            parsed = parse_ai_json(content)
            await asyncio.sleep(0.2)
            if parsed is not None:
                return parsed
            logger.warning(
                f"[{chat_title}] AI JSON o'qilmadi ({MODEL_NAME}): {content[:120]}"
            )
        except Exception as e:
            err_str = str(e)
            if "429" in err_str:
                logger.warning("⏳ Groq 429 limit: 1.5s pauza...")
                await asyncio.sleep(1.5)
            else:
                logger.error(f"❌ [{chat_title}] AI xatosi ({MODEL_NAME}): {err_str}")
                await asyncio.sleep(0.3)

    return None


# --- KANALNI ANIQLASH VA YUBORISH ---
async def resolve_target_entity() -> Any:
    global _resolved_target_entity, _resolved_target_id
    if _resolved_target_entity is not None:
        return _resolved_target_entity

    candidates: list[Any] = [TARGET_CHANNEL_RAW]
    if isinstance(TARGET_CHANNEL_RAW, int) and TARGET_CHANNEL_RAW > 0:
        candidates.append(int(f"-100{TARGET_CHANNEL_RAW}"))

    for cand in candidates:
        try:
            ent = await client.get_entity(cand)
            _resolved_target_entity = ent
            _resolved_target_id = getattr(ent, "id", None)
            return ent
        except Exception:
            continue

    try:
        dialogs = await client.get_dialogs(limit=250)
        for d in dialogs:
            ent = d.entity
            eid = getattr(ent, "id", None)
            uname = (getattr(ent, "username", None) or "").lower()
            if isinstance(TARGET_CHANNEL_RAW, str) and TARGET_CHANNEL_RAW.startswith("@"):
                if uname == TARGET_CHANNEL_RAW.lstrip("@").lower():
                    _resolved_target_entity = ent
                    _resolved_target_id = eid
                    return ent
            elif isinstance(TARGET_CHANNEL_RAW, int):
                raw_str = str(TARGET_CHANNEL_RAW)
                stripped = raw_str[4:] if raw_str.startswith("-100") else raw_str.lstrip("-")
                if eid is not None and str(eid) == stripped:
                    _resolved_target_entity = ent
                    _resolved_target_id = eid
                    return ent
    except Exception as e:
        logger.error(f"❌ Dialoglarni o'qishda xato: {e}")

    return TARGET_CHANNEL_RAW


# --- POST FORMATLASH ---
def format_post(
    data: dict[str, Any], raw_text: str, source_link: str = ""
) -> str:
    from_city = html.escape(str(data.get("from_city", "")).strip())
    to_city = html.escape(str(data.get("to_city", "")).strip())
    weight = html.escape(str(data.get("weight", "")).strip())
    raw_km = int(data.get("distance_km") or 0)
    distance = estimate_uz_distance(from_city, to_city, raw_km)

    phone_raw = str(data.get("phone", "")).strip() or extract_phone(raw_text)
    phone = html.escape(phone_raw)
    clean_raw = html.escape(raw_text.strip())

    lines = [
        f"🚛 🅿️ <b>{html.escape(TARGET_CHANNEL_TITLE)} · ✅ O'ZBEKISTON YUKLARI</b>",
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


# --- NAVBAT ISHLOVCHISI (~0.8 SONIYA ORALIQDA) ---
async def navbat_ishlovchi() -> None:
    while True:
        item = await NAVBAT.get()
        try:
            target = await resolve_target_entity()
            while True:
                try:
                    await client.send_message(
                        entity=target,
                        message=item["text"],
                        parse_mode="html",
                        link_preview=False,
                    )
                    logger.info(f"✅ YUBORILDI [{item['chat_title']}]")
                    break
                except FloodWaitError as e:
                    wait_sec = int(e.seconds) + 1
                    logger.warning(f"⏳ Telegram Flood kutish: {wait_sec}s...")
                    await asyncio.sleep(wait_sec)
                except Exception as e:
                    err_str = str(e)
                    m = re.search(
                        r"retry after (\d+)|wait of (\d+) seconds", err_str, re.IGNORECASE
                    )
                    if m:
                        sec = int(m.group(1) or m.group(2)) + 1
                        logger.warning(f"⏳ Telegram Flood kutish: {sec}s...")
                        await asyncio.sleep(sec)
                    else:
                        logger.error(f"❌ [{item['chat_title']}] Telegram xatosi: {err_str}")
                        break

            await asyncio.sleep(0.8)
        finally:
            NAVBAT.task_done()


async def process_message(
    raw_text: str, chat_title: str, source_link: str
) -> None:
    passed, reason = prefilter_text(raw_text, chat_title=chat_title)
    if not passed:
        logger.info(f"⏭ O'TMADI [{chat_title}]: {reason}")
        return

    if is_duplicate(raw_text):
        logger.info(f"⏭ O'TMADI [{chat_title}]: takroriy e'lon (oldin yuborilgan)")
        return

    post_data = fast_uz_parse(raw_text)
    if not post_data:
        ai_data = await analyze_with_ai(raw_text, chat_title)
        if not ai_data or not is_uzbekistan_only(ai_data, raw_text):
            logger.info(
                f"⏭ O'TMADI [{chat_title}]: O'zbekiston ichidagi yuk emas"
            )
            return
        post_data = ai_data

    post_text = format_post(post_data, raw_text, source_link=source_link)
    mark_seen(raw_text, source_link)

    if not NAVBAT.full():
        await NAVBAT.put({
            "text": post_text,
            "chat_title": chat_title,
        })
    else:
        logger.warning(f"⚠️ [{chat_title}] Navbat to'la, xabar o'tkazildi.")


@client.on(events.NewMessage(incoming=True))
async def new_msg_handler(event: events.NewMessage.Event) -> None:
    if not event.is_group and not event.is_channel:
        return

    chat_id = event.chat_id
    if _resolved_target_id is not None and chat_id is not None:
        raw_ev = str(chat_id)
        stripped_ev = raw_ev[4:] if raw_ev.startswith("-100") else raw_ev.lstrip("-")
        if stripped_ev == str(_resolved_target_id):
            return

    chat_title = str(chat_id)
    try:
        chat = await event.get_chat()
        if chat:
            chat_title = getattr(chat, "title", None) or chat_title
    except Exception:
        pass

    text = (event.message.message or "").strip()
    if not text:
        return

    source_link = build_source_link(event)

    task = asyncio.create_task(process_message(text, chat_title, source_link))
    _bg_tasks.add(task)
    task.add_done_callback(_bg_tasks.discard)


async def main() -> None:
    init_db()
    await client.start()
    await resolve_target_entity()
    asyncio.create_task(navbat_ishlovchi())
    print(
        f"🚀 Userbot ishga tushdi | Model: {MODEL_NAME} | Tezkor O'zbekiston yuklari"
    )
    await client.run_until_disconnected()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("🛑 To'xtatildi.")