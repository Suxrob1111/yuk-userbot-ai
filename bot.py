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


def parse_channel_id(raw: str) -> int:
    cleaned = (raw or "").strip()
    if not cleaned:
        return 0
    while cleaned.startswith("--"):
        cleaned = "-" + cleaned[2:].lstrip("-")
    try:
        return int(cleaned)
    except ValueError:
        return 0


# --- SOZLAMALAR (Environment / .env dan o'qiladi) ---
API_ID: int = int((os.getenv("API_ID", "0").strip() or "0"))
API_HASH: str = os.getenv("API_HASH", "").strip()
SESSION_STRING: str = os.getenv("SESSION_STRING", "").strip()

TARGET_CHANNEL_ID: int = parse_channel_id(os.getenv("TARGET_CHANNEL_ID", "0"))
TARGET_CHANNEL_TITLE: str = (
    os.getenv("TARGET_CHANNEL_TITLE", "YO'LDA | PREMIUM").strip()
    or "YO'LDA | PREMIUM"
)

GROQ_API_KEY: str = os.getenv("GROQ_API_KEY", "").strip()
MODEL_NAME: str = os.getenv("GROQ_MODEL", "allam-2-7b").strip() or "allam-2-7b"

WATCH_CHATS_RAW: str = os.getenv("WATCH_CHATS", "").strip()
WATCH_CHATS: set[int] = set()
WATCH_USERNAMES: set[str] = set()
for item in WATCH_CHATS_RAW.split(","):
    item = item.strip()
    if not item:
        continue
    if item.startswith("@"):
        WATCH_USERNAMES.add(item.lstrip("@").lower())
    else:
        parsed_id = parse_channel_id(item)
        if parsed_id != 0:
            WATCH_CHATS.add(parsed_id)
        else:
            WATCH_USERNAMES.add(item.lower())

default_db = "/tmp/yuk_posts.db" if os.name != "nt" else "yuk_posts.db"
DB_PATH: str = os.getenv("DB_PATH", default_db).strip() or default_db

if not API_ID or not API_HASH:
    raise RuntimeError("API_ID yoki API_HASH sozlamalarda ko'rsatilmagan!")
if not SESSION_STRING:
    raise RuntimeError("SESSION_STRING sozlamalarda ko'rsatilmagan!")
if not TARGET_CHANNEL_ID:
    raise RuntimeError("TARGET_CHANNEL_ID noto'g'ri yoki bo'sh!")

client = TelegramClient(StringSession(SESSION_STRING), API_ID, API_HASH)
groq_client = Groq(api_key=GROQ_API_KEY) if GROQ_API_KEY else None

NAVBAT: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=2000)
_ai_semaphore = asyncio.Semaphore(1)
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


# --- FILTRLAR (FAQAT O'ZBEKISTON ICHIDAGI YUKLAR) ---
SPAM_MARKERS: tuple[str, ...] = (
    "aksiya",
    "kredit",
    "sotiladi",
    "ijaraga",
    "ishga taklif",
)

CARGO_KEYWORDS: tuple[str, ...] = (
    "yuk",
    "юк",
    "gruz",
    "груз",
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
    "fransiya",
    "italiya",
    "chexiya",
    "ruminiya",
    "latviya",
    "litva",
    "ukraina",
    "киев",
    "kyiv",
    "грузия",
    "gruziya",
    "tbilisi",
    "tiflis",
    "armeniya",
    "ереван",
    "yerevan",
    "eron",
    "иран",
    "tehron",
    "tehran",
    "afg'oniston",
    "афганистан",
    "kabul",
    "кабул",
    "hindiston",
    "индия",
    "dubay",
    "dubai",
    "оаэ",
    "uae",
    "saudiya",
    "саудовская аравия",
    "koreya",
    "корея",
    "seul",
    "сеул",
    "evraziya",
    "евразия",
    "xalqaro",
    "международн",
    "международный",
    "международная",
    "международные",
    "international",
    "sng",
    "снг",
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
    "parkent": "Parkent",
    "piskent": "Piskent",
    "chinoz": "Chinoz",
    "zangiota": "Zangiota",
    "qibray": "Qibray",
    "g'azalkent": "G'azalkent",
    "gazalkent": "G'azalkent",
    "bulung'ur": "Bulung'ur",
    "bulungur": "Bulung'ur",
    "jomboy": "Jomboy",
    "ishtixon": "Ishtixon",
    "narpay": "Narpay",
    "payariq": "Payariq",
    "pastdarg'om": "Pastdarg'om",
    "pastdargom": "Pastdarg'om",
    "toyloq": "Toyloq",
    "g'ijduvon": "G'ijduvon",
    "gijduvon": "G'ijduvon",
    "vobkent": "Vobkent",
    "romitan": "Romitan",
    "qorako'l": "Qorako'l",
    "qorako'l": "Qorako'l",
    "qorakol": "Qorako'l",
    "shofirkon": "Shofirkon",
    "olot": "Olot",
    "kogon": "Kogon",
    "g'uzor": "G'uzor",
    "guzor": "G'uzor",
    "koson": "Koson",
    "chiroqchi": "Chiroqchi",
    "kitob": "Kitob",
    "muborak": "Muborak",
    "yakkabog'": "Yakkabog'",
    "yakkabog": "Yakkabog'",
    "quva": "Quva",
    "rishton": "Rishton",
    "oltiariq": "Oltiariq",
    "beshariq": "Beshariq",
    "dang'ara": "Dang'ara",
    "dangara": "Dang'ara",
    "toshloq": "Toshloq",
    "uchko'prik": "Uchko'prik",
    "uchkoprik": "Uchko'prik",
    "qo'shtepa": "Qo'shtepa",
    "qoshtepa": "Qo'shtepa",
    "chust": "Chust",
    "pop": "Pop",
    "chortoq": "Chortoq",
    "kosonsoy": "Kosonsoy",
    "uchqo'rg'on": "Uchqo'rg'on",
    "uchqorgon": "Uchqo'rg'on",
    "to'raqo'rg'on": "To'raqo'rg'on",
    "toraqorgon": "To'raqo'rg'on",
    "shahrixon": "Shahrixon",
    "baliqchi": "Baliqchi",
    "xo'jaobod": "Xo'jaobod",
    "boysun": "Boysun",
    "jarqo'rg'on": "Jarqo'rg'on",
    "jarqorgon": "Jarqo'rg'on",
    "sherobod": "Sherobod",
    "qumqo'rg'on": "Qumqo'rg'on",
    "qumqorgon": "Qumqo'rg'on",
    "zomin": "Zomin",
    "baxmal": "Baxmal",
    "do'stlik": "Do'stlik",
    "dostlik": "Do'stlik",
    "paxtakor": "Paxtakor",
    "yangiyer": "Yangiyer",
    "karmana": "Karmana",
    "uchquduq": "Uchquduq",
    "qo'ng'irot": "Qo'ng'irot",
    "qongirot": "Qo'ng'irot",
    "beruniy": "Beruniy",
    "to'rtko'l": "To'rtko'l",
    "tortkol": "To'rtko'l",
    "xo'jayli": "Xo'jayli",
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
        if re.search(rf"(?<!\w){re.escape(place)}(?!\w)", lower):
            return place
    return None


def has_uzbek_place(text: str) -> bool:
    lower = text.lower()
    return any(
        re.search(rf"(?<!\w){re.escape(alias)}", lower)
        for alias in UZ_CITY_ALIASES
    )


def has_cargo_keyword(text: str) -> bool:
    lower = text.lower()
    suffixes = (
        "lar",
        "ler",
        "ni",
        "ga",
        "ka",
        "dan",
        "tan",
        "da",
        "ta",
        "ning",
        "li",
        "lik",
        "siz",
        "si",
    )
    suffix_pattern = "|".join(suffixes)
    return any(
        re.search(
            rf"(?<!\w){re.escape(keyword)}(?:{suffix_pattern})?(?!\w)",
            lower,
        )
        for keyword in CARGO_KEYWORDS
    )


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
        m = re.search(rf"(?<![a-zа-яёўқғҳ]){re.escape(alias)}", lower)
        if m:
            found_cities.append((m.start(), canonical))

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


def prefilter_text(text: str) -> tuple[bool, str]:
    clean = text.strip()
    if len(clean) < 5:
        return False, "matn juda qisqa"

    lower = clean.lower()

    for marker in SPAM_MARKERS:
        if marker in lower:
            return False, f"reklama/boshqa belgi: '{marker}'"

    foreign = has_foreign_place(clean)
    if foreign:
        return False, f"xorijiy manzil/xalqaro belgi: '{foreign}'"

    if not has_uzbek_place(clean):
        return False, "O'zbekiston shahri/tumani topilmadi"

    if not has_cargo_keyword(lower):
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


# --- AI TAHLIL (GROQ - allam-2-7b) ---
def build_ai_prompt(raw_text: str) -> str:
    return f"""Sen O'zbekiston ichidagi yuk tashish (logistika) e'lonlarini nazorat qilib saralovchi sun'iy intellektsan.
Vazifang: berilgan e'lon faqat O'zbekiston ichidagi qatnov ekanini tekshirish va faqat JSON formatida javob qaytarish.

QAT'IY QOIDALAR:
1. Agar yuk jo'natiladigan joy ("from_city") yoki yetkaziladigan joy ("to_city") O'zbekistondan tashqarida bo'lsa (Rossiya, Moskva, Qozog'iston, Olmaota, Turkiya, Istanbul, Xitoy, Qirg'iziston, Tojikiston, Yevropa, Xalqaro) — "is_valid": false qil!
2. Faqat O'zbekiston viloyatlari, shaharlari yoki tumanlari orasidagi ichki yuk e'lonlari ("is_valid": true) o'tishi kerak (telefon raqami bo'lmasa ham o'taversin).
3. Reklama/aksiya/kredit/ijara bo'lsa — "is_valid": false qil.
4. "from_city" va "to_city": O'zbekiston ichidagi manzilni chiroyli yoz (masalan: "Toshkent", "Namangan", "O'zbekiston").
5. "weight": og'irlik yozilgan bo'lsa qisqa yoz (masalan: "19 t", "500 kg"), bo'lmasa "".
6. "distance_km": O'zbekiston avtomobil yo'llari bo'yicha taxminiy masofani faqat raqam bilan yoz (masalan: 248), noma'lum bo'lsa 0.
7. "phone": telefon raqam bo'lsa +998XXXXXXXXX ko'rinishida yoz, bo'lmasa "".

Faqat quyidagi JSONni qaytar, boshqa hech narsa yozma:
{{
  "is_valid": true,
  "from_city": "Toshkent",
  "to_city": "Namangan",
  "weight": "19 t",
  "distance_km": 248,
  "phone": ""
}}

E'lon matni:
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
                max_tokens=400,
            )
            content = (resp.choices[0].message.content or "").strip()
            parsed = parse_ai_json(content)
            await asyncio.sleep(0.4)
            if parsed is not None:
                return parsed
            logger.warning(
                f"[{chat_title}] AI JSON o'qilmadi ({MODEL_NAME}): {content[:120]}"
            )
        except Exception as e:
            err_str = str(e)
            if "429" in err_str:
                m = re.search(r"try again in ([0-9.]+)s", err_str)
                wait_s = min(float(m.group(1)) + 0.3, 6.0) if m else 2.0
                logger.warning(f"⏳ Groq 429 limit: {wait_s:.1f}s kutilmoqda...")
                await asyncio.sleep(wait_s)
            else:
                logger.error(f"❌ [{chat_title}] AI xatosi ({MODEL_NAME}): {err_str}")
                await asyncio.sleep(0.5)

    return None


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


# --- NAVBAT ISHLOVCHISI (~1 SONIYA ORALIQDA) ---
async def navbat_ishlovchi() -> None:
    """Kanalga xabarlarni ~1 soniya oraliqda tez yuboradi, Flood chiqsa avtomatik kutadi."""
    while True:
        item = await NAVBAT.get()
        try:
            while True:
                try:
                    await client.send_message(
                        entity=item["chat_id"],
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

            await asyncio.sleep(1.0)
        finally:
            NAVBAT.task_done()


async def process_message(
    raw_text: str, chat_title: str, source_link: str
) -> None:
    passed, reason = prefilter_text(raw_text)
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
                f"⏭ O'TMADI [{chat_title}]: O'zbekiston ichidagi yuk emas yoki yaroqsiz"
            )
            return
        post_data = ai_data

    post_text = format_post(post_data, raw_text, source_link=source_link)
    mark_seen(raw_text, source_link)

    if not NAVBAT.full():
        await NAVBAT.put({
            "chat_id": TARGET_CHANNEL_ID,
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
    if str(chat_id) == str(TARGET_CHANNEL_ID):
        return

    chat_username = ""
    chat_title = str(chat_id)
    try:
        chat = await event.get_chat()
        if chat:
            chat_username = (getattr(chat, "username", None) or "").lower()
            chat_title = getattr(chat, "title", None) or chat_title
    except Exception:
        pass

    if WATCH_CHATS or WATCH_USERNAMES:
        allowed = (chat_id in WATCH_CHATS) or (
            bool(chat_username) and chat_username in WATCH_USERNAMES
        )
        if not allowed:
            return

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
    asyncio.create_task(navbat_ishlovchi())
    print(
        f"🚀 Userbot ishga tushdi | Model: {MODEL_NAME} | ~1s tezkor O'zbekiston yuklari"
    )
    await client.run_until_disconnected()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("🛑 To'xtatildi.")