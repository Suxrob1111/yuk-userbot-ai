@'
import asyncio
import logging
import os
import re

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

logging.basicConfig(level=logging.INFO)

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
TARGET_CHAT_ID = int(os.getenv("TARGET_CHAT_ID", "-1005620503243"))
CHANNEL_LINK = os.getenv("CHANNEL_LINK", "https://t.me/+X4lk4p6DEiU5YmJi").strip()
BOT_LINK = os.getenv("BOT_LINK", "https://t.me/trassa_yuk_top_bot").strip()

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN environment variable topilmadi!")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

URL_PATTERN = re.compile(r"https?://\S+")


def extract_source_url(text: str | None) -> str:
    if text:
        match = URL_PATTERN.search(text)
        if match:
            return match.group(0).rstrip(").,]")
    return CHANNEL_LINK


def build_keyboard(
    source_url: str,
    status_text: str | None = None,
    locked: bool = False,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [InlineKeyboardButton(text="🔗 Manbani ochish", url=source_url)]
    ]

    if status_text:
        rows.append([InlineKeyboardButton(text=status_text, callback_data="noop")])

    if not locked:
        rows.append([
            InlineKeyboardButton(text="✅ Qabul qilish", callback_data="action:accept"),
            InlineKeyboardButton(text="🚫 Bu dispech", callback_data="action:dispatch"),
        ])

    return InlineKeyboardMarkup(inline_keyboard=rows)


def append_status_line(original_text: str, line: str) -> str:
    cleaned = re.sub(r"\n\n📌 Holat:.*", "", original_text, flags=re.DOTALL)
    return f"{cleaned}\n\n📌 Holat: {line}"


@dp.message(CommandStart())
async def cmd_start(message: Message) -> None:
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🚚 Kanalga o'tish", url=CHANNEL_LINK)],
        [InlineKeyboardButton(text="🤖 Asosiy bot", url=BOT_LINK)],
    ])
    await message.answer(
        "Assalomu alaykum! Bu bot <b>TRASSA | 1-QO'L YUKLAR</b> kanalidagi "
        "e'lon tugmalarini boshqaradi.",
        parse_mode="HTML",
        reply_markup=keyboard,
    )


@dp.callback_query(F.data == "noop")
async def cb_noop(callback: CallbackQuery) -> None:
    await callback.answer("Bu e'lon holati allaqachon belgilangan.", show_alert=False)


@dp.callback_query(F.data.startswith("action:"))
async def cb_action(callback: CallbackQuery) -> None:
    if not callback.message:
        await callback.answer("Xabar topilmadi.", show_alert=True)
        return

    action = callback.data.split(":", 1)[1]
    user = callback.from_user
    actor = f"@{user.username}" if user and user.username else (user.full_name if user else "Foydalanuvchi")

    current_text = callback.message.text or callback.message.caption or ""
    source_url = extract_source_url(current_text)

    if action == "accept":
        status_badge = f"✅ Qabul qilindi ({actor})"
        status_line = f"Qabul qilindi — {actor}"
        toast = "Yuk qabul qilindi!"
    elif action == "dispatch":
        status_badge = f"🚫 Dispech deb belgilandi ({actor})"
        status_line = f"Dispech — {actor}"
        toast = "Dispech sifatida belgilandi!"
    else:
        await callback.answer("Noma'lum amal.", show_alert=True)
        return

    new_markup = build_keyboard(
        source_url=source_url,
        status_text=status_badge,
        locked=True,
    )

    try:
        if callback.message.text is not None:
            updated_text = append_status_line(callback.message.text, status_line)
            await callback.message.edit_text(
                updated_text,
                reply_markup=new_markup,
                disable_web_page_preview=True,
            )
        elif callback.message.caption is not None:
            updated_caption = append_status_line(callback.message.caption, status_line)
            await callback.message.edit_caption(
                caption=updated_caption,
                reply_markup=new_markup,
            )
        else:
            await callback.message.edit_reply_markup(reply_markup=new_markup)
    except Exception as exc:
        logging.warning("Xabarni tahrirlashda xato: %s", exc)

    await callback.answer(toast, show_alert=False)


async def main() -> None:
    await bot.delete_webhook(drop_pending_updates=False)
    logging.info("Tugmalar boti ishga tushdi. Target chat: %s", TARGET_CHAT_ID)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
'@ | Set-Content -Path ".\button_bot.py" -Encoding UTF8; py -m py_compile .\button_bot.py; (Get-Item .\button_bot.py).Length