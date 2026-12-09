import asyncio
import json
import os
import re
import sqlite3
import time
from collections import Counter

import httpx
from dotenv import load_dotenv
from telethon import TelegramClient, events
from telethon.sessions import StringSession

load_dotenv(override=True)

API_ID = int(os.getenv("API_ID"))
API_HASH = os.getenv("API_HASH")
SESSION_STRING = os.getenv("SESSION_STRING")
BOT_TOKEN = os.getenv("BOT_TOKEN")
TARGET_CHAT_ID = int(os.getenv("TARGET_CHAT_ID"))
DB_PATH = "cargo_moderation.db"

BOT_TITLE = "Yuk Top Bot"
BOT_USERNAME = "@trassa_yuk_top_bot"
BOT_SLOGAN = "eng ishonchli yuklar"

SEND_DELAY = 3.5        # kanalga xabarlar orasidagi pauza (soniya)
MAX_AGE = 15 * 60       # 15 daqiqadan eski e'lon tashlanadi
MAX_TEXT = 400          # shundan uzun xabar = reklama yoki ro'yxat
MAX_MENTIONS = 3        # joy nomlari bundan ko'p uchrasa = ko'p yo'nalish
MAX_PHONES = 2          # xabarda shundan ko'p har xil raqam bo'lsa tashlanadi
PHONE_LIMIT = 3         # bitta raqam 24 soatda shundan ko'p e'lon bersa = dispetcher

client = TelegramClient(StringSession(SESSION_STRING), API_ID, API_HASH)
cargo_queue = asyncio.Queue(maxsize=300)
stats = Counter()

# ---------- matnni tozalash (kirill -> lotin, apostrofsiz) ----------
CYR = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo", "ж": "j",
    "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
    "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "x", "ц": "ts",
    "ч": "ch", "ш": "sh", "щ": "sh", "ъ": "", "ы": "i", "ь": "", "э": "e", "ю": "yu",
    "я": "ya", "ў": "o", "қ": "q", "ғ": "g", "ҳ": "h",
}


def norm(text: str) -> str:
    t = text.lower()
    for ch in "ʻʼ’‘`´'":
        t = t.replace(ch, "")
    return "".join(CYR.get(ch, ch) for ch in t)


# ---------- FAQAT O'ZBEKISTON ICHIDAGI JOY NOMLARI ----------
PLACES = {
    "Toshkent": ["toshkent", "tashkent", "toshkant", "toshknt"],
    "Samarqand": ["samarqand", "samarkand", "smrqnd"],
    "Buxoro": ["buxoro", "buxara", "bukhara"],
    "Navoiy": ["navoiy", "navoi", "navoyi"],
    "Xorazm": ["xorazm", "xorezm", "horazm"],
    "Urganch": ["urganch", "urgench"],
    "Xiva": ["xiva"],
    "Nukus": ["nukus"],
    "Qoraqalpog'iston": ["qoraqalpoq", "qoraqalpogiston", "karakalpak"],
    "Andijon": ["andijon", "andijan"],
    "Namangan": ["namangan"],
    "Farg'ona": ["fargona", "fergana"],
    "Qo'qon": ["qoqon", "kokand"],
    "Marg'ilon": ["margilon", "margilan"],
    "Qarshi": ["qarshi", "karshi"],
    "Termiz": ["termiz", "termez"],
    "Denov": ["denov", "denau"],
    "Jizzax": ["jizzax", "jizzakh", "dzhizak"],
    "Guliston": ["guliston", "gulistan"],
    "Sirdaryo": ["sirdaryo", "syrdarya"],
    "Zarafshon": ["zarafshon", "zarafshan"],
    "Uchquduq": ["uchquduq"],
    "Olmaliq": ["olmaliq", "almalyk"],
    "Angren": ["angren"],
    "Chirchiq": ["chirchiq", "chirchik"],
    "Bekobod": ["bekobod", "bekabad"],
    "Shahrisabz": ["shahrisabz", "shaxrisabz"],
    "Qashqadaryo": ["qashqadaryo", "kashkadarya"],
    "Surxondaryo": ["surxondaryo", "surxandaryo", "surkhandarya"],
    "Qumqo'rg'on": ["qumqorgon", "qumqurgon"],
    "G'ijduvon": ["gijduvon"],
    "Kogon": ["kogon"],
    "Muborak": ["muborak"],
    "Yangiyo'l": ["yangiyol"],
    "Zomin": ["zomin"],
    "Oltinko'l": ["oltinkol"],
    "O'zbekiston": ["ozbekiston", "uzbekistan"],
}

FOREIGN_KEYWORDS = [
    "almaty", "olmota", "alma ata", "shymkent", "shimkent", "chimkent",
    "qozogiston", "kazaxstan", "kazakhstan", "moskva", "moscow", "rossiya",
    "russia", "sankt-peterburg", "peterburg", "piter", "novosibirsk",
    "ekaterinburg", "kazan", "qirgiziston", "bishkek", "osh",
    "tojikiston", "dushanbe", "khujand", "turkmaniston", "ashxobod",
]

PLACE_PATTERNS = {
    name: re.compile(
        "(?:" + "|".join(re.escape(a) for a in sorted(al, key=len, reverse=True)) + r")(y?)(dan|ga|ka|qa)?"
    )
    for name, al in PLACES.items()
}

# ---------- filtr so'zlari ----------
BAD_WORDS = [
    "reklama", "obuna", "kanalga", "kanal ", "guruhga", "guruh ", "t.me", "http", "@",
    "aksiya", "chegirma", "kurs", "vakansiya", "ish kerak", "ishchi", "sotiladi",
    "sotaman", "arzon", "xizmat", "kompaniya", "komissiya", "kamissiya",
    "dispatcher", "dispetcher", "dispecher", "bezovta", "logist", "taksi",
    "kredit", "lizing", "yangi mashina", "avtosalon", "perevod", "xalqaro",
    "ushbu kanalga taklif qildi",
]

DRIVER_WORDS = [
    "mashina bor", "mashinam bor", "moshina bor", "bosh mashina", "bosh fura",
    "bosh turibdi", "bosh turibman", "bosh turibmiz", "yuk kerak", "yuk izlayman",
    "yuk qidiryapman", "yuk qidiraman", "yuk olaman", "yuk olamiz", "yuk topaman",
    "yukga tayyor", "yuk bering", "yuk bolsa", "yuk bor bolsa", "fura bor",
    "tent bor", "ref bor", "plashatka bor", "yuk berasizlarmi",
]

TRUCK_WORDS = [
    "fura", "tent", "ten ", "plashat", "ref ", "refrij", "mashina", "moshina",
    "kamaz", "isuzu", "gazel", "labo", "konteyner", "damas", "man ",
]

OWNER_PHRASES = [
    "yuk bor", "yuki bor", "yuklanadi", "yuklaymiz", "yuk tayyor", "yuk chiqadi",
    "yuk bor edi", "yuk bor!",
]

EMOJI_RE = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF]")

VALID_CODES = {
    "20", "33", "50", "55", "61", "62", "65", "66", "67", "69", "70", "71", "72",
    "73", "74", "75", "76", "77", "78", "79", "88", "90", "91", "93", "94", "95",
    "97", "98", "99",
}

PHONE_RE = re.compile(
    r"(?<!\d)(?:\+?998[\s\-()]*)?\(?(\d{2})\)?[\s\-]?(\d{3})[\s\-]?(\d{2})[\s\-]?(\d{2})(?!\d)"
)


def get_phones(text: str):
    out = []
    for m in PHONE_RE.finditer(text):
        if m.group(1) in VALID_CODES:
            p = "".join(m.groups())
            if p not in out:
                out.append(p)
    return out


# ---------- begona yozuvlarni tozalash ----------
STRIP_PATTERNS = [
    r"(?i)\btrassa\s*\|\s*1-qo['’`ʻ‘]?l\s*yuklar\b",
    r"(?i)\byo['’`ʻ‘]?lda\s*premium\b",
    r"(?i)\bbirinchi\s*qo['’`ʻ‘]?l\s*yuk\b",
    r"(?i)\byuk\s*top\s*bot\s*eng\s*ishonchli\s*yuklar\b",
    r"(?i)\bmanbani\s*ochish\b",
    r"(?i)\bqabul\s*qilish\b",
    r"(?i)\bbu\s*dispech\b",
    r"(?i)\S+\s+sizni\s+ushbu\s+kanalga\s+taklif\s+qildi\b",
]


def clean_source_text(text: str) -> str:
    cleaned = text
    for pat in STRIP_PATTERNS:
        cleaned = re.sub(pat, "", cleaned)
    lines = [re.sub(r"[ \t]{2,}", " ", line).strip() for line in cleaned.splitlines()]
    lines = [line for line in lines if line and not re.fullmatch(r"[·|•\-–—]+", line)]
    return "\n".join(lines).strip()[:MAX_TEXT]


# ---------- ma'lumotlarni ajratib olish ----------
def has_foreign_place(t: str) -> bool:
    return any(fk in t for fk in FOREIGN_KEYWORDS)


def find_places(t: str):
    found, mentions = [], 0
    for name, pat in PLACE_PATTERNS.items():
        ms = list(pat.finditer(t))
        if not ms:
            continue
        first = ms[0]
        role = {"dan": "from", "ga": "to", "ka": "to", "qa": "to"}.get(first.group(2))
        found.append((first.start(), name, role))
        mentions += len(ms)
    found.sort()
    return found, mentions


def make_route(found):
    if not found:
        return None
    froms = [p for p in found if p[2] == "from"]
    tos = [p for p in found if p[2] == "to"]
    if froms and tos and froms[0][1] != tos[0][1]:
        return f"{froms[0][1]} ➡️ {tos[0][1]}"
    if len(found) >= 2:
        first_place = found[0][1]
        second_place = next((p[1] for p in found[1:] if p[1] != first_place), None)
        if second_place:
            return f"{first_place} ➡️ {second_place}"
    return f"📍 {found[0][1]}"


def get_weight(t2: str):
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:t\b|tn\b|tonna|tonn)", t2)
    return f"{m.group(1).replace(',', '.')} t" if m else None


def get_truck(t2: str):
    names = []
    if "refrij" in t2 or re.search(r"\bref", t2):
        names.append("Ref fura")
    if "plashat" in t2:
        names.append("Plashatka")
    if re.search(r"\bten\b|\btent", t2):
        names.append("Tent fura")
    for key, label in [
        ("kamaz", "Kamaz"), ("isuzu", "Isuzu"), ("gazel", "Gazel"),
        ("labo", "Labo"), ("konteyner", "Konteyner"),
    ]:
        if re.search(r"\b" + key, t2):
            names.append(label)
    if not names and "fura" in t2:
        names.append("Fura")
    return " / ".join(names) if names else None


CARGO_MAP = [
    ("metal", "Metal"), ("kartoshka", "Kartoshka"), ("kartowka", "Kartoshka"),
    ("kartoska", "Kartoshka"), ("kartonka", "Kartonka"), ("shakar", "Shakar"),
    ("sement", "Sement"), ("piyoz", "Piyoz"), ("meva", "Meva"), ("sabzavot", "Sabzavot"),
    ("mebel", "Mebel"), ("texnika", "Texnika"), ("paxta", "Paxta"), ("bugdoy", "Bug'doy"),
    ("gisht", "G'isht"), ("taxta", "Taxta"), ("temir", "Temir"), ("komir", "Ko'mir"),
    ("oziq", "Oziq-ovqat"), ("un", "Un"), ("olma", "Olma"), ("uzum", "Uzum"),
    ("pomidor", "Pomidor"), ("sabzi", "Sabzi"), ("karobka", "Karobka"),
    ("rulon", "Rulon"), ("plitka", "Plitka"), ("shifer", "Shifer"),
    ("armatura", "Armatura"), ("truba", "Truba"), ("shina", "Shina"),
    ("laminat", "Laminat"), ("dsp", "DSP"), ("gaz blok", "Gaz blok"),
]


def get_cargo(t2: str):
    for key, label in CARGO_MAP:
        if re.search(r"\b" + re.escape(key), t2):
            return label
    return None


def get_price(t2: str):
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(mln|million|ming|k)\b", t2)
    if m:
        unit = "mln so'm" if m.group(2) in ("mln", "million") else "ming so'm"
        return f"{m.group(1).replace(',', '.')} {unit}"
    m = re.search(r"(?<![\d.,])(\d{1,3}(?:[.,\s]\d{3}){1,3})(?!\d)", t2)
    if m:
        digits = re.sub(r"\D", "", m.group(1))
        if len(digits) >= 6:
            return f"{int(digits):,}".replace(",", " ") + " so'm"
    return None


def build_post(text: str, found, phone: str) -> str:
    cleaned = clean_source_text(text)
    t2 = norm(PHONE_RE.sub(" ", cleaned))
    lines = [f"{BOT_TITLE} ({BOT_USERNAME}) — {BOT_SLOGAN}", ""]
    route = make_route(found)
    if route:
        lines.append(f"🧭 {route}")
    weight, truck, cargo, price = get_weight(t2), get_truck(t2), get_cargo(t2), get_price(t2)
    if weight:
        lines.append(f"⚖️ Vazn: {weight}")
    if truck:
        lines.append(f"🚚 Mashina: {truck}")
    if cargo:
        lines.append(f"📦 Yuk: {cargo}")
    if price:
        lines.append(f"💰 Narx: {price}")
    lines.append(f"☎️ Aloqa: +998{phone}")
    if cleaned:
        lines += ["", "📝 E'lon:", cleaned]
    return "\n".join(lines)


# ---------- baza ----------
def db():
    return sqlite3.connect(DB_PATH)


def init_db():
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS posts(
            chat_id INTEGER,
            msg_id INTEGER,
            source_url TEXT,
            source_title TEXT,
            phone TEXT,
            status TEXT DEFAULT 'new',
            PRIMARY KEY(chat_id, msg_id))""")
        cols = [r[1] for r in c.execute("PRAGMA table_info(posts)").fetchall()]
        if "source_title" not in cols:
            c.execute("ALTER TABLE posts ADD COLUMN source_title TEXT")
        c.execute("CREATE TABLE IF NOT EXISTS dispatchers(phone TEXT PRIMARY KEY)")
        c.execute("CREATE TABLE IF NOT EXISTS seen(h TEXT PRIMARY KEY, ts REAL)")
        c.execute("CREATE TABLE IF NOT EXISTS phone_log(phone TEXT, ts REAL)")
        c.execute("CREATE TABLE IF NOT EXISTS bot_users(user_id INTEGER PRIMARY KEY, first_name TEXT)")


def check_db(t: str, phone: str):
    now = time.time()
    with db() as c:
        if c.execute("SELECT 1 FROM dispatchers WHERE phone=?", (phone,)).fetchone():
            return False, "dispetcher_baza"
        h = re.sub(r"\W+", "", t)
        if c.execute("SELECT 1 FROM seen WHERE h=?", (h,)).fetchone():
            return False, "dublikat"
        c.execute("INSERT INTO seen VALUES(?,?)", (h, now))
        c.execute("INSERT INTO phone_log VALUES(?,?)", (phone, now))
        n = c.execute(
            "SELECT COUNT(*) FROM phone_log WHERE phone=? AND ts>?",
            (phone, now - 86400),
        ).fetchone()[0]
        if n > PHONE_LIMIT:
            return False, "raqam_kop"
    return True, ""


def source_link(chat, msg_id: int) -> str:
    uname = getattr(chat, "username", None)
    if uname:
        return f"https://t.me/{uname}/{msg_id}"
    cid = str(chat.id)
    cid = cid[4:] if cid.startswith("-100") else cid.lstrip("-")
    return f"https://t.me/c/{cid}/{msg_id}"


def source_name(chat) -> str:
    title = getattr(chat, "title", None)
    if title:
        return str(title).strip()
    first = getattr(chat, "first_name", None) or ""
    last = getattr(chat, "last_name", None) or ""
    full = f"{first} {last}".strip()
    if full:
        return full
    uname = getattr(chat, "username", None)
    return f"@{uname}" if uname else "Noma'lum manba"


# ---------- hamma guruh va kanalni tinglash ----------
@client.on(events.NewMessage(incoming=True))
async def handler(event):
    if not (event.is_group or event.is_channel):
        return
    if event.chat_id == TARGET_CHAT_ID:
        return
    stats["keldi"] += 1

    text = event.raw_text or ""
    if len(text) < 15:
        stats["qisqa"] += 1
        return
    if len(text) > MAX_TEXT:
        stats["uzun"] += 1
        return

    phones = get_phones(text)
    if not phones:
        stats["telefon_yoq"] += 1
        return
    if len(phones) > MAX_PHONES:
        stats["kop_telefon"] += 1
        return

    if len(EMOJI_RE.findall(text)) > 8:
        stats["kop_emoji"] += 1
        return

    t = norm(text)
    if has_foreign_place(t):
        stats["chet_el_yuki"] += 1
        return
    if any(b in t for b in BAD_WORDS):
        stats["reklama_soz"] += 1
        return
    if any(d in t for d in DRIVER_WORDS):
        stats["haydovchi_taklifi"] += 1
        return

    t_pad = t + " "
    owner = any(o in t_pad for o in OWNER_PHRASES) or (
        "kerak" in t_pad and any(w in t_pad for w in TRUCK_WORDS)
    )
    if not owner:
        stats["yuk_egasi_belgisi_yoq"] += 1
        return

    sender = await event.get_sender()
    if getattr(sender, "bot", False):
        return
    name = " ".join(
        filter(
            None,
            [
                getattr(sender, "first_name", None),
                getattr(sender, "last_name", None),
                getattr(sender, "title", None),
            ],
        )
    ).lower()
    if any(w in name for w in ("logist", "dispatch", "dispet", "dispech")):
        stats["yuboruvchi_dispetcher"] += 1
        return

    found, mentions = find_places(t)
    if not found:
        stats["joy_topilmadi"] += 1
        return
    if mentions > MAX_MENTIONS:
        stats["kop_yonalish"] += 1
        return

    phone = phones[0]
    ok, reason = check_db(t, phone)
    if not ok:
        stats[reason] += 1
        return

    chat = await event.get_chat()
    item = {
        "post": build_post(text, found, phone),
        "src": source_link(chat, event.id),
        "src_title": source_name(chat),
        "phone": phone,
        "ts": time.time(),
    }
    try:
        cargo_queue.put_nowait(item)
        stats["navbatga_tushdi"] += 1
    except asyncio.QueueFull:
        stats["navbat_tolgan"] += 1


# ---------- kanalga navbat bilan yuborish ----------
def make_keyboard(status: str = "new"):
    accept_label = "✅ Qabul qilindi" if status == "accepted" else "✅ Qabul qilish"
    return {
        "inline_keyboard": [
            [{"text": "🔗 Manbani ochish", "callback_data": "show_source"}],
            [
                {"text": accept_label, "callback_data": "accept"},
                {"text": "🚫 Bu dispech", "callback_data": "dispatcher"},
            ],
        ]
    }


async def send_item(http: httpx.AsyncClient, item: dict) -> bool:
    kb = make_keyboard("new")
    for _ in range(4):
        r = await http.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
            json={
                "chat_id": TARGET_CHAT_ID,
                "text": item["post"],
                "reply_markup": kb,
            },
        )
        res = r.json()
        if res.get("ok"):
            mid = res["result"]["message_id"]
            with db() as c:
                c.execute(
                    """INSERT OR REPLACE INTO posts(chat_id, msg_id, source_url, source_title, phone, status)
                       VALUES(?, ?, ?, ?, ?, 'new')""",
                    (TARGET_CHAT_ID, mid, item["src"], item["src_title"], item["phone"]),
                )
            stats["yuborildi"] += 1
            return True
        if res.get("error_code") == 429:
            wait = res.get("parameters", {}).get("retry_after", 5)
            print(f"Telegram kut dedi: {wait} soniya")
            await asyncio.sleep(wait + 1)
            continue
        print("Yuborishda xato:", res)
        return False
    return False


# ---------- tugmalar, /start va kanalga a'zo bo'lganda shaxsiy bot xabari ----------
async def answer_callback(http: httpx.AsyncClient, cq_id: str, text: str, show_alert: bool = False):
    await http.post(
        f"https://api.telegram.org/bot{BOT_TOKEN}/answerCallbackQuery",
        json={
            "callback_query_id": cq_id,
            "text": text[:200],
            "show_alert": show_alert,
        },
    )


async def send_bot_dm(http: httpx.AsyncClient, user_id: int, text: str):
    try:
        r = await http.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
            json={"chat_id": user_id, "text": text},
        )
        res = r.json()
        if not res.get("ok"):
            print(f"Shaxsiy xabar yuborilmadi ({user_id}):", res)
    except Exception as e:
        print(f"Shaxsiy xabar xatosi ({user_id}):", e)


async def handle_message_update(http: httpx.AsyncClient, msg: dict):
    chat = msg.get("chat") or {}
    from_user = msg.get("from") or {}
    if chat.get("type") == "private" and from_user.get("id"):
        uid = int(from_user["id"])
        fname = from_user.get("first_name") or ""
        with db() as c:
            c.execute(
                "INSERT OR REPLACE INTO bot_users(user_id, first_name) VALUES(?, ?)",
                (uid, fname),
            )
        txt = (msg.get("text") or "").strip()
        if txt.startswith("/start"):
            await send_bot_dm(
                http,
                uid,
                f"Assalomu alaykum! Siz {BOT_TITLE} ({BOT_USERNAME}) — {BOT_SLOGAN} botidasiz.\n\n"
                "Kanalga a'zo bo'lganingizda ham yangi yuklar va muhim xabarlar haqida shu yerda xabardor bo'lasiz.",
            )


async def handle_chat_member_update(http: httpx.AsyncClient, cm: dict):
    chat = cm.get("chat") or {}
    if int(chat.get("id") or 0) != TARGET_CHAT_ID:
        return
    old_status = (cm.get("old_chat_member") or {}).get("status")
    new_status = (cm.get("new_chat_member") or {}).get("status")
    user = (cm.get("new_chat_member") or {}).get("user") or {}
    uid = user.get("id")
    if not uid:
        return

    joined_statuses = {"member", "administrator", "creator"}
    if old_status not in joined_statuses and new_status in joined_statuses:
        with db() as c:
            c.execute(
                "INSERT OR IGNORE INTO bot_users(user_id, first_name) VALUES(?, ?)",
                (int(uid), user.get("first_name") or ""),
            )
        await send_bot_dm(
            http,
            int(uid),
            f"Tabriklaymiz! Siz kanalga a'zo bo'ldingiz.\n"
            f"Bot: {BOT_TITLE} ({BOT_USERNAME}) — {BOT_SLOGAN}.\n"
            "Eng yangi 1-qo'l yuk e'lonlarini shu bot orqali kuzatib boring!",
        )


async def handle_callback(http: httpx.AsyncClient, cq: dict):
    cq_id = cq["id"]
    data = cq.get("data", "")
    from_user = cq.get("from") or {}
    uid = from_user.get("id")
    if uid:
        with db() as c:
            c.execute(
                "INSERT OR IGNORE INTO bot_users(user_id, first_name) VALUES(?, ?)",
                (int(uid), from_user.get("first_name") or ""),
            )

    msg = cq.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id")
    msg_id = msg.get("message_id")

    if not chat_id or not msg_id:
        await answer_callback(http, cq_id, "Xabar topilmadi")
        return

    with db() as c:
        row = c.execute(
            "SELECT source_url, source_title, phone, status FROM posts WHERE chat_id=? AND msg_id=?",
            (chat_id, msg_id),
        ).fetchone()

    src_url = row[0] if row and row[0] else "Havola topilmadi"
    src_title = row[1] if row and row[1] else "Noma'lum manba"
    phone = row[2] if row and row[2] else ""
    status = row[3] if row and row[3] else "new"

    if data == "show_source":
        info = f"Manba: {src_title}\nHavola: {src_url}"
        await answer_callback(http, cq_id, info, show_alert=True)
        return

    if data == "accept":
        if status == "accepted":
            await answer_callback(http, cq_id, "Bu yuk allaqachon qabul qilingan.")
            return

        with db() as c:
            c.execute(
                "UPDATE posts SET status='accepted' WHERE chat_id=? AND msg_id=?",
                (chat_id, msg_id),
            )

        await http.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/editMessageReplyMarkup",
            json={
                "chat_id": chat_id,
                "message_id": msg_id,
                "reply_markup": make_keyboard("accepted"),
            },
        )
        await answer_callback(http, cq_id, "Qabul qilindi!")
        return

    if data == "dispatcher":
        if phone:
            with db() as c:
                c.execute("INSERT OR IGNORE INTO dispatchers(phone) VALUES(?)", (phone,))
                c.execute(
                    "UPDATE posts SET status='dispatcher' WHERE chat_id=? AND msg_id=?",
                    (chat_id, msg_id),
                )
        await http.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/deleteMessage",
            json={"chat_id": chat_id, "message_id": msg_id},
        )
        await answer_callback(http, cq_id, "Dispetcher bazaga qo'shildi va xabar o'chirildi.")


async def bot_callback_poller():
    offset = 0
    allowed = json.dumps(["message", "callback_query", "chat_member"])
    async with httpx.AsyncClient(timeout=35) as http:
        while True:
            try:
                r = await http.get(
                    f"https://api.telegram.org/bot{BOT_TOKEN}/getUpdates",
                    params={"offset": offset, "timeout": 25, "allowed_updates": allowed},
                )
                data = r.json()
                if data.get("ok"):
                    for upd in data.get("result", []):
                        offset = upd["update_id"] + 1
                        if "message" in upd:
                            await handle_message_update(http, upd["message"])
                        if "callback_query" in upd:
                            await handle_callback(http, upd["callback_query"])
                        if "chat_member" in upd:
                            await handle_chat_member_update(http, upd["chat_member"])
                else:
                    await asyncio.sleep(3)
            except Exception as e:
                print("Callback poller xatosi:", e)
                await asyncio.sleep(3)


async def queue_sender():
    async with httpx.AsyncClient(timeout=20) as http:
        while True:
            item = await cargo_queue.get()
            try:
                if time.time() - item["ts"] > MAX_AGE:
                    stats["eskirgan"] += 1
                    continue
                await send_item(http, item)
                await asyncio.sleep(SEND_DELAY)
            except Exception as e:
                print("Sender xatosi:", e)
                await asyncio.sleep(5)
            finally:
                cargo_queue.task_done()


async def stats_printer():
    while True:
        await asyncio.sleep(60)
        if stats:
            print("Oxirgi daqiqa:", dict(stats))
            stats.clear()


async def main():
    init_db()
    await client.start()
    await client.get_dialogs()
    asyncio.create_task(queue_sender())
    asyncio.create_task(bot_callback_poller())
    asyncio.create_task(stats_printer())
    print("Userbot ishga tushdi: hamma guruh va kanallar tinglanmoqda")
    await client.run_until_disconnected()


if __name__ == "__main__":
    asyncio.run(main())