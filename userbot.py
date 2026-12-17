<<<<<<< HEAD
﻿import asyncio
import html
import math
import os
import re
import sqlite3
import time
from collections import Counter, deque

import httpx
from dotenv import load_dotenv
from telethon import TelegramClient, events
from telethon.sessions import StringSession

load_dotenv(override=True)

API_ID = int(os.getenv("API_ID"))
API_HASH = os.getenv("API_HASH")
SESSION_STRING = os.getenv("SESSION_STRING")
BOT_TOKEN = os.getenv("BOT_TOKEN")

_raw_target = (
    os.getenv("TARGET_CHAT_ID")
    or os.getenv("TARGET_CHANNEL_ID")
    or os.getenv("CHANNEL_ID")
    or ""
).strip()
TARGET_CHAT_ID = int(_raw_target) if _raw_target.lstrip("-").isdigit() else _raw_target

DB_PATH = os.path.join(os.getenv("DATA_DIR", "."), "cargo_moderation.db")

BRAND = "Yuk Top Bot eng ishonchli yuklar"   # post sarlavhasi

SEND_DELAY = 3.5        # kanalga xabarlar orasidagi pauza (soniya)
MAX_AGE = 15 * 60       # 15 daqiqadan eski e'lon tashlanadi
MAX_TEXT = 400          # shundan uzun xabar = reklama yoki ro'yxat
MAX_MENTIONS = 3        # joy nomlari bundan ko'p uchrasa = ko'p yo'nalish
MAX_PHONES = 2          # xabarda shundan ko'p har xil raqam bo'lsa tashlanadi
PHONE_LIMIT = 3         # bitta raqam 24 soatda shundan ko'p e'lon bersa = dispetcher
ROAD_FACTOR = 1.25      # to'g'ri chiziq masofasini yo'l masofasiga taxminiy aylantirish
MAIN_WEIGHT = 3         # asosiy («markazi») manbalarning navbat vazni

# ---------- YUK OLINADIGAN MANBALAR ----------
SOURCE_USERNAMES = {"yukmarkzimega", "uhxjccxyxjcufhhh", "trallervodiy", "tanar_xizmati"}
SOURCE_TITLE_WORDS = ["markazi", "tralleruzb", "tanar@"]
MAIN_WORDS = ["markazi"]
BLOCK_WORDS = ["lorry", "lorri"]

client = TelegramClient(StringSession(SESSION_STRING), API_ID, API_HASH)
stats = Counter()
source_cache = {}
source_queues = {}
rotation = []
rot_pos = 0

# ---------- matnni tozalash (kirill -> lotin, apostrofsiz) ----------
CYR = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo", "ж": "j",
    "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
    "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "x", "ц": "ts",
    "ч": "ch", "ш": "sh", "щ": "sh", "ъ": "", "ы": "i", "ь": "", "э": "e", "ю": "yu",
    "я": "ya", "ў": "o", "қ": "q", "ғ": "g", "ҳ": "h",
}


def norm(text):
    t = text.lower()
    for ch in "ʻʼ’‘`´'":
        t = t.replace(ch, "")
    return "".join(CYR.get(ch, ch) for ch in t)


def esc(s):
    return html.escape(s, quote=False)


# ---------- O'zbekiston joylari: nom -> (variantlar, kenglik, uzunlik) ----------
PLACES = {
    "Toshkent": (["toshkent", "tashkent", "toshkant"], 41.2995, 69.2401),
    "Samarqand": (["samarqand", "samarkand"], 39.6542, 66.9597),
    "Buxoro": (["buxoro", "buxara", "bukhara"], 39.7747, 64.4286),
    "Navoiy": (["navoiy", "navoi", "navoyi"], 40.0844, 65.3792),
    "Urganch": (["urganch", "urgench"], 41.5500, 60.6333),
    "Xorazm": (["xorazm", "xorezm", "horazm"], 41.5500, 60.6333),
    "Xiva": (["xiva"], 41.3783, 60.3639),
    "Beruniy": (["beruniy"], 41.6911, 60.7522),
    "To'rtko'l": (["tortkol", "turtkul"], 41.5503, 61.0006),
    "Nukus": (["nukus"], 42.4600, 59.6100),
    "Qoraqalpog'iston": (["qoraqalpoq", "qoraqalpogiston", "karakalpak"], 42.4600, 59.6100),
    "Andijon": (["andijon", "andijan"], 40.7821, 72.3442),
    "Asaka": (["asaka"], 40.6411, 72.2381),
    "Oltinko'l": (["oltinkol"], 40.8100, 72.1800),
    "Namangan": (["namangan"], 40.9983, 71.6726),
    "Chust": (["chust"], 41.0017, 71.2358),
    "Farg'ona": (["fargona", "fergana"], 40.3864, 71.7864),
    "Qo'qon": (["qoqon", "kokand"], 40.5286, 70.9425),
    "Marg'ilon": (["margilon", "margilan"], 40.4711, 71.7247),
    "Qarshi": (["qarshi", "karshi"], 38.8606, 65.7890),
    "Qashqadaryo": (["qashqadaryo", "kashkadarya"], 38.8606, 65.7890),
    "Shahrisabz": (["shahrisabz", "shaxrisabz"], 39.0578, 66.8342),
    "G'uzor": (["guzor"], 38.6200, 66.2500),
    "Muborak": (["muborak"], 39.2517, 65.1533),
    "Termiz": (["termiz", "termez"], 37.2242, 67.2783),
    "Surxondaryo": (["surxondaryo", "surxandaryo", "surkhandarya"], 37.2242, 67.2783),
    "Denov": (["denov", "denau"], 38.2714, 67.9006),
    "Qumqo'rg'on": (["qumqorgon", "qumqurgon"], 37.8300, 67.5833),
    "Jizzax": (["jizzax", "jizzakh", "dzhizak"], 40.1158, 67.8422),
    "Zomin": (["zomin"], 39.9611, 68.3944),
    "Guliston": (["guliston", "gulistan"], 40.4897, 68.7842),
    "Sirdaryo": (["sirdaryo", "syrdarya"], 40.4897, 68.7842),
    "Zarafshon": (["zarafshon", "zarafshan"], 41.5750, 64.2000),
    "Uchquduq": (["uchquduq"], 42.1558, 63.5578),
    "Nurota": (["nurota"], 40.5614, 65.6891),
    "G'ijduvon": (["gijduvon"], 40.1000, 64.6833),
    "Kogon": (["kogon"], 39.7217, 64.5517),
    "G'azli": (["gazli"], 40.1333, 63.4500),
    "Olmaliq": (["olmaliq", "almalyk"], 40.8444, 69.5983),
    "Angren": (["angren"], 41.0167, 70.1436),
    "Chirchiq": (["chirchiq", "chirchik"], 41.4689, 69.5822),
    "Bekobod": (["bekobod", "bekabad"], 40.2200, 69.2697),
    "Yangiyo'l": (["yangiyol"], 41.1117, 69.0467),
}

PLACE_PATTERNS = {
    name: re.compile(
        "(?:" + "|".join(re.escape(a) for a in sorted(v[0], key=len, reverse=True)) + r")(y?)(dan|ga|ka|qa)?"
    )
    for name, v in PLACES.items()
}

# ---------- xorijiy yuklar (olinmaydi) ----------
FOREIGN_RE = re.compile(
    r"\b(?:rossiya|russia|moskva|moscow|sankt|peterburg|novosibirsk|ekaterinburg|nijnekam|"
    r"chelyabinsk|krasnodar|volgograd|saratov|orenburg|tyumen|omsk|kazan\b|samara(?![qk])|"
    r"almaty|olmota|astana|shymkent|shimkent|chimkent|aktau|aktobe|kostanay|qostanay|"
    r"pavlodar|karaganda|qaraganda|qozogiston|qozoqiston|kazaxstan|kazakhstan|qirgiz|"
    r"bishkek|tojikiston|tajikistan|dushanbe|turkmaniston|ashgabat|afgoniston|kabul|"
    r"turkiya|istanbul|xitoy|kitay|china|eron\b|tehron|ozarbayjon|baku\b|gruziya|tbilisi|"
    r"belarus|minsk|ukraina|kiyev|polsha|germaniya|yevropa|europe|litva|latviya|"
    r"bolgariya|vengriya|chexiya|rumyniya|export|eksport|xalqaro|mejdunarod)"
)

# ---------- filtr so'zlari ----------
BAD_WORDS = [
    "reklama", "obuna", "kanalga", "kanal ", "guruhga", "guruh ", "t.me", "http", "@",
    "aksiya", "chegirma", "kurs", "vakansiya", "ish kerak", "ishchi", "sotiladi",
    "sotaman", "arzon", "xizmat", "kompaniya", "komissiya", "kamissiya",
    "dispatcher", "dispetcher", "dispecher", "bezovta", "logist", "taksi",
    "kredit", "lizing", "yangi mashina", "avtosalon", "lorry", "lorri",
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
    "yuk bor", "yuki bor", "yukimiz", "yuklanadi", "yuklaymiz", "yuk tayyor",
    "yuk chiqadi", "yuk bor edi", "yuk bor!",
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


def get_phones(text):
    out = []
    for m in PHONE_RE.finditer(text):
        if m.group(1) in VALID_CODES:
            p = "".join(m.groups())
            if p not in out:
                out.append(p)
    return out


# ---------- manbani aniqlash ----------
def match_source(chat):
    uname = (getattr(chat, "username", None) or "").lower()
    if not uname:
        for u in (getattr(chat, "usernames", None) or []):
            if getattr(u, "username", None):
                uname = u.username.lower()
                break
    raw_title = getattr(chat, "title", None) or ""
    title = norm(raw_title)
    if any(w in title or w in uname for w in BLOCK_WORDS):
        return None
    if uname in SOURCE_USERNAMES or any(w in title for w in SOURCE_TITLE_WORDS):
        weight = MAIN_WEIGHT if any(w in title for w in MAIN_WORDS) else 1
        return {"title": raw_title or uname or "Manba", "username": uname, "weight": weight}
    return None


# ---------- ma'lumotlarni ajratib olish ----------
def find_places(t):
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
    froms = [p for p in found if p[2] == "from"]
    tos = [p for p in found if p[2] == "to"]
    if froms and tos and froms[0][1] != tos[0][1]:
        a, b = froms[0][1], tos[0][1]
    elif len(found) >= 2:
        a, b = found[0][1], found[1][1]
    elif len(found) == 1:
        return f"📍 {found[0][1]}", None, None
    else:
        return None, None, None
    return f"{a} ➡️ {b}", a, b


def distance_km(a, b):
    la1, lo1 = PLACES[a][1], PLACES[a][2]
    la2, lo2 = PLACES[b][1], PLACES[b][2]
    p1, p2 = math.radians(la1), math.radians(la2)
    dphi = p2 - p1
    dl = math.radians(lo2 - lo1)
    h = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return int(round(2 * 6371 * math.asin(math.sqrt(h)) * ROAD_FACTOR))


def get_weight(t2):
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:tonna|tonn|ton|tn|t)\b", t2)
    return f"{m.group(1).replace(',', '.')} t" if m else None


def get_truck(t2):
    names = []
    if "refrij" in t2 or re.search(r"\bref", t2):
        names.append("Ref fura")
    if "plashat" in t2:
        names.append("Plashatka")
    if re.search(r"\bten\b|\btent", t2):
        names.append("Tent fura")
    for key, label in [
        ("kamaz", "Kamaz"),
        ("isuzu", "Isuzu"),
        ("gazel", "Gazel"),
        ("labo", "Labo"),
        ("konteyner", "Konteyner"),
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
    ("mebel", "Mebel"), ("matras", "Matras"), ("texnika", "Texnika"), ("paxta", "Paxta"),
    ("bugdoy", "Bug'doy"), ("gisht", "G'isht"), ("taxta", "Taxta"), ("temir", "Temir"),
    ("komir", "Ko'mir"), ("oziq", "Oziq-ovqat"), ("olma", "Olma"), ("uzum", "Uzum"),
    ("pomidor", "Pomidor"), ("sabzi", "Sabzi"), ("karobka", "Karobka"),
    ("rulon", "Rulon"), ("plitka", "Plitka"), ("shifer", "Shifer"),
    ("armatura", "Armatura"), ("truba", "Truba"), ("shina", "Shina"),
    ("laminat", "Laminat"), ("dsp", "DSP"), ("gaz blok", "Gaz blok"),
]


def get_cargo(t2):
    for key, label in CARGO_MAP:
        if re.search(r"\b" + re.escape(key), t2):
            return label
    return None


def get_price(t2):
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


def build_post(text, found, phone):
    t2 = norm(PHONE_RE.sub(" ", text))
    route, a, b = make_route(found)
    lines = [f"🚛🅿️ <b>{esc(BRAND)}</b> ✅", "<b>BIRINCHI QO'L YUK</b>", ""]
    if route:
        lines.append(f"🧭 <b>{esc(route)}</b>")
    if a and b:
        d = distance_km(a, b)
        if d >= 5:
            lines.append(f"🛣 Masofa: ~{d} km")
    weight, truck, cargo, price = get_weight(t2), get_truck(t2), get_cargo(t2), get_price(t2)
    if weight:
        lines.append(f"⚖️ Vazn: {weight}")
    if truck:
        lines.append(f"🚚 Mashina: {truck}")
    if cargo:
        lines.append(f"📦 Yuk: {esc(cargo)}")
    if price:
        lines.append(f"💰 Narx: {price}")
    lines.append(f"☎️ Aloqa: +998{phone}")
    lines += ["", "📝 <b>E'lon:</b>", f"<blockquote>{esc(text.strip()[:MAX_TEXT])}</blockquote>"]
    return "\n".join(lines)


# ---------- baza ----------
def db():
    conn = sqlite3.connect(DB_PATH, timeout=15.0)
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


def init_db():
    with db() as c:
        c.execute(
            """CREATE TABLE IF NOT EXISTS posts(
            chat_id INTEGER, msg_id INTEGER, source_url TEXT, phone TEXT,
            status TEXT DEFAULT 'new', PRIMARY KEY(chat_id, msg_id))"""
        )
        try:
            c.execute("ALTER TABLE posts ADD COLUMN source_title TEXT")
        except sqlite3.OperationalError:
            pass
        c.execute("CREATE TABLE IF NOT EXISTS dispatchers(phone TEXT PRIMARY KEY)")
        c.execute("CREATE TABLE IF NOT EXISTS seen(h TEXT PRIMARY KEY, ts REAL)")
        c.execute("CREATE TABLE IF NOT EXISTS phone_log(phone TEXT, ts REAL)")


def check_db(t, phone):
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


# ---------- manbalar bo'yicha navbat (almashib olish) ----------
def enqueue(chat_id, weight, item):
    if chat_id not in source_queues:
        source_queues[chat_id] = deque(maxlen=40)
        rotation.extend([chat_id] * weight)
    source_queues[chat_id].append(item)


def next_item():
    global rot_pos
    n = len(rotation)
    for _ in range(n):
        cid = rotation[rot_pos % n]
        rot_pos += 1
        q = source_queues[cid]
        if q:
            return q.popleft()
    return None


# ---------- tinglash: faqat tanlangan manbalar ----------
@client.on(events.NewMessage(incoming=True))
async def handler(event):
    if not (event.is_group or event.is_channel):
        return
    if event.chat_id == TARGET_CHAT_ID:
        return

    src = source_cache.get(event.chat_id)
    if src is None:
        chat = await event.get_chat()
        src = match_source(chat) or False
        source_cache[event.chat_id] = src
    if not src:
        stats["boshqa_guruh"] += 1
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
    if any(b in t for b in BAD_WORDS):
        stats["reklama_soz"] += 1
        return
    if FOREIGN_RE.search(t):
        stats["xorijiy_yuk"] += 1
        return
    if any(d in t for d in DRIVER_WORDS):
        stats["haydovchi_taklifi"] += 1
        return

    t_pad = t + " "
    owner = (
        any(o in t_pad for o in OWNER_PHRASES)
        or ("kerak" in t_pad and any(w in t_pad for w in TRUCK_WORDS))
        or (get_weight(norm(PHONE_RE.sub(" ", text))) and " bor " in t_pad)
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
    if any(w in name for w in ("logist", "dispatch", "dispet", "dispech", "lorry")):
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

    if src["username"]:
        link = f"https://t.me/{src['username']}/{event.id}"
        public = True
    else:
        cid = str(event.chat_id)
        cid = cid[4:] if cid.startswith("-100") else cid.lstrip("-")
        link = f"https://t.me/c/{cid}/{event.id}"
        public = False

    item = {
        "post": build_post(text, found, phone),
        "src": link,
        "public": public,
        "title": src["title"],
        "phone": phone,
        "ts": time.time(),
    }
    enqueue(event.chat_id, src["weight"], item)
    stats["navbatga_tushdi"] += 1
    stats["manba_" + re.sub(r"[^a-z0-9]", "", norm(src["title"]))[:14]] += 1


# ---------- kanalga navbat bilan yuborish (429 chekloviga tushmaslik uchun) ----------
def make_keyboard(item):
    if item["public"]:
        label = f"🔗 Manbani ochish · {item['title'][:24]}"
        first = [{"text": label, "url": item["src"]}]
    else:
        first = [{"text": "🔗 Manbani ochish", "callback_data": "source"}]
    return {
        "inline_keyboard": [
            first,
            [
                {"text": "✅ Qabul qilish", "callback_data": "accept"},
                {"text": "🚫 Bu dispech", "callback_data": "dispatcher"},
            ],
        ]
    }


async def send_item(http, item):
    kb = make_keyboard(item)
    for _ in range(4):
        r = await http.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
            json={
                "chat_id": TARGET_CHAT_ID,
                "text": item["post"],
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
                "reply_markup": kb,
            },
        )
        res = r.json()
        if res.get("ok"):
            mid = res["result"]["message_id"]
            with db() as c:
                c.execute(
                    "INSERT OR REPLACE INTO posts(chat_id,msg_id,source_url,phone,source_title) "
                    "VALUES(?,?,?,?,?)",
                    (TARGET_CHAT_ID, mid, item["src"], item["phone"], item["title"]),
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


async def queue_sender():
    async with httpx.AsyncClient(timeout=20) as http:
        while True:
            item = next_item()
            if item is None:
                await asyncio.sleep(1)
                continue
            try:
                if time.time() - item["ts"] > MAX_AGE:
                    stats["eskirgan"] += 1
                    continue
                await send_item(http, item)
                await asyncio.sleep(SEND_DELAY)
            except Exception as e:
                print("Sender xatosi:", e)
                await asyncio.sleep(5)


async def stats_printer():
    while True:
        await asyncio.sleep(60)
        if stats:
            print("Oxirgi daqiqa:", dict(stats))
            stats.clear()


async def report_sources():
    lines = []
    async for d in client.iter_dialogs():
        if not (d.is_group or d.is_channel):
            continue
        s = match_source(d.entity)
        if s:
            lines.append(f"  - {s['title']} (vazn {s['weight']})")
    print(f"Yuk olinadigan manbalar ({len(lines)} ta):")
    for line in lines:
        print(line)
    if not lines:
        print("DIQQAT: hech bir manba topilmadi. Akkaunt guruhlarga a'zomi?")


async def main():
    init_db()
    await client.start()
    await client.get_dialogs()
    await report_sources()
    asyncio.create_task(queue_sender())
    asyncio.create_task(stats_printer())
    print("Userbot ishga tushdi")
    await client.run_until_disconnected()


if __name__ == "__main__":
    asyncio.run(main())
=======
import asyncio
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

BRAND = "Yuk Top Bot eng ishonchli yuklar"   # post sarlavhasi (faqat shu chiqadi)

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
CYR = {"а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo", "ж": "j",
       "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
       "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "x", "ц": "ts",
       "ч": "ch", "ш": "sh", "щ": "sh", "ъ": "", "ы": "i", "ь": "", "э": "e", "ю": "yu",
       "я": "ya", "ў": "o", "қ": "q", "ғ": "g", "ҳ": "h"}


def norm(text):
    t = text.lower()
    for ch in "ʻʼ’‘`´'":
        t = t.replace(ch, "")
    return "".join(CYR.get(ch, ch) for ch in t)


# ---------- joy nomlari (apostrofsiz variantlar) ----------
PLACES = {
    "Toshkent": ["toshkent", "tashkent", "toshkant"],
    "Samarqand": ["samarqand", "samarkand"],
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
    "Almaty": ["almaty", "olmota", "alma ata"],
    "Shymkent": ["shymkent", "shimkent", "chimkent"],
    "Qozog'iston": ["qozogiston", "kazaxstan", "kazakhstan"],
    "Moskva": ["moskva", "moscow"],
    "Rossiya": ["rossiya", "russia"],
}

PLACE_PATTERNS = {
    name: re.compile(
        "(?:" + "|".join(re.escape(a) for a in sorted(al, key=len, reverse=True)) + r")(y?)(dan|ga|ka|qa)?")
    for name, al in PLACES.items()
}

# ---------- filtr so'zlari ----------
BAD_WORDS = ["reklama", "obuna", "kanalga", "kanal ", "guruhga", "guruh ", "t.me", "http", "@",
             "aksiya", "chegirma", "kurs", "vakansiya", "ish kerak", "ishchi", "sotiladi",
             "sotaman", "arzon", "xizmat", "kompaniya", "komissiya", "kamissiya",
             "dispatcher", "dispetcher", "dispecher", "bezovta", "logist", "taksi",
             "kredit", "lizing", "yangi mashina", "avtosalon"]

# haydovchi o'zini taklif qilyapti (bu yuk emas)
DRIVER_WORDS = ["mashina bor", "mashinam bor", "moshina bor", "bosh mashina", "bosh fura",
                "bosh turibdi", "bosh turibman", "bosh turibmiz", "yuk kerak", "yuk izlayman",
                "yuk qidiryapman", "yuk qidiraman", "yuk olaman", "yuk olamiz", "yuk topaman",
                "yukga tayyor", "yuk bering", "yuk bolsa", "yuk bor bolsa", "fura bor",
                "tent bor", "ref bor", "plashatka bor", "yuk berasizlarmi"]

TRUCK_WORDS = ["fura", "tent", "ten ", "plashat", "ref ", "refrij", "mashina", "moshina",
               "kamaz", "isuzu", "gazel", "labo", "konteyner", "damas", "man "]

OWNER_PHRASES = ["yuk bor", "yuki bor", "yuklanadi", "yuklaymiz", "yuk tayyor", "yuk chiqadi",
                 "yuk bor edi", "yuk bor!"]

EMOJI_RE = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF]")

VALID_CODES = {"20", "33", "50", "55", "61", "62", "65", "66", "67", "69", "70", "71", "72",
               "73", "74", "75", "76", "77", "78", "79", "88", "90", "91", "93", "94", "95",
               "97", "98", "99"}

PHONE_RE = re.compile(
    r"(?<!\d)(?:\+?998[\s\-()]*)?\(?(\d{2})\)?[\s\-]?(\d{3})[\s\-]?(\d{2})[\s\-]?(\d{2})(?!\d)")


def get_phones(text):
    out = []
    for m in PHONE_RE.finditer(text):
        if m.group(1) in VALID_CODES:
            p = "".join(m.groups())
            if p not in out:
                out.append(p)
    return out


# ---------- ma'lumotlarni ajratib olish ----------
def find_places(t):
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
    froms = [p for p in found if p[2] == "from"]
    tos = [p for p in found if p[2] == "to"]
    if froms and tos and froms[0][1] != tos[0][1]:
        return f"{froms[0][1]} ➡️ {tos[0][1]}"
    if len(found) >= 2:
        return f"{found[0][1]} ➡️ {found[1][1]}"
    if len(found) == 1:
        return f"📍 {found[0][1]}"
    return None


def get_weight(t2):
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:t\b|tn\b|tonna|tonn)", t2)
    return f"{m.group(1).replace(',', '.')} t" if m else None


def get_truck(t2):
    names = []
    if "refrij" in t2 or re.search(r"\bref", t2):
        names.append("Ref fura")
    if "plashat" in t2:
        names.append("Plashatka")
    if re.search(r"\bten\b|\btent", t2):
        names.append("Tent fura")
    for key, label in [("kamaz", "Kamaz"), ("isuzu", "Isuzu"), ("gazel", "Gazel"),
                       ("labo", "Labo"), ("konteyner", "Konteyner")]:
        if re.search(r"\b" + key, t2):
            names.append(label)
    if not names and "fura" in t2:
        names.append("Fura")
    return " / ".join(names) if names else None


CARGO_MAP = [("metal", "Metal"), ("kartoshka", "Kartoshka"), ("kartowka", "Kartoshka"),
             ("kartoska", "Kartoshka"), ("kartonka", "Kartonka"), ("shakar", "Shakar"),
             ("sement", "Sement"), ("piyoz", "Piyoz"), ("meva", "Meva"), ("sabzavot", "Sabzavot"),
             ("mebel", "Mebel"), ("texnika", "Texnika"), ("paxta", "Paxta"), ("bugdoy", "Bug'doy"),
             ("gisht", "G'isht"), ("taxta", "Taxta"), ("temir", "Temir"), ("komir", "Ko'mir"),
             ("oziq", "Oziq-ovqat"), ("un", "Un"), ("olma", "Olma"), ("uzum", "Uzum"),
             ("pomidor", "Pomidor"), ("sabzi", "Sabzi"), ("karobka", "Karobka"),
             ("rulon", "Rulon"), ("plitka", "Plitka"), ("shifer", "Shifer"),
             ("armatura", "Armatura"), ("truba", "Truba"), ("shina", "Shina"),
             ("laminat", "Laminat"), ("dsp", "DSP"), ("gaz blok", "Gaz blok")]


def get_cargo(t2):
    for key, label in CARGO_MAP:
        if re.search(r"\b" + re.escape(key), t2):
            return label
    return None


def get_price(t2):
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


def build_post(text, found, phone):
    t2 = norm(PHONE_RE.sub(" ", text))
    lines = [BRAND, ""]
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
    lines += ["", "📝 E'lon:", text.strip()[:MAX_TEXT]]
    return "\n".join(lines)


# ---------- baza ----------
def db():
    return sqlite3.connect(DB_PATH)


def init_db():
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS posts(
            chat_id INTEGER, msg_id INTEGER, source_url TEXT, phone TEXT,
            status TEXT DEFAULT 'new', PRIMARY KEY(chat_id, msg_id))""")
        try:
            c.execute("ALTER TABLE posts ADD COLUMN source_title TEXT")
        except sqlite3.OperationalError:
            pass   # ustun allaqachon bor
        c.execute("CREATE TABLE IF NOT EXISTS dispatchers(phone TEXT PRIMARY KEY)")
        c.execute("CREATE TABLE IF NOT EXISTS seen(h TEXT PRIMARY KEY, ts REAL)")
        c.execute("CREATE TABLE IF NOT EXISTS phone_log(phone TEXT, ts REAL)")


def check_db(t, phone):
    now = time.time()
    with db() as c:
        if c.execute("SELECT 1 FROM dispatchers WHERE phone=?", (phone,)).fetchone():
            return False, "dispetcher_baza"
        h = re.sub(r"\W+", "", t)
        if c.execute("SELECT 1 FROM seen WHERE h=?", (h,)).fetchone():
            return False, "dublikat"
        c.execute("INSERT INTO seen VALUES(?,?)", (h, now))
        c.execute("INSERT INTO phone_log VALUES(?,?)", (phone, now))
        n = c.execute("SELECT COUNT(*) FROM phone_log WHERE phone=? AND ts>?",
                      (phone, now - 86400)).fetchone()[0]
        if n > PHONE_LIMIT:
            return False, "raqam_kop"
    return True, ""


def source_link(chat, msg_id):
    uname = getattr(chat, "username", None)
    if uname:
        return f"https://t.me/{uname}/{msg_id}"
    cid = str(chat.id)
    cid = cid[4:] if cid.startswith("-100") else cid.lstrip("-")
    return f"https://t.me/c/{cid}/{msg_id}"


def source_title(chat):
    return (getattr(chat, "title", None) or getattr(chat, "username", None) or "Noma'lum")[:100]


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
    if any(b in t for b in BAD_WORDS):
        stats["reklama_soz"] += 1
        return
    if any(d in t for d in DRIVER_WORDS):
        stats["haydovchi_taklifi"] += 1
        return

    t_pad = t + " "
    owner = any(o in t_pad for o in OWNER_PHRASES) or (
        "kerak" in t_pad and any(w in t_pad for w in TRUCK_WORDS))
    if not owner:
        stats["yuk_egasi_belgisi_yoq"] += 1
        return

    sender = await event.get_sender()
    if getattr(sender, "bot", False):
        return
    name = " ".join(filter(None, [getattr(sender, "first_name", None),
                                  getattr(sender, "last_name", None),
                                  getattr(sender, "title", None)])).lower()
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
    item = {"post": build_post(text, found, phone),
            "src": source_link(chat, event.id),
            "title": source_title(chat),
            "phone": phone, "ts": time.time()}
    try:
        cargo_queue.put_nowait(item)
        stats["navbatga_tushdi"] += 1
    except asyncio.QueueFull:
        stats["navbat_tolgan"] += 1


# ---------- kanalga navbat bilan yuborish (429 chekloviga tushmaslik uchun) ----------
# ---------- kanalga navbat bilan yuborish (429 chekloviga tushmaslik uchun) ----------
async def send_item(http, item):
    kb = {"inline_keyboard": [
        [{"text": "🔗 Manbani ochish", "callback_data": "source"}],
        [{"text": "✅ Qabul qilish", "callback_data": "accept"},
         {"text": "🚫 Bu dispech", "callback_data": "dispatcher"}],
    ]}
    for _ in range(4):
        r = await http.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
            json={"chat_id": TARGET_CHAT_ID, "text": item["post"], "reply_markup": kb},
        )
        res = r.json()
        if res.get("ok"):
            mid = res["result"]["message_id"]
            with db() as c:
                c.execute("INSERT OR REPLACE INTO posts(chat_id,msg_id,source_url,phone,source_title) "
                          "VALUES(?,?,?,?,?)",
                          (TARGET_CHAT_ID, mid, item["src"], item["phone"], item["title"]))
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
    asyncio.create_task(stats_printer())
    print("Userbot ishga tushdi: hamma guruh va kanallar tinglanmoqda")
    await client.run_until_disconnected()


if __name__ == "__main__":
    asyncio.run(main())
>>>>>>> 855922b796be5014190a0679a488cbd5970fb40c
