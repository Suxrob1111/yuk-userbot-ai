import asyncio

import mod_bot
import userbot


async def main():
    userbot.init_db()
    await userbot.client.start()
    await userbot.client.get_dialogs()
    asyncio.create_task(userbot.queue_sender())
    asyncio.create_task(userbot.stats_printer())
    asyncio.create_task(mod_bot.poll_updates())
    print("Userbot va tugmalar boti birga ishga tushdi")
    await userbot.client.run_until_disconnected()


if __name__ == "__main__":
    asyncio.run(main())