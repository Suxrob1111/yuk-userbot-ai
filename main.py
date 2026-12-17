import asyncio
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