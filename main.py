<<<<<<< HEAD
п»їimport asyncio
import os
import sys

from dotenv import load_dotenv

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

load_dotenv(override=True)
os.makedirs(os.getenv("DATA_DIR", "."), exist_ok=True)

import userbot
import yuk_bot


async def main():
    userbot.init_db()
    yuk_bot.init_sub_db()
    await userbot.client.start()
    await userbot.client.get_dialogs()
    await userbot.report_sources()
    await yuk_bot.setup_bank_listener(userbot.client)
    asyncio.create_task(userbot.queue_sender())
    asyncio.create_task(userbot.stats_printer())
    asyncio.create_task(yuk_bot.expiry_loop())
    print("Userbot va Yuk Top Bot birga ishga tushdi")
    await asyncio.gather(
        userbot.client.run_until_disconnected(),
        yuk_bot.dp.start_polling(
            yuk_bot.bot,
            allowed_updates=["message", "callback_query", "channel_post", "edited_channel_post"],

            handle_signals=False,
        ),
    )


if __name__ == "__main__":
    asyncio.run(main())
=======
п»їtry:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

import asyncio
import logging
import os
import sqlite3
from datetime import datetime, timedelta, timezone

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

logging.basicConfig(level=logging.INFO)

BOT_TOKEN = os.getenv("YUK_TOP_BOT_TOKEN", os.getenv("BOT_TOKEN", "")).strip()
if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN (yoki YUK_TOP_BOT_TOKEN) topilmadi!")

# Majburiy obuna sozlamalari
REQUIRED_CHANNEL_ID = int(os.getenv("REQUIRED_CHANNEL_ID", "-1005620503243"))
REQUIRED_CHANNEL_URL = os.getenv(
    "REQUIRED_CHANNEL_URL", "https://t.me/+X4lk4p6DEiU5YmJi"
).strip()
REQUIRED_BOT_USERNAME = os.getenv(
    "REQUIRED_BOT_USERNAME", "trassa_yuk_top_bot"
).lstrip("@").strip()
REQUIRED_BOT_URL = os.getenv(
    "REQUIRED_BOT_URL", f"https://t.me/{REQUIRED_BOT_USERNAME}"
).strip()

ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
DISPATCH_PHONE = "+998 50 477 59 91"
DB_PATH = os.getenv("DB_PATH", "yuk_top_limits.db")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()


def init_db() -> None:
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            full_name TEXT,
            trial_granted INTEGER DEFAULT 0,
            expires_at TEXT,
            plan_type TEXT
        )
        """
    )
    conn.commit()
    conn.close()


def get_user(user_id: int) -> tuple | None:
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        "SELECT user_id, username, full_name, trial_granted, expires_at, paid_plan "
        "FROM users WHERE user_id = ?"
        if False
        else "SELECT user_id, username, full_name, trial_granted, expires_at, plan_type "
        "FROM users WHERE user_id = ?",
        (user_id,),
    )
    row = cur.fetchone()
    conn.close()
    return row


def upsert_user(user: Message | CallbackQuery) -> None:
    u = user.from_user
    if not u:
        return
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO users (user_id, username, full_name)
        VALUES (?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            username = excluded.username,
            full_name = excluded.full_name
        """,
        (u.id, u.username or "", u.full_name or ""),
    )
    conn.commit()
    conn.close()


def grant_trial_48h(user_id: int) -> datetime:
    now = datetime.now(timezone.utc)
    expires = now + timedelta(hours=48)
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        """
        UPDATE users
        SET trial_granted = 1,
            expires_at = ?,
            plan_type = 'trial_48h'
        WHERE user_id = ?
        """,
        (expires.isoformat(), user_id),
    )
    conn.commit()
    conn.close()
    return expires


def grant_paid_plan(user_id: int, days: int, plan_label: str) -> datetime:
    row = get_user(user_id)
    now = datetime.now(timezone.utc)
    base_time = now
    if row and row[4]:
        try:
            old_exp = datetime.fromisoformat(row[4])
            if old_exp > now:
                base_time = old_exp
        except ValueError:
            pass
    new_exp = base_time + timedelta(days=days)
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO users (user_id, trial_granted, expires_at, plan_type)
        VALUES (?, 1, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            trial_granted = 1,
            expires_at = excluded.expires_at,
            plan_type = excluded.plan_type
        """,
        (user_id, new_exp.isoformat(), plan_label),
    )
    conn.commit()
    conn.close()
    return new_exp


def check_limit_status(user_id: int) -> tuple[bool, str, datetime | None]:
    """
    Qaytaradi: (faolmi, holat_turi, tugash_vaqti)
    holat_turi: 'new' | 'active' | 'expired'
    """
    row = get_user(user_id)
    if not row or not row[3] or not row[4]:
        return False, "new", None

    try:
        expires = datetime.fromisoformat(row[4])
    except ValueError:
        return False, "expired", None

    now = datetime.now(timezone.utc)
    if expires > now:
        return True, "active", expires
    return False, "expired", expires


async def is_channel_member(user_id: int) -> bool:
    try:
        member = await bot.get_chat_member(chat_id=REQUIRED_CHANNEL_ID, user_id=user_id)
        return member.status in {"creator", "administrator", "member", "restricted"}
    except Exception as exc:
        logging.warning("Kanal a'zoligini tekshirishda xato: %s", exc)
        return False


def subscribe_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="рџ“ў Kanalga a'zo bo'lish", url=REQUIRED_CHANNEL_URL)],
            [InlineKeyboardButton(text="рџ¤– Botga a'zo bo'lish", url=REQUIRED_BOT_URL)],
            [
                InlineKeyboardButton(
                    text="вњ… A'zo bo'ldim (Tekshirish)", callback_data="check_sub"
                )
            ],
        ]
    )


def active_access_keyboard(expires: datetime) -> InlineKeyboardMarkup:
    exp_str = expires.astimezone(timezone(timedelta(hours=5))).strftime("%d.%m.%Y %H:%M")
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="рџљљ Kanalga kirish", url=REQUIRED_CHANNEL_URL)],
            [
                InlineKeyboardButton(
                    text=f"вЏі Limit tugaydi: {exp_str}", callback_data="limit_info"
                )
            ],
            [
                InlineKeyboardButton(
                    text="рџ“ћ Dispetcher bilan bog'lanish", callback_data="contact_dispatch"
                )
            ],
        ]
    )


def paid_plans_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="рџ’і 1 kunlik limit вЂ” 10 000 so'm", callback_data="plan:1d"
                )
            ],
            [
                InlineKeyboardButton(
                    text="рџ’і 1 haftalik limit вЂ” 25 000 so'm", callback_data="plan:7d"
                )
            ],
            [
                InlineKeyboardButton(
                    text="рџ’і 1 oylik limit вЂ” 70 000 so'm", callback_data="plan:30d"
                )
            ],
            [
                InlineKeyboardButton(
                    text="рџ“ћ Dispetcher bilan bog'lanish", callback_data="contact_dispatch"
                )
            ],
        ]
    )


def paid_plans_text(header: str) -> str:
    return (
        f"{header}\n\n"
        "рџ”’ <b>Bepul kanal kirishi yakunlandi.</b>\n"
        "Davom etish uchun faqat <b>pulli limitlar</b> mavjud:\n\n"
        "вЂў <b>1 kunlik limit:</b> 10 000 so'm\n"
        "вЂў <b>1 haftalik limit:</b> 25 000 so'm\n"
        "вЂў <b>1 oylik limit:</b> 70 000 so'm\n\n"
        f"рџ“ћ <b>Dispetcher uchun bog'lanish:</b> <code>{DISPATCH_PHONE}</code>"
    )


@dp.message(CommandStart())
async def cmd_start(message: Message) -> None:
    if not message.from_user:
        return
    upsert_user(message)
    uid = message.from_user.id

    is_active, status_type, expires = check_limit_status(uid)
    if is_active and expires:
        exp_uz = expires.astimezone(timezone(timedelta(hours=5))).strftime("%d.%m.%Y %H:%M")
        await message.answer(
            f"вњ… Sizda faol limit mavjud!\n"
            f"вЏі Tugash vaqti: <b>{exp_uz}</b>\n\n"
            f"рџ“ћ Dispetcher uchun bog'lanish: <code>{DISPATCH_PHONE}</code>",
            parse_mode="HTML",
            reply_markup=active_access_keyboard(expires),
        )
        return

    if status_type == "expired":
        await message.answer(
            paid_plans_text("вЏі <b>Limitingiz tugagan!</b>"),
            parse_mode="HTML",
            reply_markup=paid_plans_keyboard(),
        )
        return

    await message.answer(
        "рџљљ <b>Yuk Top Bot</b>ga xush kelibsiz!\n\n"
        "Botdan foydalanish va <b>48 soatlik bepul limit</b> olish uchun "
        "<b>majburiy</b> ravishda quyidagi <b>kanal</b> va <b>bot</b>ga a'zo bo'ling.\n\n"
        "A'zo bo'lgach, pastdagi <b>В«вњ… A'zo bo'ldim (Tekshirish)В»</b> tugmasini bosing.",
        parse_mode="HTML",
        reply_markup=subscribe_keyboard(),
    )


@dp.callback_query(F.data == "check_sub")
async def cb_check_sub(callback: CallbackQuery) -> None:
    if not callback.from_user or not callback.message:
        return
    upsert_user(callback)
    uid = callback.from_user.id

    is_active, status_type, expires = check_limit_status(uid)
    if is_active and expires:
        await callback.answer("Limitingiz allaqachon faol!", show_alert=False)
        await callback.message.edit_text(
            "вњ… Sizda faol limit mavjud. Kanalga kirishingiz mumkin.",
            reply_markup=active_access_keyboard(expires),
        )
        return

    if status_type == "expired":
        await callback.answer("48 soatlik bepul limit tugagan.", show_alert=True)
        await callback.message.edit_text(
            paid_plans_text("вЏі <b>48 soatlik bepul limit tugagan!</b>"),
            parse_mode="HTML",
            reply_markup=paid_plans_keyboard(),
        )
        return

    in_channel = await is_channel_member(uid)
    if not in_channel:
        await callback.answer(
            "вќЊ Avval kanalga a'zo bo'ling va botga kirib, qayta tekshiring!",
            show_alert=True,
        )
        return

    expires = grant_trial_48h(uid)
    exp_uz = expires.astimezone(timezone(timedelta(hours=5))).strftime("%d.%m.%Y %H:%M")

    await callback.answer("рџЋ‰ Sizga 48 soatlik limit berildi!", show_alert=True)
    await callback.message.edit_text(
        "рџЋ‰ <b>Sizga 48 soatlik limit berildi!</b>\n\n"
        f"вЏі Limit amal qilish muddati: <b>{exp_uz}</b> gacha.\n"
        "48 soat tugagach kanal o'chib, faqat pulli limitlar qoladi.\n\n"
        f"рџ“ћ Dispetcher uchun bog'lanish: <code>{DISPATCH_PHONE}</code>",
        parse_mode="HTML",
        reply_markup=active_access_keyboard(expires),
    )


@dp.callback_query(F.data.startswith("plan:"))
async def cb_plan(callback: CallbackQuery) -> None:
    if not callback.from_user:
        return
    plan_code = callback.data.split(":", 1)[1]
    plans = {
        "1d": ("1 kunlik limit", "10 000 so'm"),
        "7d": ("1 haftalik limit", "25 000 so'm"),
        "30d": ("1 oylik limit", "70 000 so'm"),
    }
    title, price = plans.get(plan_code, ("Pulli limit", ""))
    await callback.answer(f"{title} ({price})", show_alert=False)

    msg = (
        f"рџ’і <b>{title}</b> вЂ” <b>{price}</b>\n\n"
        "Limitni faollashtirish uchun dispetcher bilan bog'laning:\n"
        f"рџ“ћ Dispetcher uchun bog'lanish: <code>{DISPATCH_PHONE}</code>\n"
        f"рџ†” Sizning ID: <code>{callback.from_user.id}</code>"
    )
    if callback.message:
        await callback.message.answer(msg, parse_mode="HTML")


@dp.callback_query(F.data == "contact_dispatch")
async def cb_contact_dispatch(callback: CallbackQuery) -> None:
    await callback.answer(f"Dispetcher: {DISPATCH_PHONE}", show_alert=True)
    if callback.message:
        await callback.message.answer(
            f"рџ“ћ <b>Dispetcher uchun bog'lanish:</b> <code>{DISPATCH_PHONE}</code>",
            parse_mode="HTML",
        )


@dp.callback_query(F.data == "limit_info")
async def cb_limit_info(callback: CallbackQuery) -> None:
    await callback.answer("Limit muddati ko'rsatilgan.", show_alert=False)


# Admin uchun pulli limit berish buyrug'i: /give <user_id> <1d|7d|30d>
@dp.message(Command("give"))
async def cmd_give(message: Message) -> None:
    if not message.from_user or (ADMIN_ID and message.from_user.id != ADMIN_ID):
        return
    parts = (message.text or "").split()
    if len(parts) != 3:
        await message.answer("Foydalanish: <code>/give USER_ID 1d|7d|30d</code>", parse_mode="HTML")
        return

    try:
        target_id = int(parts[1])
    except ValueError:
        await message.answer("USER_ID raqam bo'lishi kerak.")
        return

    mapping = {
        "1d": (1, "paid_1d", "1 kunlik limit"),
        "7d": (7, "paid_7d", "1 haftalik limit"),
        "30d": (30, "paid_30d", "1 oylik limit"),
    }
    code = parts[2].lower()
    if code not in mapping:
        await message.answer("Tarif faqat <code>1d</code>, <code>7d</code> yoki <code>30d</code> bo'lsin.", parse_mode="HTML")
        return

    days, plan_key, plan_title = mapping[code]
    exp = grant_paid_plan(target_id, days, plan_key)
    exp_uz = exp.astimezone(timezone(timedelta(hours=5))).strftime("%d.%m.%Y %H:%M")

    await message.answer(
        f"вњ… <code>{target_id}</code> ga <b>{plan_title}</b> berildi.\n"
        f"вЏі Tugash vaqti: <b>{exp_uz}</b>",
        parse_mode="HTML",
    )


async def main() -> None:
    init_db()
    await bot.delete_webhook(drop_pending_updates=False)
    logging.info("Yuk Top Bot ishga tushdi.")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
>>>>>>> 855922b796be5014190a0679a488cbd5970fb40c
