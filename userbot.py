import asyncio
import hashlib
import json
import logging
import os
import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib import error, request

from dotenv import load_dotenv
from telethon import TelegramClient, events
from telethon.tl.types import Channel, Chat

ENV_PATH = Path(__file__).resolve().parent / ".env"
load_dotenv(dotenv_path=ENV_PATH, override=True)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("userbot")

BLOCKED_PHRASES = [
    "lorry",
    "лорри",
    "lorry_filter_bot",
    "yuk top bot",
    "o'zbekiston ichki yuki",
    "odam qo'shing",
    "odam qo‘shing",
    "odam qo'shishingiz",
    "odam qo‘shishingiz",
    "guruhda yozish uchun",
    "yozish uchun guruhga",
    "qo'shdingiz:",
    "qo‘shdingiz:",
    "odam qo'shishni o'chirish",
    "odam qo‘shishni o'chirish",
    "hisoblaydi",
    "imtiyoz berish",
    "men qo'shdim",
    "men qo‘shdim",
    "akumulyator",
    "аккумулятор",
    "uzatilgan",
    "quyidagidan",
    "quyidagicha",
    "/guruh",
    "robot failed",
    "not a manager",
    "delete link",
    "usdt",
    "inr",
    "deposit",
    "make money",
    "whatsapp",
    "join my channel",
    "fraudulent fund",
    "mixed funds",
    "stock funds",
    "diip.uz",
    "ilovada ko'rish",
    "ilovada ko‘rish",
    "logistika o'rganib",
    "logistika o‘rganib",
    "pulini chiqarilmayotgan",
    "kurs",
    "darslik",
    "reklama",
    "aksiya",
    "chegirma",
    "skidka",
    "obuna bo'ling",
    "obuna bo‘ling",
    "kanalga o'ting",
    "kanalga o‘ting",
    "guruhga qo'shiling",
    "guruhga qo‘shiling",
    "vip guruh",
    "pul ishlash",
    "stavka",
    "kazino",
    "1xbet",
    "kredit",
    "mikroqarz",
]

FOREIGN_WORDS = [
    "rossiya",
    "россия",
    "moskva",
    "москва",
    "масква",
    "maskva",
    "piter",
    "peterburg",
    "петербург",
    "qozog'iston",
    "qozog‘iston",
    "kazaxstan",
    "казахстан",
    "olmaota",
    "almaty",
    "astana",
    "shymkent",
    "qirg'iziston",
    "qirg‘iziston",
    "bishkek",
    "tojikiston",
    "dushanbe",
    "turkmaniston",
    "xitoy",
    "китай",
    "urunmchi",
    "urumchi",
    "kashgar",
    "guanchjou",
    "dubay",
    "baa",
    "turkiya",
    "турция",
    "istanbul",
    "gaziantep",
    "litva",
    "latviya",
    "polsha",
    "germaniya",
    "belarus",
    "xalqaro",
    "экспорт",
    "импорт",
]

UZBEKISTAN_REGIONS = [
    "toshkent",
    "тошкент",
    "samarqand",
    "самарканд",
    "buxoro",
    "бухоро",
    "navoiy",
    "навоий",
    "qashqadaryo",
    "qarshi",
    "shahrisabz",
    "surxondaryo",
    "termiz",
    "denov",
    "xorazm",
    "urgench",
    "xiva",
    "jizzax",
    "sirdaryo",
    "guliston",
    "andijon",
    "андижон",
    "farg'ona",
    "farg‘ona",
    "qo'qon",
    "qo‘qon",
    "marg'ilon",
    "namangan",
    "nukus",
    "qoraqalpog'iston",
    "chirchiq",
    "olmaliq",
    "angren",
    "bektemir",
    "o'zbekiston",
    "ўзбекистон",
    "vodiy",
    "voha",
]

CARGO_WORDS = [
    "yuk",
    "fura",
    "tent",
    "ref",
    "gazel",
    "labo",
    "isuzu",
    "kamaz",
    "man",
    "daf",
    "volvo",
    "sprinter",
    "tral",
    "tonna",
    "tn",
    "kg",
    "kub",
    "m3",
    "kerak",
    "bor",
    "olib ket",
    "jo'nat",
    "jo‘nat",
]

KNOWN_SOURCE_URLS: dict[str, str] = {
    "yuktashuzb": "https://t.me/YUKTASHUZB",
    "andijon_isuzu_yuk_markazi": "https://t.me/ANDIJON_ISUZU_Yuk_markazi",
    "yukmarkazi_labochilar": "https://t.me/Yukmarkazi_labochilar",
    "yuk_markaz_uzbekistan": "https://t.me/yuk_markaz_uzbekistan",
    "yukmarkzimega": "https://t.me/YUKMARKZIMEGA",
}


def _normalize_text(raw: str) -> str:
    no_tags = re.sub(r"<[^>]+>", " ", raw or "")
    nfkc = unicodedata.normalize("NFKC", no_tags)
    nfkc = nfkc.replace("‘", "'").replace("’", "'").replace("`", "'")
    return " ".join(nfkc.split()).strip()


def _normalize_ingest_url(raw_url: str) -> str:
    val = (raw_url or "").strip()
    if not val:
        return "http://127.0.0.1:8080/ai-cargo"
    md_match = re.search(r"https?://[^\s\)\]]+", val)
    if md_match:
        val = md_match.group(0)
    return val.strip("[]()<>\"' ")


def _parse_int_set(env_key: str) -> set[int]:
    raw = os.getenv(env_key, "").strip()
    if not raw:
        return set()
    result: set[int] = set()
    for part in raw.split(","):
        item = part.strip()
        if item.lstrip("-").isdigit():
            result.add(int(item))
    return result


def _get_excluded_output_chats() -> set[int]:
    return _parse_int_set("TARGET_CHANNEL_ID") | _parse_int_set("CHANNEL_ID")


def _is_lorry_source(source_title: str, source_username: str) -> bool:
    hay = f"{source_title or ''} {source_username or ''}".lower()
    return "lorry" in hay or "лорри" in hay


def _is_mostly_symbols_or_short(text: str) -> bool:
    if len(text) < 16:
        return True
    letters_and_digits = re.findall(r"[A-Za-zА-Яа-яЁёЎўҚқҒғҲҳ0-9]", text)
    if len(letters_and_digits) < 8:
        return True
    return (len(letters_and_digits) / max(len(text), 1)) < 0.30


class AICargoFilter:
    def __init__(self) -> None:
        self.gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
        self.priority_chats = _parse_int_set("PRIORITY_CHAT_IDS")
        main_id = os.getenv("MAIN_SOURCE_CHAT_ID", "").strip()
        if main_id.lstrip("-").isdigit():
            self.priority_chats.add(int(main_id))
        self.main_source_keys = {
            "yukmarkzimega",
            "yuk markazi",
            "yuk_markazi",
            "yuktashuzb",
            "andijon_isuzu_yuk_markazi",
            "yukmarkazi_labochilar",
            "yuk_markaz_uzbekistan",
            (os.getenv("MAIN_SOURCE_TITLE") or "").strip().lower(),
        }
        self.main_source_keys.discard("")
        self.fresh_minutes = int((os.getenv("FRESH_WINDOW_MINUTES") or "30").strip())
        self._seen_hashes: set[str] = set()

    def _is_main_source(self, chat_id: int | None, source_title: str, source_username: str) -> bool:
        if chat_id is not None and chat_id in self.priority_chats:
            return True
        hay = f"{source_title or ''} {source_username or ''}".lower()
        return any(k in hay for k in self.main_source_keys)

    def _is_duplicate(self, text: str) -> bool:
        norm = _normalize_text(text).lower()
        digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()
        if digest in self._seen_hashes:
            return True
        self._seen_hashes.add(digest)
        if len(self._seen_hashes) > 30000:
            self._seen_hashes.clear()
        return False

    def _is_fresh(self, msg_date: datetime | None) -> bool:
        if msg_date is None:
            return True
        if msg_date.tzinfo is None:
            msg_date = msg_date.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - msg_date) <= timedelta(minutes=self.fresh_minutes)

    def _is_blocked(self, text: str) -> bool:
        low = _normalize_text(text).lower()
        if any(p in low for p in BLOCKED_PHRASES):
            return True
        return bool(re.search(r"\b(usdt|inr|whatsapp|deposit|1xbet|lorry)\b", low))

    def _is_foreign_cargo(self, text: str) -> bool:
        low = _normalize_text(text).lower()
        return any(fw in low for fw in FOREIGN_WORDS)

    def _has_uzbekistan_cargo_signals(self, text: str) -> bool:
        low = _normalize_text(text).lower()
        if self._is_foreign_cargo(low):
            return False
        has_cargo = any(w in low for w in CARGO_WORDS)
        has_uz_region = any(r in low for r in UZBEKISTAN_REGIONS)
        has_route = bool(re.search(r"(->|=>|—|–|→|➔|-|\bdan\s+.+\s+ga\b)", low))
        has_number = bool(re.search(r"\d+", low))
        return has_cargo and (has_uz_region or has_route or has_number)

    def _extract_phone(self, text: str) -> str:
        match = re.search(
            r"(\+?998[\s\-]?\d{2}[\s\-]?\d{3}[\s\-]?\d{2}[\s\-]?\d{2}|\b\d{9}\b)",
            text,
        )
        return match.group(0).strip() if match else "Ko'rsatilmagan"

    def _fallback_card(self, clean_orig: str) -> str:
        phone = self._extract_phone(clean_orig)
        return (
            "🚚 O'ZBEKISTON ICHKI YUKI\n"
            "🧭 Yo'nalish: O'zbekiston hududi\n"
            f"☎️ Aloqa: {phone}\n\n"
            "📝 E'lon:\n"
            f"{clean_orig}"
        )

    def _ai_card_sync(self, text: str, is_main: bool) -> tuple[bool, str]:
        clean_orig = _normalize_text(text)
        if self._is_foreign_cargo(clean_orig):
            return False, ""

        if not self.gemini_key or not self.gemini_key.startswith("AIza"):
            if not is_main and not self._has_uzbekistan_cargo_signals(clean_orig):
                return False, ""
            return True, self._fallback_card(clean_orig)

        prompt = (
            "Sen O'zbekiston ichki yuk tashish e'lonlarini saralovchi AI yordamchisan.\n"
            "QAT'IY QOIDA:\n"
            "1) FAQAT O'zbekiston ichidagi (viloyatlar/shaharlar o'rtasidagi) yuk e'lonlarini qabul qil.\n"
            "2) Chet el / xalqaro yuklar (Rossiya, Moskva, Qozog'iston, Xitoy, Dubay, Turkiya, Litva va h.k.) bo'lsa 'keep': false qaytar.\n"
            "3) Reklama, USDT, guruhga odam qo'shish, hisoblagich/imtiyoz, qisqa yoki mavhum xabar bo'lsa 'keep': false qaytar.\n"
            "'keep': true bo'lsa, quyidagi maydonlarni to'ldir (noma'lum bo'lsa '-'):\n"
            "- route: masalan 'Toshkent ➔ Samarqand'\n"
            "- transport: masalan 'Fura' yoki 'Isuzu' yoki 'Gazel'\n"
            "- weight: masalan '20 t' yoki '-'\n"
            "- phone: telefon raqam yoki '@username'\n"
            "Faqat JSON qaytar: {\"keep\": true/false, \"route\": \"...\", \"transport\": \"...\", \"weight\": \"...\", \"phone\": \"...\"}\n\n"
            f"Matn:\n{clean_orig}"
        )

        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"gemini-2.0-flash:generateContent?key={self.gemini_key}"
        )
        payload = json.dumps(
            {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.05},
            }
        ).encode("utf-8")

        req = request.Request(
            url, data=payload, headers={"Content-Type": "application/json"}, method="POST"
        )
        try:
            with request.urlopen(req, timeout=12) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            raw_out = (
                body["candidates"][0]["content"]["parts"][0]["text"]
                .strip()
                .removeprefix("```json")
                .removeprefix("```")
                .removesuffix("```")
                .strip()
            )
            parsed = json.loads(raw_out)
            if not bool(parsed.get("keep", False)):
                return False, ""

            route = _normalize_text(str(parsed.get("route") or "-"))
            transport = _normalize_text(str(parsed.get("transport") or "-"))
            weight = _normalize_text(str(parsed.get("weight") or "-"))
            phone = _normalize_text(str(parsed.get("phone") or "")) or self._extract_phone(clean_orig)

            if self._is_foreign_cargo(route):
                return False, ""

            lines = ["🚚 O'ZBEKISTON ICHKI YUKI"]
            if route and route != "-":
                lines.append(f"🧭 Yo'nalish: {route}")
            if transport and transport != "-":
                lines.append(f"🚛 Mashina: {transport}")
            if weight and weight != "-":
                lines.append(f"⚖️ Vazn: {weight}")
            lines.append(f"☎️ Aloqa: {phone}")
            lines.append("")
            lines.append("📝 E'lon:")
            lines.append(clean_orig)
            return True, "\n".join(lines)
        except Exception as exc:
            logger.warning("Gemini javob bermadi, zaxira karta ishlaydi: %s", exc)
            return True, self._fallback_card(clean_orig)

    async def process_message(
        self,
        text: str,
        chat_id: int | None,
        source_title: str,
        source_username: str,
        is_channel: bool,
        msg_date: datetime | None,
        is_forwarded: bool = False,
        from_archive_rotation: bool = False,
    ) -> str | None:
        if _is_lorry_source(source_title, source_username):
            return None

        cleaned_raw = _normalize_text(text)
        if not cleaned_raw or _is_mostly_symbols_or_short(cleaned_raw):
            return None
        if self._is_blocked(cleaned_raw):
            return None
        if self._is_foreign_cargo(cleaned_raw):
            return None
        if self._is_duplicate(cleaned_raw):
            return None

        is_main = self._is_main_source(chat_id, source_title, source_username)
        if is_forwarded and not is_main:
            return None

        if not is_main and not self._has_uzbekistan_cargo_signals(cleaned_raw):
            return None

        is_priority = is_channel or is_main or from_archive_rotation
        if not is_priority and not self._is_fresh(msg_date):
            return None

        keep, final_card = await asyncio.to_thread(self._ai_card_sync, cleaned_raw, is_main)
        if not keep or not final_card:
            return None
        if self._is_blocked(final_card) or self._is_foreign_cargo(final_card):
            return None
        return final_card


def _resolve_source_url(username: str, title: str) -> str:
    clean_u = (username or "").lstrip("@").strip()
    if clean_u:
        return f"[https://t.me/](https://t.me/){clean_u}"
    low = (title or "").lower()
    for key, url in KNOWN_SOURCE_URLS.items():
        if key in low:
            return url
    return "[https://t.me/YUKMARKZIMEGA](https://t.me/YUKMARKZIMEGA)"


def _post_to_bot_sync(
    ingest_url: str,
    secret: str,
    text: str,
    chat_id: int | None,
    source_title: str,
    source_username: str,
    in_archive: bool,
) -> None:
    clean_url = _normalize_ingest_url(ingest_url)
    resolved_url = _resolve_source_url(source_username, source_title)
    payload = json.dumps(
        {
            "text": text,
            "chat_id": chat_id,
            "source_title": source_title,
            "source_username": source_username,
            "source_url": resolved_url,
            "in_archive": in_archive,
        }
    ).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if secret:
        headers["X-AI-Secret"] = secret

    last_exc: Exception | None = None
    for attempt in range(2):
        try:
            req = request.Request(clean_url, data=payload, headers=headers, method="POST")
            with request.urlopen(req, timeout=10) as resp:
                resp.read()
            return
        except Exception as exc:
            last_exc = exc
            if attempt < 1:
                time.sleep(1.0)
    if last_exc:
        raise last_exc


def _is_target_or_archive_candidate(title: str, username: str) -> tuple[bool, bool]:
    if _is_lorry_source(title, username):
        return False, False
    hay = f"{title or ''} {username or ''}".lower()
    primary_keys = [
        "yukmarkzimega",
        "yuktashuzb",
        "andijon_isuzu_yuk_markazi",
        "yukmarkazi_labochilar",
        "yuk_markaz_uzbekistan",
        "ўзбекистон бўйлаб yuk",
        "toshkent_isuzu_yuk markazi",
        "yuk tashish xizmati",
        "yuk topish markazi logistics",
        "yuk markazi",
    ]
    is_primary = any(k in hay for k in primary_keys)
    return True, is_primary


async def _collect_rotating_targets(
    client: TelegramClient, archive_ids: set[int], excluded_chats: set[int]
) -> list[tuple[int, str, str, bool]]:
    first_channel: list[tuple[int, str, str, bool]] = []
    image_channels: list[tuple[int, str, str, bool]] = []
    other_archive: list[tuple[int, str, str, bool]] = []
    seen_ids: set[int] = set()

    try:
        archive_ids.clear()
        async for dialog in client.iter_dialogs(folder=1):
            if dialog.id is None:
                continue
            cid = int(dialog.id)
            archive_ids.add(cid)
            if cid in excluded_chats:
                continue
            entity = dialog.entity
            is_ch = isinstance(entity, Channel) and not getattr(entity, "megagroup", False)
            is_grp = isinstance(entity, Chat) or (
                isinstance(entity, Channel) and bool(getattr(entity, "megagroup", False))
            )
            if not (is_ch or is_grp):
                continue
            title = getattr(dialog, "title", "") or str(cid)
            username = getattr(entity, "username", "") or ""
            allowed, is_primary = _is_target_or_archive_candidate(title, username)
            if not allowed or cid in seen_ids:
                continue
            seen_ids.add(cid)
            item = (cid, title, username, is_ch)
            low = f"{title} {username}".lower()
            if "yukmarkzimega" in low:
                first_channel.append(item)
            elif is_primary:
                image_channels.append(item)
            else:
                other_archive.append(item)

        async for dialog in client.iter_dialogs(limit=80):
            if dialog.id is None:
                continue
            cid = int(dialog.id)
            if cid in seen_ids or cid in excluded_chats:
                continue
            entity = dialog.entity
            is_ch = isinstance(entity, Channel) and not getattr(entity, "megagroup", False)
            is_grp = isinstance(entity, Chat) or (
                isinstance(entity, Channel) and bool(getattr(entity, "megagroup", False))
            )
            if not (is_ch or is_grp):
                continue
            title = getattr(dialog, "title", "") or str(cid)
            username = getattr(entity, "username", "") or ""
            allowed, is_primary = _is_target_or_archive_candidate(title, username)
            if not allowed or not is_primary:
                continue
            seen_ids.add(cid)
            item = (cid, title, username, is_ch)
            low = f"{title} {username}".lower()
            if "yukmarkzimega" in low:
                first_channel.append(item)
            else:
                image_channels.append(item)
    except Exception as exc:
        logger.warning("Chatlar ro'yxatini olishda xato: %s", exc)

    ordered: list[tuple[int, str, str, bool]] = []
    ordered.extend(first_channel)
    idx_img = 0
    idx_oth = 0
    while idx_img < len(image_channels) or idx_oth < len(other_archive):
        if idx_img < len(image_channels):
            ordered.append(image_channels[idx_img])
            idx_img += 1
        if idx_oth < len(other_archive):
            ordered.append(other_archive[idx_oth])
            idx_oth += 1
    return ordered


async def archive_round_robin_worker(
    client: TelegramClient,
    ai_filter: AICargoFilter,
    archive_ids: set[int],
    excluded_chats: set[int],
    ingest_url: str,
    ingest_secret: str,
) -> None:
    first_pass_done: set[int] = set()
    cursor = 0

    while True:
        try:
            targets = await _collect_rotating_targets(client, archive_ids, excluded_chats)
            if not targets:
                await asyncio.sleep(15)
                continue

            if cursor >= len(targets):
                cursor = 0

            cid, title, username, is_ch = targets[cursor]
            cursor = (cursor + 1) % len(targets)

            limit = 2 if cid not in first_pass_done else 1
            first_pass_done.add(cid)

            try:
                msgs = await asyncio.wait_for(client.get_messages(cid, limit=limit), timeout=8.0)
            except asyncio.TimeoutError:
                logger.warning("Chat vaqti tugadi (qotmaslik uchun o'tkazildi): %s", title)
                await asyncio.sleep(1.0)
                continue
            except Exception as exc:
                logger.warning("Chat o'qilmadi (%s): %s", title, exc)
                await asyncio.sleep(1.0)
                continue

            for msg in reversed(msgs or []):
                txt = (getattr(msg, "raw_text", None) or getattr(msg, "message", None) or "").strip()
                if not txt:
                    continue
                is_fwd = bool(getattr(msg, "fwd_from", None))
                ready = await ai_filter.process_message(
                    text=txt,
                    chat_id=cid,
                    source_title=title,
                    source_username=username,
                    is_channel=is_ch,
                    msg_date=getattr(msg, "date", None),
                    is_forwarded=is_fwd,
                    from_archive_rotation=True,
                )
                if ready:
                    try:
                        await asyncio.to_thread(
                            _post_to_bot_sync,
                            ingest_url,
                            ingest_secret,
                            ready,
                            cid,
                            title,
                            username,
                            cid in archive_ids,
                        )
                        logger.info("Navbatdan yuk yuborildi (manba=%s).", title)
                    except Exception as exc:
                        logger.warning("Navbat yukini yuborishda xato (%s): %s", title, exc)

            await asyncio.sleep(2.5)
        except Exception as exc:
            logger.warning("Navbat siklida xato: %s", exc)
            await asyncio.sleep(5.0)


async def run_userbot() -> None:
    load_dotenv(dotenv_path=ENV_PATH, override=True)

    api_id_raw = os.getenv("API_ID", "").strip()
    api_hash = os.getenv("API_HASH", "").strip()
    if not api_id_raw or not api_hash:
        raise ValueError(f"API_ID va API_HASH muhit o'zgaruvchilari to'ldirilmagan ({ENV_PATH}).")

    session_name_raw = (os.getenv("SESSION_NAME") or "yuk_userbot_session").strip()
    session_path = str(Path(__file__).resolve().parent / session_name_raw)
    ingest_url = _normalize_ingest_url(os.getenv("AI_INGEST_URL", ""))
    ingest_secret = os.getenv("AI_INGEST_SECRET", "").strip()
    excluded_chats = _get_excluded_output_chats()

    ai_filter = AICargoFilter()
    archive_ids: set[int] = set()
    client = TelegramClient(session_path, int(api_id_raw), api_hash)

    @client.on(events.NewMessage(incoming=True))
    async def on_new_message(event: events.NewMessage.Event) -> None:
        if event.is_private:
            return
        if event.chat_id is not None and int(event.chat_id) in excluded_chats:
            return
        text = (event.raw_text or "").strip()
        if not text:
            return

        chat = await event.get_chat()
        is_channel = isinstance(chat, Channel) and not getattr(chat, "megagroup", False)
        is_group = isinstance(chat, Chat) or (
            isinstance(chat, Channel) and bool(getattr(chat, "megagroup", False))
        )
        if not (is_channel or is_group):
            return

        source_title = getattr(chat, "title", "") or str(event.chat_id or "")
        source_username = getattr(chat, "username", "") or ""
        if _is_lorry_source(source_title, source_username):
            return

        in_archive = (event.chat_id in archive_ids) if event.chat_id is not None else False
        is_fwd = bool(getattr(event.message, "fwd_from", None))

        ready_text = await ai_filter.process_message(
            text=text,
            chat_id=event.chat_id,
            source_title=source_title,
            source_username=source_username,
            is_channel=is_channel,
            msg_date=event.date,
            is_forwarded=is_fwd,
            from_archive_rotation=False,
        )
        if not ready_text:
            return

        try:
            await asyncio.to_thread(
                _post_to_bot_sync,
                ingest_url,
                ingest_secret,
                ready_text,
                event.chat_id,
                source_title,
                source_username,
                in_archive,
            )
            logger.info("Yangi yuk yuborildi (manba=%s, arxiv=%s).", source_title, in_archive)
        except error.URLError as exc:
            logger.error("Bot /ai-cargo ga ulanib bo'lmadi: %s", exc)
        except Exception as exc:
            logger.error("Xabarni yuborishda kutilmagan xato: %s", exc)

    rotation_task: asyncio.Task | None = None
    try:
        await client.start()
        rotation_task = asyncio.create_task(
            archive_round_robin_worker(
                client=client,
                ai_filter=ai_filter,
                archive_ids=archive_ids,
                excluded_chats=excluded_chats,
                ingest_url=ingest_url,
                ingest_secret=ingest_secret,
            )
        )
        logger.info("Userbot ishga tushdi (Faqat O'zbekiston yuklari, tugmalar va manba havolasi faol).")
        await client.run_until_disconnected()
    finally:
        if rotation_task and not rotation_task.done():
            rotation_task.cancel()
        if client.is_connected():
            await client.disconnect()


async def run_ai_cargo_worker() -> None:
    await run_userbot()


if __name__ == "__main__":
    asyncio.run(run_userbot())
