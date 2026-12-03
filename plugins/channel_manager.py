import asyncio
import html
import io
import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple, Union

from pyrogram import Client, enums, filters, types
from pyrogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from database.users_chats_db import db
from info import ADMINS, COMMAND_PREFIXES, LOG_CHANNEL
from Script import script
from utils import (
    get_file_id,
    get_readable_time,
    is_admin_sync,
    is_chat_or_global_admin,
    parse_Inline_buttons_from_text,
    safe_edit_message,
    to_smallcaps,
)

logger = logging.getLogger("MMWChannelMgr")

CH_SEP = "|"
_MSG_LINK_RE = re.compile(r"t\.me/(?:c/(\d+)/|([A-Za-z0-9_]+)/)(\d+)")


def _parse_delay_seconds(raw: str) -> int:
    s = str(raw or "").strip().lower()
    if s.isdigit():
        return int(s)
    m = re.match(r"^(\d+)\s*([smhd])$", s)
    if not m:
        return 0
    val, unit = int(m.group(1)), m.group(2)
    mult = {"s": 1, "m": 60, "h": 3600, "d": 86400}[unit]
    return val * mult


async def resolve_target_channel_and_verify(
    client: Client,
    message: Message,
    explicit_arg: Optional[str] = None,
) -> Tuple[bool, Optional[types.Chat], Optional[Dict[str, Any]]]:
    """
    Resolve target channel from:
    1) Current chat if command is executed directly inside a channel
    2) Explicit channel_id / @username argument if provided
    3) User's connected channel via /connect
    Then verify that caller is Channel Owner, Channel Admin, or Bot ADMINS.
    """
    caller_id = message.from_user.id if message.from_user else 0
    sender_chat_id = message.sender_chat.id if message.sender_chat else 0
    target_chat_id: Optional[Union[int, str]] = None

    if message.chat.type == enums.ChatType.CHANNEL:
        target_chat_id = message.chat.id
    elif explicit_arg and (explicit_arg.startswith("-100") or explicit_arg.startswith("@")):
        target_chat_id = int(explicit_arg) if explicit_arg.lstrip("-").isdigit() else explicit_arg
    elif caller_id:
        conn_id = await db.get_user_connected_channel(caller_id)
        if conn_id:
            target_chat_id = conn_id

    if not target_chat_id:
        await message.reply_text(
            " <b>𝐧𝐨 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐜𝐨𝐧𝐧𝐞𝐜𝐭𝐞𝐝!</b>\n\n"
            "• 𝐮s𝐞 <code>/connect -100xxxxxxxxxx</code> 𝐨𝐫 <code>/connect @channel_username</code> 𝐟𝐢𝐫s𝐭,\n"
            "• 𝐨𝐫 𝐫𝐮𝐧 𝐭𝐡𝐞 𝐜𝐨𝐦𝐦𝐚𝐧𝐝 𝐝𝐢𝐫𝐞𝐜𝐭𝐥𝐲 𝐢𝐧s𝐢𝐝𝐞 𝐲𝐨𝐮𝐫 𝐜𝐡𝐚𝐧𝐧𝐞𝐥!",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
        return False, None, None

    try:
        chat_obj = await client.get_chat(target_chat_id)
    except Exception as e:
        await message.reply_text(
            f" <b>𝐜𝐚𝐧𝐧𝐨𝐭 𝐚𝐜𝐜𝐞ss 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 <code>{html.escape(str(target_chat_id))}</code>:</b>\n"
            f"<i>𝐦𝐚𝐤𝐞 s𝐮𝐫𝐞 𝐢 𝐚𝐦 𝐚𝐝𝐝𝐞𝐝 𝐚s 𝐚𝐧 𝐚𝐝𝐦𝐢𝐧 𝐢𝐧 𝐭𝐡𝐞 𝐜𝐡𝐚𝐧𝐧𝐞𝐥! ({html.escape(str(e))})</i>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
        return False, None, None

    if chat_obj.type != enums.ChatType.CHANNEL:
        await message.reply_text(
            " <b>𝐭𝐚𝐫𝐠𝐞𝐭 𝐜𝐡𝐚𝐭 𝐢s 𝐧𝐨𝐭 𝐚 𝐜𝐡𝐚𝐧𝐧𝐞𝐥!</b> 𝐮s𝐞 <code>/helpdesk</code> 𝐟𝐨𝐫 𝐠𝐫𝐨𝐮𝐩s.",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
        return False, None, None

    authorized = await is_chat_or_global_admin(
        client,
        chat_obj.id,
        user_id=caller_id,
        sender_chat_id=sender_chat_id,
    )
    if not authorized:
        logger.warning(
            " 𝐮𝐧𝐚𝐮𝐭𝐡𝐨𝐫𝐢𝐳𝐞𝐝 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐜𝐦𝐝 › 𝐮s𝐞𝐫=%s 𝐜𝐡𝐚𝐧𝐧𝐞𝐥=%s",
            caller_id,
            chat_obj.id,
        )
        await message.reply_text(
            " <b>𝐚𝐜𝐜𝐞ss 𝐝𝐞𝐧𝐢𝐞𝐝!</b>\n"
            "<i>𝐨𝐧𝐥𝐲 𝐭𝐡𝐞 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐨𝐰𝐧𝐞𝐫, 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐚𝐝𝐦𝐢𝐧s, 𝐨𝐫 𝐛𝐨𝐭 𝐚𝐝𝐦𝐢𝐧s 𝐜𝐚𝐧 𝐦𝐚𝐧𝐚𝐠𝐞 𝐭𝐡𝐢s 𝐜𝐡𝐚𝐧𝐧𝐞𝐥.</i>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
        return False, None, None

    cfg = await db.get_channel_config(chat_obj.id, title=chat_obj.title or "Channel")
    return True, chat_obj, cfg


def _extract_msg_id(arg: str) -> Optional[int]:
    if not arg:
        return None
    cleaned = arg.strip()
    if cleaned.isdigit():
        return int(cleaned)
    m = _MSG_LINK_RE.search(cleaned)
    if m:
        return int(m.group(3))
    return None


def _apply_channel_template(
    raw_text: str,
    cfg: Dict[str, Any],
    existing_markup: Optional[InlineKeyboardMarkup] = None,
) -> Tuple[str, Optional[InlineKeyboardMarkup]]:
    cleaned_body, inline_markup = parse_Inline_buttons_from_text(raw_text or "")
    header = (cfg.get("header_text") or "").strip()
    footer = (cfg.get("footer_text") or "").strip()

    parts = []
    if header:
        parts.append(header)
    if cleaned_body:
        parts.append(cleaned_body)
    if footer:
        parts.append(footer)

    final_text = "\n\n".join(parts).strip()

    rows: List[List[InlineKeyboardButton]] = []
    if inline_markup and inline_markup.inline_keyboard:
        rows.extend(inline_markup.inline_keyboard)
    elif existing_markup and existing_markup.inline_keyboard:
        rows.extend(existing_markup.inline_keyboard)

    btn_label = (cfg.get("button_text") or "").strip()
    btn_url = (cfg.get("button_url") or "").strip()
    if btn_label and btn_url.startswith(("http://", "https://", "tg://")):
        rows.append([InlineKeyboardButton(btn_label, url=btn_url)])

    return final_text, (InlineKeyboardMarkup(rows) if rows else None)


async def build_channel_help_view(
    client: Client,
    user_id: int,
    section: str = "home",
    channel_id: Optional[int] = None,
) -> Tuple[str, InlineKeyboardMarkup]:
    conn_id = channel_id or (await db.get_user_connected_channel(user_id) if user_id else None)
    cfg = await db.get_channel_config(conn_id) if conn_id else {}
    ch_title = html.escape(str(cfg.get("title", "𝐧𝐨 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐜𝐨𝐧𝐧𝐞𝐜𝐭𝐞𝐝")))
    conn_badge = f"<code>{conn_id}</code> ({ch_title})" if conn_id else "<code>𝐧𝐨𝐧𝐞 (𝐮s𝐞 /connect)</code>"

    if section == "posting":
        text = (
            " <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐩𝐨s𝐭𝐢𝐧𝐠, s𝐜𝐡𝐞𝐝𝐮𝐥𝐞, 𝐛𝐚𝐭𝐜𝐡 &amp; 𝐩𝐢𝐧s</b> \n"
            "━━━━━━━━━━━━━━━━━━━━━━\n"
            f" <b>𝐚𝐜𝐭𝐢𝐯𝐞 𝐜𝐡𝐚𝐧𝐧𝐞𝐥:</b> {conn_badge}\n\n"
            "• <code>/cpost &lt;text&gt;</code> — 𝐩𝐮𝐛𝐥𝐢s𝐡 𝐟𝐨𝐫𝐦𝐚𝐭𝐭𝐞𝐝 𝐩𝐨s𝐭 (𝐨𝐫 𝐫𝐞𝐩𝐥𝐲 𝐭𝐨 𝐚𝐧𝐲 𝐦𝐞𝐝𝐢𝐚/𝐦𝐞ss𝐚𝐠𝐞)\n"
            "• <code>/cschedule &lt;10m/1h&gt; &lt;text&gt;</code> — s𝐜𝐡𝐞𝐝𝐮𝐥𝐞 𝐚 𝐭𝐢𝐦𝐞𝐝 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐩𝐨s𝐭\n"
            "• <code>/cedit &lt;msg_id/link&gt; &lt;new_text&gt;</code> — 𝐞𝐝𝐢𝐭 𝐚𝐧 𝐞x𝐢s𝐭𝐢𝐧𝐠 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐩𝐨s𝐭\n"
            "• <code>/cdel &lt;msg_id/link&gt;</code> — 𝐝𝐞𝐥𝐞𝐭𝐞 𝐚 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐩𝐨s𝐭\n"
            "• <code>/ccopy &lt;post_link&gt;</code> — 𝐜𝐥𝐨𝐧𝐞 𝐚𝐧𝐲 𝐩𝐨s𝐭 𝐭𝐨 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 (𝐧𝐨 𝐟𝐨𝐫𝐰𝐚𝐫𝐝 𝐭𝐚𝐠)\n"
            "• <code>/cbatch &lt;start_link&gt; &lt;end_link&gt;</code> — 𝐛𝐚𝐭𝐜𝐡 𝐜𝐥𝐨𝐧𝐞 𝐩𝐨s𝐭s 𝐭𝐨 𝐜𝐡𝐚𝐧𝐧𝐞𝐥\n"
            "• <code>/cpin [msg_id/link] [loud]</code> — 𝐩𝐢𝐧 𝐚 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐦𝐞ss𝐚𝐠𝐞\n"
            "• <code>/cunpin [msg_id/link]</code> │ <code>/cunpinall</code> — 𝐮𝐧𝐩𝐢𝐧 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐦𝐞ss𝐚𝐠𝐞s\n"
            "• <code>/cpoll Question | Opt 1 | Opt 2</code> — 𝐩𝐨s𝐭 𝐢𝐧𝐭𝐞𝐫𝐚𝐜𝐭𝐢𝐯𝐞 𝐩𝐨𝐥𝐥\n\n"
            " <b>𝐢𝐧𝐥𝐢𝐧𝐞 𝐛𝐮𝐭𝐭𝐨𝐧 s𝐲𝐧𝐭𝐚x 𝐢𝐧 /cpost:</b>\n"
            "<code>[ 𝐣𝐨𝐢𝐧 𝐜𝐡𝐚𝐧𝐧𝐞𝐥](buttonurl:https://t.me/mallumovieworldmain1)</code>"
        )
    elif section == "templates":
        text = (
            " <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐚𝐮𝐭𝐨-𝐜𝐚𝐩𝐭𝐢𝐨𝐧, 𝐚𝐮𝐭𝐨-s𝐭𝐫𝐞𝐚𝐦 &amp; 𝐭𝐞𝐦𝐩𝐥𝐚𝐭𝐞s</b> \n"
            "━━━━━━━━━━━━━━━━━━━━━━\n"
            f" <b>𝐚𝐜𝐭𝐢𝐯𝐞 𝐜𝐡𝐚𝐧𝐧𝐞𝐥:</b> {conn_badge}\n"
            f"• <b>𝐚𝐮𝐭𝐨-𝐭𝐚𝐠 𝐧𝐞𝐰 𝐩𝐨s𝐭s:</b> <code>{' 𝐨𝐧' if cfg.get('auto_tag_enabled') else ' 𝐨𝐟𝐟'}</code>\n"
            f"• <b>𝐚𝐮𝐭𝐨-𝐜𝐚𝐩𝐭𝐢𝐨𝐧:</b> <code>{' 𝐨𝐧' if cfg.get('auto_caption_enabled', True) else ' 𝐨𝐟𝐟'}</code>\n"
            f"• <b>𝐚𝐮𝐭𝐨-s𝐭𝐫𝐞𝐚𝐦 (4 𝐩𝐥𝐚𝐲𝐞𝐫s):</b> <code>{' 𝐨𝐧' if cfg.get('auto_stream_enabled') else ' 𝐨𝐟𝐟'}</code>\n"
            f"• <b>𝐚𝐮𝐭𝐨-𝐫𝐞𝐚𝐜𝐭 𝐞𝐦𝐨𝐣𝐢:</b> <code>{html.escape(cfg.get('auto_react_emoji') or '𝐨𝐟𝐟')}</code>\n"
            f"• <b>𝐚𝐮𝐭𝐨-𝐝𝐞𝐥𝐞𝐭𝐞 𝐭𝐢𝐦𝐞𝐫:</b> <code>{cfg.get('auto_delete_seconds', 0)}s</code>\n\n"
            " <b>𝐚𝐮𝐭𝐨 &amp; 𝐭𝐞𝐦𝐩𝐥𝐚𝐭𝐞 𝐜𝐨𝐦𝐦𝐚𝐧𝐝s:</b>\n"
            "• <code>/csetheader &lt;text|off&gt;</code> — s𝐞𝐭 𝐚𝐮𝐭𝐨 𝐡𝐞𝐚𝐝𝐞𝐫\n"
            "• <code>/csetfooter &lt;text|off&gt;</code> — s𝐞𝐭 𝐚𝐮𝐭𝐨 𝐟𝐨𝐨𝐭𝐞𝐫 / s𝐢𝐠𝐧𝐚𝐭𝐮𝐫𝐞\n"
            "• <code>/csetbutton Label | https://url | off</code> — s𝐞𝐭 𝐚𝐮𝐭𝐨 𝐮𝐫𝐥 𝐛𝐮𝐭𝐭𝐨𝐧\n"
            "• <code>/cautotag &lt;on|off&gt;</code> — 𝐚𝐮𝐭𝐨-𝐚𝐩𝐩𝐥𝐲 𝐭𝐞𝐦𝐩𝐥𝐚𝐭𝐞 𝐭𝐨 𝐚𝐥𝐥 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐩𝐨s𝐭s\n"
            "• <code>/cautocaption &lt;template|on|off&gt;</code> — s𝐞𝐭 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐚𝐮𝐭𝐨-𝐜𝐚𝐩𝐭𝐢𝐨𝐧\n"
            "• <code>/cautostream &lt;on|off&gt;</code> — 𝐚𝐮𝐭𝐨-𝐚𝐭𝐭𝐚𝐜𝐡 4-𝐩𝐥𝐚𝐲𝐞𝐫 s𝐭𝐫𝐞𝐚𝐦 𝐛𝐮𝐭𝐭𝐨𝐧s\n"
            "• <code>/cautoreact &lt;emoji|off&gt;</code> — 𝐚𝐮𝐭𝐨-𝐫𝐞𝐚𝐜𝐭 𝐨𝐧 𝐧𝐞𝐰 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐩𝐨s𝐭s\n"
            "• <code>/cautodel &lt;seconds|off&gt;</code> — 𝐚𝐮𝐭𝐨-𝐝𝐞𝐥𝐞𝐭𝐞 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐩𝐨s𝐭s"
        )
    elif section == "branding":
        text = (
            " <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐛𝐫𝐚𝐧𝐝𝐢𝐧𝐠, 𝐢𝐧𝐯𝐢𝐭𝐞s, 𝐚𝐝𝐦𝐢𝐧s &amp; 𝐛𝐚𝐜𝐤𝐮𝐩</b> \n"
            "━━━━━━━━━━━━━━━━━━━━━━\n"
            f" <b>𝐚𝐜𝐭𝐢𝐯𝐞 𝐜𝐡𝐚𝐧𝐧𝐞𝐥:</b> {conn_badge}\n\n"
            "• <code>/ctitle &lt;new_title&gt;</code> — 𝐜𝐡𝐚𝐧𝐠𝐞 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐭𝐢𝐭𝐥𝐞\n"
            "• <code>/cdesc &lt;new_bio&gt;</code> — 𝐜𝐡𝐚𝐧𝐠𝐞 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐝𝐞s𝐜𝐫𝐢𝐩𝐭𝐢𝐨𝐧\n"
            "• <code>/cpic</code> — 𝐫𝐞𝐩𝐥𝐲 𝐭𝐨 𝐚 𝐩𝐡𝐨𝐭𝐨 𝐭𝐨 s𝐞𝐭 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐩𝐢𝐜𝐭𝐮𝐫𝐞\n"
            "• <code>/cdelpic</code> — 𝐫𝐞𝐦𝐨𝐯𝐞 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐩𝐢𝐜𝐭𝐮𝐫𝐞\n"
            "• <code>/cinvite</code> │ <code>/crevoke</code> — 𝐠𝐞𝐧𝐞𝐫𝐚𝐭𝐞 𝐨𝐫 𝐫𝐞𝐯𝐨𝐤𝐞 𝐢𝐧𝐯𝐢𝐭𝐞 𝐥𝐢𝐧𝐤\n"
            "• <code>/cadmins</code> — 𝐥𝐢s𝐭 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐨𝐰𝐧𝐞𝐫 &amp; 𝐚𝐝𝐦𝐢𝐧𝐢s𝐭𝐫𝐚𝐭𝐨𝐫s\n"
            "• <code>/cstats</code> — 𝐯𝐢𝐞𝐰 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 s𝐮𝐛s𝐜𝐫𝐢𝐛𝐞𝐫s &amp; 𝐜𝐨𝐧𝐟𝐢𝐠 s𝐭𝐚𝐭s\n"
            "• <code>/cbackup</code> │ <code>/crestore</code> — 𝐞x𝐩𝐨𝐫𝐭 &amp; 𝐫𝐞s𝐭𝐨𝐫𝐞 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐣s𝐨𝐧\n"
            "• <code>/csettings</code> — 𝐢𝐧𝐭𝐞𝐫𝐚𝐜𝐭𝐢𝐯𝐞 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐟𝐞𝐚𝐭𝐮𝐫𝐞 &amp; 𝐭𝐞𝐦𝐩𝐥𝐚𝐭𝐞 𝐞𝐝𝐢𝐭𝐨𝐫\n"
            "• <code>/creplace</code> │ <code>/cblacklist</code> │ <code>/csignature</code> │ <code>/cclone</code>\n"
            "• <code>/editstudio</code> │ <code>/editpost</code> │ <code>/editbuttons</code> │ <code>/editmedia</code>"
        )
    elif section == "settings":
        def _b(k: str, d: bool = False) -> str:
            return " 𝐨𝐧" if cfg.get(k, d) else " 𝐨𝐟𝐟"

        text = (
            " <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐥𝐢𝐯𝐞 s𝐞𝐭𝐭𝐢𝐧𝐠s &amp; 𝐚𝐮𝐭𝐨𝐦𝐚𝐭𝐢𝐨𝐧</b> \n"
            "━━━━━━━━━━━━━━━━━━━━━━\n"
            f" <b>𝐚𝐜𝐭𝐢𝐯𝐞 𝐜𝐡𝐚𝐧𝐧𝐞𝐥:</b> {conn_badge}\n\n"
            f"•  <b>𝐚𝐮𝐭𝐨-𝐭𝐚𝐠 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐩𝐨s𝐭s:</b> <code>{_b('auto_tag_enabled')}</code>\n"
            f"•  <b>𝐚𝐮𝐭𝐨-𝐜𝐚𝐩𝐭𝐢𝐨𝐧 𝐦𝐞𝐝𝐢𝐚:</b> <code>{_b('auto_caption_enabled', True)}</code>\n"
            f"•  <b>𝐚𝐮𝐭𝐨-s𝐭𝐫𝐞𝐚𝐦 (4 𝐩𝐥𝐚𝐲𝐞𝐫s):</b> <code>{_b('auto_stream_enabled')}</code>\n"
            f"•  <b>𝐩𝐫𝐨𝐭𝐞𝐜𝐭 𝐜𝐨𝐧𝐭𝐞𝐧𝐭 (𝐧𝐨 𝐟𝐨𝐫𝐰𝐚𝐫𝐝):</b> <code>{_b('protect_posts')}</code>\n"
            f"•  <b>s𝐢𝐥𝐞𝐧𝐭 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭 𝐩𝐨s𝐭s:</b> <code>{_b('silent_posts')}</code>\n"
            f"•  <b>𝐝𝐢s𝐚𝐛𝐥𝐞 𝐥𝐢𝐧𝐤 𝐩𝐫𝐞𝐯𝐢𝐞𝐰:</b> <code>{_b('disable_preview', True)}</code>\n\n"
            " <i>𝐭𝐚𝐩 𝐛𝐞𝐥𝐨𝐰 𝐭𝐨 𝐭𝐨𝐠𝐠𝐥𝐞 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 s𝐞𝐭𝐭𝐢𝐧𝐠s 𝐢𝐧s𝐭𝐚𝐧𝐭𝐥𝐲:</i>"
        )
        rows = [
            [
                InlineKeyboardButton(
                    f" 𝐚𝐮𝐭𝐨-𝐭𝐚𝐠: {_b('auto_tag_enabled')}",
                    callback_data=f"chdesk{CH_SEP}toggle{CH_SEP}auto_tag_enabled",
                ),
                InlineKeyboardButton(
                    f" 𝐚𝐮𝐭𝐨-𝐜𝐚𝐩: {_b('auto_caption_enabled', True)}",
                    callback_data=f"chdesk{CH_SEP}toggle{CH_SEP}auto_caption_enabled",
                ),
            ],
            [
                InlineKeyboardButton(
                    f" 𝐚𝐮𝐭𝐨-s𝐭𝐫𝐞𝐚𝐦: {_b('auto_stream_enabled')}",
                    callback_data=f"chdesk{CH_SEP}toggle{CH_SEP}auto_stream_enabled",
                ),
                InlineKeyboardButton(
                    f" 𝐩𝐫𝐨𝐭𝐞𝐜𝐭: {_b('protect_posts')}",
                    callback_data=f"chdesk{CH_SEP}toggle{CH_SEP}protect_posts",
                ),
            ],
            [
                InlineKeyboardButton(
                    f" s𝐢𝐥𝐞𝐧𝐭: {_b('silent_posts')}",
                    callback_data=f"chdesk{CH_SEP}toggle{CH_SEP}silent_posts",
                ),
                InlineKeyboardButton(
                    f" 𝐧𝐨 𝐩𝐫𝐞𝐯𝐢𝐞𝐰: {_b('disable_preview', True)}",
                    callback_data=f"chdesk{CH_SEP}toggle{CH_SEP}disable_preview",
                ),
            ],
            [
                InlineKeyboardButton(" 𝐛𝐚𝐜𝐤", callback_data=f"chdesk{CH_SEP}home"),
                InlineKeyboardButton(" 𝐡𝐨𝐦𝐞", callback_data="nav_home"),
                InlineKeyboardButton(" 𝐜𝐥𝐨s𝐞", callback_data="close_data"),
            ],
        ]
        return text, InlineKeyboardMarkup(rows)
    else:
        text = (
            " <b>𝐦𝐦𝐰 𝐛𝐨𝐭𝐳 𝐩𝐫𝐨 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐦𝐚𝐧𝐚𝐠𝐞𝐫 &amp; 𝐡𝐞𝐥𝐩𝐞𝐫</b> \n"
            "━━━━━━━━━━━━━━━━━━━━━━\n"
            " <b>𝐫𝐞𝐪𝐮𝐢𝐫𝐞𝐦𝐞𝐧𝐭:</b> 𝐚𝐝𝐝 𝐭𝐡𝐞 𝐛𝐨𝐭 𝐚s <b>𝐚𝐝𝐦𝐢𝐧</b> 𝐢𝐧 𝐲𝐨𝐮𝐫 𝐜𝐡𝐚𝐧𝐧𝐞𝐥.\n"
            " <b>𝐚𝐜𝐜𝐞ss:</b> 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐨𝐰𝐧𝐞𝐫 • 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐚𝐝𝐦𝐢𝐧s • 𝐛𝐨𝐭 𝐚𝐝𝐦𝐢𝐧s\n"
            f" <b>𝐜𝐨𝐧𝐧𝐞𝐜𝐭𝐞𝐝 𝐜𝐡𝐚𝐧𝐧𝐞𝐥:</b> {conn_badge}\n\n"
            " <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐦𝐨𝐝𝐮𝐥𝐞s:</b>\n"
            "•  <b>𝐜𝐨𝐧𝐧𝐞𝐜𝐭:</b> <code>/connect &lt;id/@username&gt;</code>, <code>/disconnect</code>, <code>/connections</code>\n"
            "•  <b>𝐩𝐨s𝐭𝐢𝐧𝐠:</b> <code>/cpost</code>, <code>/cschedule</code>, <code>/cedit</code>, <code>/cdel</code>, <code>/cpin</code>, <code>/cunpin</code>, <code>/ccopy</code>, <code>/cbatch</code>\n"
            "•  <b>𝐚𝐮𝐭𝐨 &amp; 𝐭𝐞𝐦𝐩𝐥𝐚𝐭𝐞s:</b> <code>/csetheader</code>, <code>/csetfooter</code>, <code>/csetbutton</code>, <code>/cautotag</code>, <code>/cautocaption</code>, <code>/cautostream</code>, <code>/cautoreact</code>, <code>/cautodel</code>\n"
            "•  <b>𝐛𝐫𝐚𝐧𝐝𝐢𝐧𝐠:</b> <code>/ctitle</code>, <code>/cdesc</code>, <code>/cpic</code>, <code>/cinvite</code>, <code>/cadmins</code>, <code>/cstats</code>, <code>/cbackup</code>\n\n"
            " <b>s𝐞𝐥𝐞𝐜𝐭 𝐚 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐦𝐨𝐝𝐮𝐥𝐞 𝐛𝐞𝐥𝐨𝐰:</b>"
        )

    bottom_row = (
        [
            InlineKeyboardButton(" 𝐠𝐫𝐨𝐮𝐩 𝐡𝐞𝐥𝐩𝐝𝐞s𝐤", callback_data="hdesk|home"),
            InlineKeyboardButton(" 𝐡𝐨𝐦𝐞", callback_data="nav_home"),
            InlineKeyboardButton(" 𝐜𝐥𝐨s𝐞", callback_data="close_data"),
        ]
        if section == "home"
        else [
            InlineKeyboardButton(" 𝐛𝐚𝐜𝐤", callback_data=f"chdesk{CH_SEP}home"),
            InlineKeyboardButton(" 𝐡𝐨𝐦𝐞", callback_data="nav_home"),
            InlineKeyboardButton(" 𝐜𝐥𝐨s𝐞", callback_data="close_data"),
        ]
    )
    nav_buttons = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(" 𝐩𝐨s𝐭𝐢𝐧𝐠 & s𝐜𝐡𝐞𝐝𝐮𝐥𝐞", callback_data=f"chdesk{CH_SEP}posting"),
            InlineKeyboardButton(" 𝐚𝐮𝐭𝐨 & 𝐭𝐞𝐦𝐩𝐥𝐚𝐭𝐞s", callback_data=f"chdesk{CH_SEP}templates"),
        ],
        [
            InlineKeyboardButton(" 𝐛𝐫𝐚𝐧𝐝𝐢𝐧𝐠 & 𝐢𝐧𝐟𝐨", callback_data=f"chdesk{CH_SEP}branding"),
            InlineKeyboardButton(" 𝐥𝐢𝐯𝐞 s𝐞𝐭𝐭𝐢𝐧𝐠s", callback_data=f"chdesk{CH_SEP}settings"),
        ],
        [
            InlineKeyboardButton(" 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐟𝐞𝐚𝐭𝐮𝐫𝐞 𝐞𝐝𝐢𝐭𝐨𝐫", callback_data="cfeat|open"),
            InlineKeyboardButton(" 𝐩𝐨s𝐭 & 𝐛𝐮𝐭𝐭𝐨𝐧 s𝐭𝐮𝐝𝐢𝐨", callback_data="postedit|home"),
        ],
        [
            InlineKeyboardButton(" 𝐚𝐮𝐭𝐨-𝐟𝐨𝐫𝐰𝐚𝐫𝐝", callback_data="autofwd|home"),
            InlineKeyboardButton(" 𝐚𝐮𝐭𝐨-s𝐞𝐭", callback_data="autoset|home"),
        ],
        bottom_row,
    ])
    return text, nav_buttons


@Client.on_message(filters.command(["channelhelp", "chhelp", "cpanel"], prefixes=COMMAND_PREFIXES))
async def channel_help_cmd(client: Client, message: Message):
    """Open the interactive Pro Channel Manager & Helper panel."""
    uid = message.from_user.id if message.from_user else 0
    cid = message.chat.id if message.chat.type == enums.ChatType.CHANNEL else None
    logger.info(" /channelhelp 𝐢𝐧𝐯𝐨𝐤𝐞𝐝 › 𝐮s𝐞𝐫=%s 𝐜𝐡𝐚𝐭=%s", uid, message.chat.id)
    text, markup = await build_channel_help_view(client, uid, "home", channel_id=cid)
    await message.reply_text(
        text,
        reply_markup=markup,
        quote=True,
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_message(filters.command("connect", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def connect_channel_cmd(client: Client, message: Message):
    """Connect a Telegram channel to manage it from PM or group."""
    uid = message.from_user.id if message.from_user else 0
    if not uid:
        return await message.reply_text(" <b>𝐩𝐥𝐞𝐚s𝐞 𝐫𝐮𝐧 <code>/connect</code> 𝐟𝐫𝐨𝐦 𝐲𝐨𝐮𝐫 𝐮s𝐞𝐫 𝐚𝐜𝐜𝐨𝐮𝐧𝐭.</b>", parse_mode=enums.ParseMode.HTML)

    target_arg = message.command[1].strip() if len(message.command) > 1 else None
    if not target_arg and message.forward_from_chat and message.forward_from_chat.type == enums.ChatType.CHANNEL:
        target_arg = str(message.forward_from_chat.id)
    elif not target_arg and message.reply_to_message and message.reply_to_message.forward_from_chat:
        target_arg = str(message.reply_to_message.forward_from_chat.id)

    if not target_arg:
        return await message.reply_text(
            " <b>𝐡𝐨𝐰 𝐭𝐨 𝐜𝐨𝐧𝐧𝐞𝐜𝐭 𝐲𝐨𝐮𝐫 𝐜𝐡𝐚𝐧𝐧𝐞𝐥:</b>\n\n"
            "1⃣ 𝐚𝐝𝐝 𝐦𝐞 𝐚s 𝐚𝐧 <b>𝐚𝐝𝐦𝐢𝐧</b> 𝐢𝐧 𝐲𝐨𝐮𝐫 𝐜𝐡𝐚𝐧𝐧𝐞𝐥.\n"
            "2⃣ s𝐞𝐧𝐝 <code>/connect -100xxxxxxxxxx</code> 𝐨𝐫 <code>/connect @channel_username</code>\n"
            "<i>(𝐨𝐫 𝐟𝐨𝐫𝐰𝐚𝐫𝐝 𝐚 𝐦𝐞ss𝐚𝐠𝐞 𝐟𝐫𝐨𝐦 𝐲𝐨𝐮𝐫 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐚𝐧𝐝 𝐫𝐞𝐩𝐥𝐲 𝐰𝐢𝐭𝐡 <code>/connect</code>)</i>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    ok, chat_obj, cfg = await resolve_target_channel_and_verify(client, message, explicit_arg=target_arg)
    if not ok or not chat_obj:
        return

    await db.connect_user_channel(uid, chat_obj.id, title=chat_obj.title or "Channel")
    members_cnt = 0
    try:
        members_cnt = await client.get_chat_members_count(chat_obj.id)
    except Exception:
        pass

    if LOG_CHANNEL:
        try:
            await client.send_message(
                LOG_CHANNEL,
                script.LOG_TEXT_C.format(
                    html.escape(chat_obj.title or "Channel"),
                    chat_obj.id,
                    members_cnt,
                    message.from_user.mention,
                ),
            )
        except Exception:
            pass

    text, markup = await build_channel_help_view(client, uid, "home", channel_id=chat_obj.id)
    await message.reply_text(
        f" <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐜𝐨𝐧𝐧𝐞𝐜𝐭𝐞𝐝 s𝐮𝐜𝐜𝐞ss𝐟𝐮𝐥𝐥𝐲!</b> \n"
        f"• <b>𝐭𝐢𝐭𝐥𝐞:</b> <b>{html.escape(chat_obj.title or 'Channel')}</b>\n"
        f"• <b>𝐢𝐝:</b> <code>{chat_obj.id}</code> │ <b>s𝐮𝐛s𝐜𝐫𝐢𝐛𝐞𝐫s:</b> <code>{members_cnt:,}</code>\n\n"
        + text,
        reply_markup=markup,
        quote=True,
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_message(filters.command("disconnect", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def disconnect_channel_cmd(client: Client, message: Message):
    """Disconnect the currently connected channel."""
    uid = message.from_user.id if message.from_user else 0
    conn = await db.get_user_connected_channel(uid)
    if not conn:
        return await message.reply_text("ℹ <b>𝐲𝐨𝐮 𝐝𝐨 𝐧𝐨𝐭 𝐡𝐚𝐯𝐞 𝐚𝐧 𝐚𝐜𝐭𝐢𝐯𝐞 𝐜𝐨𝐧𝐧𝐞𝐜𝐭𝐞𝐝 𝐜𝐡𝐚𝐧𝐧𝐞𝐥.</b>", quote=True, parse_mode=enums.ParseMode.HTML)
    await db.disconnect_user_channel(uid)
    await message.reply_text(
        f" <b>𝐝𝐢s𝐜𝐨𝐧𝐧𝐞𝐜𝐭𝐞𝐝 𝐟𝐫𝐨𝐦 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 <code>{conn}</code>!</b>",
        quote=True,
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_message(filters.command(["connections", "mychannels"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def list_connections_cmd(client: Client, message: Message):
    """View active and previously connected channels."""
    uid = message.from_user.id if message.from_user else 0
    active_cid = await db.get_user_connected_channel(uid)
    ch_list = await db.get_user_channels(uid)

    if not active_cid and not ch_list:
        return await message.reply_text(
            "ℹ <b>𝐧𝐨 𝐜𝐨𝐧𝐧𝐞𝐜𝐭𝐞𝐝 𝐜𝐡𝐚𝐧𝐧𝐞𝐥s 𝐟𝐨𝐮𝐧𝐝.</b>\n"
            "𝐮s𝐞 <code>/connect -100xxxxxxxxxx</code> 𝐭𝐨 𝐜𝐨𝐧𝐧𝐞𝐜𝐭 𝐲𝐨𝐮𝐫 𝐜𝐡𝐚𝐧𝐧𝐞𝐥!",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    lines = [" <b>𝐲𝐨𝐮𝐫 𝐜𝐨𝐧𝐧𝐞𝐜𝐭𝐞𝐝 𝐜𝐡𝐚𝐧𝐧𝐞𝐥s</b> \n━━━━━━━━━━━━━━━━━━━━━━"]
    for ch in ch_list:
        cid = ch.get("chat_id")
        title = html.escape(str(ch.get("title", "Channel")))
        mark = " <b>[𝐚𝐜𝐭𝐢𝐯𝐞]</b>" if cid == active_cid else ""
        lines.append(f"• {mark} <b>{title}</b> — <code>{cid}</code>")

    await message.reply_text("\n".join(lines), quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("cpost", prefixes=COMMAND_PREFIXES))
async def channel_post_cmd(client: Client, message: Message):
    """Publish a formatted post or media message to the connected/current channel."""
    ok, chat_obj, cfg = await resolve_target_channel_and_verify(client, message)
    if not ok or not chat_obj or not cfg:
        return

    raw_text = message.text.split(None, 1)[1].strip() if message.text and len(message.text.split(None, 1)) > 1 else ""
    reply = message.reply_to_message

    if not raw_text and not reply:
        return await message.reply_text(
            " <b>𝐮s𝐚𝐠𝐞:</b>\n"
            "• <code>/cpost Hello subscribers! [ Join](buttonurl:https://t.me/...)</code>\n"
            "• 𝐨𝐫 𝐫𝐞𝐩𝐥𝐲 𝐭𝐨 𝐚𝐧𝐲 𝐩𝐡𝐨𝐭𝐨/𝐯𝐢𝐝𝐞𝐨/𝐦𝐞ss𝐚𝐠𝐞 𝐰𝐢𝐭𝐡 <code>/cpost [custom caption]</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    base_text = raw_text or (reply.text or reply.caption or "" if reply else "")
    final_text, markup = _apply_channel_template(base_text, cfg)
    protect = bool(cfg.get("protect_posts", False))
    silent = bool(cfg.get("silent_posts", False))
    no_preview = bool(cfg.get("disable_preview", True))

    try:
        if reply and reply.media:
            sent = await reply.copy(
                chat_id=chat_obj.id,
                caption=final_text[:1024] if final_text else None,
                reply_markup=markup,
                parse_mode=enums.ParseMode.HTML,
                protect_content=protect,
                disable_notification=silent,
            )
        else:
            sent = await client.send_message(
                chat_id=chat_obj.id,
                text=final_text or "",
                reply_markup=markup,
                parse_mode=enums.ParseMode.HTML,
                disable_web_page_preview=no_preview,
                protect_content=protect,
                disable_notification=silent,
            )
        logger.info(" /cpost 𝐩𝐮𝐛𝐥𝐢s𝐡𝐞𝐝 › 𝐜𝐡𝐚𝐧𝐧𝐞𝐥=%s 𝐦s𝐠_𝐢𝐝=%s", chat_obj.id, sent.id)
        if message.chat.id != chat_obj.id:
            await message.reply_text(
                f" <b>𝐩𝐨s𝐭 𝐩𝐮𝐛𝐥𝐢s𝐡𝐞𝐝 𝐭𝐨 {html.escape(chat_obj.title or 'Channel')}!</b> \n"
                f"• <b>𝐦𝐞ss𝐚𝐠𝐞 𝐢𝐝:</b> <code>{sent.id}</code>",
                quote=True,
                parse_mode=enums.ParseMode.HTML,
            )
        else:
            try:
                await message.delete()
            except Exception:
                pass
    except Exception as e:
        logger.error(" /cpost 𝐟𝐚𝐢𝐥𝐞𝐝 › 𝐜𝐡𝐚𝐧𝐧𝐞𝐥=%s 𝐞𝐫𝐫=%s", chat_obj.id, e)
        await message.reply_text(f" <b>𝐩𝐨s𝐭 𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("cschedule", prefixes=COMMAND_PREFIXES))
async def channel_schedule_post_cmd(client: Client, message: Message):
    """Schedule a delayed post or media message to the connected/current channel."""
    ok, chat_obj, cfg = await resolve_target_channel_and_verify(client, message)
    if not ok or not chat_obj or not cfg:
        return

    parts = message.text.split(None, 2) if message.text else []
    reply = message.reply_to_message
    if len(parts) < 2:
        return await message.reply_text(
            "⏱ <b>s𝐜𝐡𝐞𝐝𝐮𝐥𝐞 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐩𝐨s𝐭:</b>\n"
            "• <code>/cschedule 10m Hello Channel!</code>\n"
            "• 𝐨𝐫 𝐫𝐞𝐩𝐥𝐲 𝐭𝐨 𝐚𝐧𝐲 𝐦𝐞𝐝𝐢𝐚 𝐰𝐢𝐭𝐡 <code>/cschedule 30m [custom caption]</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    delay_s = _parse_delay_seconds(parts[1])
    if delay_s <= 0 or delay_s > 7 * 86400:
        return await message.reply_text(
            " <b>𝐢𝐧𝐯𝐚𝐥𝐢𝐝 𝐝𝐞𝐥𝐚𝐲!</b> 𝐮s𝐞 <code>30s</code>, <code>10m</code>, <code>2h</code>, 𝐨𝐫 <code>1d</code> (𝐦𝐚x 7 𝐝𝐚𝐲s).",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    raw_text = parts[2].strip() if len(parts) > 2 else ""
    if not raw_text and not reply:
        return await message.reply_text(" <b>𝐩𝐫𝐨𝐯𝐢𝐝𝐞 𝐩𝐨s𝐭 𝐭𝐞x𝐭 𝐨𝐫 𝐫𝐞𝐩𝐥𝐲 𝐭𝐨 𝐚 𝐦𝐞ss𝐚𝐠𝐞!</b>", quote=True, parse_mode=enums.ParseMode.HTML)

    base_text = raw_text or (reply.text or reply.caption or "" if reply else "")
    final_text, markup = _apply_channel_template(base_text, cfg)
    protect = bool(cfg.get("protect_posts", False))
    silent = bool(cfg.get("silent_posts", False))
    no_preview = bool(cfg.get("disable_preview", True))

    await message.reply_text(
        f"⏱ <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐩𝐨s𝐭 s𝐜𝐡𝐞𝐝𝐮𝐥𝐞𝐝!</b> \n"
        f"•  <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥:</b> {html.escape(chat_obj.title or 'Channel')} (<code>{chat_obj.id}</code>)\n"
        f"• ⏳ <b>𝐩𝐮𝐛𝐥𝐢s𝐡𝐢𝐧𝐠 𝐢𝐧:</b> <code>{get_readable_time(delay_s)}</code>",
        quote=True,
        parse_mode=enums.ParseMode.HTML,
    )

    async def _delayed_publish():
        await asyncio.sleep(delay_s)
        try:
            if reply and reply.media:
                await reply.copy(
                    chat_id=chat_obj.id,
                    caption=final_text[:1024] if final_text else None,
                    reply_markup=markup,
                    parse_mode=enums.ParseMode.HTML,
                    protect_content=protect,
                    disable_notification=silent,
                )
            else:
                await client.send_message(
                    chat_id=chat_obj.id,
                    text=final_text or "",
                    reply_markup=markup,
                    parse_mode=enums.ParseMode.HTML,
                    disable_web_page_preview=no_preview,
                    protect_content=protect,
                    disable_notification=silent,
                )
            logger.info("⏰ s𝐜𝐡𝐞𝐝𝐮𝐥𝐞𝐝 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐩𝐨s𝐭 𝐩𝐮𝐛𝐥𝐢s𝐡𝐞𝐝 › 𝐜𝐡𝐚𝐧𝐧𝐞𝐥=%s", chat_obj.id)
        except Exception as e:
            logger.error(" s𝐜𝐡𝐞𝐝𝐮𝐥𝐞𝐝 𝐩𝐨s𝐭 𝐟𝐚𝐢𝐥𝐞𝐝 › 𝐜𝐡𝐚𝐧𝐧𝐞𝐥=%s 𝐞𝐫𝐫=%s", chat_obj.id, e)

    asyncio.create_task(_delayed_publish())


@Client.on_message(filters.command("cedit", prefixes=COMMAND_PREFIXES))
async def channel_edit_cmd(client: Client, message: Message):
    """Edit an existing message or caption in the channel."""
    ok, chat_obj, cfg = await resolve_target_channel_and_verify(client, message)
    if not ok or not chat_obj or not cfg:
        return

    msg_id: Optional[int] = None
    new_text = ""

    if message.reply_to_message and message.chat.id == chat_obj.id:
        msg_id = message.reply_to_message.id
        new_text = message.text.split(None, 1)[1].strip() if len(message.text.split(None, 1)) > 1 else ""
    elif len(message.command) >= 3:
        msg_id = _extract_msg_id(message.command[1])
        new_text = message.text.split(None, 2)[2].strip()

    if not msg_id or not new_text:
        return await message.reply_text(
            " <b>𝐮s𝐚𝐠𝐞:</b> <code>/cedit &lt;msg_id_or_link&gt; &lt;new_text&gt;</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    final_text, markup = _apply_channel_template(new_text, cfg)
    try:
        target_msg = await client.get_messages(chat_obj.id, msg_id)
        await safe_edit_message(target_msg, final_text, reply_markup=markup, parse_mode=enums.ParseMode.HTML)
        logger.info(" /cedit s𝐮𝐜𝐜𝐞ss › 𝐜𝐡𝐚𝐧𝐧𝐞𝐥=%s 𝐦s𝐠_𝐢𝐝=%s", chat_obj.id, msg_id)
        await message.reply_text(
            f" <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐩𝐨s𝐭 <code>{msg_id}</code> 𝐮𝐩𝐝𝐚𝐭𝐞𝐝!</b> ",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
    except Exception as e:
        await message.reply_text(f" <b>𝐞𝐝𝐢𝐭 𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("cdel", prefixes=COMMAND_PREFIXES))
async def channel_del_cmd(client: Client, message: Message):
    """Delete a post in the channel."""
    ok, chat_obj, _ = await resolve_target_channel_and_verify(client, message)
    if not ok or not chat_obj:
        return

    msg_id = (
        message.reply_to_message.id
        if (message.reply_to_message and message.chat.id == chat_obj.id)
        else (_extract_msg_id(message.command[1]) if len(message.command) > 1 else None)
    )
    if not msg_id:
        return await message.reply_text(" <b>𝐮s𝐚𝐠𝐞:</b> <code>/cdel &lt;msg_id_or_link&gt;</code>", quote=True, parse_mode=enums.ParseMode.HTML)

    try:
        await client.delete_messages(chat_obj.id, [msg_id])
        logger.info(" /cdel s𝐮𝐜𝐜𝐞ss › 𝐜𝐡𝐚𝐧𝐧𝐞𝐥=%s 𝐦s𝐠_𝐢𝐝=%s", chat_obj.id, msg_id)
        await message.reply_text(f" <b>𝐝𝐞𝐥𝐞𝐭𝐞𝐝 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐩𝐨s𝐭 <code>{msg_id}</code>!</b>", quote=True, parse_mode=enums.ParseMode.HTML)
    except Exception as e:
        await message.reply_text(f" <b>𝐝𝐞𝐥𝐞𝐭𝐞 𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command(["cpin", "cunpin", "cunpinall"], prefixes=COMMAND_PREFIXES))
async def channel_pin_cmds(client: Client, message: Message):
    """Pin or unpin messages in the channel."""
    ok, chat_obj, _ = await resolve_target_channel_and_verify(client, message)
    if not ok or not chat_obj:
        return

    cmd = message.command[0].lower()
    if cmd == "cunpinall":
        try:
            await client.unpin_all_chat_messages(chat_obj.id)
            logger.info(" /cunpinall › 𝐜𝐡𝐚𝐧𝐧𝐞𝐥=%s", chat_obj.id)
            return await message.reply_text(
                f" <b>𝐮𝐧𝐩𝐢𝐧𝐧𝐞𝐝 𝐚𝐥𝐥 𝐦𝐞ss𝐚𝐠𝐞s 𝐢𝐧 {html.escape(chat_obj.title or 'Channel')}!</b>",
                quote=True,
                parse_mode=enums.ParseMode.HTML,
            )
        except Exception as e:
            return await message.reply_text(f" <b>𝐞𝐫𝐫𝐨𝐫:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)

    msg_id = (
        message.reply_to_message.id
        if (message.reply_to_message and message.chat.id == chat_obj.id)
        else (_extract_msg_id(message.command[1]) if len(message.command) > 1 else None)
    )
    if not msg_id:
        return await message.reply_text(f" <b>𝐮s𝐚𝐠𝐞:</b> <code>/{cmd} &lt;msg_id_or_link&gt;</code>", quote=True, parse_mode=enums.ParseMode.HTML)

    try:
        if cmd == "cpin":
            loud = "loud" in message.text.lower()
            await client.pin_chat_message(chat_obj.id, msg_id, disable_notification=not loud)
            await message.reply_text(f" <b>𝐩𝐢𝐧𝐧𝐞𝐝 𝐦𝐞ss𝐚𝐠𝐞 <code>{msg_id}</code> 𝐢𝐧 {html.escape(chat_obj.title or 'Channel')}!</b>", quote=True, parse_mode=enums.ParseMode.HTML)
        else:
            await client.unpin_chat_message(chat_obj.id, msg_id)
            await message.reply_text(f" <b>𝐮𝐧𝐩𝐢𝐧𝐧𝐞𝐝 𝐦𝐞ss𝐚𝐠𝐞 <code>{msg_id}</code>!</b>", quote=True, parse_mode=enums.ParseMode.HTML)
    except Exception as e:
        await message.reply_text(f" <b>𝐞𝐫𝐫𝐨𝐫:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command(["ctitle", "cdesc", "cpic", "cdelpic"], prefixes=COMMAND_PREFIXES))
async def channel_branding_cmds(client: Client, message: Message):
    """Update channel title, description/bio, or photo."""
    ok, chat_obj, _ = await resolve_target_channel_and_verify(client, message)
    if not ok or not chat_obj:
        return

    cmd = message.command[0].lower()
    try:
        if cmd == "ctitle":
            if len(message.command) < 2:
                return await message.reply_text(" <b>𝐮s𝐚𝐠𝐞:</b> <code>/ctitle &lt;new_title&gt;</code>", quote=True, parse_mode=enums.ParseMode.HTML)
            new_title = message.text.split(None, 1)[1].strip()[:128]
            await client.set_chat_title(chat_obj.id, new_title)
            await db.update_channel_config(chat_obj.id, {"title": new_title}, title=new_title)
            await message.reply_text(f" <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐭𝐢𝐭𝐥𝐞 𝐮𝐩𝐝𝐚𝐭𝐞𝐝 𝐭𝐨:</b> <code>{html.escape(new_title)}</code>", quote=True, parse_mode=enums.ParseMode.HTML)

        elif cmd == "cdesc":
            if len(message.command) < 2:
                return await message.reply_text(" <b>𝐮s𝐚𝐠𝐞:</b> <code>/cdesc &lt;new_description&gt;</code>", quote=True, parse_mode=enums.ParseMode.HTML)
            new_desc = message.text.split(None, 1)[1].strip()[:255]
            await client.set_chat_description(chat_obj.id, new_desc)
            await message.reply_text(" <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐝𝐞s𝐜𝐫𝐢𝐩𝐭𝐢𝐨𝐧 𝐮𝐩𝐝𝐚𝐭𝐞𝐝!</b>", quote=True, parse_mode=enums.ParseMode.HTML)

        elif cmd == "cpic":
            if not message.reply_to_message or not message.reply_to_message.photo:
                return await message.reply_text(" <b>𝐫𝐞𝐩𝐥𝐲 𝐭𝐨 𝐚 𝐩𝐡𝐨𝐭𝐨 𝐰𝐢𝐭𝐡 <code>/cpic</code>!</b>", quote=True, parse_mode=enums.ParseMode.HTML)
            photo_path = await client.download_media(message.reply_to_message.photo.file_id)
            await client.set_chat_photo(chat_obj.id, photo=photo_path)
            await message.reply_text(" <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐩𝐡𝐨𝐭𝐨 𝐮𝐩𝐝𝐚𝐭𝐞𝐝 s𝐮𝐜𝐜𝐞ss𝐟𝐮𝐥𝐥𝐲!</b>", quote=True, parse_mode=enums.ParseMode.HTML)

        elif cmd == "cdelpic":
            await client.delete_chat_photo(chat_obj.id)
            await message.reply_text(" <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐩𝐡𝐨𝐭𝐨 𝐫𝐞𝐦𝐨𝐯𝐞𝐝!</b>", quote=True, parse_mode=enums.ParseMode.HTML)
    except Exception as e:
        await message.reply_text(f" <b>𝐞𝐫𝐫𝐨𝐫:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command(["cinvite", "crevoke"], prefixes=COMMAND_PREFIXES))
async def channel_invite_cmds(client: Client, message: Message):
    """Export or revoke channel invite links."""
    ok, chat_obj, _ = await resolve_target_channel_and_verify(client, message)
    if not ok or not chat_obj:
        return

    cmd = message.command[0].lower()
    try:
        if cmd == "cinvite":
            link = await client.create_chat_invite_link(chat_obj.id)
            await message.reply_text(
                f" <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐢𝐧𝐯𝐢𝐭𝐞 𝐥𝐢𝐧𝐤 ({html.escape(chat_obj.title or 'Channel')}):</b>\n"
                f"<code>{link.invite_link}</code>",
                quote=True,
                parse_mode=enums.ParseMode.HTML,
            )
        else:
            curr = await client.export_chat_invite_link(chat_obj.id)
            await message.reply_text(
                f" <b>𝐩𝐫𝐢𝐦𝐚𝐫𝐲 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐢𝐧𝐯𝐢𝐭𝐞 𝐥𝐢𝐧𝐤 𝐫𝐞𝐠𝐞𝐧𝐞𝐫𝐚𝐭𝐞𝐝:</b>\n<code>{curr}</code>",
                quote=True,
                parse_mode=enums.ParseMode.HTML,
            )
    except Exception as e:
        await message.reply_text(f" <b>𝐞𝐫𝐫𝐨𝐫:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command(["cadmins", "cstats", "cbackup", "cexport"], prefixes=COMMAND_PREFIXES))
async def channel_info_cmds(client: Client, message: Message):
    """List channel administrators, view channel statistics, or export JSON backup."""
    ok, chat_obj, cfg = await resolve_target_channel_and_verify(client, message)
    if not ok or not chat_obj or not cfg:
        return

    cmd = message.command[0].lower()
    if cmd == "cadmins":
        lines = [f" <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐚𝐝𝐦𝐢𝐧𝐢s𝐭𝐫𝐚𝐭𝐨𝐫s — {html.escape(chat_obj.title or 'Channel')}</b> \n━━━━━━━━━━━━━━━━━━━━━━"]
        try:
            async for m in client.get_chat_members(chat_obj.id, filter=enums.ChatMembersFilter.ADMINISTRATORS):
                if m.user:
                    role = " 𝐨𝐰𝐧𝐞𝐫" if m.status == enums.ChatMemberStatus.OWNER else " 𝐚𝐝𝐦𝐢𝐧"
                    bot_tag = " " if m.user.is_bot else ""
                    lines.append(f"• {role}: {m.user.mention}{bot_tag} (<code>{m.user.id}</code>)")
        except Exception as e:
            lines.append(f" <code>{html.escape(str(e))}</code>")
        return await message.reply_text("\n".join(lines), quote=True, parse_mode=enums.ParseMode.HTML)

    if cmd in ("cbackup", "cexport"):
        payload = json.dumps(cfg, indent=2, default=str)
        bio = io.BytesIO(payload.encode("utf-8"))
        bio.name = f"channel_backup_{chat_obj.id}.json"
        logger.info(" /cbackup 𝐞x𝐩𝐨𝐫𝐭𝐞𝐝 › 𝐜𝐡𝐚𝐧𝐧𝐞𝐥=%s", chat_obj.id)
        return await message.reply_document(
            document=bio,
            caption=f" <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐜𝐨𝐧𝐟𝐢𝐠 𝐛𝐚𝐜𝐤𝐮𝐩 — {html.escape(chat_obj.title or 'Channel')} (<code>{chat_obj.id}</code>)</b>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    subs = 0
    try:
        subs = await client.get_chat_members_count(chat_obj.id)
    except Exception:
        pass
    uname = f"@{chat_obj.username}" if chat_obj.username else "<code>𝐩𝐫𝐢𝐯𝐚𝐭𝐞</code>"
    await message.reply_text(
        f" <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 s𝐭𝐚𝐭𝐢s𝐭𝐢𝐜s &amp; 𝐜𝐨𝐧𝐟𝐢𝐠</b> \n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"• <b>𝐭𝐢𝐭𝐥𝐞:</b> <b>{html.escape(chat_obj.title or 'Channel')}</b>\n"
        f"• <b>𝐢𝐝:</b> <code>{chat_obj.id}</code>\n"
        f"• <b>𝐮s𝐞𝐫𝐧𝐚𝐦𝐞:</b> {uname}\n"
        f"• <b>s𝐮𝐛s𝐜𝐫𝐢𝐛𝐞𝐫s:</b> <code>{subs:,}</code>\n"
        f"• <b>𝐚𝐮𝐭𝐨-𝐭𝐚𝐠:</b> <code>{' 𝐨𝐧' if cfg.get('auto_tag_enabled') else ' 𝐨𝐟𝐟'}</code>\n"
        f"• <b>𝐚𝐮𝐭𝐨-𝐜𝐚𝐩𝐭𝐢𝐨𝐧:</b> <code>{' 𝐨𝐧' if cfg.get('auto_caption_enabled', True) else ' 𝐨𝐟𝐟'}</code>\n"
        f"• <b>𝐚𝐮𝐭𝐨-s𝐭𝐫𝐞𝐚𝐦 (4 𝐩𝐥𝐚𝐲𝐞𝐫s):</b> <code>{' 𝐨𝐧' if cfg.get('auto_stream_enabled') else ' 𝐨𝐟𝐟'}</code>\n"
        f"• <b>𝐩𝐫𝐨𝐭𝐞𝐜𝐭 𝐩𝐨s𝐭s:</b> <code>{' 𝐨𝐧' if cfg.get('protect_posts') else ' 𝐨𝐟𝐟'}</code>",
        quote=True,
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_message(
    filters.command(
        ["csetheader", "csetfooter", "csetbutton", "cautotag", "cautocaption", "cautostream", "cautoreact", "cautodel"],
        prefixes=COMMAND_PREFIXES,
    )
)
async def channel_template_cmds(client: Client, message: Message):
    """Configure automatic channel post header, footer, URL button, auto-tag, auto-caption, auto-stream, auto-react, and auto-delete."""
    ok, chat_obj, cfg = await resolve_target_channel_and_verify(client, message)
    if not ok or not chat_obj or not cfg:
        return

    cmd = message.command[0].lower()
    arg = message.text.split(None, 1)[1].strip() if message.text and len(message.text.split(None, 1)) > 1 else ""

    if cmd == "csetheader":
        if not arg:
            return await message.reply_text(" <b>𝐮s𝐚𝐠𝐞:</b> <code>/csetheader &lt;text|off&gt;</code>", quote=True, parse_mode=enums.ParseMode.HTML)
        val = "" if arg.lower() in ("off", "none", "clear", "reset") else arg
        await db.update_channel_config(chat_obj.id, {"header_text": val}, title=chat_obj.title or "")
        return await message.reply_text(
            f" <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐡𝐞𝐚𝐝𝐞𝐫 {'𝐜𝐥𝐞𝐚𝐫𝐞𝐝' if not val else '𝐮𝐩𝐝𝐚𝐭𝐞𝐝'}!</b>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    if cmd == "csetfooter":
        if not arg:
            return await message.reply_text(" <b>𝐮s𝐚𝐠𝐞:</b> <code>/csetfooter &lt;text|off&gt;</code>", quote=True, parse_mode=enums.ParseMode.HTML)
        val = "" if arg.lower() in ("off", "none", "clear", "reset") else arg
        await db.update_channel_config(chat_obj.id, {"footer_text": val}, title=chat_obj.title or "")
        return await message.reply_text(
            f" <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐟𝐨𝐨𝐭𝐞𝐫 {'𝐜𝐥𝐞𝐚𝐫𝐞𝐝' if not val else '𝐮𝐩𝐝𝐚𝐭𝐞𝐝'}!</b>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    if cmd == "csetbutton":
        if not arg:
            return await message.reply_text(
                " <b>𝐮s𝐚𝐠𝐞:</b> <code>/csetbutton  Join Channel | https://t.me/mallumovieworldmain1</code>\n"
                "<i>(𝐨𝐫 <code>/csetbutton off</code> 𝐭𝐨 𝐫𝐞𝐦𝐨𝐯𝐞)</i>",
                quote=True,
                parse_mode=enums.ParseMode.HTML,
            )
        if arg.lower() in ("off", "none", "clear", "reset"):
            await db.update_channel_config(chat_obj.id, {"button_text": "", "button_url": ""}, title=chat_obj.title or "")
            return await message.reply_text(" <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐝𝐞𝐟𝐚𝐮𝐥𝐭 𝐛𝐮𝐭𝐭𝐨𝐧 𝐫𝐞𝐦𝐨𝐯𝐞𝐝!</b>", quote=True, parse_mode=enums.ParseMode.HTML)
        if "|" not in arg:
            return await message.reply_text(" <b>s𝐞𝐩𝐚𝐫𝐚𝐭𝐞 𝐥𝐚𝐛𝐞𝐥 𝐚𝐧𝐝 𝐮𝐫𝐥 𝐰𝐢𝐭𝐡 <code>|</code>:</b>\n<code>/csetbutton Label | https://...</code>", quote=True, parse_mode=enums.ParseMode.HTML)
        lbl, url = [x.strip() for x in arg.split("|", 1)]
        await db.update_channel_config(chat_obj.id, {"button_text": lbl, "button_url": url}, title=chat_obj.title or "")
        return await message.reply_text(
            f" <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐛𝐮𝐭𝐭𝐨𝐧 s𝐚𝐯𝐞𝐝:</b> <code>{html.escape(lbl)}</code>  <code>{html.escape(url)}</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    if cmd == "cautotag":
        new_state = not bool(cfg.get("auto_tag_enabled", False)) if not arg else (arg.lower() in ("on", "true", "1", "yes", "enable"))
        await db.update_channel_config(chat_obj.id, {"auto_tag_enabled": new_state}, title=chat_obj.title or "")
        return await message.reply_text(
            f" <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐚𝐮𝐭𝐨-𝐭𝐚𝐠:</b> <code>{' 𝐞𝐧𝐚𝐛𝐥𝐞𝐝' if new_state else ' 𝐝𝐢s𝐚𝐛𝐥𝐞𝐝'}</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    if cmd == "cautocaption":
        if not arg:
            new_state = not bool(cfg.get("auto_caption_enabled", True))
            await db.update_channel_config(chat_obj.id, {"auto_caption_enabled": new_state}, title=chat_obj.title or "")
            return await message.reply_text(
                f" <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐚𝐮𝐭𝐨-𝐜𝐚𝐩𝐭𝐢𝐨𝐧:</b> <code>{' 𝐞𝐧𝐚𝐛𝐥𝐞𝐝' if new_state else ' 𝐝𝐢s𝐚𝐛𝐥𝐞𝐝'}</code>\n"
                f" <i>𝐮s𝐞 <code>/cautocaption &lt;template&gt;</code> 𝐭𝐨 s𝐞𝐭 𝐚 𝐜𝐮s𝐭𝐨𝐦 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐜𝐚𝐩𝐭𝐢𝐨𝐧!</i>",
                quote=True,
                parse_mode=enums.ParseMode.HTML,
            )
        if arg.lower() in ("off", "disable", "0", "false"):
            await db.update_channel_config(chat_obj.id, {"auto_caption_enabled": False, "custom_caption": ""}, title=chat_obj.title or "")
            return await message.reply_text(" <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐚𝐮𝐭𝐨-𝐜𝐚𝐩𝐭𝐢𝐨𝐧 𝐝𝐢s𝐚𝐛𝐥𝐞𝐝!</b>", quote=True, parse_mode=enums.ParseMode.HTML)
        if arg.lower() in ("on", "enable", "1", "true"):
            await db.update_channel_config(chat_obj.id, {"auto_caption_enabled": True}, title=chat_obj.title or "")
            return await message.reply_text(" <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐚𝐮𝐭𝐨-𝐜𝐚𝐩𝐭𝐢𝐨𝐧 𝐞𝐧𝐚𝐛𝐥𝐞𝐝!</b>", quote=True, parse_mode=enums.ParseMode.HTML)
        await db.update_channel_config(chat_obj.id, {"auto_caption_enabled": True, "custom_caption": arg}, title=chat_obj.title or "")
        return await message.reply_text(
            f" <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐜𝐮s𝐭𝐨𝐦 𝐜𝐚𝐩𝐭𝐢𝐨𝐧 s𝐚𝐯𝐞𝐝!</b>\n<code>{html.escape(arg)}</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    if cmd == "cautostream":
        new_state = not bool(cfg.get("auto_stream_enabled", False)) if not arg else (arg.lower() in ("on", "true", "1", "yes", "enable"))
        await db.update_channel_config(chat_obj.id, {"auto_stream_enabled": new_state}, title=chat_obj.title or "")
        return await message.reply_text(
            f" <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐚𝐮𝐭𝐨-s𝐭𝐫𝐞𝐚𝐦 (4 𝐩𝐥𝐚𝐲𝐞𝐫s):</b> <code>{' 𝐞𝐧𝐚𝐛𝐥𝐞𝐝' if new_state else ' 𝐝𝐢s𝐚𝐛𝐥𝐞𝐝'}</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    if cmd == "cautoreact":
        if not arg or arg.lower() in ("off", "none", "disable"):
            await db.update_channel_config(chat_obj.id, {"auto_react_emoji": ""}, title=chat_obj.title or "")
            return await message.reply_text(" <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐚𝐮𝐭𝐨-𝐫𝐞𝐚𝐜𝐭 𝐝𝐢s𝐚𝐛𝐥𝐞𝐝!</b>", quote=True, parse_mode=enums.ParseMode.HTML)
        emoji_val = arg.split()[0][:4]
        await db.update_channel_config(chat_obj.id, {"auto_react_emoji": emoji_val}, title=chat_obj.title or "")
        return await message.reply_text(f" <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐚𝐮𝐭𝐨-𝐫𝐞𝐚𝐜𝐭 s𝐞𝐭 𝐭𝐨:</b> {html.escape(emoji_val)}", quote=True, parse_mode=enums.ParseMode.HTML)

    if cmd == "cautodel":
        if not arg or arg.lower() in ("off", "0", "disable"):
            await db.update_channel_config(chat_obj.id, {"auto_delete_seconds": 0}, title=chat_obj.title or "")
            return await message.reply_text("⏱ <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐚𝐮𝐭𝐨-𝐝𝐞𝐥𝐞𝐭𝐞 𝐝𝐢s𝐚𝐛𝐥𝐞𝐝!</b>", quote=True, parse_mode=enums.ParseMode.HTML)
        sec = _parse_delay_seconds(arg)
        if sec <= 0:
            return await message.reply_text(" <b>𝐮s𝐚𝐠𝐞:</b> <code>/cautodel 10m</code> 𝐨𝐫 <code>/cautodel off</code>", quote=True, parse_mode=enums.ParseMode.HTML)
        await db.update_channel_config(chat_obj.id, {"auto_delete_seconds": sec}, title=chat_obj.title or "")
        return await message.reply_text(
            f"⏱ <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐚𝐮𝐭𝐨-𝐝𝐞𝐥𝐞𝐭𝐞 s𝐞𝐭 𝐭𝐨:</b> <code>{get_readable_time(sec)}</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )


@Client.on_callback_query(filters.regex(r"^chdesk\|"))
async def channel_help_callback_router(client: Client, query: CallbackQuery):
    uid = query.from_user.id if query.from_user else 0
    parts = query.data.split(CH_SEP)
    action = parts[1] if len(parts) > 1 else "home"
    chat_id = query.message.chat.id if (query.message and query.message.chat.type == enums.ChatType.CHANNEL) else None

    logger.info(" 𝐜𝐡𝐝𝐞s𝐤_𝐜𝐛 › 𝐮s𝐞𝐫=%s 𝐚𝐜𝐭𝐢𝐨𝐧=%s", uid, action)

    if action in ("home", "posting", "templates", "branding", "settings"):
        await query.answer()
        text, markup = await build_channel_help_view(client, uid, action, channel_id=chat_id)
        await safe_edit_message(query.message, text, reply_markup=markup, parse_mode=enums.ParseMode.HTML)
        return

    if action == "toggle" and len(parts) > 2:
        field = parts[2]
        conn_id = chat_id or await db.get_user_connected_channel(uid)
        if not conn_id:
            return await query.answer(" 𝐜𝐨𝐧𝐧𝐞𝐜𝐭 𝐚 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐟𝐢𝐫s𝐭 𝐰𝐢𝐭𝐡 /connect!", show_alert=True)
        if not await is_chat_or_global_admin(client, conn_id, user_id=uid):
            return await query.answer(" 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐚𝐝𝐦𝐢𝐧s/𝐨𝐰𝐧𝐞𝐫 𝐨𝐫 𝐛𝐨𝐭 𝐚𝐝𝐦𝐢𝐧s 𝐨𝐧𝐥𝐲!", show_alert=True)
        cfg = await db.get_channel_config(conn_id)
        new_val = not bool(cfg.get(field, False))
        await db.update_channel_config(conn_id, {field: new_val})
        await query.answer(f" {field}: {'𝐨𝐧' if new_val else '𝐨𝐟𝐟'}")
        text, markup = await build_channel_help_view(client, uid, "settings", channel_id=conn_id)
        await safe_edit_message(query.message, text, reply_markup=markup, parse_mode=enums.ParseMode.HTML)
        return


@Client.on_message(filters.channel & ~filters.service, group=4)
async def channel_auto_template_watchdog(client: Client, message: Message):
    """Automatically append configured header/footer/button and auto-react to new channel posts."""
    if not message.chat or message.chat.type != enums.ChatType.CHANNEL:
        return
    txt_or_cap = message.text or message.caption or ""
    if txt_or_cap.startswith(tuple(COMMAND_PREFIXES)):
        return

    cfg = await db.get_channel_config(message.chat.id, title=message.chat.title or "Channel")
    blocked_words = cfg.get("blocked_words") or []
    if blocked_words and txt_or_cap:
        low_txt = txt_or_cap.lower()
        if any(str(w).lower() in low_txt for w in blocked_words if w):
            try:
                await message.delete()
                logger.info(" 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐛𝐥𝐨𝐜𝐤𝐞𝐝 𝐰𝐨𝐫𝐝 𝐩𝐨s𝐭 𝐝𝐞𝐥𝐞𝐭𝐞𝐝 › 𝐜𝐡𝐚𝐧𝐧𝐞𝐥=%s 𝐦s𝐠=%s", message.chat.id, message.id)
            except Exception:
                pass
            return
    rep_rules = cfg.get("replace_rules") or {}
    if rep_rules and txt_or_cap:
        for old_w, new_w in rep_rules.items():
            if old_w in txt_or_cap:
                txt_or_cap = txt_or_cap.replace(old_w, new_w)

    if not message.media:
        react_emoji = (cfg.get("auto_react_emoji") or "").strip()
        if react_emoji:
            try:
                await client.send_reaction(message.chat.id, message.id, react_emoji)
            except Exception:
                pass

    if not cfg.get("auto_tag_enabled"):
        return

    header = (cfg.get("header_text") or "").strip()
    footer = (cfg.get("footer_text") or "").strip()
    btn_text = (cfg.get("button_text") or "").strip()
    btn_url = (cfg.get("button_url") or "").strip()

    if not (header or footer or (btn_text and btn_url)):
        return

    if footer and footer in txt_or_cap:
        return

    new_text, new_markup = _apply_channel_template(txt_or_cap, cfg, existing_markup=message.reply_markup)
    try:
        if message.text is not None:
            await message.edit_text(
                new_text,
                reply_markup=new_markup,
                parse_mode=enums.ParseMode.HTML,
                disable_web_page_preview=bool(cfg.get("disable_preview", True)),
            )
        elif message.media:
            await message.edit_caption(
                caption=new_text[:1024],
                reply_markup=new_markup,
                parse_mode=enums.ParseMode.HTML,
            )
        logger.info(" 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐚𝐮𝐭𝐨-𝐭𝐚𝐠 𝐚𝐩𝐩𝐥𝐢𝐞𝐝 › 𝐜𝐡𝐚𝐧𝐧𝐞𝐥=%s 𝐦s𝐠_𝐢𝐝=%s", message.chat.id, message.id)
    except Exception as e:
        logger.debug(" 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐚𝐮𝐭𝐨-𝐭𝐚𝐠 s𝐤𝐢𝐩 › %s", e)
