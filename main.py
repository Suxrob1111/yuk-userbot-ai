import asyncio
import html
import logging
import os
import re
import sqlite3
import time
from pathlib import Path
from urllib.parse import quote

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.types import (CallbackQuery, ChatJoinRequest, InlineKeyboardButton,
                           InlineKeyboardMarkup, Message)
from dotenv import load_dotenv
from telethon import TelegramClient, events
from telethon.sessions import StringSession
from telethon.tl.types import Channel, Chat

import userbot as ub  # filtrlar va ro'yxatlar shu yerdan olinadi

try:
    import filters as flt  # agar alohida filters.py moduli bo'lsa
except ImportError:
    flt = ub

BASE = Path(__file__).resolve().parent
load_dotenv(BASE / ".env", override=True)
logging.basicConfig(level=logging.INFO)
log = logging.getLogger("main")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
CHANNEL_ID = int(os.getenv("TARGET_CHANNEL_ID") or os.getenv("CHANNEL_ID") or 0)
ADMIN_ID = int(os.getenv("ADMIN_ID") or 0)
PAY_CARD = os.getenv("PAY_CARD", "0000 0000 0000 0000")
PAY_OWNER = os.getenv("PAY_OWNER", "")
PROXY_URL = os.getenv("PROXY_URL", "").strip() or None
DB_PATH = str(BASE / "cargo_moderation.db")
FREE_HOURS = 48

# --- Filtr sozlamalari
MAX_LEN = int(os.getenv("MAX_LEN") or 250)   # shundan uzun xabar o'tmaydi
BLOCK_SOURCES = ("targo",)                    # shu so'z bor kanal/guruhdan olinmaydi
BLOCK_TEXT = ("targo", "#free")               # matnda shular bo'lsa olinmaydi
GREETING = re.compile(
    r"^\s*(assalomu\s+alaykum|assalomu\s+aleykum|assalom\s+alaykum|assalomualaykum|salom)\b[\s,.!:\-]*",
    re.I,
)

PLANS = {
    "1": ("1 kunlik", 1, 10000),
    "7": ("1 haftalik", 7, 25000),
    "30": ("1 oylik", 30, 70000),
}

bot = Bot(
    BOT_TOKEN,
    session=AiohttpSession(proxy=PROXY_URL, timeout=90),
    default=DefaultBotProperties(parse_mode=ParseMode.HTML),
)
dp = Dispatcher()
BOT_USERNAME = ""
pending: dict[int, str] = {}


def money(n: int) -> str:
    return f"{n:,}".replace(",", " ")


# ---------------------------------------------------------------- DB
def db():
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    return c


def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users(
            user_id INTEGER PRIMARY KEY, username TEXT, name TEXT,
            expires_at INTEGER DEFAULT 0, trial_used INTEGER DEFAULT 0,
            in_channel INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS payments(
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER,
            plan TEXT, status TEXT DEFAULT 'new');
        CREATE TABLE IF NOT EXISTS posts(
            chat_id INTEGER, msg_id INTEGER, source_url TEXT, phone TEXT,
            status TEXT DEFAULT 'new', PRIMARY KEY(chat_id, msg_id));
        CREATE TABLE IF NOT EXISTS dispatchers(phone TEXT PRIMARY KEY);
        """)


def upsert_user(uid, username, name):
    with db() as c:
        c.execute("INSERT OR IGNORE INTO users(user_id) VALUES(?)", (uid,))
        c.execute("UPDATE users SET username=?, name=? WHERE user_id=?", (username, name, uid))


def get_user(uid):
    with db() as c:
        return c.execute("SELECT * FROM users WHERE user_id=?", (uid,)).fetchone()


def is_active(uid: int) -> bool:
    if uid == ADMIN_ID:
        return True
    u = get_user(uid)
    return bool(u and u["expires_at"] > time.time())


def add_seconds(uid: int, seconds: int):
    u = get_user(uid)
    base = max(int(time.time()), u["expires_at"] if u else 0)
    with db() as c:
        c.execute("UPDATE users SET expires_at=? WHERE user_id=?", (base + seconds, uid))


def grant_trial(uid: int) -> bool:
    u = get_user(uid)
    if u and u["trial_used"]:
        return False
    with db() as c:
        c.execute("UPDATE users SET trial_used=1 WHERE user_id=?", (uid,))
    add_seconds(uid, FREE_HOURS * 3600)
    return True


def left_text(uid: int) -> str:
    u = get_user(uid)
    sec = (u["expires_at"] if u else 0) - int(time.time())
    if sec <= 0:
        return "⛔ Limit tugagan"
    d, h = sec // 86400, (sec % 86400) // 3600
    m = (sec % 3600) // 60
    return f"⏳ Qolgan vaqt: {d} kun {h} soat {m} daqiqa" if d else f"⏳ Qolgan vaqt: {h} soat {m} daqiqa"


def is_dispatcher(phone: str) -> bool:
    with db() as c:
        return c.execute("SELECT 1 FROM dispatchers WHERE phone=?", (phone,)).fetchone() is not None


# ---------------------------------------------------------------- Klaviaturalar
def kb_main() -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text="📺 Kanalga kirish", callback_data="join")]]
    for key, (name, _d, price) in PLANS.items():
        rows.append([InlineKeyboardButton(
            text=f"💳 {name} — {money(price)} so'm",
            callback_data=f"buy:{key}",
        )])
    rows.append([
        InlineKeyboardButton(text="📩 SMS xabar", callback_data="sms"),
        InlineKeyboardButton(text="⏳ Limitim", callback_data="me"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def kb_post() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Qabul qilish", callback_data="accept"),
        InlineKeyboardButton(text="🚫 Bu dispech", callback_data="dispatcher"),
    ]])


# ---------------------------------------------------------------- Bot: obuna
@dp.message(CommandStart(), F.chat.type == "private")
async def cmd_start(m: Message):
    uid = m.from_user.id
    upsert_user(uid, m.from_user.username, m.from_user.full_name)
    if grant_trial(uid):
        await m.answer(
            f"🎁 <b>Sizga {FREE_HOURS} soatlik bepul limit berildi!</b>\n\n"
            "Kanalga kirish uchun pastdagi tugmani bosing.",
            reply_markup=kb_main(),
        )
    else:
        await m.answer(f"👋 Xush kelibsiz!\n{left_text(uid)}", reply_markup=kb_main())


@dp.callback_query(F.data == "me")
async def cb_me(cb: CallbackQuery):
    await cb.answer(left_text(cb.from_user.id), show_alert=True)


CHANNEL_JOIN_URL = "https://t.me/Trssa_1"


@dp.callback_query(F.data == "join")
async def cb_join(cb: CallbackQuery):
    await cb.answer()
    uid = cb.from_user.id
    if not is_active(uid):
        await cb.message.answer("⛔ Bepul limitingiz tugagan. Tarif tanlang:", reply_markup=kb_main())
        return
    try:
        link = await bot.create_chat_invite_link(
            CHANNEL_ID, name=f"u{uid}", creates_join_request=True
        )
        join_url = link.invite_link
    except Exception as exc:
        log.warning("Havola yaratib bo'lmadi, zaxira havola ishlatiladi: %s", exc)
        join_url = CHANNEL_JOIN_URL
    await cb.message.answer(
        f"✅ {left_text(uid)}\nQuyidagi tugmani bosib kanalga kiring.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📺 Kanalga kirish", url=join_url)]
        ]),
    )


@dp.chat_join_request()
async def on_join_request(req: ChatJoinRequest):
    if req.chat.id != CHANNEL_ID:
        return
    uid = req.from_user.id
    upsert_user(uid, req.from_user.username, req.from_user.full_name)
    if is_active(uid):
        await req.approve()
        with db() as c:
            c.execute("UPDATE users SET in_channel=1 WHERE user_id=?", (uid,))
    else:
        await req.decline()
        try:
            await bot.send_message(
                req.user_chat_id,
                "⛔ Kanalga kirish uchun avval botdan obuna bo'ling.\n"
                f"👉 @{BOT_USERNAME}",
                reply_markup=kb_main(),
            )
        except Exception:
            pass


@dp.callback_query(F.data.startswith("buy:"))
async def cb_buy(cb: CallbackQuery):
    key = cb.data.split(":")[1]
    name, _d, price = PLANS[key]
    pending[cb.from_user.id] = key
    await cb.answer()
    await cb.message.answer(
        f"💳 <b>{name}</b> — {money(price)} so'm\n\n"
        f"Karta: <code>{PAY_CARD}</code>\n{html.escape(PAY_OWNER)}\n\n"
        "To'lovni qilib, <b>chek rasmini shu yerga yuboring</b>. Admin tasdiqlagach kanalga kirasiz."
    )


@dp.message(F.photo, F.chat.type == "private")
async def on_check(m: Message):
    key = pending.pop(m.from_user.id, None)
    if not key:
        await m.answer("Avval tarifni tanlang:", reply_markup=kb_main())
        return
    with db() as c:
        pid = c.execute(
            "INSERT INTO payments(user_id, plan) VALUES(?,?)",
            (m.from_user.id, key),
        ).lastrowid
    name, _d, price = PLANS[key]
    await bot.send_photo(
        ADMIN_ID,
        m.photo[-1].file_id,
        caption=f"💰 To'lov #{pid}\n👤 {html.escape(m.from_user.full_name)} "
                f"(@{m.from_user.username or '-'}) id={m.from_user.id}\n"
                f"📦 {name} — {money(price)} so'm",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ Tasdiqlash", callback_data=f"ok:{pid}"),
            InlineKeyboardButton(text="❌ Rad etish", callback_data=f"no:{pid}"),
        ]]),
    )
    await m.answer("✅ Chek adminga yuborildi. Tasdiqlanishini kuting.")


@dp.callback_query(F.data.regexp(r"^(ok|no):\d+$"))
async def cb_admin(cb: CallbackQuery):
    if cb.from_user.id != ADMIN_ID:
        await cb.answer("Faqat admin", show_alert=True)
        return
    act, pid = cb.data.split(":")
    with db() as c:
        p = c.execute("SELECT * FROM payments WHERE id=?", (int(pid),)).fetchone()
        if not p or p["status"] != "new":
            await cb.answer("Allaqachon ko'rib chiqilgan", show_alert=True)
            return
        c.execute(
            "UPDATE payments SET status=? WHERE id=?",
            ("paid" if act == "ok" else "rejected", int(pid)),
        )
    uid = p["user_id"]
    if act == "ok":
        name, days, _ = PLANS[p["plan"]]
        add_seconds(uid, days * 86400)
        await bot.send_message(
            uid,
            f"✅ To'lov tasdiqlandi: <b>{name}</b>\n{left_text(uid)}",
            reply_markup=kb_main(),
        )
        await cb.message.edit_caption(caption=(cb.message.caption or "") + "\n\n✅ TASDIQLANDI")
    else:
        await bot.send_message(uid, "❌ To'lov tasdiqlanmadi. Admin bilan bog'laning.")
        await cb.message.edit_caption(caption=(cb.message.caption or "") + "\n\n❌ RAD ETILDI")
    await cb.answer()


@dp.message(Command("give"), F.from_user.id == ADMIN_ID)
async def cmd_give(m: Message):
    try:
        _, uid, days = m.text.split()
        upsert_user(int(uid), None, None)
        add_seconds(int(uid), int(days) * 86400)
        await m.answer("Berildi ✅")
    except Exception:
        await m.answer("Format: /give USER_ID KUN")


@dp.message(Command("id"))
async def cmd_id(m: Message):
    await m.answer(f"ID: <code>{m.chat.id}</code>")


@dp.message(Command("setup"), F.from_user.id == ADMIN_ID)
async def cmd_setup(m: Message):
    msg = await bot.send_message(
        CHANNEL_ID,
        "Assalomu alaykum! Bu premium guruh — <b>birinchi qo'l yuklar</b> markazi.\n"
        "🚚 Faqat O'zbekiston bo'ylab yuklar.\n"
        "✅ Yukni olish uchun «Qabul qilish», dispecher bo'lsa «Bu dispech» tugmasini bosing.",
    )
    await bot.pin_chat_message(CHANNEL_ID, msg.message_id)


# ---------------------------------------------------------------- SMS xabar
@dp.callback_query(F.data == "sms")
async def cb_sms(cb: CallbackQuery):
    link = f"https://t.me/{BOT_USERNAME}"
    text = (
        f"{link} dispecherlarning asl yordamchisi!\n"
        "Biz sizga birinchi qo'l yuklarni topib beramiz.\n\n"
        f"Premium guruhdan {FREE_HOURS} soat bepul foydalaning!"
    )
    await cb.answer()
    await cb.message.answer(
        f"📩 <b>SMS / xabar matni</b> (nusxa olib yuboring):\n\n<code>{html.escape(text)}</code>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text="📤 Telegramda ulashish",
                url=f"https://t.me/share/url?url={quote(link)}&text={quote(text)}",
            )
        ]]),
    )


# ---------------------------------------------------------------- Kanal tugmalari
@dp.callback_query(F.data.in_({"accept", "dispatcher"}))
async def cb_post(cb: CallbackQuery):
    chat_id, msg_id = cb.message.chat.id, cb.message.message_id
    with db() as c:
        row = c.execute(
            "SELECT phone FROM posts WHERE chat_id=? AND msg_id=?",
            (chat_id, msg_id),
        ).fetchone()
        phone = row["phone"] if row else ""
        if cb.data == "accept":
            c.execute("UPDATE posts SET status='accepted' WHERE chat_id=? AND msg_id=?", (chat_id, msg_id))
            label, alert = "✅ Qabul qilindi", "Qabul qilindi!"
        else:
            c.execute("UPDATE posts SET status='dispatcher' WHERE chat_id=? AND msg_id=?", (chat_id, msg_id))
            if phone:
                c.execute("INSERT OR IGNORE INTO dispatchers(phone) VALUES(?)", (phone,))
            label, alert = "🚫 Dispech deb belgilandi", "Dispecher bazasiga qo'shildi!"
    try:
        await cb.message.edit_reply_markup(reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text=label, callback_data="done")]]
        ))
    except Exception:
        pass
    await cb.answer(alert, show_alert=(cb.data == "dispatcher"))


@dp.callback_query(F.data == "done")
async def cb_done(cb: CallbackQuery):
    await cb.answer()


# ---------------------------------------------------------------- Muddat tugaganlarni chiqarish
async def expiry_loop():
    while True:
        try:
            with db() as c:
                rows = c.execute(
                    "SELECT user_id FROM users WHERE in_channel=1 AND expires_at<?",
                    (int(time.time()),),
                ).fetchall()
            for r in rows:
                uid = r["user_id"]
                if uid == ADMIN_ID:
                    continue
                try:
                    await bot.ban_chat_member(CHANNEL_ID, uid)
                    await bot.unban_chat_member(CHANNEL_ID, uid, only_if_banned=True)
                except Exception as exc:
                    log.warning("Chiqarib bo'lmadi %s: %s", uid, exc)
                with db() as c:
                    c.execute("UPDATE users SET in_channel=0 WHERE user_id=?", (uid,))
                try:
                    await bot.send_message(
                        uid,
                        "⛔ Limitingiz tugadi, guruhdan chiqarildingiz.\n"
                        "Davom etish uchun tarif tanlang:",
                        reply_markup=kb_main(),
                    )
                except Exception:
                    pass
        except Exception as exc:
            log.warning("expiry_loop: %s", exc)
        await asyncio.sleep(60)


# ---------------------------------------------------------------- Yukni qisqa kartochkaga aylantirish
REGIONS = [
    ("Toshkent", ("toshkent", "tashkent", "тошкент", "ташкент")),
    ("Samarqand", ("samarqand", "самарканд")),
    ("Buxoro", ("buxor", "бухор")),
    ("Navoiy", ("navoi", "навои")),
    ("Qashqadaryo", ("qashqadaryo", "qarshi", "shahrisabz")),
    ("Surxondaryo", ("surxondaryo", "termiz", "denov")),
    ("Xorazm", ("xorazm", "urgench", "xiva")),
    ("Jizzax", ("jizzax",)),
    ("Sirdaryo", ("sirdaryo", "guliston")),
    ("Andijon", ("andijon", "андижон")),
    ("Farg'ona", ("farg'on", "fargon", "farxon", "qo'qon", "marg'ilon")),
    ("Namangan", ("namangan",)),
    ("Qoraqalpog'iston", ("nukus", "qoraqalpo")),
]
TRANSPORTS = [
    ("Fura", "fura"), ("Tent", "tent"), ("Ref", "ref"), ("Gazel", "gazel"),
    ("Labo", "labo"), ("Isuzu", "isuzu"), ("Kamaz", "kamaz"), ("Damas", "damas"),
    ("Sprinter", "sprinter"), ("Tral", "tral"), ("MAN", "man"), ("DAF", "daf"),
    ("Volvo", "volvo"),
]


def extract_route(low: str) -> str:
    found = []
    for name, stems in REGIONS:
        pos = [low.find(s) for s in stems if s in low]
        if pos:
            found.append((min(pos), name))
    names = [n for _, n in sorted(found)]
    if len(names) >= 2:
        return f"{names[0]} → {names[1]}"
    return names[0] if names else ""


def extract_transport(low: str) -> str:
    for name, key in TRANSPORTS:
        pat = rf"\b{key}\b" if len(key) <= 4 else rf"\b{key}\w*"
        if re.search(pat, low):
            return name
    return ""


def extract_weight(low: str) -> str:
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(tonna|tn|t|kg|kub|m3|кг|тонн\w*)\b", low)
    return f"{m.group(1)} {m.group(2)}" if m else ""


def extract_phone(text: str) -> str:
    m = re.search(r"(?:\+?998[\s\-]?)?(\d{2})[\s\-]?(\d{3})[\s\-]?(\d{2})[\s\-]?(\d{2})\b", text)
    if m:
        return "+998" + "".join(m.groups())
    u = re.search(r"@[A-Za-z0-9_]{4,}", text)
    return u.group(0) if u else ""


def all_phones(text: str) -> set:
    res = set()
    for m in re.finditer(r"(?:\+?998[\s\-]?)?(\d{2})[\s\-]?(\d{3})[\s\-]?(\d{2})[\s\-]?(\d{2})\b", text):
        res.add("".join(m.groups()))
    return res


def is_multi_cargo(text: str) -> bool:
    low = text.lower()
    return (low.count("yuk bor") + low.count("yuk_bor") >= 2) or len(all_phones(text)) >= 2


def build_card(clean: str, phone: str, url: str) -> str:
    low = clean.lower()
    lines = ["🚚 <b>YUK BOR</b>"]
    for icon, val in (
        ("📍", extract_route(low)),
        ("🚛", extract_transport(low)),
        ("⚖️", extract_weight(low)),
        ("📞", phone),
    ):
        if val:
            lines.append(f"{icon} {html.escape(val)}")
    short = clean if len(clean) <= 350 else clean[:350] + "…"
    lines += ["", "📝 <b>E'lon matni:</b>", html.escape(short)]
    if url:
        lines += ["", f'🔗 <a href="{url}">Manbani ochish »</a>']
    return "\n".join(lines)


def msg_url(chat, chat_id, msg_id) -> str:
    u = getattr(chat, "username", None)
    if u:
        return f"https://t.me/{u}/{msg_id}"
    s = str(chat_id)
    return f"https://t.me/c/{s[4:]}/{msg_id}" if s.startswith("-100") else ""


def _filter_check(fn_name: str, *args) -> bool:
    fn = getattr(flt, fn_name, None) or getattr(ub, fn_name, None)
    return bool(fn(*args)) if callable(fn) else False


# ---------------------------------------------------------------- Userbot + ishga tushirish
async def main():
    global BOT_USERNAME
    init_db()

    for attempt in range(10):
        try:
            BOT_USERNAME = (await bot.get_me()).username
            break
        except Exception as exc:
            log.warning("Telegramga ulanib bo'lmadi (%s/10): %s", attempt + 1, exc)

    api_id = (os.getenv("API_ID") or "").strip()
    api_hash = (os.getenv("API_HASH") or "").strip()
    if not api_id or not api_hash:
        raise ValueError("Environment ichida API_ID va API_HASH yo'q")

    session_str = (os.getenv("SESSION_STRING") or "").strip()
    if session_str:
        session = StringSession(session_str)
    else:
        session = str(BASE / (os.getenv("SESSION_NAME") or "yuk_userbot_session"))

    client = TelegramClient(session, int(api_id), api_hash)
    excluded: set[int] = set()
    send_lock = asyncio.Lock()

    @client.on(events.NewMessage(incoming=True))
    async def on_new(event):
        if event.is_private or (event.chat_id in excluded):
            return
        raw = (event.raw_text or "").strip()
        if not raw:
            return
        chat = await event.get_chat()
        is_ch = isinstance(chat, Channel) and not getattr(chat, "megagroup", False)
        is_grp = isinstance(chat, Chat) or (isinstance(chat, Channel) and getattr(chat, "megagroup", False))
        if not (is_ch or is_grp):
            return
        title = getattr(chat, "title", "") or str(event.chat_id)
        uname = getattr(chat, "username", "") or ""
        if ub._is_lorry_source(title, uname):
            return

        clean = ub._normalize_text(raw)

        # --- yangi filtrlar
        if any(b in f"{title} {uname}".lower() for b in BLOCK_SOURCES):
            return
        if any(b in clean.lower() for b in BLOCK_TEXT):
            return
        clean = GREETING.sub("", clean).strip()
        if len(clean) > MAX_LEN or is_multi_cargo(clean):
            return

        if (
            ub._is_mostly_symbols_or_short(clean)
            or _filter_check("_is_blocked", clean)
            or _filter_check("_is_foreign_cargo", clean)
        ):
            return
        is_main = _filter_check("_is_main_source", event.chat_id, title, uname)
        if getattr(event.message, "fwd_from", None) and not is_main:
            return
        if not is_main and not _filter_check("_has_uzbekistan_cargo_signals", clean):
            return
        phone = extract_phone(clean)
        if not phone or is_dispatcher(phone):
            return
        if _filter_check("_is_duplicate", clean):
            return

        url = msg_url(chat, event.chat_id, event.message.id)
        card = build_card(clean, phone, url)
        async with send_lock:
            try:
                sent = await bot.send_message(
                    CHANNEL_ID,
                    card,
                    reply_markup=kb_post(),
                    disable_web_page_preview=True,
                )
                with db() as c:
                    c.execute(
                        "INSERT OR REPLACE INTO posts(chat_id,msg_id,source_url,phone) VALUES(?,?,?,?)",
                        (CHANNEL_ID, sent.message_id, url, phone),
                    )
                log.info("Yuk yuborildi (manba=%s)", title)
            except Exception as exc:
                log.error("Guruhga yuborib bo'lmadi: %s", exc)
            await asyncio.sleep(1.5)  # Telegram limiti uchun

    await client.start()
    await client.get_dialogs()
    log.info("Hammasi ishga tushdi: @%s", BOT_USERNAME)
    await asyncio.gather(
        client.run_until_disconnected(),
        dp.start_polling(bot, handle_signals=False),
        expiry_loop(),
    )


async def runner():
    try:
        await main()
    finally:
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(runner())
    except KeyboardInterrupt:
        pass
