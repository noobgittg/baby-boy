import asyncio
import copy
import html
import logging
import random
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote_plus

from pyrogram.types import InlineKeyboardButton

from Script import script
from database.users_chats_db import db
from info import CHNL_LNK, CUSTOM_FILE_CAPTION, GRP_LNK, PICS, PROTECT_CONTENT

logger = logging.getLogger(__name__)

_DOC_ID = "global_customization"
_DB_TIMEOUT = 5.0

_STATE: Dict[str, Any] = {}
_LOADED: bool = False

DEFAULT_FSUB_TEXT = (
    "📢 <b>ᴘʟᴇᴀsᴇ ᴊᴏɪɴ ᴏᴜʀ ᴜᴘᴅᴀᴛᴇs ᴄʜᴀɴɴᴇʟ(s) ᴛᴏ ɢᴇᴛ ᴛʜɪs ғɪʟᴇ!</b>\n\n"
    "👇 <i>ᴛᴀᴘ ᴛʜᴇ ʙᴜᴛᴛᴏɴ(s) ʙᴇʟᴏᴡ ᴛᴏ ᴊᴏɪɴ/ʀᴇǫᴜᴇsᴛ — ʙᴜᴛᴛᴏɴs ᴜᴘᴅᴀᴛᴇ ᴀᴜᴛᴏᴍᴀᴛɪᴄᴀʟʟʏ "
    "ᴀɴᴅ ʏᴏᴜʀ ғɪʟᴇ ᴡɪʟʟ ʙᴇ sᴇɴᴛ ɪɴsᴛᴀɴᴛʟʏ:</i>"
)

DEFAULT_NOT_FOUND_TEXT = (
    "<b>👋 ʜᴇʏ {mention}, ɴᴏ ʀᴇsᴜʟᴛs ғᴏᴜɴᴅ.</b>\n\n"
    "<b>🎬 ᴘʟᴇᴀsᴇ ᴄʜᴇᴄᴋ ʏᴏᴜʀ sᴘᴇʟʟɪɴɢ ᴀɴᴅ ᴛʀʏ ᴀɢᴀɪɴ.</b>\n"
    "<b>📌 ᴏɴʟʏ <u>ᴏᴛᴛ / ʜᴅ ʀᴇʟᴇᴀsᴇs</u> ᴀʀᴇ ᴀᴠᴀɪʟᴀʙʟᴇ.</b>\n\n"
    "<b><blockquote>⚠️ ᴀʟʀᴇᴀᴅʏ ᴏɴ ᴏᴛᴛ? ʀᴇᴘᴏʀᴛ ʜᴇʀᴇ 👉 <a href='https://t.me/Mrkimebot'>ᴅᴇᴠᴇʟᴏᴘᴇʀ</a></blockquote></b>"
)

DEFAULT_SEARCH_HEADER = (
    "<b>ʜᴇʏ 👋🏻 {mention}\n\n"
    "<blockquote>🍂 ᴍᴏᴠɪᴇ : {query}\n"
    "🗳️ ʀᴇsᴜʟᴛs : {total}\n"
    "📚 ᴘᴀɢᴇ : {page}/{total_pages}"
    "{filter_line}</blockquote>"
    "{mode_line}</b>"
)

DEFAULT_AUTO_DELETE_NOTICE_TEXT = (
    "‼️ <b>ɪᴍᴘᴏʀᴛᴀɴᴛ</b> ‼️\n\n"
    "⚠️ <b>ғɪʟᴇ ᴡɪʟʟ ʙᴇ ᴅᴇʟᴇᴛᴇᴅ ɪɴ {delay_text}.</b>\n\n"
    "<b>ɪғ ʏᴏᴜ ᴡᴀɴᴛ ᴛᴏ ᴅᴏᴡɴʟᴏᴀᴅ ᴛʜɪs ғɪʟᴇ, ғᴏʀᴡᴀʀᴅ ɪᴛ ᴛᴏ ᴀɴʏ ᴄʜᴀᴛ ᴏʀ sᴀᴠᴇᴅ ᴍᴇssᴀɢᴇs.</b>"
)

DEFAULT_AUTO_DELETED_TEXT = (
    "<b>🗑️ ғɪʟᴇ ᴀᴜᴛᴏ-ᴅᴇʟᴇᴛᴇᴅ</b>\n\n"
    "<i>ᴛᴀᴘ ʙᴇʟᴏᴡ ᴛᴏ ɢᴇᴛ ᴛʜɪs ғɪʟᴇ ᴀɢᴀɪɴ 👇</i>"
)

DEFAULT_MAINTENANCE_TEXT = (
    "🚧 <b>ʙᴏᴛ ɪs ᴜɴᴅᴇʀ ᴍᴀɪɴᴛᴇɴᴀɴᴄᴇ</b>\n\n"
    "<blockquote>⚙️ ᴡᴇ ᴀʀᴇ ᴜᴘɢʀᴀᴅɪɴɢ ᴛʜᴇ sʏsᴛᴇᴍ ғᴏʀ ғᴀsᴛᴇʀ sᴘᴇᴇᴅ.\n"
    "⏳ ᴘʟᴇᴀsᴇ ᴛʀʏ ᴀɢᴀɪɴ ɪɴ ᴀ ғᴇᴡ ᴍɪɴᴜᴛᴇs!</blockquote>"
)

DEFAULT_FSUB_BUTTONS_CFG = {
    "req_label": "〄 ʀᴇǫᴜᴇsᴛ ᴛᴏ ᴊᴏɪɴ ᴄʜᴀɴɴᴇʟ {slot} 〄",
    "auth_label": "📢 ᴊᴏɪɴ ᴜᴘᴅᴀᴛᴇs ᴄʜᴀɴɴᴇʟ {slot} 📢",
    "default_label": "📢 ᴊᴏɪɴ ᴜᴘᴅᴀᴛᴇs ᴄʜᴀɴɴᴇʟ 📢",
    "try_again_label": "🔄 ᴛʀʏ ᴀɢᴀɪɴ / ɢᴇᴛ ғɪʟᴇ ✅",
    "extra_buttons": [],
}

DEFAULT_FILTER_TOP_BUTTONS = {
    "send_all": True,
    "select_files": True,
    "facets": True,
    "info_row": True,
}

DEFAULT_START_MEDIA = {
    "mode": "default",
    "media": "",
    "type": "video",
}

DEFAULT_SEARCH_PROMO = [
    [{"text": "🎬 ᴊᴏɪɴ ʜᴇʀᴇ ғᴏʀ ᴍᴏᴠɪᴇs", "url": "https://t.me/mallumovieworldmain2"}]
]

DEFAULT_FILE_BUTTONS = [
    [
        {"text": "🎬 ᴍᴏᴠɪᴇ ɢʀᴏᴜᴘ", "url": GRP_LNK},
        {"text": "📢 ᴜᴘᴅᴀᴛᴇs ᴄʜᴀɴɴᴇʟ", "url": CHNL_LNK},
    ]
]

DEFAULT_START_BUTTONS = [
    [
        {"text": "🎬 ᴊᴏɪɴ ᴏᴜʀ ɢʀᴏᴜᴘ", "url": GRP_LNK},
        {"text": "📢 ᴄʜᴀɴɴᴇʟ", "url": CHNL_LNK},
    ],
    [
        {"text": "➕ ᴀᴅᴅ ᴍᴇ ᴛᴏ ʏᴏᴜʀ ɢʀᴏᴜᴘ ➕", "url": "https://t.me/{bot_username}?startgroup=true"}
    ],
    [
        {"text": "⚠️ ʀᴜʟᴇs", "cb": "rules"},
        {"text": "ℹ️ ᴀʙᴏᴜᴛ", "cb": "about"},
    ],
]

ALL_SETTING_KEYS = (
    "start_text",
    "help_text",
    "about_text",
    "search_header",
    "not_found_text",
    "fsub_text",
    "file_caption",
    "file_footer",
    "auto_delete",
    "search_delete",
    "max_select_files",
    "protect_content",
    "start_buttons",
    "file_buttons",
    "search_promo",
    "fsub_buttons",
    "start_media",
    "filter_top_buttons",
    "maintenance",
    "anti_link",
    "result_btn_style",
    "spell_delete",
    "max_query_len",
    "blacklist_words",
    "group_search",
    "spell_google_btn",
    "auto_delete_notice",
    "search_cooldown",
    "btn_name_len",
    "file_btn_icon",
    "facet_lang",
    "facet_audio",
    "facet_quality",
    "facet_year",
    "facet_season",
    "facet_episode",
    "show_file_size",
    "show_page_counter",
    "auto_delete_notice_text",
    "auto_deleted_text",
    "web_watch_enabled",
    "web_download_enabled",
)


class _SafeFormatDict(dict):
    def __missing__(self, key):
        return "{" + str(key) + "}"


def _get_col():
    if getattr(db, "db", None) is None:
        return None
    return db.db["admin_settings"]


async def load_admin_settings() -> Dict[str, Any]:
    global _STATE, _LOADED
    col = _get_col()
    if col is None:
        return dict(_STATE)
    last_err = None
    for attempt in range(2):
        try:
            doc = await asyncio.wait_for(col.find_one({"_id": _DOC_ID}), timeout=_DB_TIMEOUT)
            if isinstance(doc, dict):
                cleaned = {k: v for k, v in doc.items() if k != "_id" and k in ALL_SETTING_KEYS}
                _STATE = cleaned
            elif not _LOADED:
                _STATE = {}
            _LOADED = True
            logger.info("⚙️ ᴀᴅᴍɪɴ ᴄᴜsᴛᴏᴍɪᴢᴀᴛɪᴏɴ ʟᴏᴀᴅᴇᴅ │ ᴄᴜsᴛᴏᴍ_ᴋᴇʏs:%d", len(_STATE))
            return dict(_STATE)
        except Exception as e:
            last_err = e
            if attempt == 0:
                await asyncio.sleep(0.25)
    logger.warning("⚠️ ᴀᴅᴍɪɴ ᴄᴜsᴛᴏᴍɪᴢᴀᴛɪᴏɴ ʟᴏᴀᴅ ᴡᴀʀɴɪɴɢ │ %s", last_err)
    return dict(_STATE)


async def set_admin_setting(key: str, value: Any) -> bool:
    if key not in ALL_SETTING_KEYS:
        return False
    col = _get_col()
    if col is None:
        logger.warning("⚠️ ᴀᴅᴍɪɴ sᴇᴛᴛɪɴɢ sᴀᴠᴇ sᴋɪᴘᴘᴇᴅ (ᴅʙ ɴᴏᴛ ʀᴇᴀᴅʏ) │ %s", key)
        return False
    if col is not None:
        saved = False
        last_err = None
        for attempt in range(2):
            try:
                await asyncio.wait_for(
                    col.update_one({"_id": _DOC_ID}, {"$set": {key: value}}, upsert=True),
                    timeout=_DB_TIMEOUT,
                )
                saved = True
                break
            except Exception as e:
                last_err = e
                if attempt == 0:
                    await asyncio.sleep(0.2)
        if not saved:
            logger.warning("⚠️ ᴀᴅᴍɪɴ sᴇᴛᴛɪɴɢ sᴀᴠᴇ ᴇʀʀᴏʀ │ %s │ %s", key, last_err)
            return False
    _STATE[key] = copy.deepcopy(value)
    return True


async def reset_admin_setting(key: str) -> bool:
    if key not in ALL_SETTING_KEYS:
        return False
    col = _get_col()
    if col is None:
        logger.warning("⚠️ ᴀᴅᴍɪɴ sᴇᴛᴛɪɴɢ ʀᴇsᴇᴛ sᴋɪᴘᴘᴇᴅ (ᴅʙ ɴᴏᴛ ʀᴇᴀᴅʏ) │ %s", key)
        return False
    if col is not None:
        ok = False
        last_err = None
        for attempt in range(2):
            try:
                await asyncio.wait_for(
                    col.update_one({"_id": _DOC_ID}, {"$unset": {key: ""}}, upsert=True),
                    timeout=_DB_TIMEOUT,
                )
                ok = True
                break
            except Exception as e:
                last_err = e
                if attempt == 0:
                    await asyncio.sleep(0.2)
        if not ok:
            logger.warning("⚠️ ᴀᴅᴍɪɴ sᴇᴛᴛɪɴɢ ʀᴇsᴇᴛ ᴇʀʀᴏʀ │ %s │ %s", key, last_err)
            return False
    _STATE.pop(key, None)
    return True



async def reset_admin_settings(keys: List[str]) -> bool:
    """Atomically remove a group of valid custom overrides."""
    valid_keys = list(dict.fromkeys(key for key in (keys or []) if key in ALL_SETTING_KEYS))
    if not valid_keys:
        return False
    col = _get_col()
    if col is None:
        logger.warning("⚠️ ᴀᴅᴍɪɴ sᴇᴛᴛɪɴɢ ɢʀᴏᴜᴘ ʀᴇsᴇᴛ sᴋɪᴘᴘᴇᴅ (ᴅʙ ɴᴏᴛ ʀᴇᴀᴅʏ)")
        return False
    last_err = None
    for attempt in range(2):
        try:
            await asyncio.wait_for(
                col.update_one(
                    {"_id": _DOC_ID},
                    {"$unset": {key: "" for key in valid_keys}},
                    upsert=True,
                ),
                timeout=_DB_TIMEOUT,
            )
            for key in valid_keys:
                _STATE.pop(key, None)
            return True
        except Exception as exc:
            last_err = exc
            if attempt == 0:
                await asyncio.sleep(0.2)
    logger.warning("⚠️ ᴀᴅᴍɪɴ sᴇᴛᴛɪɴɢ ɢʀᴏᴜᴘ ʀᴇsᴇᴛ ᴇʀʀᴏʀ │ %s", last_err)
    return False


async def reset_all_admin_settings() -> bool:
    col = _get_col()
    if col is None:
        logger.warning("⚠️ ᴀᴅᴍɪɴ sᴇᴛᴛɪɴɢs ʀᴇsᴇᴛ ᴀʟʟ sᴋɪᴘᴘᴇᴅ (ᴅʙ ɴᴏᴛ ʀᴇᴀᴅʏ)")
        return False
    if col is not None:
        try:
            await asyncio.wait_for(col.delete_one({"_id": _DOC_ID}), timeout=_DB_TIMEOUT)
        except Exception as e:
            logger.warning("⚠️ ᴀᴅᴍɪɴ sᴇᴛᴛɪɴɢs ʀᴇsᴇᴛ ᴀʟʟ ᴇʀʀᴏʀ │ %s", e)
            return False
    _STATE.clear()
    return True


def is_customized(key: str) -> bool:
    return key in _STATE


def customized_count() -> int:
    return sum(1 for k in ALL_SETTING_KEYS if k in _STATE)


def get_raw_setting(key: str, default: Any = None) -> Any:
    if key in _STATE:
        return copy.deepcopy(_STATE[key])
    return copy.deepcopy(default)


def is_valid_url(url: str) -> bool:
    if not url:
        return False
    u = str(url).strip()
    if len(u) > 512:
        return False
    return u.startswith(("https://", "http://", "tg://"))


def parse_buttons_spec(raw_text: str, allow_callbacks: bool = False) -> Tuple[List[List[Dict[str, str]]], List[str]]:
    rows: List[List[Dict[str, str]]] = []
    errors: List[str] = []
    lines = [ln.strip() for ln in (raw_text or "").splitlines() if ln.strip()]
    for line_no, line in enumerate(lines, 1):
        row: List[Dict[str, str]] = []
        parts = [p.strip() for p in line.split("&&") if p.strip()]
        for part in parts:
            if "|" not in part:
                errors.append(f"ʟɪɴᴇ {line_no}: ᴍɪssɪɴɢ '|' sᴇᴘᴀʀᴀᴛᴏʀ")
                continue
            label, target = part.split("|", 1)
            label = label.strip()[:64]
            target = target.strip()
            if not label:
                errors.append(f"ʟɪɴᴇ {line_no}: ᴇᴍᴘᴛʏ ʙᴜᴛᴛᴏɴ ʟᴀʙᴇʟ")
                continue
            if allow_callbacks and target.lower().startswith("cb:"):
                cb_val = target[3:].strip()[:64]
                if not cb_val:
                    errors.append(f"ʟɪɴᴇ {line_no}: ᴇᴍᴘᴛʏ ᴄᴀʟʟʙᴀᴄᴋ")
                    continue
                row.append({"text": label, "cb": cb_val})
            else:
                if target.startswith("@"):
                    target = f"https://t.me/{target[1:]}"
                elif target.startswith("t.me/"):
                    target = f"https://{target}"
                if not is_valid_url(target):
                    errors.append(f"ʟɪɴᴇ {line_no}: ɪɴᴠᴀʟɪᴅ ᴜʀʟ '{target[:40]}'")
                    continue
                row.append({"text": label, "url": target})
        if row:
            rows.append(row)
    return rows, errors


def format_buttons_spec(rows: List[List[Dict[str, str]]]) -> str:
    if not rows:
        return "(ɴᴏɴᴇ / ʜɪᴅᴅᴇɴ)"
    lines: List[str] = []
    for row in rows:
        parts = []
        for item in row:
            txt = item.get("text", "")
            if item.get("cb"):
                parts.append(f"{txt} | cb:{item['cb']}")
            elif item.get("url"):
                parts.append(f"{txt} | {item['url']}")
        if parts:
            lines.append(" && ".join(parts))
    return "\n".join(lines) if lines else "(ɴᴏɴᴇ / ʜɪᴅᴅᴇɴ)"


def build_inline_rows(
    rows: List[List[Dict[str, str]]],
    *,
    bot_username: str = "",
    file_id: str = "",
    file_name: str = "",
) -> List[List[InlineKeyboardButton]]:
    built: List[List[InlineKeyboardButton]] = []
    safe_vars = _SafeFormatDict(
        bot_username=bot_username or "",
        file_id=file_id or "",
        file_name=quote_plus(str(file_name or ""))[:100],
    )
    for row in rows or []:
        btn_row: List[InlineKeyboardButton] = []
        for item in row:
            txt = str(item.get("text", "")).strip()[:64]
            if not txt:
                continue
            if item.get("cb"):
                cb_val = str(item["cb"]).strip()[:64]
                if cb_val:
                    btn_row.append(InlineKeyboardButton(txt, callback_data=cb_val))
            elif item.get("url"):
                try:
                    resolved_url = str(item["url"]).format_map(safe_vars).strip()
                except Exception:
                    resolved_url = str(item["url"]).strip()
                if is_valid_url(resolved_url):
                    btn_row.append(InlineKeyboardButton(txt, url=resolved_url))
        if btn_row:
            built.append(btn_row)
    return built


def _safe_render(template: str, positional: Tuple[Any, ...], named: Dict[str, Any]) -> str:
    if not template:
        return ""
    if "{}" in template and positional:
        try:
            return template.format(*positional)
        except Exception:
            pass
    try:
        return template.format_map(_SafeFormatDict(named))
    except Exception:
        return template


def get_start_text(mention: str, bot_username: str, bot_name: str) -> str:
    tpl = _STATE.get("start_text")
    if tpl is None:
        tpl = script.START_TXT
    return _safe_render(
        tpl,
        (mention, bot_username, bot_name),
        {
            "mention": mention,
            "user": mention,
            "bot_username": bot_username,
            "bot_name": bot_name,
        },
    )


def get_help_text() -> str:
    tpl = _STATE.get("help_text")
    if tpl is None:
        return script.HELP
    return str(tpl)


def get_about_text() -> str:
    tpl = _STATE.get("about_text")
    if tpl is None:
        return script.ABOUT_TXT
    return str(tpl)


def get_fsub_text() -> str:
    tpl = _STATE.get("fsub_text")
    if tpl is None:
        return DEFAULT_FSUB_TEXT
    return str(tpl)


def get_search_header(
    *,
    mention: str,
    query: str,
    total: int,
    page: int,
    total_pages: int,
    filter_line: str,
    mode_line: str,
) -> str:
    tpl = _STATE.get("search_header")
    if tpl is None:
        tpl = DEFAULT_SEARCH_HEADER
    safe_query = html.escape(str(query or ""))
    rendered = _safe_render(
        tpl,
        (mention, safe_query, total, page, total_pages),
        {
            "mention": mention,
            "user": mention,
            "query": safe_query,
            "movie": safe_query,
            "total": total,
            "results": total,
            "page": page,
            "total_pages": total_pages,
            "filter_line": filter_line,
            "mode_line": mode_line,
        },
    )
    if filter_line and "{filter_line}" not in tpl:
        rendered = f"{rendered}{filter_line}"
    if mode_line and "{mode_line}" not in tpl:
        rendered = f"{rendered}{mode_line}"
    return rendered


def get_not_found_text(mention: str, query: str = "") -> str:
    tpl = _STATE.get("not_found_text")
    if tpl is None:
        tpl = DEFAULT_NOT_FOUND_TEXT
    safe_q = html.escape(str(query or ""))
    return _safe_render(
        tpl,
        (mention, safe_q),
        {
            "mention": mention,
            "user": mention,
            "query": safe_q,
            "movie": safe_q,
        },
    )


def get_file_caption(file_name: str, file_size: str, file_caption: Optional[str] = None) -> str:
    tpl = _STATE.get("file_caption")
    if tpl is None:
        tpl = CUSTOM_FILE_CAPTION or script.CUSTOM_FILE_CAPTION
    base_name = "" if file_name is None else str(file_name)
    base_size = "" if file_size is None else str(file_size)
    base_cap = base_name if file_caption is None else str(file_caption)
    if tpl:
        rendered = _safe_render(
            tpl,
            (base_name, base_size, base_cap),
            {
                "file_name": base_name,
                "file_size": base_size,
                "file_caption": base_cap,
            },
        )
    else:
        rendered = base_cap or f"<code>{html.escape(base_name)}</code>"

    footer = _STATE.get("file_footer")
    if footer:
        rendered = f"{rendered}\n\n{footer}"
    return rendered[:1024]


_DURATION_TOKEN_RE = re.compile(
    r"(\d+)\s*(days|day|d|hours|hour|hrs|hr|h|minutes|minute|mins|min|m|seconds|second|secs|sec|s)?",
    re.IGNORECASE,
)

_UNIT_SECONDS = {
    "": 1,
    "s": 1,
    "sec": 1,
    "secs": 1,
    "second": 1,
    "seconds": 1,
    "m": 60,
    "min": 60,
    "mins": 60,
    "minute": 60,
    "minutes": 60,
    "h": 3600,
    "hr": 3600,
    "hrs": 3600,
    "hour": 3600,
    "hours": 3600,
    "d": 86400,
    "day": 86400,
    "days": 86400,
}


def parse_duration_seconds(raw_text: str, max_seconds: int = 30 * 86400) -> Optional[int]:
    txt = str(raw_text or "").strip().lower()
    if not txt:
        return None
    if txt in ("0", "off", "none", "disable", "disabled"):
        return 0
    cleaned = re.sub(r"[\s,]+", "", txt)
    pos = 0
    total = 0
    matched_any = False
    for m in _DURATION_TOKEN_RE.finditer(cleaned):
        if m.start() != pos:
            return None
        val = int(m.group(1))
        unit = (m.group(2) or "").lower()
        mult = _UNIT_SECONDS.get(unit)
        if mult is None:
            return None
        total += val * mult
        pos = m.end()
        matched_any = True
    if not matched_any or pos != len(cleaned):
        return None
    return max(0, min(int(max_seconds), total))


def get_search_delete_seconds() -> int:
    val = _STATE.get("search_delete")
    if val is None:
        return 86400
    try:
        return max(0, min(30 * 86400, int(val)))
    except (TypeError, ValueError):
        return 86400


def get_start_buttons(bot_username: str) -> List[List[InlineKeyboardButton]]:
    rows = _STATE.get("start_buttons")
    if rows is None:
        rows = DEFAULT_START_BUTTONS
    return build_inline_rows(rows, bot_username=bot_username)


def get_file_buttons(file_id: str = "", file_name: str = "") -> List[List[InlineKeyboardButton]]:
    rows = _STATE.get("file_buttons")
    if rows is None:
        rows = DEFAULT_FILE_BUTTONS
    return build_inline_rows(rows, file_id=file_id, file_name=file_name)


def get_search_promo_buttons() -> List[List[InlineKeyboardButton]]:
    rows = _STATE.get("search_promo")
    if rows is None:
        rows = DEFAULT_SEARCH_PROMO
    if not rows:
        return []
    return build_inline_rows(rows)


def get_fsub_buttons_config() -> Dict[str, Any]:
    cfg = copy.deepcopy(DEFAULT_FSUB_BUTTONS_CFG)
    custom = _STATE.get("fsub_buttons")
    if isinstance(custom, dict):
        cfg.update(custom)
    return cfg


def get_auto_delete_seconds() -> int:
    val = _STATE.get("auto_delete")
    if val is None:
        return 300
    try:
        return max(0, min(86400, int(val)))
    except (TypeError, ValueError):
        return 300


def get_max_select_files() -> int:
    value = _STATE.get("max_select_files")
    if value is None:
        return 8
    try:
        return max(1, min(20, int(value)))
    except (TypeError, ValueError):
        return 8


def is_protect_content(pre: str = "file") -> bool:
    if "protect_content" in _STATE:
        return bool(_STATE["protect_content"])
    if pre in ("filep", "checksubp"):
        return True
    return bool(PROTECT_CONTENT)


def get_protect_content_flag() -> bool:
    val = _STATE.get("protect_content")
    if val is None:
        return bool(PROTECT_CONTENT)
    return bool(val)


def get_start_media_config() -> Dict[str, str]:
    cfg = dict(DEFAULT_START_MEDIA)
    custom = _STATE.get("start_media")
    if isinstance(custom, dict):
        cfg.update(custom)
    return cfg


def resolve_start_media() -> Tuple[str, Optional[str]]:
    cfg = get_start_media_config()
    mode = cfg.get("mode", "default")
    if mode == "none":
        return "none", None
    if mode in ("photo", "video", "animation") and cfg.get("media"):
        return mode, str(cfg["media"])
    if PICS:
        return "video", random.choice(PICS)
    return "none", None


def get_filter_top_toggles() -> Dict[str, bool]:
    cfg = dict(DEFAULT_FILTER_TOP_BUTTONS)
    custom = _STATE.get("filter_top_buttons")
    if isinstance(custom, dict):
        for k in DEFAULT_FILTER_TOP_BUTTONS:
            if k in custom:
                cfg[k] = bool(custom[k])
    return cfg


def get_maintenance_config() -> Dict[str, Any]:
    cfg = {
        "enabled": False,
        "text": DEFAULT_MAINTENANCE_TEXT,
    }
    custom = _STATE.get("maintenance")
    if isinstance(custom, dict):
        cfg["enabled"] = bool(custom.get("enabled", False))
        if custom.get("text"):
            cfg["text"] = str(custom["text"])
    return cfg


def is_maintenance_enabled() -> bool:
    return bool(get_maintenance_config().get("enabled", False))


def get_maintenance_text() -> str:
    return str(get_maintenance_config().get("text") or DEFAULT_MAINTENANCE_TEXT)


def get_spell_delete_seconds() -> int:
    val = _STATE.get("spell_delete")
    if val is None:
        return 10
    try:
        return max(0, min(86400, int(val)))
    except Exception:
        return 10


def get_max_query_length() -> int:
    val = _STATE.get("max_query_len")
    if val is None:
        return 50
    try:
        return max(10, min(300, int(val)))
    except Exception:
        return 50


def is_anti_link_enabled() -> bool:
    val = _STATE.get("anti_link")
    if val is None:
        return True
    return bool(val)


def get_result_btn_style() -> str:
    val = str(_STATE.get("result_btn_style") or "single").strip().lower()
    return "double" if val == "double" else "single"


def get_custom_blacklist() -> List[str]:
    val = _STATE.get("blacklist_words")
    if isinstance(val, list):
        return [str(w).strip().lower() for w in val if str(w).strip()]
    return []


def get_effective_blacklist() -> List[str]:
    base = [str(w).strip().lower() for w in getattr(script, "BLACKLIST", []) if str(w).strip()]
    extra = get_custom_blacklist()
    seen = set()
    merged: List[str] = []
    for w in base + extra:
        if w not in seen:
            seen.add(w)
            merged.append(w)
    return merged


def is_group_search_enabled() -> bool:
    val = _STATE.get("group_search")
    if val is None:
        return True
    return bool(val)


def is_spell_google_btn_enabled() -> bool:
    val = _STATE.get("spell_google_btn")
    if val is None:
        return True
    return bool(val)


def get_btn_name_len() -> int:
    val = _STATE.get("btn_name_len")
    if val is None:
        return 55
    try:
        return max(20, min(64, int(val)))
    except Exception:
        return 55


def get_file_btn_icon() -> str:
    val = _STATE.get("file_btn_icon")
    if val is None:
        return "➲"
    return str(val).strip()[:8]


def get_search_cooldown() -> int:
    val = _STATE.get("search_cooldown")
    if val is None:
        return 0
    try:
        return max(0, min(60, int(val)))
    except Exception:
        return 0


def is_auto_delete_notice_enabled() -> bool:
    val = _STATE.get("auto_delete_notice")
    if val is None:
        return True
    return bool(val)


_FACET_SETTING_KEYS = {
    "lang": "facet_lang",
    "audio": "facet_audio",
    "quality": "facet_quality",
    "year": "facet_year",
    "season": "facet_season",
    "episode": "facet_episode",
}


def is_facet_enabled(kind: str) -> bool:
    key = _FACET_SETTING_KEYS.get(str(kind or "").lower())
    return True if key is None else bool(_STATE.get(key, True))


def is_show_file_size() -> bool:
    return bool(_STATE.get("show_file_size", True))


def is_show_page_counter() -> bool:
    return bool(_STATE.get("show_page_counter", True))


def get_auto_delete_notice_text(delay_text: str = "5 Minutes") -> str:
    tpl = _STATE.get("auto_delete_notice_text")
    if tpl is None:
        tpl = DEFAULT_AUTO_DELETE_NOTICE_TEXT
    return _safe_render(
        str(tpl),
        (delay_text,),
        {"delay_text": delay_text, "time": delay_text},
    )


def get_auto_deleted_text(delay_text: str = "") -> str:
    tpl = _STATE.get("auto_deleted_text")
    if tpl is None:
        tpl = DEFAULT_AUTO_DELETED_TEXT
    return _safe_render(
        str(tpl),
        (delay_text,) if delay_text else (),
        {"delay_text": delay_text, "time": delay_text},
    )


def is_web_watch_enabled() -> bool:
    val = _STATE.get("web_watch_enabled")
    return True if val is None else bool(val)


def is_web_download_enabled() -> bool:
    val = _STATE.get("web_download_enabled")
    return True if val is None else bool(val)
