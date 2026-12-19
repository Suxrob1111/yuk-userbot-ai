import asyncio
import logging
import os
import sys

from aiogram import Bot, Dispatcher
from dotenv import load_dotenv

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

load_dotenv(override=True)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("main")

DATA_DIR = os.getenv("DATA_DIR", ".")
os.makedirs(DATA_DIR, exist_ok=True)

import userbot
import yuk_bot

PRIMARY_TOKEN = (os.getenv("YUK_TOP_BOT_TOKEN") or os.getenv("BOT_TOKEN") or "").strip()
SECOND_TOKEN = (os.getenv("BOT_TOKEN") or "").strip()


async def run_userbot() -> None:
    while True:
        try:
            userbot.init_db()
            await userbot.client.start()
            await userbot.client.get_dialogs()
            await userbot.report_sources()
            await yuk_bot.setup_bank_listener(userbot.client)

            tasks = [
                asyncio.create_task(userbot.queue_sender(), name="queue_sender"),
                asyncio.create_task(userbot.stats_printer(), name="stats_printer"),
                asyncio.create_task(userbot.client.run_until_disconnected(), name="telethon_client"),
            ]
            logger.info("Userbot ishga tushdi")
            await asyncio.gather(*tasks)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Userbot qayta ulanadi (5s): %s", exc)
            await asyncio.sleep(5)


async def _poll_bot_forever(bot_obj: Bot, dp_obj: Dispatcher, label: str) -> None:
    me = await bot_obj.get_me()
    logger.info("%s polling boshlandi: @%s (id=%s)", label, me.username, me.id)
    try:
        while True:
            try:
                await dp_obj.start_polling(
                    bot_obj,
                    allowed_updates=["message", "callback_query", "channel_post", "edited_channel_post"],
                    handle_signals=False,
                )
                break
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("%s tarmoq xatosi, 3s dan keyin qayta ulanadi: %s", label, exc)
                await asyncio.sleep(3)
    finally:
        await bot_obj.session.close()


async def run_primary_bot() -> None:
    yuk_bot.init_sub_db()
    expiry_task = asyncio.create_task(yuk_bot.expiry_loop(), name="expiry_loop")
    try:
        await _poll_bot_forever(yuk_bot.bot, yuk_bot.dp, "Asosiy bot")
    finally:
        expiry_task.cancel()


async def run_second_bot() -> None:
    if not SECOND_TOKEN or SECOND_TOKEN == PRIMARY_TOKEN:
        logger.info("Ikkinchi bot o'tkazib yuborildi (token bir xil yoki bo'sh)")
        return
    bot2 = Bot(token=SECOND_TOKEN)
    dp2 = Dispatcher()
    dp2.include_router(yuk_bot.create_bot_router("second_router"))
    await _poll_bot_forever(bot2, dp2, "Ikkinchi bot")


async def main() -> None:
    results = await asyncio.gather(
        run_userbot(),
        run_primary_bot(),
        run_second_bot(),
        return_exceptions=True,
    )
    for name, res in zip(("userbot", "primary_bot", "second_bot"), results):
        if isinstance(res, Exception):
            logger.error("%s to'xtadi (xato): %s", name, res)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Jarayon foydalanuvchi tomonidan to'xtatildi")
