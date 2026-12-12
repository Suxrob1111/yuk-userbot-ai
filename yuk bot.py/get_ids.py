import os

from dotenv import load_dotenv
from telethon.sessions import StringSession
from telethon.sync import TelegramClient

load_dotenv(override=True)

API_ID = int(os.getenv("API_ID"))
API_HASH = os.getenv("API_HASH")
SESSION_STRING = os.getenv("SESSION_STRING")

with TelegramClient(StringSession(SESSION_STRING), API_ID, API_HASH) as client:
    for d in client.iter_dialogs():
        if d.is_group or d.is_channel:
            print(d.id, "|", d.name)