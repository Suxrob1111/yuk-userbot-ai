import asyncio
import logging
import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone

from aiogram import Bot, Dispatcher, F, Router
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import CommandStart
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from aiohttp import web

router = Router()

PLANS = {
    "day": {"label": "1 kunlik limit — 10 000 so'm", "price": "10 000 so'm", "days": 1},
    "week": {"label": "1 haftalik limit — 25 000 so'm", "price": "25 000 so'm", "days": 7},
    "month": {"label": "1 oylik limit — 70 000 so'm", "price": "70 000 so'm", "days": 30},
}

CARGO_META_STORE: dict[str, dict] = {}
PHONE_RE = re.compile(r"(?:\+?998[\s\-()]*)?\d{2}[\s\-()]*\d{3}[\s\-]*\d{2}[\s\-]*\d{2}")


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _parse_dt(dt_str: str | None) -> datetime | None:
    if not dt_str:
        return None
    dt = datetime.fromisoformat(dt_str)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _format_dt(dt: datetime | str | None) -> str:
    if not dt:
        return "Tugagan"
    parsed = dt if isinstance(dt, datetime) else _parse_dt(dt)
    if not parsed:
        return "Tugagan"
    return parsed.astimezone(timezone(timedelta(hours=5))).strftime("%Y-%m-%d %H:%M")


def _get_db_path() -> str:
    raw = (os.getenv("DB_PATH") or "").strip()
    if raw:
        return raw
    data_dir = (os.getenv("DATA_DIR") or ".").strip()
    return os.path.join(data_dir, "yuk_top_v3.db")


def init_sub_db() -> None:
    db_path = _get_db_path()
    parent = os.path.dirname(os.path.abspath(db_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with sqlite3.connect(db_path, timeout=15.0) as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                full_name TEXT NOT NULL,
                username TEXT,
                trial_expires_at TEXT NOT NULL,
                paid_expires_at TEXT,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS blocked_dispatchers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                phone_norm TEXT,
                source_title TEXT,
                source_chat_id TEXT,
                sample_text TEXT,
                marked_by INTEGER,
                created_at TEXT NOT NULL
            )
            """
        )


def _normalize_phone(raw_phone: str) -> str:
    digits = re.sub(r"\D+", "", raw_phone or "")
    if digits.startswith("998") and len(digits) == 12:
        return digits
    if len(digits) == 9:
        return f"998{digits}"
    return digits


def _extract_phones(text: str) -> list[str]:
    found: list[str] = []
    for match in PHONE_RE.findall(text or ""):
        norm = _normalize_phone(match)
        if len(norm) >= 9 and norm not in found:
            found.append(norm)
    return found


def _save_dispatcher_block(
    db_path: str,
    text: str,
    source_title: str,
    source_chat_id: int | str | None,
    marked_by: int | None,
) -> list[str]:
    phones = _extract_phones(text)
    now_iso = _now_utc().isoformat()
    chat_str = str(source_chat_id) if source_chat_id is not None else ""
    snippet = (text or "")[:300]

    with sqlite3.connect(db_path, timeout=15.0) as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        if phones:
            for ph in phones:
                exists = conn.execute(
                    "SELECT 1 FROM blocked_dispatchers WHERE phone_norm = ?",
                    (ph,),
                ).fetchone()
                if not exists:
                    conn.execute(
                        """
                        INSERT INTO blocked_dispatchers (
                            phone_norm, source_title, source_chat_id, sample_text, marked_by, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (ph, source_title, chat_str, snippet, marked_by, now_iso),
                    )
        else:
            conn.execute(
                """
                INSERT INTO blocked_dispatchers (
                    phone_norm, source_title, source_chat_id, sample_text, marked_by, created_at
                ) VALUES (NULL, ?, ?, ?, ?, ?)
                """,
                (source_title, chat_str, snippet, marked_by, now_iso),
            )
    return phones


class LimitStorage:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        parent = os.path.dirname(os.path.abspath(db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id INTEGER PRIMARY KEY,
                    full_name TEXT NOT NULL,
                    username TEXT,
                    trial_expires_at TEXT NOT NULL,
                    paid_expires_at TEXT,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS blocked_dispatchers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    phone_norm TEXT,
                    source_title TEXT,
                    source_chat_id TEXT,
                    sample_text TEXT,
                    marked_by INTEGER,
                    created_at TEXT NOT NULL
                )
                """
            )

    def ensure_user(self, user_id: int, full_name: str, username: str | None) -> dict:
        now = _now_utc()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
            if row is None:
                trial_exp = (now + timedelta(hours=48)).isoformat()
                conn.execute(
                    """
                    INSERT INTO users (
                        user_id, full_name, username, trial_expires_at, paid_expires_at, created_at
                    ) VALUES (?, ?, ?, ?, NULL, ?)
                    """,
                    (user_id, full_name, username, trial_exp, now.isoformat()),
                )
            else:
                conn.execute(
                    "UPDATE users SET full_name = ?, username = ? WHERE user_id = ?",
                    (full_name, username, user_id),
                )
            row = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
            return dict(row)

    def get_limit_status(self, user: dict) -> tuple[str, datetime | None, bool]:
        now = _now_utc()
        paid_dt = _parse_dt(user.get("paid_expires_at"))
        if paid_dt and paid_dt > now:
            return "Pullik limit faol", paid_dt, True

        trial_dt = _parse_dt(user.get("trial_expires_at"))
        if trial_dt and trial_dt > now:
            return "48 soatlik bepul limit faol", trial_dt, True

        return "Limit tugagan", None, False

    def get_all_users(self) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM users").fetchall()
            return [dict(r) for r in rows]


def _get_channel_id() -> int | str:
    raw = (
        os.getenv("TARGET_CHAT_ID")
        or os.getenv("TARGET_CHANNEL_ID")
        or os.getenv("CHANNEL_ID")
        or ""
    ).strip()
    if not raw:
        raise ValueError("TARGET_CHAT_ID yoki TARGET_CHANNEL_ID muhit o'zgaruvchisi topilmadi.")
    if raw.lstrip("-").isdigit():
        return int(raw)
    return raw if raw.startswith("@") else f"@{raw}"


def _get_channel_url(channel_ref: int | str) -> str:
    custom_url = os.getenv("CHANNEL_URL", "").strip()
    if custom_url:
        return custom_url
    if isinstance(channel_ref, str) and channel_ref.startswith("@"):
        return f"https://t.me/{channel_ref[1:]}"
    return "https://t.me/"


def _get_manager_url() -> str:
    raw = (os.getenv("MANAGER_URL") or os.getenv("MANAGER_USERNAME") or "").strip()
    if not raw:
        return "https://t.me/"
    if raw.startswith("http://") or raw.startswith("https://"):
        return raw
    return f"https://t.me/{raw.lstrip('@')}"


def _get_manager_chat_id() -> int | str:
    raw = (
        os.getenv("MANAGER_CHAT_ID")
        or os.getenv("MANAGER_ID")
        or os.getenv("ADMIN_USER_ID")
        or os.getenv("OWNER_ID")
        or "9240848612"
    ).strip()
    if raw.lstrip("-").isdigit():
        return int(raw)
    return raw if raw.startswith("@") else f"@{raw}"


def _get_card_details() -> tuple[str, str]:
    card_number = (
        os.getenv("CARD_NUMBER")
        or os.getenv("PAYMENT_CARD")
        or "Karta raqami sozlanmagan (CARD_NUMBER)"
    ).strip()
    card_holder = (
        os.getenv("CARD_HOLDER")
        or os.getenv("PAYMENT_CARD_HOLDER")
        or "Karta egasi ismi sozlanmagan (CARD_HOLDER)"
    ).strip()
    return card_number, card_holder


async def _is_channel_member(b: Bot, channel_ref: int | str, user_id: int) -> bool:
    try:
        member = await b.get_chat_member(chat_id=channel_ref, user_id=user_id)
        return member.status in {
            ChatMemberStatus.CREATOR,
            ChatMemberStatus.ADMINISTRATOR,
            ChatMemberStatus.MEMBER,
            ChatMemberStatus.RESTRICTED,
        }
    except (TelegramBadRequest, TelegramForbiddenError):
        return False


async def _kick_from_channel(b: Bot, channel_ref: int | str, user_id: int) -> None:
    try:
        await b.ban_chat_member(chat_id=channel_ref, user_id=user_id)
        await b.unban_chat_member(chat_id=channel_ref, user_id=user_id)
    except (TelegramBadRequest, TelegramForbiddenError):
        pass


def _subscribe_keyboard(channel_url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📢 Kanalga a'zo bo'lish", url=channel_url)],
            [InlineKeyboardButton(text="✅ A'zo bo'ldim (tekshirish)", callback_data="check_sub")],
        ]
    )


def _plans_keyboard(manager_url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="1 kunlik limit — 10 000 so'm", callback_data="plan:day")],
            [InlineKeyboardButton(text="1 haftalik limit — 25 000 so'm", callback_data="plan:week")],
            [InlineKeyboardButton(text="1 oylik limit — 70 000 so'm", callback_data="plan:month")],
            [InlineKeyboardButton(text="👨‍💼 Menejer bilan bog'lanish", url=manager_url)],
        ]
    )


def _payment_keyboard(manager_url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="👨‍💼 Menejer bilan bog'lanish", url=manager_url)],
            [InlineKeyboardButton(text="⬅️ Tariflarga qaytish", callback_data="back_plans")],
        ]
    )


def _build_source_url(
    username: str,
    source_title: str,
    chat_id: int | str | None,
    explicit_url: str | None = None,
) -> str:
    if explicit_url and explicit_url.startswith("https://t.me/"):
        return explicit_url.strip()
    clean_u = (username or "").lstrip("@").strip()
    if clean_u:
        return f"https://t.me/{clean_u}"
    low = (source_title or "").lower()
    if "yuktashuzb" in low or "ўзбекистон бўйлаб" in low:
        return "https://t.me/YUKTASHUZB"
    if "andijon_isuzu" in low or "toshkent_isuzu" in low:
        return "https://t.me/ANDIJON_ISUZU_Yuk_markazi"
    if "yukmarkazi_labochilar" in low or "yuk tashish xizmati" in low:
        return "https://t.me/Yukmarkazi_labochilar"
    if "yuk_markaz_uzbekistan" in low or "yuk topish markazi logistics" in low:
        return "https://t.me/yuk_markaz_uzbekistan"
    if "yukmarkzimega" in low or "yuk markazi" in low or "fura isuzu bor" in low:
        return "https://t.me/YUKMARKZIMEGA"
    if isinstance(chat_id, int) and str(chat_id).startswith("-100"):
        internal_id = str(chat_id)[4:]
        if internal_id.isdigit():
            return f"https://t.me/c/{internal_id}"
    return "https://t.me/YUKMARKZIMEGA"


def _channel_cargo_keyboard(
    chat_id: int | str,
    message_id: int,
    source_url: str | None = None,
    source_title: str | None = None,
    accepted: bool = False,
) -> InlineKeyboardMarkup:
    token = f"{chat_id}_{message_id}"
    clean_title = (source_title or "YUKMARKZIMEGA").strip()
    src_link = (source_url or "https://t.me/YUKMARKZIMEGA").strip()
    accept_text = "✅ Qabul qilindi" if accepted else "✅ Qabul qilish"

    rows: list[list[InlineKeyboardButton]] = [
        [InlineKeyboardButton(text=f"🔗 Manbani ochish · {clean_title[:28]}", url=src_link)],
        [
            InlineKeyboardButton(text=accept_text, callback_data=f"cargo_acc:{token}"),
            InlineKeyboardButton(text="🚫 Bu dispech", callback_data=f"cargo_del:{token}"),
        ],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _parse_cargo_token(token: str, fallback_msg: Message | None) -> tuple[int | str, int | None, str]:
    if "_" in token:
        left, right = token.rsplit("_", 1)
        if right.isdigit():
            ch_id: int | str = int(left) if left.lstrip("-").isdigit() else left
            return ch_id, int(right), f"{left}:{right}"
    if fallback_msg:
        return fallback_msg.chat.id, fallback_msg.message_id, f"{fallback_msg.chat.id}:{fallback_msg.message_id}"
    return "", None, token


def _strip_html_tags(raw: str) -> str:
    cleaned = re.sub(r"<[^>]+>", " ", raw or "")
    return " ".join(cleaned.split()).strip()


def _extract_source_from_markup(msg: Message | None) -> tuple[str, str]:
    title = "Manba ko'rsatilmagan"
    url = ""
    if not msg or not msg.reply_markup:
        return title, url
    for row in msg.reply_markup.inline_keyboard:
        for btn in row:
            if btn.url:
                url = btn.url
                if "·" in btn.text:
                    title = btn.text.split("·", 1)[1].strip()
                elif btn.text:
                    title = btn.text.strip()
                return title, url
    return title, url


def format_ai_cargo_post(ai_text: str, bot_title: str = "Yuk Top Bot") -> str:
    return f"🤖 {bot_title} — O'zbekiston yuklari\n\n{ai_text.strip()}"


async def publish_ai_cargo_to_channel(
    b: Bot,
    channel_ref: int | str,
    ai_text: str,
    source_title: str = "YUKMARKZIMEGA",
    chat_id: int | str | None = None,
    source_username: str = "",
    source_url: str = "",
    in_archive: bool = False,
    bot_title: str = "Yuk Top Bot",
) -> None:
    if not ai_text or not ai_text.strip():
        return
    clean_title = source_title or "YUKMARKZIMEGA"
    clean_u = (source_username or "").lstrip("@")
    src_url = _build_source_url(clean_u, clean_title, chat_id, explicit_url=source_url)
    post_text = format_ai_cargo_post(ai_text=ai_text, bot_title=bot_title)
    plain_text = _strip_html_tags(post_text)

    try:
        sent = await b.send_message(
            chat_id=channel_ref,
            text=post_text,
            parse_mode="HTML",
            reply_markup=_channel_cargo_keyboard(channel_ref, 0, src_url, clean_title, accepted=False),
        )
    except TelegramBadRequest:
        sent = await b.send_message(
            chat_id=channel_ref,
            text=plain_text,
            reply_markup=_channel_cargo_keyboard(channel_ref, 0, src_url, clean_title, accepted=False),
        )

    try:
        await b.edit_message_reply_markup(
            chat_id=channel_ref,
            message_id=sent.message_id,
            reply_markup=_channel_cargo_keyboard(channel_ref, sent.message_id, src_url, clean_title, accepted=False),
        )
    except TelegramBadRequest:
        pass

    CARGO_META_STORE[f"{channel_ref}:{sent.message_id}"] = {
        "text": plain_text,
        "source_title": clean_title,
        "chat_id": chat_id,
        "username": clean_u,
        "source_url": src_url,
        "in_archive": bool(in_archive),
        "accepted": False,
    }


def _build_main_text(full_name: str, status_label: str, expires_at: datetime | None) -> str:
    exp_text = _format_dt(expires_at) if expires_at else "Tugagan"
    return (
        f"Assalomu alaykum, {full_name}!\n"
        f"Yuk Top Bot faol.\n\n"
        f"📊 Limit holati: {status_label}\n"
        f"⏳ Amal qilish muddati: {exp_text}\n\n"
        f"Kerakli limit paketini tanlang yoki menejer bilan bog'laning:"
    )


async def _send_or_edit_menu(
    target: Message | CallbackQuery,
    b: Bot,
    storage: LimitStorage,
    channel_ref: int | str,
    manager_url: str,
    edit: bool = False,
) -> None:
    user_obj = target.from_user
    if user_obj is None:
        return

    full_name = user_obj.full_name or "Mijoz"
    record = await asyncio.to_thread(storage.ensure_user, user_obj.id, full_name, user_obj.username)
    status_label, expires_at, has_access = storage.get_limit_status(record)

    if not has_access:
        asyncio.create_task(_kick_from_channel(b=b, channel_ref=channel_ref, user_id=user_obj.id))

    text = _build_main_text(full_name, status_label, expires_at)
    markup = _plans_keyboard(manager_url)

    if edit and isinstance(target, CallbackQuery) and target.message:
        try:
            await target.message.edit_text(text, reply_markup=markup)
            return
        except TelegramBadRequest:
            pass

    msg = target.message if isinstance(target, CallbackQuery) else target
    if msg:
        await msg.answer(text, reply_markup=markup)


@router.message(CommandStart())
async def cmd_start(
    message: Message,
    bot: Bot,
    storage: LimitStorage,
    channel_ref: int | str,
    channel_url: str,
    manager_url: str,
) -> None:
    user_obj = message.from_user
    if user_obj is None:
        return

    if not await _is_channel_member(bot, channel_ref, user_obj.id):
        await message.answer(
            "Botdan foydalanish uchun avval kanalga a'zo bo'ling.\n"
            "A'zo bo'lgach, 48 soatlik bepul limit avtomatik faollashadi.",
            reply_markup=_subscribe_keyboard(channel_url),
        )
        return

    await _send_or_edit_menu(
        target=message,
        b=bot,
        storage=storage,
        channel_ref=channel_ref,
        manager_url=manager_url,
        edit=False,
    )


@router.callback_query(F.data == "check_sub")
async def cb_check_sub(
    callback: CallbackQuery,
    bot: Bot,
    storage: LimitStorage,
    channel_ref: int | str,
    channel_url: str,
    manager_url: str,
) -> None:
    user_obj = callback.from_user
    if user_obj is None:
        await callback.answer()
        return

    if not await _is_channel_member(bot, channel_ref, user_obj.id):
        await callback.answer("Siz hali kanalga a'zo emassiz. Avval kanalga kiring.", show_alert=True)
        return

    await callback.answer("A'zolik tasdiqlandi! 48 soatlik limit faol.")
    await _send_or_edit_menu(
        target=callback,
        b=bot,
        storage=storage,
        channel_ref=channel_ref,
        manager_url=manager_url,
        edit=True,
    )


@router.callback_query(F.data.startswith("plan:"))
async def cb_select_plan(
    callback: CallbackQuery,
    storage: LimitStorage,
    manager_url: str,
    card_number: str,
    card_holder: str,
) -> None:
    await callback.answer()
    user_obj = callback.from_user
    if user_obj is None or callback.data is None:
        return

    plan = PLANS.get(callback.data.split(":", 1)[1])
    if plan is None:
        return

    full_name = user_obj.full_name or "Mijoz"
    asyncio.create_task(asyncio.to_thread(storage.ensure_user, user_obj.id, full_name, user_obj.username))

    text = (
        "To'lov ma'lumotlari\n\n"
        f"Mijoz ismi: {full_name}\n"
        f"Tanlangan paket: {plan['label']}\n"
        f"To'lov summasi: {plan['price']}\n\n"
        f"Karta raqami: <code>{card_number}</code>\n"
        f"Karta egasi: <b>{card_holder}</b>\n\n"
        "To'lov qilgach, chekni yuborish yoki limitni faollashtirish uchun "
        "Menejer bilan bog'lanish tugmasini bosing."
    )

    if callback.message:
        try:
            await callback.message.edit_text(text, parse_mode="HTML", reply_markup=_payment_keyboard(manager_url))
        except TelegramBadRequest:
            await callback.message.answer(text, parse_mode="HTML", reply_markup=_payment_keyboard(manager_url))


@router.callback_query(F.data == "back_plans")
async def cb_back_plans(
    callback: CallbackQuery,
    bot: Bot,
    storage: LimitStorage,
    channel_ref: int | str,
    manager_url: str,
) -> None:
    await callback.answer()
    await _send_or_edit_menu(
        target=callback,
        b=bot,
        storage=storage,
        channel_ref=channel_ref,
        manager_url=manager_url,
        edit=True,
    )


def _is_delete_callback(data: str | None) -> bool:
    if not data:
        return False
    low = data.lower()
    return (
        low.startswith("cargo_del")
        or low.startswith("del_cargo")
        or low.startswith("dispech")
        or "dispetch" in low
        or "dispech" in low
        or low.endswith(":del")
        or low.endswith("_del")
    )


def _is_accept_callback(data: str | None) -> bool:
    if not data:
        return False
    low = data.lower()
    return (
        low.startswith("cargo_acc")
        or low.startswith("acc_cargo")
        or "qabul" in low
        or "accept" in low
        or low.endswith(":acc")
        or low.endswith("_acc")
    )


@router.callback_query(F.func(lambda c: _is_delete_callback(c.data)))
async def cb_cargo_delete(callback: CallbackQuery, bot: Bot) -> None:
    token = callback.data.split(":", 1)[1] if (callback.data and ":" in callback.data) else ""
    ch_id, msg_id, meta_key = _parse_cargo_token(token, callback.message)

    target_chat = callback.message.chat.id if callback.message else ch_id
    target_msg = callback.message.message_id if callback.message else msg_id

    if target_chat == "" or target_msg is None:
        await callback.answer("Xabar topilmadi.", show_alert=True)
        return

    actual_key = f"{target_chat}:{target_msg}"
    meta = CARGO_META_STORE.get(actual_key) or CARGO_META_STORE.get(meta_key)

    post_raw = ""
    if callback.message:
        post_raw = callback.message.html_text or callback.message.text or callback.message.caption or ""
    post_clean = (meta.get("text") if meta and meta.get("text") else "") or _strip_html_tags(post_raw)

    markup_title, _ = _extract_source_from_markup(callback.message)
    src_title = (meta.get("source_title") if meta and meta.get("source_title") else "") or markup_title
    src_chat_id = meta.get("chat_id") if meta else None
    actor_id = callback.from_user.id if callback.from_user else None

    try:
        saved_phones = await asyncio.to_thread(
            _save_dispatcher_block,
            _get_db_path(),
            post_clean,
            src_title,
            src_chat_id,
            actor_id,
        )
    except Exception as exc:
        logging.warning("Dispetcher bloklash bazasiga yozishda xato: %s", exc)
        saved_phones = []

    try:
        await bot.delete_message(chat_id=target_chat, message_id=target_msg)
        CARGO_META_STORE.pop(meta_key, None)
        CARGO_META_STORE.pop(actual_key, None)
        if saved_phones:
            await callback.answer(
                f"🚫 Dispetcher bloklandi ({', '.join(saved_phones)}) va post o'chirildi.",
                show_alert=True,
            )
        else:
            await callback.answer("🚫 Dispetcher e'loni o'chirildi.")
    except TelegramBadRequest as exc:
        err_low = str(exc).lower()
        if "message to delete not found" in err_low or "message can't be deleted" in err_low:
            CARGO_META_STORE.pop(meta_key, None)
            CARGO_META_STORE.pop(actual_key, None)
            await callback.answer("Xabar allaqachon o'chirilgan yoki o'chirish huquqi yo'q.", show_alert=True)
        else:
            await callback.answer(f"O'chirishda xato: {exc}", show_alert=True)
    except Exception as exc:
        await callback.answer(f"Xato: {exc}", show_alert=True)


@router.callback_query(F.func(lambda c: _is_accept_callback(c.data)))
async def cb_cargo_accept(callback: CallbackQuery, bot: Bot) -> None:
    token = callback.data.split(":", 1)[1] if (callback.data and ":" in callback.data) else ""
    ch_id, msg_id, meta_key = _parse_cargo_token(token, callback.message)

    actual_chat = callback.message.chat.id if callback.message else ch_id
    actual_msg = callback.message.message_id if callback.message else msg_id
    actual_key = f"{actual_chat}:{actual_msg}" if (actual_chat != "" and actual_msg is not None) else meta_key

    meta = CARGO_META_STORE.get(actual_key) or CARGO_META_STORE.get(meta_key)

    post_raw = ""
    if callback.message:
        post_raw = callback.message.html_text or callback.message.text or callback.message.caption or ""
    post_clean = _strip_html_tags(post_raw)

    markup_title, markup_url = _extract_source_from_markup(callback.message)

    actor = callback.from_user
    actor_name = actor.full_name if actor else "Menejer/Xodim"
    actor_user = f"@{actor.username}" if (actor and actor.username) else (f"ID: {actor.id}" if actor else "")

    cargo_body = (meta.get("text") if meta and meta.get("text") else "") or post_clean or "Matn topilmadi"
    src_title = (meta.get("source_title") if meta and meta.get("source_title") else "") or markup_title
    src_url = (meta.get("source_url") if meta and meta.get("source_url") else "") or markup_url

    msg_to_manager = (
        f"✅ <b>YUK QABUL QILINDI</b>\n\n"
        f"👤 Qabul qildi: <b>{actor_name}</b> ({actor_user})\n"
        f"📌 Manba: <b>{src_title}</b>\n"
        f"🔗 Havola: {src_url or 'Ko‘rsatilmagan'}\n\n"
        f"📦 <b>Yuk ma'lumotlari:</b>\n{cargo_body}"
    )

    manager_target = _get_manager_chat_id()

    try:
        await bot.send_message(chat_id=manager_target, text=msg_to_manager, parse_mode="HTML")
        if meta is not None:
            meta["accepted"] = True
        if callback.message and actual_chat != "" and actual_msg is not None:
            try:
                await bot.edit_message_reply_markup(
                    chat_id=actual_chat,
                    message_id=actual_msg,
                    reply_markup=_channel_cargo_keyboard(
                        actual_chat,
                        actual_msg,
                        src_url or "https://t.me/YUKMARKZIMEGA",
                        src_title,
                        accepted=True,
                    ),
                )
            except TelegramBadRequest:
                pass
        await callback.answer("✅ Yuk qabul qilindi va menejerga yuborildi!", show_alert=True)
    except Exception as exc:
        await callback.answer(f"Menejerga yuborishda xato: {exc}", show_alert=True)


@router.message()
async def handle_any_message(
    message: Message,
    bot: Bot,
    storage: LimitStorage,
    channel_ref: int | str,
    channel_url: str,
    manager_url: str,
) -> None:
    user_obj = message.from_user
    if user_obj is None:
        return

    record = await asyncio.to_thread(storage.ensure_user, user_obj.id, user_obj.full_name or "Mijoz", user_obj.username)
    status_label, expires_at, has_access = storage.get_limit_status(record)

    if not has_access:
        asyncio.create_task(_kick_from_channel(b=bot, channel_ref=channel_ref, user_id=user_obj.id))
        await message.answer(
            "Sizning 48 soatlik limitingiz tugagan.\n"
            "Kanalga kirish yopildi. Davom etish uchun paket tanlang yoki menejer bilan bog'laning:",
            reply_markup=_plans_keyboard(manager_url),
        )
        return

    if not await _is_channel_member(bot, channel_ref, user_obj.id):
        await message.answer(
            "Botdan foydalanish uchun avval kanalga a'zo bo'ling.\n"
            "A'zo bo'lgach, 48 soatlik bepul limit beriladi.",
            reply_markup=_subscribe_keyboard(channel_url),
        )
        return

    await message.answer(
        f"So'rovingiz qabul qilindi ({status_label}, tugash vaqti: {_format_dt(expires_at)}).\n"
        f"Tariflarni ko'rish yoki menejer bilan bog'lanish uchun quyidagi tugmalardan foydalaning:",
        reply_markup=_plans_keyboard(manager_url),
    )


async def setup_bank_listener(client) -> None:
    if client is None:
        return

    from telethon import events

    @client.on(events.NewMessage(incoming=True))
    async def _on_bank_message(event) -> None:
        raw_text = (event.raw_text or "").strip()
        if not raw_text:
            return
        low = raw_text.lower()
        bank_keywords = (
            "karta",
            "o'tkazma",
            "otkazma",
            "to'lov",
            "tolov",
            "chek",
            "uzcard",
            "humo",
            "click",
            "payme",
            "so'm",
            "som",
            "uzs",
            "счет",
            "перевод",
            "карта",
        )
        if any(k in low for k in bank_keywords):
            sender_id = getattr(event, "sender_id", None)
            logging.info("Bank/to'lov xabari aniqlandi (sender=%s): %s", sender_id, raw_text[:160])

    logging.info("Bank listener userbot clientga ulandi.")


async def expiry_loop() -> None:
    await asyncio.sleep(5)
    while True:
        try:
            channel_ref = _get_channel_id()
            users = await asyncio.to_thread(_storage.get_all_users)
            for user in users:
                _, _, has_access = _storage.get_limit_status(user)
                if not has_access:
                    uid = int(user["user_id"])
                    await _kick_from_channel(b=bot, channel_ref=channel_ref, user_id=uid)
        except Exception as exc:
            logging.warning("expiry_loop xatosi: %s", exc)
        await asyncio.sleep(600)


async def start_ingest_server_only() -> None:
    host = (os.getenv("AI_INGEST_HOST") or "0.0.0.0").strip()
    port = int((os.getenv("AI_INGEST_PORT") or "8080").strip())
    secret = (os.getenv("AI_INGEST_SECRET") or "").strip()
    channel_ref = _get_channel_id()
    bot_info = await bot.get_me()
    bot_title = bot_info.first_name or "Yuk Top Bot"

    async def handle_ai_message(request: web.Request) -> web.Response:
        if secret and request.headers.get("X-AI-Secret", "").strip() != secret:
            return web.json_response({"ok": False, "error": "unauthorized"}, status=401)
        try:
            data = await request.json()
        except Exception:
            return web.json_response({"ok": False, "error": "invalid_json"}, status=400)

        ai_text = str(data.get("text") or data.get("message") or "").strip()
        if not ai_text:
            return web.json_response({"ok": False, "error": "empty_text"}, status=400)

        await publish_ai_cargo_to_channel(
            b=bot,
            channel_ref=channel_ref,
            ai_text=ai_text,
            source_title=str(data.get("source_title") or "YUKMARKZIMEGA"),
            chat_id=data.get("chat_id"),
            source_username=str(data.get("source_username") or ""),
            source_url=str(data.get("source_url") or ""),
            in_archive=bool(data.get("in_archive", False)),
            bot_title=bot_title,
        )
        return web.json_response({"ok": True})

    app = web.Application()
    app.router.add_post("/ai-cargo", handle_ai_message)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host=host, port=port)
    await site.start()
    logging.info("AI ingest server faol: http://%s:%s/ai-cargo", host, port)


init_sub_db()
_bot_token = (os.getenv("BOT_TOKEN") or "").strip()
_channel_ref = _get_channel_id()
_channel_url = _get_channel_url(_channel_ref)
_manager_url = _get_manager_url()
_card_number, _card_holder = _get_card_details()
_storage = LimitStorage(db_path=_get_db_path())

bot = Bot(token=_bot_token)
dp = Dispatcher()
dp.include_router(router)
dp["storage"] = _storage
dp["channel_ref"] = _channel_ref
dp["channel_url"] = _channel_url
dp["manager_url"] = _manager_url
dp["card_number"] = _card_number
dp["card_holder"] = _card_holder
