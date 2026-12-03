from collections import defaultdict, deque
from datetime import datetime, timedelta
import asyncio
import html
import logging
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple, Union

from pyrogram import Client, enums, filters, types
from pyrogram.errors import (
    ChatAdminRequired,
    FloodWait,
    MessageDeleteForbidden,
    MessageNotModified,
    PeerIdInvalid,
    RPCError,
    UserAdminInvalid,
    UserNotParticipant,
)
from pyrogram.types import (
    CallbackQuery,
    ChatMemberUpdated,
    ChatJoinRequest,
    ChatPermissions,
    ChatPrivileges,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from database.users_chats_db import db
from info import ADMINS, CHNL_LNK, COMMAND_PREFIXES, GRP_LNK, LOG_CHANNEL, SUPPORT_CHAT
from utils import (
    build_safe_type as _build_safe_type,
    extract_user,
    get_file_id,
    get_readable_time,
    is_admin_sync,
    last_online,
    safe_edit_message,
    temp,
)

logger = logging.getLogger("GokuHelpdesk")

HD_SEP = "|"


PROMOTE_STD_PRIVS = _build_safe_type(
    ChatPrivileges,
    can_manage_chat=True,
    can_change_info=True,
    can_delete_messages=True,
    can_invite_users=True,
    can_restrict_members=True,
    can_pin_messages=True,
    can_manage_video_chats=True,
    can_manage_topics=True,
    can_promote_members=False,
)

PROMOTE_FULL_PRIVS = _build_safe_type(
    ChatPrivileges,
    can_manage_chat=True,
    can_change_info=True,
    can_delete_messages=True,
    can_invite_users=True,
    can_restrict_members=True,
    can_pin_messages=True,
    can_promote_members=True,
    can_manage_video_chats=True,
    can_manage_topics=True,
)

DEMOTE_PRIVS = _build_safe_type(
    ChatPrivileges,
    can_manage_chat=False,
    can_change_info=False,
    can_delete_messages=False,
    can_invite_users=False,
    can_restrict_members=False,
    can_pin_messages=False,
    can_promote_members=False,
    can_manage_video_chats=False,
    can_manage_topics=False,
)

MUTE_PERMS = _build_safe_type(
    ChatPermissions,
    can_send_messages=False,
    can_send_media_messages=False,
    can_send_other_messages=False,
    can_send_audios=False,
    can_send_documents=False,
    can_send_photos=False,
    can_send_videos=False,
    can_send_video_notes=False,
    can_send_voice_notes=False,
    can_send_polls=False,
    can_add_web_page_previews=False,
    can_change_info=False,
    can_invite_users=False,
    can_pin_messages=False,
    can_manage_topics=False,
)

UNMUTE_PERMS = _build_safe_type(
    ChatPermissions,
    can_send_messages=True,
    can_send_media_messages=True,
    can_send_other_messages=True,
    can_send_audios=True,
    can_send_documents=True,
    can_send_photos=True,
    can_send_videos=True,
    can_send_video_notes=True,
    can_send_voice_notes=True,
    can_send_polls=True,
    can_add_web_page_previews=True,
    can_invite_users=True,
    can_manage_topics=True,
)

RESTRICT_MEDIA_PERMS = _build_safe_type(
    ChatPermissions,
    can_send_messages=True,
    can_send_media_messages=False,
    can_send_other_messages=False,
    can_send_audios=False,
    can_send_documents=False,
    can_send_photos=False,
    can_send_videos=False,
    can_send_video_notes=False,
    can_send_voice_notes=False,
    can_send_polls=False,
    can_add_web_page_previews=False,
    can_invite_users=False,
)

SUPPORTED_LOCK_TYPES = (
    "all",
    "button",
    "emoji",
    "forward",
    "url",
    "username",
    "msg",
    "media",
    "document",
    "photo",
    "video",
    "audio",
    "voice",
    "links",
    "stickers",
    "gifs",
    "polls",
    "inline",
    "bots",
    "contact",
)

URL_DETECTOR_RE = re.compile(
    r"(?:https?://|www\.|t\.me/|telegram\.me/|telegram\.dog/)[A-Za-z0-9_.-]+(?:/[^\s]*)?",
    re.IGNORECASE,
)

USERNAME_DETECTOR_RE = re.compile(r"(?:^|\s)@[A-Za-z0-9_]{4,32}\b")
EMOJI_DETECTOR_RE = re.compile(
    r"[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF]"
)

SPAM_PATTERNS_RE = re.compile(
    r"(?:free\s+crypto|airdrop\s+claim|bit\.ly/|tinyurl\.com/|whatsapp\.com/channel|earn\s+\$\d+)",
    re.IGNORECASE,
)

_FLOOD_TRACKER: Dict[Tuple[int, int], deque] = defaultdict(lambda: deque(maxlen=30))
_LAST_MSG_HASH: Dict[Tuple[int, int], Tuple[str, float, int]] = {}
_PENDING_PURGES: Dict[str, Dict[str, Any]] = {}
_PENDING_VERIFICATIONS: Dict[Tuple[int, int], asyncio.Task] = {}


def parse_duration_arg(raw: str) -> Tuple[int, str]:
    if not raw:
        return 0, ""
    m = re.match(r"^(\d+)([smhdw])$", raw.strip().lower())
    if not m:
        return 0, ""
    val = int(m.group(1))
    unit = m.group(2)
    mult = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}[unit]
    secs = max(30, val * mult)
    return secs, f"{val}{unit}"


async def safe_tg_call(coro_fn, *args, **kwargs):
    for attempt in range(3):
        try:
            return await coro_fn(*args, **kwargs)
        except FloodWait as fw:
            wait_s = int(getattr(fw, "value", getattr(fw, "x", 5))) + 1
            if wait_s > 60:
                raise
            await asyncio.sleep(wait_s)
        except Exception:
            raise


async def verify_group_and_permissions(
    client: Client,
    message: Message,
    required_bot_perm: Optional[str] = None,
    required_user_perm: Optional[str] = None,
    require_bot_admin: bool = True,
    allow_channel: bool = True,
) -> Tuple[bool, Optional[str], Optional[types.ChatMember], Optional[types.ChatMember]]:
    allowed_types = (
        (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP, enums.ChatType.CHANNEL)
        if allow_channel
        else (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP)
    )
    if message.chat.type not in allowed_types:
        await message.reply_text(
            " <b>𝐠𝐫𝐨𝐮𝐩 / 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐜𝐨𝐦𝐦𝐚𝐧𝐝!</b>\n"
            "<i>𝐭𝐡𝐢s 𝐜𝐨𝐦𝐦𝐚𝐧𝐝 𝐦𝐮s𝐭 𝐛𝐞 𝐮s𝐞𝐝 𝐢𝐧s𝐢𝐝𝐞 𝐚 𝐭𝐞𝐥𝐞𝐠𝐫𝐚𝐦 𝐠𝐫𝐨𝐮𝐩 𝐨𝐫 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐰𝐡𝐞𝐫𝐞 𝐢 𝐚𝐦 𝐚𝐧 𝐚𝐝𝐦𝐢𝐧𝐢s𝐭𝐫𝐚𝐭𝐨𝐫 (𝐨𝐫 𝐮s𝐞 <code>/connect</code> 𝐟𝐨𝐫 𝐜𝐡𝐚𝐧𝐧𝐞𝐥s).</i>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
        return False, "not_group", None, None

    chat_id = message.chat.id
    user = message.from_user

    is_anon_chat_admin = bool(
        message.sender_chat and message.sender_chat.id == chat_id
    )
    user_id = user.id if user else 0
    is_global_admin = is_admin_sync(user_id)

    bot_member: Optional[types.ChatMember] = None
    try:
        bot_member = await client.get_chat_member(chat_id, "self")
    except Exception as e:
        if require_bot_admin:
            await message.reply_text(
                f" <b>𝐜𝐚𝐧𝐧𝐨𝐭 𝐯𝐞𝐫𝐢𝐟𝐲 𝐛𝐨𝐭 𝐚𝐝𝐦𝐢𝐧 s𝐭𝐚𝐭𝐮s:</b> <code>{html.escape(str(e))}</code>",
                quote=True,
                parse_mode=enums.ParseMode.HTML,
            )
            return False, "bot_check_failed", None, None

    if require_bot_admin:
        if not bot_member or bot_member.status not in (
            enums.ChatMemberStatus.ADMINISTRATOR,
            enums.ChatMemberStatus.OWNER,
        ):
            await message.reply_text(
                " <b>𝐛𝐨𝐭 𝐢s 𝐧𝐨𝐭 𝐚𝐧 𝐚𝐝𝐦𝐢𝐧𝐢s𝐭𝐫𝐚𝐭𝐨𝐫!</b>\n\n"
                " <i>𝐩𝐥𝐞𝐚s𝐞 𝐩𝐫𝐨𝐦𝐨𝐭𝐞 𝐦𝐞 𝐚s 𝐚𝐧 𝐚𝐝𝐦𝐢𝐧 𝐢𝐧 𝐭𝐡𝐢s 𝐠𝐫𝐨𝐮𝐩 𝐰𝐢𝐭𝐡 𝐦𝐨𝐝𝐞𝐫𝐚𝐭𝐢𝐨𝐧 𝐩𝐞𝐫𝐦𝐢ss𝐢𝐨𝐧s 𝐟𝐢𝐫s𝐭.</i>",
                quote=True,
                parse_mode=enums.ParseMode.HTML,
            )
            return False, "bot_not_admin", bot_member, None

        if required_bot_perm and bot_member.privileges:
            if not getattr(bot_member.privileges, required_bot_perm, False):
                perm_label = required_bot_perm.replace("can_", "").replace("_", " ").upper()
                await message.reply_text(
                    f" <b>𝐦𝐢ss𝐢𝐧𝐠 𝐛𝐨𝐭 𝐩𝐞𝐫𝐦𝐢ss𝐢𝐨𝐧:</b> <code>{perm_label}</code>\n"
                    "<i>𝐩𝐥𝐞𝐚s𝐞 𝐞𝐧𝐚𝐛𝐥𝐞 𝐭𝐡𝐢s 𝐩𝐞𝐫𝐦𝐢ss𝐢𝐨𝐧 𝐟𝐨𝐫 𝐭𝐡𝐞 𝐛𝐨𝐭 𝐢𝐧 𝐠𝐫𝐨𝐮𝐩 𝐚𝐝𝐦𝐢𝐧 s𝐞𝐭𝐭𝐢𝐧𝐠s.</i>",
                    quote=True,
                    parse_mode=enums.ParseMode.HTML,
                )
                return False, "bot_missing_perm", bot_member, None

    if is_global_admin or is_anon_chat_admin or user_id in (777000, 1087968824):
        return True, None, bot_member, None

    if not user:
        await message.reply_text(
            " <b>𝐚𝐧𝐨𝐧𝐲𝐦𝐨𝐮s s𝐞𝐧𝐝𝐞𝐫 𝐧𝐨𝐭 𝐚𝐮𝐭𝐡𝐨𝐫𝐢𝐳𝐞𝐝!</b>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
        return False, "anon_denied", bot_member, None

    try:
        user_member = await client.get_chat_member(chat_id, user_id)
    except Exception:
        user_member = None

    if not user_member or user_member.status not in (
        enums.ChatMemberStatus.OWNER,
        enums.ChatMemberStatus.ADMINISTRATOR,
    ):
        await message.reply_text(
            " <b>𝐚𝐜𝐜𝐞ss 𝐝𝐞𝐧𝐢𝐞𝐝!</b>\n"
            "<i>𝐨𝐧𝐥𝐲 𝐭𝐡𝐞 𝐠𝐫𝐨𝐮𝐩 𝐨𝐰𝐧𝐞𝐫, 𝐠𝐫𝐨𝐮𝐩 𝐚𝐝𝐦𝐢𝐧s, 𝐨𝐫 𝐦𝐦𝐰 𝐛𝐨𝐭𝐳 𝐚𝐝𝐦𝐢𝐧s 𝐜𝐚𝐧 𝐮s𝐞 𝐭𝐡𝐢s 𝐜𝐨𝐦𝐦𝐚𝐧𝐝.</i>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
        return False, "user_not_admin", bot_member, user_member

    if user_member.status == enums.ChatMemberStatus.OWNER:
        return True, None, bot_member, user_member

    if required_user_perm and user_member.privileges:
        if not getattr(user_member.privileges, required_user_perm, False):
            perm_label = required_user_perm.replace("can_", "").replace("_", " ").upper()
            await message.reply_text(
                f" <b>𝐢𝐧s𝐮𝐟𝐟𝐢𝐜𝐢𝐞𝐧𝐭 𝐚𝐝𝐦𝐢𝐧 𝐫𝐢𝐠𝐡𝐭s!</b>\n"
                f"<i>𝐲𝐨𝐮 𝐧𝐞𝐞𝐝 <code>{perm_label}</code> 𝐩𝐞𝐫𝐦𝐢ss𝐢𝐨𝐧 𝐭𝐨 𝐫𝐮𝐧 𝐭𝐡𝐢s 𝐜𝐨𝐦𝐦𝐚𝐧𝐝.</i>",
                quote=True,
                parse_mode=enums.ParseMode.HTML,
            )
            return False, "user_missing_perm", bot_member, user_member

    return True, None, bot_member, user_member


async def is_user_group_or_global_admin(client: Client, chat_id: int, user_id: int) -> bool:
    if not user_id:
        return False
    if is_admin_sync(user_id) or user_id in (777000, 1087968824):
        return True
    try:
        mem = await client.get_chat_member(chat_id, user_id)
        return mem.status in (enums.ChatMemberStatus.OWNER, enums.ChatMemberStatus.ADMINISTRATOR)
    except Exception:
        return False


async def resolve_target_user_and_reason(
    client: Client,
    message: Message,
) -> Tuple[Optional[types.User], str]:
    reason = ""
    if message.reply_to_message and message.reply_to_message.from_user:
        target_user = message.reply_to_message.from_user
        if message.text and len(message.text.split(None, 1)) > 1:
            reason = message.text.split(None, 1)[1].strip()
        return target_user, reason

    if not message.command or len(message.command) < 2:
        return None, ""

    parts = message.text.split(None, 2)
    target_arg = parts[1].strip()
    if len(parts) > 2:
        reason = parts[2].strip()

    if (
        message.entities
        and len(message.entities) > 1
        and message.entities[1].type == enums.MessageEntityType.TEXT_MENTION
        and message.entities[1].user
    ):
        return message.entities[1].user, reason

    try:
        uid_or_uname: Union[int, str] = int(target_arg) if target_arg.lstrip("-").isdigit() else target_arg
        user_obj = await client.get_users(uid_or_uname)
        if isinstance(user_obj, list):
            user_obj = user_obj[0] if user_obj else None
        return user_obj, reason
    except Exception:
        return None, reason


async def validate_moderation_target(
    client: Client,
    message: Message,
    target_user: Optional[types.User],
    allow_admin_target: bool = False,
) -> bool:
    if not target_user:
        await message.reply_text(
            " <b>𝐭𝐚𝐫𝐠𝐞𝐭 𝐮s𝐞𝐫 𝐦𝐢ss𝐢𝐧𝐠!</b>\n"
            "<i>𝐫𝐞𝐩𝐥𝐲 𝐭𝐨 𝐚 𝐮s𝐞𝐫's 𝐦𝐞ss𝐚𝐠𝐞 𝐨𝐫 𝐩𝐫𝐨𝐯𝐢𝐝𝐞 <code>@username</code> / <code>user_id</code>.</i>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
        return False

    if target_user.id == temp.ME:
        await message.reply_text(
            " <b>𝐢 𝐜𝐚𝐧𝐧𝐨𝐭 𝐩𝐞𝐫𝐟𝐨𝐫𝐦 𝐭𝐡𝐢s 𝐦𝐨𝐝𝐞𝐫𝐚𝐭𝐢𝐨𝐧 𝐚𝐜𝐭𝐢𝐨𝐧 𝐨𝐧 𝐦𝐲s𝐞𝐥𝐟!</b>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
        return False

    if not allow_admin_target and is_admin_sync(target_user.id):
        await message.reply_text(
            " <b>𝐭𝐚𝐫𝐠𝐞𝐭 𝐢s 𝐚 𝐠𝐥𝐨𝐛𝐚𝐥 𝐦𝐦𝐰 𝐛𝐨𝐭𝐳 𝐚𝐝𝐦𝐢𝐧 𝐚𝐧𝐝 𝐜𝐚𝐧𝐧𝐨𝐭 𝐛𝐞 𝐫𝐞s𝐭𝐫𝐢𝐜𝐭𝐞𝐝!</b>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
        return False

    try:
        t_mem = await client.get_chat_member(message.chat.id, target_user.id)
        if t_mem.status == enums.ChatMemberStatus.OWNER:
            await message.reply_text(
                " <b>𝐭𝐡𝐞 𝐠𝐫𝐨𝐮𝐩 𝐨𝐰𝐧𝐞𝐫 𝐜𝐚𝐧𝐧𝐨𝐭 𝐛𝐞 𝐦𝐨𝐝𝐞𝐫𝐚𝐭𝐞𝐝 𝐨𝐫 𝐝𝐞𝐦𝐨𝐭𝐞𝐝!</b>",
                quote=True,
                parse_mode=enums.ParseMode.HTML,
            )
            return False
        if not allow_admin_target and t_mem.status == enums.ChatMemberStatus.ADMINISTRATOR:
            await message.reply_text(
                " <b>𝐭𝐚𝐫𝐠𝐞𝐭 𝐢s 𝐚 𝐠𝐫𝐨𝐮𝐩 𝐚𝐝𝐦𝐢𝐧𝐢s𝐭𝐫𝐚𝐭𝐨𝐫!</b>\n"
                "<i>𝐝𝐞𝐦𝐨𝐭𝐞 𝐭𝐡𝐞𝐦 𝐟𝐢𝐫s𝐭 𝐰𝐢𝐭𝐡 <code>/demote</code> 𝐢𝐟 𝐲𝐨𝐮 𝐰𝐢s𝐡 𝐭𝐨 𝐫𝐞s𝐭𝐫𝐢𝐜𝐭 𝐭𝐡𝐞𝐦.</i>",
                quote=True,
                parse_mode=enums.ParseMode.HTML,
            )
            return False
    except UserNotParticipant:
        pass
    except Exception:
        pass

    return True


async def dispatch_mod_log(
    client: Client,
    chat: types.Chat,
    action_title: str,
    admin_user: Optional[types.User],
    target_user: Optional[types.User] = None,
    reason: str = "",
    extra: str = "",
) -> None:
    admin_id = admin_user.id if admin_user else 0
    target_id = target_user.id if target_user else 0
    await db.record_mod_log(
        chat_id=chat.id,
        action=action_title,
        admin_id=admin_id,
        target_id=target_id,
        details=reason or extra,
    )

    cfg = await db.get_helpdesk_config(chat.id)
    log_ch = int(cfg.get("log_channel") or LOG_CHANNEL or 0)
    if not log_ch:
        return

    admin_mention = admin_user.mention if admin_user else "𝐚𝐧𝐨𝐧𝐲𝐦𝐨𝐮s 𝐚𝐝𝐦𝐢𝐧"
    target_line = (
        f"• <b>𝐭𝐚𝐫𝐠𝐞𝐭:</b> {target_user.mention} (<code>{target_user.id}</code>)\n"
        if target_user
        else ""
    )
    reason_line = f"• <b>𝐫𝐞𝐚s𝐨𝐧:</b> <code>{html.escape(reason)}</code>\n" if reason else ""
    extra_line = f"• <b>𝐝𝐞𝐭𝐚𝐢𝐥s:</b> {extra}\n" if extra else ""
    now_str = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")

    log_text = (
        f" <b>𝐦𝐦𝐰 𝐛𝐨𝐭𝐳 𝐡𝐞𝐥𝐩𝐝𝐞s𝐤 𝐦𝐨𝐝𝐞𝐫𝐚𝐭𝐢𝐨𝐧 𝐥𝐨𝐠</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"• <b>𝐚𝐜𝐭𝐢𝐨𝐧:</b> <code>{html.escape(action_title)}</code>\n"
        f"• <b>𝐠𝐫𝐨𝐮𝐩:</b> <b>{html.escape(chat.title or 'Private Group')}</b> (<code>{chat.id}</code>)\n"
        f"• <b>𝐚𝐝𝐦𝐢𝐧:</b> {admin_mention} (<code>{admin_id}</code>)\n"
        f"{target_line}{reason_line}{extra_line}"
        f"• <b>𝐭𝐢𝐦𝐞:</b> <code>{now_str}</code>"
    )
    try:
        await client.send_message(log_ch, log_text, parse_mode=enums.ParseMode.HTML)
    except Exception as e:
        logger.debug("Moderation log send notice for %s: %s", log_ch, e)


@Client.on_message(filters.command("promote", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_promote_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, "can_promote_members", "can_promote_members"
    )
    if not ok:
        return

    target, custom_title = await resolve_target_user_and_reason(client, message)
    if not await validate_moderation_target(client, message, target, allow_admin_target=True):
        return

    try:
        await safe_tg_call(
            client.promote_chat_member,
            chat_id=message.chat.id,
            user_id=target.id,
            privileges=PROMOTE_STD_PRIVS,
        )
        if custom_title:
            try:
                await safe_tg_call(
                    client.set_administrator_title,
                    message.chat.id,
                    target.id,
                    custom_title[:16],
                )
            except Exception:
                pass
        await message.reply_text(
            f" <b>𝐚𝐝𝐦𝐢𝐧 𝐩𝐫𝐨𝐦𝐨𝐭𝐢𝐨𝐧 s𝐮𝐜𝐜𝐞ss𝐟𝐮𝐥!</b> \n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"• <b>𝐮s𝐞𝐫:</b> {target.mention} (<code>{target.id}</code>)\n"
            f"• <b>𝐫𝐨𝐥𝐞:</b> <code>s𝐭𝐚𝐧𝐝𝐚𝐫𝐝 𝐚𝐝𝐦𝐢𝐧𝐢s𝐭𝐫𝐚𝐭𝐨𝐫</code>\n"
            f"• <b>𝐭𝐢𝐭𝐥𝐞:</b> <code>{html.escape(custom_title[:16] if custom_title else '𝐚𝐝𝐦𝐢𝐧')}</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
        await dispatch_mod_log(client, message.chat, "PROMOTE", message.from_user, target, custom_title)
    except Exception as e:
        await message.reply_text(f" <b>𝐩𝐫𝐨𝐦𝐨𝐭𝐢𝐨𝐧 𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("fullpromote", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_fullpromote_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, "can_promote_members", "can_promote_members"
    )
    if not ok:
        return

    target, custom_title = await resolve_target_user_and_reason(client, message)
    if not await validate_moderation_target(client, message, target, allow_admin_target=True):
        return

    try:
        await safe_tg_call(
            client.promote_chat_member,
            chat_id=message.chat.id,
            user_id=target.id,
            privileges=PROMOTE_FULL_PRIVS,
        )
        if custom_title:
            try:
                await safe_tg_call(
                    client.set_administrator_title,
                    message.chat.id,
                    target.id,
                    custom_title[:16],
                )
            except Exception:
                pass
        await message.reply_text(
            f" <b>𝐟𝐮𝐥𝐥 𝐚𝐝𝐦𝐢𝐧 𝐩𝐫𝐨𝐦𝐨𝐭𝐢𝐨𝐧 s𝐮𝐜𝐜𝐞ss𝐟𝐮𝐥!</b> \n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"• <b>𝐮s𝐞𝐫:</b> {target.mention} (<code>{target.id}</code>)\n"
            f"• <b>𝐫𝐨𝐥𝐞:</b> <code>𝐟𝐮𝐥𝐥 𝐚𝐝𝐦𝐢𝐧𝐢s𝐭𝐫𝐚𝐭𝐨𝐫 (𝐚𝐥𝐥 𝐫𝐢𝐠𝐡𝐭s)</code>\n"
            f"• <b>𝐭𝐢𝐭𝐥𝐞:</b> <code>{html.escape(custom_title[:16] if custom_title else 's𝐞𝐧𝐢𝐨𝐫 𝐚𝐝𝐦𝐢𝐧')}</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
        await dispatch_mod_log(client, message.chat, "FULL_PROMOTE", message.from_user, target, custom_title)
    except Exception as e:
        await message.reply_text(f" <b>𝐟𝐮𝐥𝐥 𝐩𝐫𝐨𝐦𝐨𝐭𝐢𝐨𝐧 𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("demote", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_demote_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, "can_promote_members", "can_promote_members"
    )
    if not ok:
        return

    target, reason = await resolve_target_user_and_reason(client, message)
    if not await validate_moderation_target(client, message, target, allow_admin_target=True):
        return

    try:
        await safe_tg_call(
            client.promote_chat_member,
            chat_id=message.chat.id,
            user_id=target.id,
            privileges=DEMOTE_PRIVS,
        )
        await message.reply_text(
            f" <b>𝐚𝐝𝐦𝐢𝐧 𝐝𝐞𝐦𝐨𝐭𝐞𝐝 s𝐮𝐜𝐜𝐞ss𝐟𝐮𝐥𝐥𝐲!</b>\n"
            f"• <b>𝐮s𝐞𝐫:</b> {target.mention} (<code>{target.id}</code>)\n"
            f"• <b>s𝐭𝐚𝐭𝐮s:</b> <code>𝐚𝐥𝐥 𝐚𝐝𝐦𝐢𝐧 𝐩𝐫𝐢𝐯𝐢𝐥𝐞𝐠𝐞s 𝐫𝐞𝐦𝐨𝐯𝐞𝐝</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
        await dispatch_mod_log(client, message.chat, "DEMOTE", message.from_user, target, reason)
    except Exception as e:
        await message.reply_text(f" <b>𝐝𝐞𝐦𝐨𝐭𝐢𝐨𝐧 𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command(["title", "settitle"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_set_title_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, "can_promote_members", "can_promote_members"
    )
    if not ok:
        return

    target, custom_title = await resolve_target_user_and_reason(client, message)
    if not target or not custom_title:
        return await message.reply_text(
            " <b>𝐮s𝐚𝐠𝐞:</b> 𝐫𝐞𝐩𝐥𝐲 𝐭𝐨 𝐚𝐧 𝐚𝐝𝐦𝐢𝐧 𝐰𝐢𝐭𝐡 <code>/title &lt;custom title&gt;</code> 𝐨𝐫 <code>/title @admin &lt;title&gt;</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    try:
        await safe_tg_call(client.set_administrator_title, message.chat.id, target.id, custom_title[:16])
        await message.reply_text(
            f" <b>𝐚𝐝𝐦𝐢𝐧 𝐭𝐢𝐭𝐥𝐞 𝐮𝐩𝐝𝐚𝐭𝐞𝐝!</b>\n"
            f"• <b>𝐚𝐝𝐦𝐢𝐧:</b> {target.mention}\n"
            f"• <b>𝐧𝐞𝐰 𝐭𝐢𝐭𝐥𝐞:</b> <code>{html.escape(custom_title[:16])}</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
        await dispatch_mod_log(client, message.chat, "SET_ADMIN_TITLE", message.from_user, target, custom_title[:16])
    except Exception as e:
        await message.reply_text(f" <b>𝐟𝐚𝐢𝐥𝐞𝐝 𝐭𝐨 s𝐞𝐭 𝐭𝐢𝐭𝐥𝐞:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("pin", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_pin_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, "can_pin_messages", "can_pin_messages"
    )
    if not ok:
        return

    if not message.reply_to_message:
        return await message.reply_text(
            " <b>𝐮s𝐚𝐠𝐞:</b> 𝐫𝐞𝐩𝐥𝐲 𝐭𝐨 𝐚 𝐦𝐞ss𝐚𝐠𝐞 𝐰𝐢𝐭𝐡 <code>/pin</code> (𝐨𝐫 <code>/pin loud</code> 𝐭𝐨 𝐧𝐨𝐭𝐢𝐟𝐲 𝐦𝐞𝐦𝐛𝐞𝐫s).",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    args = [a.lower() for a in message.command[1:]]
    loud = any(x in args for x in ("loud", "notify", "bell"))
    try:
        await safe_tg_call(
            message.reply_to_message.pin,
            disable_notification=not loud,
        )
        await message.reply_text(
            f" <b>𝐦𝐞ss𝐚𝐠𝐞 𝐩𝐢𝐧𝐧𝐞𝐝 s𝐮𝐜𝐜𝐞ss𝐟𝐮𝐥𝐥𝐲!</b> ({' 𝐧𝐨𝐭𝐢𝐟𝐢𝐞𝐝' if loud else ' s𝐢𝐥𝐞𝐧𝐭'})",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
        await dispatch_mod_log(client, message.chat, "PIN_MESSAGE", message.from_user, extra=f"Message ID: {message.reply_to_message.id}")
    except Exception as e:
        await message.reply_text(f" <b>𝐩𝐢𝐧 𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("unpin", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_unpin_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, "can_pin_messages", "can_pin_messages"
    )
    if not ok:
        return

    try:
        if message.reply_to_message:
            await safe_tg_call(message.reply_to_message.unpin)
        else:
            chat_info = await client.get_chat(message.chat.id)
            if chat_info.pinned_message:
                await safe_tg_call(client.unpin_chat_message, message.chat.id, chat_info.pinned_message.id)
            else:
                return await message.reply_text("ℹ <b>𝐧𝐨 𝐩𝐢𝐧𝐧𝐞𝐝 𝐦𝐞ss𝐚𝐠𝐞 𝐟𝐨𝐮𝐧𝐝.</b>", quote=True, parse_mode=enums.ParseMode.HTML)
        await message.reply_text(" <b>𝐦𝐞ss𝐚𝐠𝐞 𝐮𝐧𝐩𝐢𝐧𝐧𝐞𝐝 s𝐮𝐜𝐜𝐞ss𝐟𝐮𝐥𝐥𝐲!</b>", quote=True, parse_mode=enums.ParseMode.HTML)
        await dispatch_mod_log(client, message.chat, "UNPIN_MESSAGE", message.from_user)
    except Exception as e:
        await message.reply_text(f" <b>𝐮𝐧𝐩𝐢𝐧 𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("unpinall", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_unpinall_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, "can_pin_messages", "can_pin_messages"
    )
    if not ok:
        return

    btn = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(" 𝐲𝐞s, 𝐮𝐧𝐩𝐢𝐧 𝐚𝐥𝐥", callback_data=f"hdesk{HD_SEP}confirm_unpinall"),
            InlineKeyboardButton(" 𝐜𝐚𝐧𝐜𝐞𝐥", callback_data="close_data"),
        ]
    ])
    await message.reply_text(
        " <b>𝐜𝐨𝐧𝐟𝐢𝐫𝐦 𝐮𝐧𝐩𝐢𝐧 𝐚𝐥𝐥 𝐦𝐞ss𝐚𝐠𝐞s?</b>\n"
        "<i>𝐭𝐡𝐢s 𝐰𝐢𝐥𝐥 𝐮𝐧𝐩𝐢𝐧 𝐞𝐯𝐞𝐫𝐲 𝐩𝐢𝐧𝐧𝐞𝐝 𝐦𝐞ss𝐚𝐠𝐞 𝐢𝐧 𝐭𝐡𝐢s 𝐠𝐫𝐨𝐮𝐩.</i>",
        reply_markup=btn,
        quote=True,
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_message(filters.command(["adminlist", "staff", "admins"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_adminlist_cmd(client: Client, message: Message):
    if message.chat.type not in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP):
        return await message.reply_text(" <b>𝐮s𝐞 𝐭𝐡𝐢s 𝐜𝐨𝐦𝐦𝐚𝐧𝐝 𝐢𝐧s𝐢𝐝𝐞 𝐚 𝐠𝐫𝐨𝐮𝐩!</b>", quote=True, parse_mode=enums.ParseMode.HTML)

    wait = await message.reply_text(" <i>𝐟𝐞𝐭𝐜𝐡𝐢𝐧𝐠 𝐠𝐫𝐨𝐮𝐩 𝐚𝐝𝐦𝐢𝐧𝐢s𝐭𝐫𝐚𝐭𝐨𝐫s...</i>", quote=True, parse_mode=enums.ParseMode.HTML)
    owners: List[str] = []
    admins: List[str] = []
    bots: List[str] = []

    try:
        async for member in client.get_chat_members(message.chat.id, filter=enums.ChatMembersFilter.ADMINISTRATORS):
            u = member.user
            if not u:
                continue
            title_tag = f" [<code>{html.escape(member.custom_title)}</code>]" if member.custom_title else ""
            if member.status == enums.ChatMemberStatus.OWNER:
                owners.append(f" {u.mention}{title_tag}")
            elif u.is_bot:
                bots.append(f" {u.mention}{title_tag}")
            else:
                admins.append(f" {u.mention}{title_tag}")

        lines = [
            f" <b>𝐠𝐫𝐨𝐮𝐩 s𝐭𝐚𝐟𝐟 &amp; 𝐚𝐝𝐦𝐢𝐧𝐢s𝐭𝐫𝐚𝐭𝐨𝐫s</b>\n"
            f" <b>𝐜𝐡𝐚𝐭:</b> <code>{html.escape(message.chat.title or 'Group')}</code>\n"
            "━━━━━━━━━━━━━━━━━━━━━━"
        ]
        if owners:
            lines.append("<b> 𝐨𝐰𝐧𝐞𝐫:</b>\n" + "\n".join(owners))
        if admins:
            lines.append(f"\n<b> 𝐚𝐝𝐦𝐢𝐧s ({len(admins)}):</b>\n" + "\n".join(admins))
        if bots:
            lines.append(f"\n<b> 𝐚𝐝𝐦𝐢𝐧 𝐛𝐨𝐭s ({len(bots)}):</b>\n" + "\n".join(bots))
        lines.append(f"\n <b>𝐭𝐨𝐭𝐚𝐥 s𝐭𝐚𝐟𝐟:</b> <code>{len(owners) + len(admins) + len(bots)}</code>")

        await wait.edit_text("\n".join(lines), parse_mode=enums.ParseMode.HTML)
    except Exception as e:
        await wait.edit_text(f" <b>𝐟𝐚𝐢𝐥𝐞𝐝 𝐭𝐨 𝐟𝐞𝐭𝐜𝐡 𝐚𝐝𝐦𝐢𝐧 𝐥𝐢s𝐭:</b> <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command(["setgtitle", "setgrouptitle"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_setgtitle_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(client, message, "can_change_info", "can_change_info")
    if not ok:
        return
    if len(message.command) < 2:
        return await message.reply_text(" <b>𝐮s𝐚𝐠𝐞:</b> <code>/setgtitle New Group Name</code>", quote=True, parse_mode=enums.ParseMode.HTML)
    new_title = message.text.split(None, 1)[1].strip()[:128]
    try:
        await safe_tg_call(client.set_chat_title, message.chat.id, new_title)
        await message.reply_text(f" <b>𝐠𝐫𝐨𝐮𝐩 𝐭𝐢𝐭𝐥𝐞 𝐜𝐡𝐚𝐧𝐠𝐞𝐝 𝐭𝐨:</b> <code>{html.escape(new_title)}</code>", quote=True, parse_mode=enums.ParseMode.HTML)
        await dispatch_mod_log(client, message.chat, "SET_GROUP_TITLE", message.from_user, extra=new_title)
    except Exception as e:
        await message.reply_text(f" <b>𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command(["setgdesc", "setdesc", "setdescription"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_setgdesc_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(client, message, "can_change_info", "can_change_info")
    if not ok:
        return
    new_desc = message.text.split(None, 1)[1].strip()[:255] if len(message.command) >= 2 else ""
    try:
        await safe_tg_call(client.set_chat_description, message.chat.id, new_desc)
        await message.reply_text(" <b>𝐠𝐫𝐨𝐮𝐩 𝐝𝐞s𝐜𝐫𝐢𝐩𝐭𝐢𝐨𝐧 𝐮𝐩𝐝𝐚𝐭𝐞𝐝!</b>", quote=True, parse_mode=enums.ParseMode.HTML)
        await dispatch_mod_log(client, message.chat, "SET_GROUP_DESCRIPTION", message.from_user)
    except Exception as e:
        await message.reply_text(f" <b>𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command(["setgpic", "setgphoto"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_setgpic_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(client, message, "can_change_info", "can_change_info")
    if not ok:
        return
    if not message.reply_to_message or not (message.reply_to_message.photo or message.reply_to_message.document):
        return await message.reply_text(" <b>𝐮s𝐚𝐠𝐞:</b> 𝐫𝐞𝐩𝐥𝐲 𝐭𝐨 𝐚 𝐩𝐡𝐨𝐭𝐨 𝐰𝐢𝐭𝐡 <code>/setgpic</code>.", quote=True, parse_mode=enums.ParseMode.HTML)
    photo_path = None
    try:
        photo_path = await client.download_media(message.reply_to_message)
        await safe_tg_call(client.set_chat_photo, message.chat.id, photo=photo_path)
        await message.reply_text(" <b>𝐠𝐫𝐨𝐮𝐩 𝐩𝐫𝐨𝐟𝐢𝐥𝐞 𝐩𝐡𝐨𝐭𝐨 𝐮𝐩𝐝𝐚𝐭𝐞𝐝!</b>", quote=True, parse_mode=enums.ParseMode.HTML)
        await dispatch_mod_log(client, message.chat, "SET_GROUP_PHOTO", message.from_user)
    except Exception as e:
        await message.reply_text(f" <b>𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)
    finally:
        if photo_path and os.path.exists(photo_path):
            try:
                os.remove(photo_path)
            except Exception:
                pass


@Client.on_message(filters.command(["delgpic", "rmgpic", "delgphoto"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_delgpic_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(client, message, "can_change_info", "can_change_info")
    if not ok:
        return
    try:
        await safe_tg_call(client.delete_chat_photo, message.chat.id)
        await message.reply_text(" <b>𝐠𝐫𝐨𝐮𝐩 𝐩𝐫𝐨𝐟𝐢𝐥𝐞 𝐩𝐡𝐨𝐭𝐨 𝐫𝐞𝐦𝐨𝐯𝐞𝐝!</b>", quote=True, parse_mode=enums.ParseMode.HTML)
        await dispatch_mod_log(client, message.chat, "DELETE_GROUP_PHOTO", message.from_user)
    except Exception as e:
        await message.reply_text(f" <b>𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("slowmode", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_slowmode_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(client, message, "can_manage_chat", "can_manage_chat")
    if not ok:
        return
    if len(message.command) < 2:
        return await message.reply_text(
            "⏱ <b>𝐮s𝐚𝐠𝐞:</b> <code>/slowmode &lt;0|10|30|60|300|900|3600&gt;</code> (s𝐞𝐜𝐨𝐧𝐝s, <code>off</code> 𝐭𝐨 𝐝𝐢s𝐚𝐛𝐥𝐞)",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
    arg = message.command[1].lower().strip()
    secs = 0 if arg in ("off", "0", "disable") else (int(arg) if arg.isdigit() else -1)
    if secs not in (0, 10, 30, 60, 300, 900, 3600):
        return await message.reply_text(
            " <b>𝐭𝐞𝐥𝐞𝐠𝐫𝐚𝐦 s𝐮𝐩𝐩𝐨𝐫𝐭s s𝐥𝐨𝐰𝐦𝐨𝐝𝐞 𝐯𝐚𝐥𝐮𝐞s:</b> <code>0, 10, 30, 60, 300, 900, 3600</code> s𝐞𝐜𝐨𝐧𝐝s.",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
    try:
        if hasattr(client, "set_slow_mode"):
            await safe_tg_call(client.set_slow_mode, message.chat.id, secs)
            await message.reply_text(
                f"⏱ <b>s𝐥𝐨𝐰 𝐦𝐨𝐝𝐞 s𝐞𝐭 𝐭𝐨:</b> <code>{secs}s</code>" if secs else "⏱ <b>s𝐥𝐨𝐰 𝐦𝐨𝐝𝐞 𝐝𝐢s𝐚𝐛𝐥𝐞𝐝!</b>",
                quote=True,
                parse_mode=enums.ParseMode.HTML,
            )
            await dispatch_mod_log(client, message.chat, "SLOWMODE", message.from_user, extra=f"{secs}s")
        else:
            await message.reply_text(
                "ℹ <b>s𝐥𝐨𝐰 𝐦𝐨𝐝𝐞 𝐧𝐨𝐭𝐢𝐜𝐞:</b> 𝐮s𝐞 <code>/setflood 5 5 mute</code> 𝐟𝐨𝐫 𝐢𝐧s𝐭𝐚𝐧𝐭 𝐚𝐧𝐭𝐢-𝐟𝐥𝐨𝐨𝐝 𝐩𝐫𝐨𝐭𝐞𝐜𝐭𝐢𝐨𝐧.",
                quote=True,
                parse_mode=enums.ParseMode.HTML,
            )
    except Exception as e:
        await message.reply_text(f" <b>s𝐥𝐨𝐰 𝐦𝐨𝐝𝐞 𝐞𝐫𝐫𝐨𝐫:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command(["invitelink", "glink", "exportlink"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_invitelink_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(client, message, "can_invite_users", "can_invite_users")
    if not ok:
        return
    mode = message.command[1].lower() if len(message.command) >= 2 else "normal"
    try:
        if mode in ("request", "req", "joinreq"):
            inv = await safe_tg_call(
                client.create_chat_invite_link,
                message.chat.id,
                creates_join_request=True,
                name="MMW Helpdesk Approval Link",
            )
            link_url = inv.invite_link
            lbl = " 𝐣𝐨𝐢𝐧-𝐫𝐞𝐪𝐮𝐞s𝐭 𝐢𝐧𝐯𝐢𝐭𝐞 𝐥𝐢𝐧𝐤"
        else:
            link_url = await safe_tg_call(client.export_chat_invite_link, message.chat.id)
            lbl = " 𝐠𝐫𝐨𝐮𝐩 𝐢𝐧𝐯𝐢𝐭𝐞 𝐥𝐢𝐧𝐤"
        await message.reply_text(
            f"{lbl}:\n<code>{html.escape(link_url)}</code>\n\n"
            " <i>𝐭𝐢𝐩: 𝐮s𝐞 <code>/invitelink request</code> 𝐭𝐨 𝐜𝐫𝐞𝐚𝐭𝐞 𝐚 𝐣𝐨𝐢𝐧-𝐫𝐞𝐪𝐮𝐞s𝐭 𝐥𝐢𝐧𝐤 𝐨𝐫 <code>/revokelink</code> 𝐭𝐨 𝐫𝐞𝐯𝐨𝐤𝐞.</i>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
            disable_web_page_preview=True,
        )
        await dispatch_mod_log(client, message.chat, "EXPORT_INVITE_LINK", message.from_user)
    except Exception as e:
        await message.reply_text(f" <b>𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("revokelink", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_revokelink_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(client, message, "can_invite_users", "can_invite_users")
    if not ok:
        return
    try:
        new_link = await safe_tg_call(client.export_chat_invite_link, message.chat.id)
        await message.reply_text(
            f" <b>𝐩𝐫𝐞𝐯𝐢𝐨𝐮s 𝐢𝐧𝐯𝐢𝐭𝐞 𝐥𝐢𝐧𝐤 𝐫𝐞𝐯𝐨𝐤𝐞𝐝!</b>\n"
            f" <b>𝐧𝐞𝐰 𝐥𝐢𝐧𝐤:</b> <code>{html.escape(new_link)}</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
            disable_web_page_preview=True,
        )
        await dispatch_mod_log(client, message.chat, "REVOKE_INVITE_LINK", message.from_user)
    except Exception as e:
        await message.reply_text(f" <b>𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("ban", prefixes=COMMAND_PREFIXES) & (filters.group | filters.channel))
async def hd_ban_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, "can_restrict_members", "can_restrict_members"
    )
    if not ok:
        return

    target, reason = await resolve_target_user_and_reason(client, message)
    if not await validate_moderation_target(client, message, target):
        return

    dur_secs, dur_label = 0, ""
    if reason:
        r_parts = reason.split(None, 1)
        dur_secs, dur_label = parse_duration_arg(r_parts[0])
        if dur_secs:
            reason = r_parts[1] if len(r_parts) > 1 else f"Timed ban ({dur_label})"
    try:
        if dur_secs:
            until_dt = datetime.now() + timedelta(seconds=dur_secs)
            await safe_tg_call(client.ban_chat_member, message.chat.id, target.id, until_date=until_dt)
        else:
            await safe_tg_call(client.ban_chat_member, message.chat.id, target.id)
        btn = InlineKeyboardMarkup([
            [InlineKeyboardButton(" 𝐮𝐧𝐛𝐚𝐧 𝐮s𝐞𝐫", callback_data=f"hdesk{HD_SEP}unban{HD_SEP}{target.id}")]
        ])
        dur_line = f"• <b>𝐝𝐮𝐫𝐚𝐭𝐢𝐨𝐧:</b> <code>{dur_label}</code>\n" if dur_label else ""
        await message.reply_text(
            f" <b>𝐦𝐞𝐦𝐛𝐞𝐫 𝐛𝐚𝐧𝐧𝐞𝐝!</b> \n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"• <b>𝐮s𝐞𝐫:</b> {target.mention} (<code>{target.id}</code>)\n"
            f"{dur_line}"
            f"• <b>𝐫𝐞𝐚s𝐨𝐧:</b> <code>{html.escape(reason or '𝐯𝐢𝐨𝐥𝐚𝐭𝐢𝐨𝐧 𝐨𝐟 𝐠𝐫𝐨𝐮𝐩 𝐫𝐮𝐥𝐞s')}</code>",
            reply_markup=btn,
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
        await dispatch_mod_log(client, message.chat, f"BAN ({dur_label})" if dur_label else "BAN", message.from_user, target, reason)
    except Exception as e:
        await message.reply_text(f" <b>𝐛𝐚𝐧 𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("tban", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_tban_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, "can_restrict_members", "can_restrict_members"
    )
    if not ok:
        return

    target, rem = await resolve_target_user_and_reason(client, message)
    if not await validate_moderation_target(client, message, target):
        return

    parts = rem.split(None, 1) if rem else []
    dur_str = parts[0] if parts else "1h"
    reason = parts[1] if len(parts) > 1 else "Temporary Ban"
    secs, dur_label = parse_duration_arg(dur_str)
    if not secs:
        return await message.reply_text(
            "⏳ <b>𝐮s𝐚𝐠𝐞:</b> <code>/tban @user 1h reason</code> (s𝐮𝐩𝐩𝐨𝐫𝐭s <code>10m</code>, <code>2h</code>, <code>7d</code>)",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    try:
        until_dt = datetime.now() + timedelta(seconds=secs)
        await safe_tg_call(client.ban_chat_member, message.chat.id, target.id, until_date=until_dt)
        btn = InlineKeyboardMarkup([
            [InlineKeyboardButton(" 𝐮𝐧𝐛𝐚𝐧 𝐧𝐨𝐰", callback_data=f"hdesk{HD_SEP}unban{HD_SEP}{target.id}")]
        ])
        await message.reply_text(
            f"⏳ <b>𝐭𝐞𝐦𝐩𝐨𝐫𝐚𝐫𝐲 𝐛𝐚𝐧 𝐚𝐩𝐩𝐥𝐢𝐞𝐝!</b>\n"
            f"• <b>𝐮s𝐞𝐫:</b> {target.mention} (<code>{target.id}</code>)\n"
            f"• <b>𝐝𝐮𝐫𝐚𝐭𝐢𝐨𝐧:</b> <code>{dur_label}</code>\n"
            f"• <b>𝐫𝐞𝐚s𝐨𝐧:</b> <code>{html.escape(reason)}</code>",
            reply_markup=btn,
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
        await dispatch_mod_log(client, message.chat, f"TEMP_BAN ({dur_label})", message.from_user, target, reason)
    except Exception as e:
        await message.reply_text(f" <b>𝐭𝐛𝐚𝐧 𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("unban", prefixes=COMMAND_PREFIXES) & (filters.group | filters.channel))
async def hd_unban_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, "can_restrict_members", "can_restrict_members"
    )
    if not ok:
        return

    target, reason = await resolve_target_user_and_reason(client, message)
    if not target:
        return await message.reply_text(" <b>𝐮s𝐚𝐠𝐞:</b> 𝐫𝐞𝐩𝐥𝐲 𝐭𝐨 𝐚 𝐮s𝐞𝐫 𝐨𝐫 <code>/unban @user</code>", quote=True, parse_mode=enums.ParseMode.HTML)

    try:
        await safe_tg_call(client.unban_chat_member, message.chat.id, target.id)
        await message.reply_text(
            f" <b>𝐦𝐞𝐦𝐛𝐞𝐫 𝐮𝐧𝐛𝐚𝐧𝐧𝐞𝐝!</b>\n"
            f"• <b>𝐮s𝐞𝐫:</b> {target.mention} (<code>{target.id}</code>)",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
        await dispatch_mod_log(client, message.chat, "UNBAN", message.from_user, target, reason)
    except Exception as e:
        await message.reply_text(f" <b>𝐮𝐧𝐛𝐚𝐧 𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command(["kick", "punch"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_kick_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, "can_restrict_members", "can_restrict_members"
    )
    if not ok:
        return

    target, reason = await resolve_target_user_and_reason(client, message)
    if not await validate_moderation_target(client, message, target):
        return

    try:
        await safe_tg_call(client.ban_chat_member, message.chat.id, target.id)
        await asyncio.sleep(0.5)
        await safe_tg_call(client.unban_chat_member, message.chat.id, target.id)
        await message.reply_text(
            f" <b>𝐦𝐞𝐦𝐛𝐞𝐫 𝐤𝐢𝐜𝐤𝐞𝐝 𝐟𝐫𝐨𝐦 𝐠𝐫𝐨𝐮𝐩!</b>\n"
            f"• <b>𝐮s𝐞𝐫:</b> {target.mention} (<code>{target.id}</code>)\n"
            f"• <b>𝐫𝐞𝐚s𝐨𝐧:</b> <code>{html.escape(reason or '𝐤𝐢𝐜𝐤𝐞𝐝 𝐛𝐲 𝐚𝐝𝐦𝐢𝐧')}</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
        await dispatch_mod_log(client, message.chat, "KICK", message.from_user, target, reason)
    except Exception as e:
        await message.reply_text(f" <b>𝐤𝐢𝐜𝐤 𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("mute", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_mute_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, "can_restrict_members", "can_restrict_members"
    )
    if not ok:
        return

    target, reason = await resolve_target_user_and_reason(client, message)
    if not await validate_moderation_target(client, message, target):
        return

    dur_secs, dur_label = 0, ""
    if reason:
        r_parts = reason.split(None, 1)
        dur_secs, dur_label = parse_duration_arg(r_parts[0])
        if dur_secs:
            reason = r_parts[1] if len(r_parts) > 1 else f"Timed mute ({dur_label})"
    try:
        if dur_secs:
            until_dt = datetime.now() + timedelta(seconds=dur_secs)
            await safe_tg_call(
                client.restrict_chat_member,
                message.chat.id,
                target.id,
                permissions=MUTE_PERMS,
                until_date=until_dt,
            )
        else:
            await safe_tg_call(client.restrict_chat_member, message.chat.id, target.id, permissions=MUTE_PERMS)
        btn = InlineKeyboardMarkup([
            [InlineKeyboardButton(" 𝐮𝐧𝐦𝐮𝐭𝐞 𝐮s𝐞𝐫", callback_data=f"hdesk{HD_SEP}unmute{HD_SEP}{target.id}")]
        ])
        dur_line = f"• <b>𝐝𝐮𝐫𝐚𝐭𝐢𝐨𝐧:</b> <code>{dur_label}</code>\n" if dur_label else ""
        await message.reply_text(
            f" <b>𝐦𝐞𝐦𝐛𝐞𝐫 𝐦𝐮𝐭𝐞𝐝!</b>\n"
            f"• <b>𝐮s𝐞𝐫:</b> {target.mention} (<code>{target.id}</code>)\n"
            f"{dur_line}"
            f"• <b>𝐫𝐞𝐚s𝐨𝐧:</b> <code>{html.escape(reason or '𝐦𝐮𝐭𝐞𝐝 𝐛𝐲 𝐚𝐝𝐦𝐢𝐧')}</code>",
            reply_markup=btn,
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
        await dispatch_mod_log(client, message.chat, f"MUTE ({dur_label})" if dur_label else "MUTE", message.from_user, target, reason)
    except Exception as e:
        await message.reply_text(f" <b>𝐦𝐮𝐭𝐞 𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("tmute", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_tmute_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, "can_restrict_members", "can_restrict_members"
    )
    if not ok:
        return

    target, rem = await resolve_target_user_and_reason(client, message)
    if not await validate_moderation_target(client, message, target):
        return

    parts = rem.split(None, 1) if rem else []
    dur_str = parts[0] if parts else "1h"
    reason = parts[1] if len(parts) > 1 else "Temporary Mute"
    secs, dur_label = parse_duration_arg(dur_str)
    if not secs:
        return await message.reply_text(
            "⏳ <b>𝐮s𝐚𝐠𝐞:</b> <code>/tmute @user 30m reason</code> (s𝐮𝐩𝐩𝐨𝐫𝐭s <code>10m</code>, <code>2h</code>, <code>1d</code>)",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    try:
        until_dt = datetime.now() + timedelta(seconds=secs)
        await safe_tg_call(
            client.restrict_chat_member,
            message.chat.id,
            target.id,
            permissions=MUTE_PERMS,
            until_date=until_dt,
        )
        btn = InlineKeyboardMarkup([
            [InlineKeyboardButton(" 𝐮𝐧𝐦𝐮𝐭𝐞 𝐧𝐨𝐰", callback_data=f"hdesk{HD_SEP}unmute{HD_SEP}{target.id}")]
        ])
        await message.reply_text(
            f" <b>𝐭𝐞𝐦𝐩𝐨𝐫𝐚𝐫𝐲 𝐦𝐮𝐭𝐞 𝐚𝐩𝐩𝐥𝐢𝐞𝐝!</b>\n"
            f"• <b>𝐮s𝐞𝐫:</b> {target.mention} (<code>{target.id}</code>)\n"
            f"• <b>𝐝𝐮𝐫𝐚𝐭𝐢𝐨𝐧:</b> <code>{dur_label}</code>\n"
            f"• <b>𝐫𝐞𝐚s𝐨𝐧:</b> <code>{html.escape(reason)}</code>",
            reply_markup=btn,
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
        await dispatch_mod_log(client, message.chat, f"TEMP_MUTE ({dur_label})", message.from_user, target, reason)
    except Exception as e:
        await message.reply_text(f" <b>𝐭𝐦𝐮𝐭𝐞 𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command(["unmute", "unrestrict"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_unmute_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, "can_restrict_members", "can_restrict_members"
    )
    if not ok:
        return

    target, reason = await resolve_target_user_and_reason(client, message)
    if not target:
        return await message.reply_text(" <b>𝐮s𝐚𝐠𝐞:</b> 𝐫𝐞𝐩𝐥𝐲 𝐭𝐨 𝐚 𝐮s𝐞𝐫 𝐨𝐫 <code>/unmute @user</code>", quote=True, parse_mode=enums.ParseMode.HTML)

    try:
        await safe_tg_call(client.restrict_chat_member, message.chat.id, target.id, permissions=UNMUTE_PERMS)
        await message.reply_text(
            f" <b>𝐦𝐞𝐦𝐛𝐞𝐫 𝐮𝐧𝐦𝐮𝐭𝐞𝐝 / 𝐮𝐧𝐫𝐞s𝐭𝐫𝐢𝐜𝐭𝐞𝐝!</b>\n"
            f"• <b>𝐮s𝐞𝐫:</b> {target.mention} (<code>{target.id}</code>)",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
        await dispatch_mod_log(client, message.chat, "UNMUTE_UNRESTRICT", message.from_user, target, reason)
    except Exception as e:
        await message.reply_text(f" <b>𝐮𝐧𝐦𝐮𝐭𝐞 𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("restrict", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_restrict_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, "can_restrict_members", "can_restrict_members"
    )
    if not ok:
        return

    target, rem = await resolve_target_user_and_reason(client, message)
    if not await validate_moderation_target(client, message, target):
        return

    secs, dur_label = parse_duration_arg(rem.split()[0] if rem else "")
    until_dt = (datetime.now() + timedelta(seconds=secs)) if secs else None
    try:
        if until_dt:
            await safe_tg_call(
                client.restrict_chat_member,
                message.chat.id,
                target.id,
                permissions=RESTRICT_MEDIA_PERMS,
                until_date=until_dt,
            )
        else:
            await safe_tg_call(
                client.restrict_chat_member,
                message.chat.id,
                target.id,
                permissions=RESTRICT_MEDIA_PERMS,
            )
        btn = InlineKeyboardMarkup([
            [InlineKeyboardButton(" 𝐮𝐧𝐫𝐞s𝐭𝐫𝐢𝐜𝐭", callback_data=f"hdesk{HD_SEP}unmute{HD_SEP}{target.id}")]
        ])
        await message.reply_text(
            f" <b>𝐦𝐞𝐝𝐢𝐚 &amp; 𝐥𝐢𝐧𝐤 𝐫𝐞s𝐭𝐫𝐢𝐜𝐭𝐢𝐨𝐧 𝐚𝐩𝐩𝐥𝐢𝐞𝐝!</b>\n"
            f"• <b>𝐮s𝐞𝐫:</b> {target.mention} (<code>{target.id}</code>)\n"
            f"• <b>s𝐭𝐚𝐭𝐮s:</b> <code>𝐭𝐞x𝐭-𝐨𝐧𝐥𝐲 (𝐧𝐨 𝐦𝐞𝐝𝐢𝐚/s𝐭𝐢𝐜𝐤𝐞𝐫s/𝐥𝐢𝐧𝐤s)</code>"
            + (f"\n• <b>𝐝𝐮𝐫𝐚𝐭𝐢𝐨𝐧:</b> <code>{dur_label}</code>" if dur_label else ""),
            reply_markup=btn,
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
        await dispatch_mod_log(client, message.chat, "RESTRICT_MEDIA", message.from_user, target, dur_label)
    except Exception as e:
        await message.reply_text(f" <b>𝐫𝐞s𝐭𝐫𝐢𝐜𝐭 𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command(["approve", "trust"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_approve_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, "can_restrict_members", "can_restrict_members"
    )
    if not ok:
        return

    target, _ = await resolve_target_user_and_reason(client, message)
    if not target:
        return await message.reply_text(
            " <b>𝐮s𝐚𝐠𝐞:</b> 𝐫𝐞𝐩𝐥𝐲 𝐭𝐨 𝐚 𝐮s𝐞𝐫 𝐨𝐫 <code>/approve @user</code>\n"
            "<i>𝐚𝐩𝐩𝐫𝐨𝐯𝐞s 𝐚 𝐩𝐞𝐧𝐝𝐢𝐧𝐠 𝐣𝐨𝐢𝐧 𝐫𝐞𝐪𝐮𝐞s𝐭 𝐚𝐧𝐝 𝐞x𝐞𝐦𝐩𝐭s 𝐭𝐡𝐞 𝐮s𝐞𝐫 𝐟𝐫𝐨𝐦 𝐠𝐫𝐨𝐮𝐩 𝐥𝐨𝐜𝐤s &amp; 𝐚𝐧𝐭𝐢-𝐟𝐥𝐨𝐨𝐝.</i>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    try:
        await client.approve_chat_join_request(message.chat.id, target.id)
    except Exception:
        pass

    await db.add_approved_user(message.chat.id, target.id)
    await message.reply_text(
        f" <b>𝐮s𝐞𝐫 𝐚𝐩𝐩𝐫𝐨𝐯𝐞𝐝 &amp; 𝐰𝐡𝐢𝐭𝐞𝐥𝐢s𝐭𝐞𝐝!</b>\n"
        f"• <b>𝐮s𝐞𝐫:</b> {target.mention} (<code>{target.id}</code>)\n"
        f"• <b>𝐩𝐫𝐢𝐯𝐢𝐥𝐞𝐠𝐞:</b> <code>𝐞x𝐞𝐦𝐩𝐭 𝐟𝐫𝐨𝐦 𝐥𝐨𝐜𝐤s, 𝐚𝐧𝐭𝐢-𝐟𝐥𝐨𝐨𝐝 &amp; 𝐚𝐧𝐭𝐢-s𝐩𝐚𝐦</code>",
        quote=True,
        parse_mode=enums.ParseMode.HTML,
    )
    await dispatch_mod_log(client, message.chat, "APPROVE_USER", message.from_user, target)


@Client.on_message(filters.command(["unapprove", "untrust", "decline"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_unapprove_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, "can_restrict_members", "can_restrict_members"
    )
    if not ok:
        return

    target, _ = await resolve_target_user_and_reason(client, message)
    if not target:
        return await message.reply_text(" <b>𝐮s𝐚𝐠𝐞:</b> 𝐫𝐞𝐩𝐥𝐲 𝐭𝐨 𝐚 𝐮s𝐞𝐫 𝐨𝐫 <code>/unapprove @user</code>", quote=True, parse_mode=enums.ParseMode.HTML)

    try:
        await client.decline_chat_join_request(message.chat.id, target.id)
    except Exception:
        pass

    await db.remove_approved_user(message.chat.id, target.id)
    await message.reply_text(
        f" <b>𝐮s𝐞𝐫 𝐮𝐧𝐚𝐩𝐩𝐫𝐨𝐯𝐞𝐝 / 𝐝𝐞𝐜𝐥𝐢𝐧𝐞𝐝!</b>\n"
        f"• <b>𝐮s𝐞𝐫:</b> {target.mention} (<code>{target.id}</code>)",
        quote=True,
        parse_mode=enums.ParseMode.HTML,
    )
    await dispatch_mod_log(client, message.chat, "UNAPPROVE_USER", message.from_user, target)


@Client.on_message(filters.command(["approved", "trusted"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_approved_list_cmd(client: Client, message: Message):
    if message.chat.type not in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP):
        return await message.reply_text(" <b>𝐮s𝐞 𝐭𝐡𝐢s 𝐜𝐨𝐦𝐦𝐚𝐧𝐝 𝐢𝐧s𝐢𝐝𝐞 𝐚 𝐠𝐫𝐨𝐮𝐩!</b>", quote=True, parse_mode=enums.ParseMode.HTML)

    cfg = await db.get_helpdesk_config(message.chat.id)
    approved = cfg.get("approved_users", [])
    if not approved:
        return await message.reply_text(" <b>𝐧𝐨 𝐚𝐩𝐩𝐫𝐨𝐯𝐞𝐝/𝐰𝐡𝐢𝐭𝐞𝐥𝐢s𝐭𝐞𝐝 𝐮s𝐞𝐫s 𝐢𝐧 𝐭𝐡𝐢s 𝐠𝐫𝐨𝐮𝐩.</b>", quote=True, parse_mode=enums.ParseMode.HTML)

    lines = [f" <b>𝐚𝐩𝐩𝐫𝐨𝐯𝐞𝐝 𝐦𝐞𝐦𝐛𝐞𝐫s ({len(approved)})</b>\n━━━━━━━━━━━━━━━━━━━━━━"]
    for idx, uid in enumerate(approved[:40], 1):
        lines.append(f"{idx}. <a href='tg://user?id={uid}'>𝐮s𝐞𝐫 {uid}</a> (<code>{uid}</code>)")
    await message.reply_text("\n".join(lines), quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("del", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_del_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, "can_delete_messages", "can_delete_messages"
    )
    if not ok:
        return
    if not message.reply_to_message:
        return await message.reply_text(" <b>𝐮s𝐚𝐠𝐞:</b> 𝐫𝐞𝐩𝐥𝐲 𝐭𝐨 𝐚 𝐦𝐞ss𝐚𝐠𝐞 𝐰𝐢𝐭𝐡 <code>/del</code> 𝐭𝐨 𝐝𝐞𝐥𝐞𝐭𝐞 𝐢𝐭.", quote=True, parse_mode=enums.ParseMode.HTML)
    try:
        await client.delete_messages(message.chat.id, [message.reply_to_message.id, message.id])
    except Exception as e:
        await message.reply_text(f" <b>𝐝𝐞𝐥𝐞𝐭𝐞 𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("purge", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_purge_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, "can_delete_messages", "can_delete_messages"
    )
    if not ok:
        return

    if not message.reply_to_message:
        return await message.reply_text(
            " <b>𝐮s𝐚𝐠𝐞:</b> 𝐫𝐞𝐩𝐥𝐲 𝐭𝐨 𝐭𝐡𝐞 𝐨𝐥𝐝𝐞s𝐭 𝐦𝐞ss𝐚𝐠𝐞 𝐲𝐨𝐮 𝐰𝐚𝐧𝐭 𝐭𝐨 𝐝𝐞𝐥𝐞𝐭𝐞 𝐰𝐢𝐭𝐡 <code>/purge</code> (𝐨𝐫 <code>/purge 20</code>).",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    start_id = message.reply_to_message.id
    end_id = message.id
    if len(message.command) >= 2 and message.command[1].isdigit():
        count_req = min(200, max(1, int(message.command[1])))
        end_id = min(end_id, start_id + count_req)

    total_span = max(1, end_id - start_id + 1)
    if total_span > 25:
        pid = f"{message.chat.id}_{start_id}_{end_id}"
        _PENDING_PURGES[pid] = {
            "chat_id": message.chat.id,
            "start_id": start_id,
            "end_id": end_id,
            "admin_id": message.from_user.id if message.from_user else 0,
        }
        btn = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(f" 𝐩𝐮𝐫𝐠𝐞 {min(total_span, 200)} 𝐦s𝐠s", callback_data=f"hdesk{HD_SEP}confirm_purge{HD_SEP}{pid}"),
                InlineKeyboardButton(" 𝐜𝐚𝐧𝐜𝐞𝐥", callback_data="close_data"),
            ]
        ])
        return await message.reply_text(
            f" <b>𝐜𝐨𝐧𝐟𝐢𝐫𝐦 𝐛𝐮𝐥𝐤 𝐩𝐮𝐫𝐠𝐞?</b>\n"
            f"• <b>𝐫𝐚𝐧𝐠𝐞:</b> <code>{start_id} → {end_id}</code> (𝐮𝐩 𝐭𝐨 <code>{min(total_span, 200)}</code> 𝐦𝐞ss𝐚𝐠𝐞s)",
            reply_markup=btn,
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    ids = list(range(start_id, end_id + 1))[:100]
    try:
        await client.delete_messages(message.chat.id, ids)
        done = await client.send_message(
            message.chat.id,
            f" <b>𝐩𝐮𝐫𝐠𝐞𝐝 <code>{len(ids)}</code> 𝐦𝐞ss𝐚𝐠𝐞s!</b>",
            parse_mode=enums.ParseMode.HTML,
        )
        await dispatch_mod_log(client, message.chat, "PURGE", message.from_user, extra=f"{len(ids)} messages")
        await asyncio.sleep(4)
        await done.delete()
    except Exception as e:
        await message.reply_text(f" <b>𝐩𝐮𝐫𝐠𝐞 𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("warn", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_warn_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, "can_restrict_members", "can_restrict_members"
    )
    if not ok:
        return

    target, reason = await resolve_target_user_and_reason(client, message)
    if not await validate_moderation_target(client, message, target):
        return

    reason = reason or "Violation of group rules"
    admin_id = message.from_user.id if message.from_user else 0
    count, _ = await db.add_warning(message.chat.id, target.id, reason, admin_id)
    cfg = await db.get_helpdesk_config(message.chat.id)
    limit = int(cfg.get("warn_limit", 3) or 3)
    action = str(cfg.get("warn_action", "ban")).lower()

    if count >= limit:
        await db.reset_warnings(message.chat.id, target.id)
        try:
            if action == "mute":
                await safe_tg_call(client.restrict_chat_member, message.chat.id, target.id, permissions=MUTE_PERMS)
                act_str = " 𝐦𝐮𝐭𝐞𝐝"
            elif action == "kick":
                await safe_tg_call(client.ban_chat_member, message.chat.id, target.id)
                await asyncio.sleep(0.5)
                await safe_tg_call(client.unban_chat_member, message.chat.id, target.id)
                act_str = " 𝐤𝐢𝐜𝐤𝐞𝐝"
            else:
                await safe_tg_call(client.ban_chat_member, message.chat.id, target.id)
                act_str = " 𝐛𝐚𝐧𝐧𝐞𝐝"
        except Exception as e:
            act_str = f" 𝐚𝐜𝐭𝐢𝐨𝐧 𝐟𝐚𝐢𝐥𝐞𝐝 ({e})"

        await message.reply_text(
            f" <b>𝐰𝐚𝐫𝐧𝐢𝐧𝐠 𝐥𝐢𝐦𝐢𝐭 𝐫𝐞𝐚𝐜𝐡𝐞𝐝 ({count}/{limit})!</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"• <b>𝐮s𝐞𝐫:</b> {target.mention} (<code>{target.id}</code>)\n"
            f"• <b>𝐥𝐚s𝐭 𝐫𝐞𝐚s𝐨𝐧:</b> <code>{html.escape(reason)}</code>\n"
            f"• <b>𝐩𝐞𝐧𝐚𝐥𝐭𝐲:</b> <b>{act_str}</b>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
        await dispatch_mod_log(client, message.chat, f"WARN_LIMIT_{action.upper()}", message.from_user, target, reason)
        return

    btn = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(" 𝐫𝐞s𝐞𝐭 𝐰𝐚𝐫𝐧s", callback_data=f"hdesk{HD_SEP}resetwarn{HD_SEP}{target.id}"),
            InlineKeyboardButton(" 𝐛𝐚𝐧 𝐧𝐨𝐰", callback_data=f"hdesk{HD_SEP}ban{HD_SEP}{target.id}"),
        ]
    ])
    await message.reply_text(
        f" <b>𝐮s𝐞𝐫 𝐰𝐚𝐫𝐧𝐞𝐝 ({count}/{limit})!</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"• <b>𝐮s𝐞𝐫:</b> {target.mention} (<code>{target.id}</code>)\n"
        f"• <b>𝐫𝐞𝐚s𝐨𝐧:</b> <code>{html.escape(reason)}</code>\n"
        f"• <b>𝐥𝐢𝐦𝐢𝐭 𝐚𝐜𝐭𝐢𝐨𝐧:</b> <code>{action.upper()} 𝐚𝐭 {limit} 𝐰𝐚𝐫𝐧s</code>",
        reply_markup=btn,
        quote=True,
        parse_mode=enums.ParseMode.HTML,
    )
    await dispatch_mod_log(client, message.chat, f"WARN ({count}/{limit})", message.from_user, target, reason)


@Client.on_message(filters.command(["resetwarn", "resetwarns", "clearwarns", "rmwarn", "unwarn"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_resetwarn_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, "can_restrict_members", "can_restrict_members"
    )
    if not ok:
        return

    cmd = message.command[0].lower()
    target, _ = await resolve_target_user_and_reason(client, message)
    if not target:
        return await message.reply_text(f" <b>𝐮s𝐚𝐠𝐞:</b> 𝐫𝐞𝐩𝐥𝐲 𝐭𝐨 𝐚 𝐮s𝐞𝐫 𝐨𝐫 <code>/{cmd} @user</code>", quote=True, parse_mode=enums.ParseMode.HTML)

    if cmd == "unwarn":
        cfg = await db.get_helpdesk_config(message.chat.id)
        limit = int(cfg.get("warn_limit", 3) or 3)
        rem_cnt, _ = await db.remove_one_warning(message.chat.id, target.id)
        await message.reply_text(
            f" <b>𝐫𝐞𝐦𝐨𝐯𝐞𝐝 1 𝐰𝐚𝐫𝐧𝐢𝐧𝐠 𝐟𝐨𝐫 {target.mention} (<code>{target.id}</code>)!</b> (𝐫𝐞𝐦𝐚𝐢𝐧𝐢𝐧𝐠: <code>{rem_cnt}/{limit}</code>)",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
        await dispatch_mod_log(client, message.chat, f"UNWARN ({rem_cnt}/{limit})", message.from_user, target)
        return

    await db.reset_warnings(message.chat.id, target.id)
    await message.reply_text(
        f" <b>𝐰𝐚𝐫𝐧𝐢𝐧𝐠s 𝐜𝐥𝐞𝐚𝐫𝐞𝐝 𝐟𝐨𝐫 {target.mention} (<code>{target.id}</code>)!</b>",
        quote=True,
        parse_mode=enums.ParseMode.HTML,
    )
    await dispatch_mod_log(client, message.chat, "RESET_WARNINGS", message.from_user, target)


@Client.on_message(filters.command(["warnings", "warns"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_warnings_cmd(client: Client, message: Message):
    if message.chat.type not in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP):
        return await message.reply_text(" <b>𝐮s𝐞 𝐭𝐡𝐢s 𝐜𝐨𝐦𝐦𝐚𝐧𝐝 𝐢𝐧s𝐢𝐝𝐞 𝐚 𝐠𝐫𝐨𝐮𝐩!</b>", quote=True, parse_mode=enums.ParseMode.HTML)

    target, _ = await resolve_target_user_and_reason(client, message)
    if not target:
        target = message.from_user
    if not target:
        return

    wdoc = await db.get_warnings(message.chat.id, target.id)
    cfg = await db.get_helpdesk_config(message.chat.id)
    limit = int(cfg.get("warn_limit", 3) or 3)
    count = int(wdoc.get("count", 0))
    reasons = wdoc.get("reasons", [])

    if count == 0:
        return await message.reply_text(
            f" <b>{target.mention} 𝐡𝐚s <code>0/{limit}</code> 𝐰𝐚𝐫𝐧𝐢𝐧𝐠s 𝐢𝐧 𝐭𝐡𝐢s 𝐠𝐫𝐨𝐮𝐩.</b>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    r_lines = [
        f"{idx}. <code>{html.escape(r.get('reason', 'N/A'))}</code>"
        for idx, r in enumerate(reasons[-10:], 1)
    ]
    await message.reply_text(
        f" <b>𝐰𝐚𝐫𝐧𝐢𝐧𝐠 𝐡𝐢s𝐭𝐨𝐫𝐲 𝐟𝐨𝐫 {target.mention}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"• <b>𝐜𝐨𝐮𝐧𝐭:</b> <code>{count}/{limit}</code>\n"
        f"• <b>𝐩𝐞𝐧𝐚𝐥𝐭𝐲 𝐦𝐨𝐝𝐞:</b> <code>{cfg.get('warn_action', 'ban').upper()}</code>\n\n"
        f"<b> 𝐫𝐞𝐚s𝐨𝐧s:</b>\n" + "\n".join(r_lines),
        quote=True,
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_message(filters.command(["setwarnlimit", "warnlimit"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_setwarnlimit_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(client, message, "can_restrict_members", "can_restrict_members")
    if not ok:
        return
    if len(message.command) < 2 or not message.command[1].isdigit():
        return await message.reply_text(" <b>𝐮s𝐚𝐠𝐞:</b> <code>/setwarnlimit 3</code> (1–20)", quote=True, parse_mode=enums.ParseMode.HTML)
    lim = max(1, min(20, int(message.command[1])))
    await db.update_helpdesk_config(message.chat.id, {"warn_limit": lim})
    await message.reply_text(f" <b>𝐰𝐚𝐫𝐧𝐢𝐧𝐠 𝐥𝐢𝐦𝐢𝐭 s𝐞𝐭 𝐭𝐨:</b> <code>{lim}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command(["setwarnmode", "warnmode"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_setwarnmode_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(client, message, "can_restrict_members", "can_restrict_members")
    if not ok:
        return
    if len(message.command) < 2 or message.command[1].lower() not in ("ban", "mute", "kick"):
        return await message.reply_text(" <b>𝐮s𝐚𝐠𝐞:</b> <code>/setwarnmode &lt;ban|mute|kick&gt;</code>", quote=True, parse_mode=enums.ParseMode.HTML)
    mode = message.command[1].lower()
    await db.update_helpdesk_config(message.chat.id, {"warn_action": mode})
    await message.reply_text(f" <b>𝐰𝐚𝐫𝐧𝐢𝐧𝐠 𝐩𝐞𝐧𝐚𝐥𝐭𝐲 𝐦𝐨𝐝𝐞 s𝐞𝐭 𝐭𝐨:</b> <code>{mode.upper()}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("lock", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_lock_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, "can_delete_messages", "can_restrict_members"
    )
    if not ok:
        return

    if len(message.command) < 2:
        return await message.reply_text(
            " <b>𝐮s𝐚𝐠𝐞:</b> <code>/lock &lt;type&gt;</code>\n"
            f"<b>s𝐮𝐩𝐩𝐨𝐫𝐭𝐞𝐝 𝐭𝐲𝐩𝐞s:</b> <code>{', '.join(SUPPORTED_LOCK_TYPES)}</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    ltype = message.command[1].lower().strip()
    if ltype not in SUPPORTED_LOCK_TYPES:
        return await message.reply_text(
            f" <b>𝐮𝐧𝐤𝐧𝐨𝐰𝐧 𝐥𝐨𝐜𝐤 𝐭𝐲𝐩𝐞!</b>\n<b>s𝐮𝐩𝐩𝐨𝐫𝐭𝐞𝐝:</b> <code>{', '.join(SUPPORTED_LOCK_TYPES)}</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    await db.set_group_lock(message.chat.id, ltype, True)
    if ltype == "all":
        try:
            await client.set_chat_permissions(message.chat.id, MUTE_PERMS)
        except Exception:
            pass
    await message.reply_text(
        f" <b>𝐥𝐨𝐜𝐤𝐞𝐝 <code>{ltype.upper()}</code> 𝐢𝐧 𝐭𝐡𝐢s 𝐠𝐫𝐨𝐮𝐩!</b>\n"
        "<i>𝐧𝐨𝐧-𝐚𝐝𝐦𝐢𝐧 𝐚𝐧𝐝 𝐮𝐧𝐚𝐩𝐩𝐫𝐨𝐯𝐞𝐝 𝐦𝐞ss𝐚𝐠𝐞s 𝐦𝐚𝐭𝐜𝐡𝐢𝐧𝐠 𝐭𝐡𝐢s 𝐭𝐲𝐩𝐞 𝐰𝐢𝐥𝐥 𝐛𝐞 𝐚𝐮𝐭𝐨-𝐝𝐞𝐥𝐞𝐭𝐞𝐝.</i>",
        quote=True,
        parse_mode=enums.ParseMode.HTML,
    )
    await dispatch_mod_log(client, message.chat, f"LOCK_{ltype.upper()}", message.from_user)


@Client.on_message(filters.command("unlock", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_unlock_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, "can_delete_messages", "can_restrict_members"
    )
    if not ok:
        return

    if len(message.command) < 2:
        return await message.reply_text(
            " <b>𝐮s𝐚𝐠𝐞:</b> <code>/unlock &lt;type&gt;</code>\n"
            f"<b>s𝐮𝐩𝐩𝐨𝐫𝐭𝐞𝐝 𝐭𝐲𝐩𝐞s:</b> <code>{', '.join(SUPPORTED_LOCK_TYPES)}</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    ltype = message.command[1].lower().strip()
    if ltype not in SUPPORTED_LOCK_TYPES:
        return await message.reply_text(
            f" <b>𝐮𝐧𝐤𝐧𝐨𝐰𝐧 𝐥𝐨𝐜𝐤 𝐭𝐲𝐩𝐞!</b>\n<b>s𝐮𝐩𝐩𝐨𝐫𝐭𝐞𝐝:</b> <code>{', '.join(SUPPORTED_LOCK_TYPES)}</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    await db.set_group_lock(message.chat.id, ltype, False)
    if ltype == "all":
        try:
            await client.set_chat_permissions(message.chat.id, UNMUTE_PERMS)
        except Exception:
            pass
    await message.reply_text(
        f" <b>𝐮𝐧𝐥𝐨𝐜𝐤𝐞𝐝 <code>{ltype.upper()}</code> 𝐢𝐧 𝐭𝐡𝐢s 𝐠𝐫𝐨𝐮𝐩!</b>",
        quote=True,
        parse_mode=enums.ParseMode.HTML,
    )
    await dispatch_mod_log(client, message.chat, f"UNLOCK_{ltype.upper()}", message.from_user)


@Client.on_message(filters.command("locks", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_locks_cmd(client: Client, message: Message):
    if message.chat.type not in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP):
        return await message.reply_text(" <b>𝐮s𝐞 𝐭𝐡𝐢s 𝐜𝐨𝐦𝐦𝐚𝐧𝐝 𝐢𝐧s𝐢𝐝𝐞 𝐚 𝐠𝐫𝐨𝐮𝐩!</b>", quote=True, parse_mode=enums.ParseMode.HTML)

    cfg = await db.get_helpdesk_config(message.chat.id)
    locks = cfg.get("locks", {})
    lines = [
        f" <b>𝐠𝐫𝐨𝐮𝐩 s𝐞𝐜𝐮𝐫𝐢𝐭𝐲 𝐥𝐨𝐜𝐤s — {html.escape(message.chat.title or 'Group')}</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━"
    ]
    for k in SUPPORTED_LOCK_TYPES:
        state = " 𝐥𝐨𝐜𝐤𝐞𝐝" if locks.get(k) else " 𝐨𝐩𝐞𝐧"
        lines.append(f"• <code>{k:<10}</code> : <b>{state}</b>")
    lines.append("\n <i>𝐭𝐨𝐠𝐠𝐥𝐞 𝐯𝐢𝐚 <code>/lock &lt;type&gt;</code>, <code>/unlock &lt;type&gt;</code>, 𝐨𝐫 <code>/helpdesk</code>!</i>")
    await message.reply_text("\n".join(lines), quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command(["setflood", "antiflood"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_antiflood_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, "can_restrict_members", "can_restrict_members"
    )
    if not ok:
        return

    cfg = await db.get_helpdesk_config(message.chat.id)
    if len(message.command) < 2:
        enabled = cfg.get("antiflood_enabled", False)
        return await message.reply_text(
            f" <b>𝐚𝐧𝐭𝐢-𝐟𝐥𝐨𝐨𝐝 𝐩𝐫𝐨𝐭𝐞𝐜𝐭𝐢𝐨𝐧 s𝐭𝐚𝐭𝐮s</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"• <b>s𝐭𝐚𝐭𝐮s:</b> <code>{' 𝐞𝐧𝐚𝐛𝐥𝐞𝐝' if enabled else ' 𝐝𝐢s𝐚𝐛𝐥𝐞𝐝'}</code>\n"
            f"• <b>𝐭𝐡𝐫𝐞s𝐡𝐨𝐥𝐝:</b> <code>{cfg.get('flood_limit', 5)} 𝐦s𝐠s / {cfg.get('flood_window', 5)}s</code>\n"
            f"• <b>𝐩𝐞𝐧𝐚𝐥𝐭𝐲:</b> <code>{cfg.get('flood_action', 'mute').upper()}</code>\n\n"
            " <b>𝐮s𝐚𝐠𝐞:</b>\n"
            "• <code>/antiflood on</code> 𝐨𝐫 <code>/antiflood off</code>\n"
            "• <code>/setflood 5 5 mute</code> (5 𝐦s𝐠s 𝐢𝐧 5s → 𝐦𝐮𝐭𝐞/𝐛𝐚𝐧/𝐤𝐢𝐜𝐤)",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    arg1 = message.command[1].lower()
    if arg1 in ("on", "enable", "true"):
        await db.update_helpdesk_config(message.chat.id, {"antiflood_enabled": True})
        return await message.reply_text(" <b>𝐚𝐧𝐭𝐢-𝐟𝐥𝐨𝐨𝐝 𝐩𝐫𝐨𝐭𝐞𝐜𝐭𝐢𝐨𝐧 𝐞𝐧𝐚𝐛𝐥𝐞𝐝!</b>", quote=True, parse_mode=enums.ParseMode.HTML)
    if arg1 in ("off", "disable", "false"):
        await db.update_helpdesk_config(message.chat.id, {"antiflood_enabled": False})
        return await message.reply_text(" <b>𝐚𝐧𝐭𝐢-𝐟𝐥𝐨𝐨𝐝 𝐩𝐫𝐨𝐭𝐞𝐜𝐭𝐢𝐨𝐧 𝐝𝐢s𝐚𝐛𝐥𝐞𝐝!</b>", quote=True, parse_mode=enums.ParseMode.HTML)

    if arg1.isdigit():
        flimit = max(3, min(30, int(arg1)))
        fwin = max(2, min(60, int(message.command[2]))) if (len(message.command) >= 3 and message.command[2].isdigit()) else 5
        faction = message.command[3].lower() if (len(message.command) >= 4 and message.command[3].lower() in ("mute", "ban", "kick")) else "mute"
        await db.update_helpdesk_config(
            message.chat.id,
            {
                "antiflood_enabled": True,
                "flood_limit": flimit,
                "flood_window": fwin,
                "flood_action": faction,
            },
        )
        return await message.reply_text(
            f" <b>𝐚𝐧𝐭𝐢-𝐟𝐥𝐨𝐨𝐝 𝐜𝐨𝐧𝐟𝐢𝐠𝐮𝐫𝐞𝐝!</b>\n"
            f"• <b>𝐥𝐢𝐦𝐢𝐭:</b> <code>{flimit} 𝐦𝐞ss𝐚𝐠𝐞s 𝐢𝐧 {fwin}s</code>\n"
            f"• <b>𝐚𝐜𝐭𝐢𝐨𝐧:</b> <code>{faction.upper()}</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )


@Client.on_message(filters.command("spam", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_spam_cmd(client: Client, message: Message):
    """Configure Anti-Spam repeated message detector (/spam on|off, /spam limit <2-20>, /spam window <5-600>)."""
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, "can_restrict_members", "can_restrict_members"
    )
    if not ok:
        return

    cfg = await db.get_helpdesk_config(message.chat.id)
    if len(message.command) < 2:
        enabled = bool(cfg.get("antidup_enabled", False))
        s_lim = int(cfg.get("spam_limit", 3) or 3)
        s_win = int(cfg.get("spam_window", 30) or 30)
        return await message.reply_text(
            f" <b>𝐚𝐧𝐭𝐢-s𝐩𝐚𝐦 (𝐫𝐞𝐩𝐞𝐚𝐭𝐞𝐝 𝐦𝐞ss𝐚𝐠𝐞) s𝐭𝐚𝐭𝐮s</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"• <b>s𝐭𝐚𝐭𝐮s:</b> <code>{' 𝐨𝐧' if enabled else ' 𝐨𝐟𝐟'}</code>\n"
            f"• <b>𝐥𝐢𝐦𝐢𝐭:</b> <code>{s_lim} identical messages</code>\n"
            f"• <b>𝐰𝐢𝐧𝐝𝐨𝐰:</b> <code>{s_win} seconds</code>\n"
            f"• <b>𝐩𝐞𝐧𝐚𝐥𝐭𝐲:</b> <code>Warn first, then Ban</code>\n\n"
            " <b>𝐮s𝐚𝐠𝐞:</b>\n"
            "• <code>/spam on</code> 𝐨𝐫 <code>/spam off</code>\n"
            "• <code>/spam limit &lt;2-20&gt;</code>\n"
            "• <code>/spam window &lt;5-600&gt;</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    sub = message.command[1].lower().strip()
    if sub in ("on", "enable", "true", "1"):
        await db.update_helpdesk_config(message.chat.id, {"antidup_enabled": True, "antispam_enabled": True})
        return await message.reply_text(
            " <b>𝐚𝐧𝐭𝐢-s𝐩𝐚𝐦 𝐞𝐧𝐚𝐛𝐥𝐞𝐝!</b> 𝐫𝐞𝐩𝐞𝐚𝐭𝐢𝐧𝐠 𝐢𝐝𝐞𝐧𝐭𝐢𝐜𝐚𝐥 𝐦𝐞ss𝐚𝐠𝐞s 𝐰𝐢𝐥𝐥 𝐰𝐚𝐫𝐧, 𝐭𝐡𝐞𝐧 𝐛𝐚𝐧.",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
    if sub in ("off", "disable", "false", "0"):
        await db.update_helpdesk_config(message.chat.id, {"antidup_enabled": False})
        return await message.reply_text(
            " <b>𝐚𝐧𝐭𝐢-s𝐩𝐚𝐦 𝐝𝐢s𝐚𝐛𝐥𝐞𝐝!</b>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
    if sub == "limit":
        if len(message.command) < 3 or not message.command[2].isdigit():
            return await message.reply_text(" <b>𝐮s𝐚𝐠𝐞:</b> <code>/spam limit &lt;2-20&gt;</code>", quote=True, parse_mode=enums.ParseMode.HTML)
        lim = max(2, min(20, int(message.command[2])))
        await db.update_helpdesk_config(message.chat.id, {"antidup_enabled": True, "spam_limit": lim})
        return await message.reply_text(f" <b>𝐚𝐧𝐭𝐢-s𝐩𝐚𝐦 𝐥𝐢𝐦𝐢𝐭 s𝐞𝐭 𝐭𝐨:</b> <code>{lim} identical messages</code>", quote=True, parse_mode=enums.ParseMode.HTML)
    if sub == "window":
        if len(message.command) < 3 or not message.command[2].isdigit():
            return await message.reply_text(" <b>𝐮s𝐚𝐠𝐞:</b> <code>/spam window &lt;5-600&gt;</code>", quote=True, parse_mode=enums.ParseMode.HTML)
        win = max(5, min(600, int(message.command[2])))
        await db.update_helpdesk_config(message.chat.id, {"antidup_enabled": True, "spam_window": win})
        return await message.reply_text(f" <b>𝐚𝐧𝐭𝐢-s𝐩𝐚𝐦 𝐰𝐢𝐧𝐝𝐨𝐰 s𝐞𝐭 𝐭𝐨:</b> <code>{win} seconds</code>", quote=True, parse_mode=enums.ParseMode.HTML)

    return await message.reply_text(
        " <b>𝐮s𝐚𝐠𝐞:</b> <code>/spam on|off</code>, <code>/spam limit &lt;2-20&gt;</code>, 𝐨𝐫 <code>/spam window &lt;5-600&gt;</code>",
        quote=True,
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_message(filters.command(["raidmode", "antiraid", "emergency"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_raidmode_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, "can_restrict_members", "can_restrict_members"
    )
    if not ok:
        return

    cfg = await db.get_helpdesk_config(message.chat.id)
    curr = bool(cfg.get("raid_mode", False))
    if len(message.command) >= 2:
        a = message.command[1].lower()
        new_val = a in ("on", "enable", "true", "1")
    else:
        new_val = not curr

    await db.update_helpdesk_config(message.chat.id, {"raid_mode": new_val, "emergency_mode": new_val})
    await message.reply_text(
        f" <b>𝐚𝐧𝐭𝐢-𝐫𝐚𝐢𝐝 &amp; 𝐞𝐦𝐞𝐫𝐠𝐞𝐧𝐜𝐲 𝐦𝐨𝐝𝐞: {' 𝐚𝐜𝐭𝐢𝐯𝐞' if new_val else ' 𝐨𝐟𝐟'}</b>\n"
        + (
            "<i>𝐧𝐞𝐰 𝐣𝐨𝐢𝐧𝐢𝐧𝐠 𝐚𝐜𝐜𝐨𝐮𝐧𝐭s 𝐰𝐢𝐥𝐥 𝐛𝐞 𝐚𝐮𝐭𝐨𝐦𝐚𝐭𝐢𝐜𝐚𝐥𝐥𝐲 𝐫𝐞s𝐭𝐫𝐢𝐜𝐭𝐞𝐝 𝐮𝐧𝐭𝐢𝐥 𝐫𝐚𝐢𝐝 𝐦𝐨𝐝𝐞 𝐢s 𝐭𝐮𝐫𝐧𝐞𝐝 𝐨𝐟𝐟.</i>"
            if new_val
            else "<i>𝐧𝐨𝐫𝐦𝐚𝐥 𝐦𝐞𝐦𝐛𝐞𝐫 𝐣𝐨𝐢𝐧𝐢𝐧𝐠 𝐫𝐞s𝐭𝐨𝐫𝐞𝐝.</i>"
        ),
        quote=True,
        parse_mode=enums.ParseMode.HTML,
    )
    await dispatch_mod_log(client, message.chat, f"RAID_MODE_{'ON' if new_val else 'OFF'}", message.from_user)


@Client.on_message(filters.command(["welcome", "setwelcome", "resetwelcome", "setgoodbye"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_welcome_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(client, message, None, "can_change_info", require_bot_admin=False)
    if not ok:
        return

    cmd = message.command[0].lower()
    if cmd == "welcome":
        cfg = await db.get_helpdesk_config(message.chat.id)
        if len(message.command) < 2:
            st = " 𝐨𝐧" if cfg.get("welcome_enabled", True) else " 𝐨𝐟𝐟"
            return await message.reply_text(
                f" <b>𝐰𝐞𝐥𝐜𝐨𝐦𝐞 s𝐭𝐚𝐭𝐮s:</b> <code>{st}</code>\n"
                f"• <b>𝐭𝐞𝐦𝐩𝐥𝐚𝐭𝐞:</b> <code>{html.escape(str(cfg.get('welcome_text', '')))}</code>\n"
                f"• <b>𝐩𝐥𝐚𝐜𝐞𝐡𝐨𝐥𝐝𝐞𝐫s:</b> <code>{{mention}} {{first}} {{chat}} {{id}} {{count}}</code>\n\n"
                " <b>𝐮s𝐚𝐠𝐞:</b> <code>/welcome on|off</code>, <code>/setwelcome &lt;text&gt;</code>, <code>/resetwelcome</code>",
                quote=True,
                parse_mode=enums.ParseMode.HTML,
            )
        arg_w = message.command[1].lower().strip()
        en = arg_w in ("on", "enable", "true", "1", "yes")
        await db.update_helpdesk_config(message.chat.id, {"welcome_enabled": en})
        return await message.reply_text(
            f" <b>𝐰𝐞𝐥𝐜𝐨𝐦𝐞 𝐦𝐞ss𝐚𝐠𝐞s:</b> <code>{' 𝐞𝐧𝐚𝐛𝐥𝐞𝐝' if en else ' 𝐝𝐢s𝐚𝐛𝐥𝐞𝐝'}</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    if cmd == "resetwelcome":
        default_cfg = db.default_helpdesk_group_config(message.chat.id)
        await db.update_helpdesk_config(
            message.chat.id,
            {"welcome_enabled": True, "welcome_text": default_cfg["welcome_text"]},
        )
        return await message.reply_text(" <b>𝐰𝐞𝐥𝐜𝐨𝐦𝐞 𝐦𝐞ss𝐚𝐠𝐞 𝐫𝐞s𝐞𝐭 𝐭𝐨 𝐝𝐞𝐟𝐚𝐮𝐥𝐭!</b>", quote=True, parse_mode=enums.ParseMode.HTML)

    if len(message.command) < 2:
        return await message.reply_text(
            f" <b>𝐮s𝐚𝐠𝐞:</b> <code>/{cmd} Welcome {{mention}} to {{chat_title}}!</code> (𝐨𝐫 <code>/{cmd} off</code>)",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    raw_val = message.text.split(None, 1)[1].strip()
    is_off = raw_val.lower() in ("off", "disable", "false")
    if cmd == "setgoodbye":
        if is_off:
            await db.update_helpdesk_config(message.chat.id, {"goodbye_enabled": False})
            return await message.reply_text(" <b>𝐠𝐨𝐨𝐝𝐛𝐲𝐞 𝐦𝐞ss𝐚𝐠𝐞s 𝐝𝐢s𝐚𝐛𝐥𝐞𝐝!</b>", quote=True, parse_mode=enums.ParseMode.HTML)
        await db.update_helpdesk_config(message.chat.id, {"goodbye_enabled": True, "goodbye_text": raw_val})
        return await message.reply_text(" <b>𝐠𝐨𝐨𝐝𝐛𝐲𝐞 𝐦𝐞ss𝐚𝐠𝐞 s𝐚𝐯𝐞𝐝!</b>", quote=True, parse_mode=enums.ParseMode.HTML)

    if is_off:
        await db.update_helpdesk_config(message.chat.id, {"welcome_enabled": False})
        return await message.reply_text(" <b>𝐰𝐞𝐥𝐜𝐨𝐦𝐞 𝐦𝐞ss𝐚𝐠𝐞s 𝐝𝐢s𝐚𝐛𝐥𝐞𝐝!</b>", quote=True, parse_mode=enums.ParseMode.HTML)

    await db.update_helpdesk_config(message.chat.id, {"welcome_enabled": True, "welcome_text": raw_val})
    await message.reply_text(" <b>𝐜𝐮s𝐭𝐨𝐦 𝐰𝐞𝐥𝐜𝐨𝐦𝐞 𝐦𝐞ss𝐚𝐠𝐞 s𝐚𝐯𝐞𝐝!</b>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command(["setrules", "clearrules"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_setrules_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(client, message, None, "can_change_info", require_bot_admin=False)
    if not ok:
        return
    cmd = message.command[0].lower()
    if cmd == "clearrules":
        await db.update_helpdesk_config(message.chat.id, {"rules_text": ""})
        return await message.reply_text(" <b>𝐠𝐫𝐨𝐮𝐩 𝐫𝐮𝐥𝐞s 𝐜𝐥𝐞𝐚𝐫𝐞𝐝!</b>", quote=True, parse_mode=enums.ParseMode.HTML)
    if len(message.command) < 2:
        return await message.reply_text(" <b>𝐮s𝐚𝐠𝐞:</b> <code>/setrules 1. Be respectful...</code> (𝐨𝐫 <code>/clearrules</code>)", quote=True, parse_mode=enums.ParseMode.HTML)
    rules_txt = message.text.split(None, 1)[1].strip()
    await db.update_helpdesk_config(message.chat.id, {"rules_text": rules_txt})
    await message.reply_text(" <b>𝐠𝐫𝐨𝐮𝐩 𝐫𝐮𝐥𝐞s 𝐮𝐩𝐝𝐚𝐭𝐞𝐝!</b> 𝐦𝐞𝐦𝐛𝐞𝐫s 𝐜𝐚𝐧 𝐯𝐢𝐞𝐰 𝐭𝐡𝐞𝐦 𝐰𝐢𝐭𝐡 <code>/rules</code>.", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("rules", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_rules_cmd(client: Client, message: Message):
    if message.chat.type not in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP):
        return await message.reply_text(" <b>𝐮s𝐞 𝐭𝐡𝐢s 𝐜𝐨𝐦𝐦𝐚𝐧𝐝 𝐢𝐧s𝐢𝐝𝐞 𝐚 𝐠𝐫𝐨𝐮𝐩!</b>", quote=True, parse_mode=enums.ParseMode.HTML)
    cfg = await db.get_helpdesk_config(message.chat.id)
    rules_txt = cfg.get("rules_text") or " 𝐧𝐨 𝐫𝐮𝐥𝐞s 𝐜𝐨𝐧𝐟𝐢𝐠𝐮𝐫𝐞𝐝 𝐲𝐞𝐭."
    r_btn_spec = (cfg.get("rules_button") or "").strip()
    r_kb = None
    if r_btn_spec and "|" in r_btn_spec:
        lbl, url = [x.strip() for x in r_btn_spec.split("|", 1)]
        if lbl and url.startswith(("http://", "https://", "tg://")):
            r_kb = InlineKeyboardMarkup([[InlineKeyboardButton(lbl, url=url)]])
    await message.reply_text(
        f" <b>𝐫𝐮𝐥𝐞s 𝐟𝐨𝐫 {html.escape(message.chat.title or 'Group')}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n{rules_txt}",
        reply_markup=r_kb,
        quote=True,
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_message(filters.command(["setlog", "unsetlog"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_setlog_cmd(client: Client, message: Message):
    ok, _, _, _ = await verify_group_and_permissions(client, message, None, "can_change_info", require_bot_admin=False)
    if not ok:
        return

    cmd = message.command[0].lower()
    if cmd == "unsetlog":
        await db.update_helpdesk_config(message.chat.id, {"log_channel": 0})
        return await message.reply_text(" <b>𝐦𝐨𝐝𝐞𝐫𝐚𝐭𝐢𝐨𝐧 𝐥𝐨𝐠 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐮𝐧s𝐞𝐭 𝐟𝐨𝐫 𝐭𝐡𝐢s 𝐠𝐫𝐨𝐮𝐩!</b>", quote=True, parse_mode=enums.ParseMode.HTML)

    if len(message.command) < 2 or not message.command[1].lstrip("-").isdigit():
        return await message.reply_text(
            " <b>𝐮s𝐚𝐠𝐞:</b> <code>/setlog -100xxxxxxxxxx</code> (𝐨𝐫 <code>/unsetlog</code>)",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
    ch_id = int(message.command[1])
    await db.update_helpdesk_config(message.chat.id, {"log_channel": ch_id})
    await message.reply_text(f" <b>𝐦𝐨𝐝𝐞𝐫𝐚𝐭𝐢𝐨𝐧 𝐥𝐨𝐠 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 s𝐞𝐭 𝐭𝐨:</b> <code>{ch_id}</code>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message((filters.command("report", prefixes=COMMAND_PREFIXES) | filters.regex(r"(?i)(?:^|\s)@admins?\b")) & filters.incoming)
async def hd_report_cmd(client: Client, message: Message):
    if message.chat.type not in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP):
        return await message.reply_text(" <b>𝐮s𝐞 <code>/report</code> 𝐢𝐧s𝐢𝐝𝐞 𝐚 𝐠𝐫𝐨𝐮𝐩 𝐛𝐲 𝐫𝐞𝐩𝐥𝐲𝐢𝐧𝐠 𝐭𝐨 𝐚 s𝐮s𝐩𝐢𝐜𝐢𝐨𝐮s 𝐦𝐞ss𝐚𝐠𝐞.</b>", quote=True, parse_mode=enums.ParseMode.HTML)

    if not message.reply_to_message:
        return await message.reply_text(" <b>𝐩𝐥𝐞𝐚s𝐞 𝐫𝐞𝐩𝐥𝐲 𝐭𝐨 𝐭𝐡𝐞 𝐦𝐞ss𝐚𝐠𝐞 𝐲𝐨𝐮 𝐰𝐚𝐧𝐭 𝐭𝐨 𝐫𝐞𝐩𝐨𝐫𝐭 𝐭𝐨 𝐚𝐝𝐦𝐢𝐧s!</b>", quote=True, parse_mode=enums.ParseMode.HTML)

    reported_msg = message.reply_to_message
    reported_user = reported_msg.from_user
    reason = message.text.split(None, 1)[1].strip() if len(message.command) >= 2 else "Suspicious / rule-breaking message"

    admin_mentions: List[str] = []
    try:
        async for mem in client.get_chat_members(message.chat.id, filter=enums.ChatMembersFilter.ADMINISTRATORS):
            if mem.user and not mem.user.is_bot:
                admin_mentions.append(f"<a href='tg://user?id={mem.user.id}'>&#8203;</a>")
    except Exception:
        pass

    btns: List[List[InlineKeyboardButton]] = []
    if reported_user:
        btns.append([
            InlineKeyboardButton(" 𝐝𝐞𝐥𝐞𝐭𝐞 𝐦s𝐠", callback_data=f"hdesk{HD_SEP}delmsg{HD_SEP}{reported_msg.id}"),
            InlineKeyboardButton(" 𝐰𝐚𝐫𝐧", callback_data=f"hdesk{HD_SEP}warn{HD_SEP}{reported_user.id}"),
        ])
        btns.append([
            InlineKeyboardButton(" 𝐦𝐮𝐭𝐞", callback_data=f"hdesk{HD_SEP}mute{HD_SEP}{reported_user.id}"),
            InlineKeyboardButton(" 𝐛𝐚𝐧", callback_data=f"hdesk{HD_SEP}ban{HD_SEP}{reported_user.id}"),
        ])

    await message.reply_text(
        f" <b>𝐦𝐞ss𝐚𝐠𝐞 𝐫𝐞𝐩𝐨𝐫𝐭𝐞𝐝 𝐭𝐨 𝐚𝐝𝐦𝐢𝐧𝐢s𝐭𝐫𝐚𝐭𝐨𝐫s!</b>{''.join(admin_mentions[:15])}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"• <b>𝐫𝐞𝐩𝐨𝐫𝐭𝐞𝐝 𝐛𝐲:</b> {message.from_user.mention if message.from_user else 'Member'}\n"
        f"• <b>𝐨𝐟𝐟𝐞𝐧𝐝𝐞𝐫:</b> {reported_user.mention if reported_user else 'Unknown'}\n"
        f"• <b>𝐫𝐞𝐚s𝐨𝐧:</b> <code>{html.escape(reason)}</code>",
        reply_markup=InlineKeyboardMarkup(btns) if btns else None,
        quote=True,
        parse_mode=enums.ParseMode.HTML,
    )
    await dispatch_mod_log(client, message.chat, "USER_REPORT", message.from_user, reported_user, reason)


@Client.on_message(filters.command(["groupstats", "ginfo", "chatinfo"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_groupstats_cmd(client: Client, message: Message):
    if message.chat.type not in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP):
        return await message.reply_text(" <b>𝐮s𝐞 𝐭𝐡𝐢s 𝐜𝐨𝐦𝐦𝐚𝐧𝐝 𝐢𝐧s𝐢𝐝𝐞 𝐚 𝐠𝐫𝐨𝐮𝐩!</b>", quote=True, parse_mode=enums.ParseMode.HTML)

    wait = await message.reply_text(" <i>𝐠𝐚𝐭𝐡𝐞𝐫𝐢𝐧𝐠 𝐠𝐫𝐨𝐮𝐩 s𝐭𝐚𝐭𝐢s𝐭𝐢𝐜s...</i>", quote=True, parse_mode=enums.ParseMode.HTML)
    try:
        chat_full = await client.get_chat(message.chat.id)
        members_cnt = await client.get_chat_members_count(message.chat.id)
        cfg = await db.get_helpdesk_config(message.chat.id)
        locks = cfg.get("locks", {})
        active_locks = [k for k, v in locks.items() if v]
        logs_recent = await db.get_mod_logs(message.chat.id, limit=50)

        text = (
            f" <b>𝐠𝐫𝐨𝐮𝐩 𝐢𝐧𝐟𝐨𝐫𝐦𝐚𝐭𝐢𝐨𝐧 &amp; s𝐭𝐚𝐭𝐢s𝐭𝐢𝐜s</b> \n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"• <b>𝐭𝐢𝐭𝐥𝐞:</b> <code>{html.escape(chat_full.title or 'Group')}</code>\n"
            f"• <b>𝐜𝐡𝐚𝐭 𝐢𝐝:</b> <code>{chat_full.id}</code>\n"
            f"• <b>𝐮s𝐞𝐫𝐧𝐚𝐦𝐞:</b> {f'@{chat_full.username}' if chat_full.username else '<code>𝐩𝐫𝐢𝐯𝐚𝐭𝐞</code>'}\n"
            f"• <b>𝐦𝐞𝐦𝐛𝐞𝐫s:</b> <code>{members_cnt:,}</code>\n"
            f"• <b>𝐚𝐩𝐩𝐫𝐨𝐯𝐞𝐝 𝐮s𝐞𝐫s:</b> <code>{len(cfg.get('approved_users', []))}</code>\n"
            f"• <b>𝐚𝐜𝐭𝐢𝐯𝐞 𝐥𝐨𝐜𝐤s:</b> <code>{', '.join(active_locks) if active_locks else '𝐧𝐨𝐧𝐞'}</code>\n"
            f"• <b>𝐚𝐧𝐭𝐢-𝐟𝐥𝐨𝐨𝐝:</b> <code>{' 𝐨𝐧' if cfg.get('antiflood_enabled') else ' 𝐨𝐟𝐟'}</code>\n"
            f"• <b>𝐫𝐚𝐢𝐝 𝐦𝐨𝐝𝐞:</b> <code>{' 𝐚𝐜𝐭𝐢𝐯𝐞' if cfg.get('raid_mode') else ' 𝐧𝐨𝐫𝐦𝐚𝐥'}</code>\n"
            f"• <b>𝐰𝐚𝐫𝐧 𝐥𝐢𝐦𝐢𝐭:</b> <code>{cfg.get('warn_limit', 3)} ({cfg.get('warn_action', 'ban').upper()})</code>\n"
            f"• <b>𝐦𝐨𝐝 𝐚𝐜𝐭𝐢𝐨𝐧s 𝐥𝐨𝐠𝐠𝐞𝐝:</b> <code>{len(logs_recent)}</code>"
        )
        if chat_full.description:
            text += f"\n\n <b>𝐝𝐞s𝐜𝐫𝐢𝐩𝐭𝐢𝐨𝐧:</b>\n<i>{html.escape(chat_full.description[:300])}</i>"

        btn = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(" 𝐨𝐩𝐞𝐧 𝐡𝐞𝐥𝐩𝐝𝐞s𝐤", callback_data=f"hdesk{HD_SEP}home"),
                InlineKeyboardButton(" 𝐜𝐥𝐨s𝐞", callback_data="close_data"),
            ]
        ])
        await wait.edit_text(text, reply_markup=btn, parse_mode=enums.ParseMode.HTML)
    except Exception as e:
        await wait.edit_text(f" <b>𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("id", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_id_cmd(client: Client, message: Message):
    if message.chat.type == enums.ChatType.PRIVATE:
        u = message.from_user
        if not u:
            return
        await message.reply_text(
            f"<b>🆔 𝐢𝐝 𝐢𝐧𝐟𝐨𝐫𝐦𝐚𝐭𝐢𝐨𝐧</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"• <b>𝐧𝐚𝐦𝐞:</b> {u.mention}\n"
            f"• <b>𝐮s𝐞𝐫 𝐢𝐝:</b> <code>{u.id}</code>\n"
            f"• <b>𝐮s𝐞𝐫𝐧𝐚𝐦𝐞:</b> {f'@{u.username}' if u.username else '<code>𝐧𝐨𝐧𝐞</code>'}\n"
            f"• <b>𝐝𝐚𝐭𝐚 𝐜𝐞𝐧𝐭𝐞𝐫:</b> <code>{u.dc_id or '𝐧/𝐚'}</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
        return

    out = [
        f"<b>🆔 𝐜𝐡𝐚𝐭 &amp; 𝐦𝐞𝐦𝐛𝐞𝐫 𝐢𝐝</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"• <b>𝐜𝐡𝐚𝐭 𝐭𝐢𝐭𝐥𝐞:</b> <code>{html.escape(message.chat.title or 'Group')}</code>\n"
        f"• <b>𝐜𝐡𝐚𝐭 𝐢𝐝:</b> <code>{message.chat.id}</code>"
    ]
    if message.from_user:
        out.append(f"• <b>𝐲𝐨𝐮𝐫 𝐢𝐝:</b> <code>{message.from_user.id}</code>")
    if message.reply_to_message:
        ru = message.reply_to_message.from_user
        if ru:
            out.append(f"• <b>𝐫𝐞𝐩𝐥𝐢𝐞𝐝 𝐮s𝐞𝐫 𝐢𝐝:</b> <code>{ru.id}</code> ({ru.mention})")
        finfo = get_file_id(message.reply_to_message)
        if finfo:
            out.append(f"• <b>{finfo.message_type} 𝐟𝐢𝐥𝐞_𝐢𝐝:</b> <code>{finfo.file_id}</code>")
    await message.reply_text("\n".join(out), quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command(["info", "userinfo"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_info_cmd(client: Client, message: Message):
    wait = await message.reply_text(" <i>𝐟𝐞𝐭𝐜𝐡𝐢𝐧𝐠 𝐦𝐞𝐦𝐛𝐞𝐫 𝐩𝐫𝐨𝐟𝐢𝐥𝐞...</i>", quote=True, parse_mode=enums.ParseMode.HTML)
    target, _ = await resolve_target_user_and_reason(client, message)
    if not target:
        target = message.from_user
    if not target:
        return await wait.edit_text(" <b>𝐜𝐨𝐮𝐥𝐝 𝐧𝐨𝐭 𝐫𝐞s𝐨𝐥𝐯𝐞 𝐮s𝐞𝐫.</b>", parse_mode=enums.ParseMode.HTML)

    role_str = " 𝐦𝐞𝐦𝐛𝐞𝐫"
    joined_str = "𝐧/𝐚"
    warns_str = "0"
    approved_str = "𝐧𝐨"

    if message.chat.type in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP):
        try:
            mem = await client.get_chat_member(message.chat.id, target.id)
            if mem.status == enums.ChatMemberStatus.OWNER:
                role_str = " 𝐠𝐫𝐨𝐮𝐩 𝐨𝐰𝐧𝐞𝐫"
            elif mem.status == enums.ChatMemberStatus.ADMINISTRATOR:
                role_str = " 𝐚𝐝𝐦𝐢𝐧𝐢s𝐭𝐫𝐚𝐭𝐨𝐫"
            elif mem.status == enums.ChatMemberStatus.RESTRICTED:
                role_str = " 𝐫𝐞s𝐭𝐫𝐢𝐜𝐭𝐞𝐝"
            elif mem.status == enums.ChatMemberStatus.BANNED:
                role_str = " 𝐛𝐚𝐧𝐧𝐞𝐝"
            if mem.joined_date:
                joined_str = mem.joined_date.strftime("%Y-%m-%d %H:%M")
        except Exception:
            pass
        wdoc = await db.get_warnings(message.chat.id, target.id)
        cfg = await db.get_helpdesk_config(message.chat.id)
        warns_str = f"{wdoc.get('count', 0)}/{cfg.get('warn_limit', 3)}"
        approved_str = " 𝐲𝐞s" if await db.is_user_approved(message.chat.id, target.id) else " 𝐧𝐨"

    if is_admin_sync(target.id):
        role_str += " │  𝐦𝐦𝐰 𝐚𝐝𝐦𝐢𝐧"

    text = (
        f" <b>𝐦𝐞𝐦𝐛𝐞𝐫 𝐩𝐫𝐨𝐟𝐢𝐥𝐞 &amp; s𝐭𝐚𝐭𝐮s</b> \n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"• <b>𝐧𝐚𝐦𝐞:</b> {target.mention}\n"
        f"• <b>𝐮s𝐞𝐫 𝐢𝐝:</b> <code>{target.id}</code>\n"
        f"• <b>𝐮s𝐞𝐫𝐧𝐚𝐦𝐞:</b> {f'@{target.username}' if target.username else '<code>𝐧𝐨𝐧𝐞</code>'}\n"
        f"• <b>𝐝𝐜 𝐢𝐝:</b> <code>{target.dc_id or '𝐧/𝐚'}</code>\n"
        f"• <b>s𝐭𝐚𝐭𝐮s:</b> <code>{last_online(target) or '𝐚𝐜𝐭𝐢𝐯𝐞'}</code>\n"
        f"• <b>𝐫𝐨𝐥𝐞:</b> <code>{role_str}</code>\n"
        f"• <b>𝐣𝐨𝐢𝐧𝐞𝐝:</b> <code>{joined_str}</code>\n"
        f"• <b>𝐰𝐚𝐫𝐧𝐢𝐧𝐠s:</b> <code>{warns_str}</code> │ <b>𝐚𝐩𝐩𝐫𝐨𝐯𝐞𝐝:</b> <code>{approved_str}</code>"
    )
    btn = InlineKeyboardMarkup([[InlineKeyboardButton(" 𝐜𝐥𝐨s𝐞", callback_data="close_data")]])
    await wait.edit_text(text, reply_markup=btn, parse_mode=enums.ParseMode.HTML)


def build_helpdesk_menu_view(section: str, cfg: Optional[Dict[str, Any]] = None) -> Tuple[str, InlineKeyboardMarkup]:
    cfg = cfg or {}
    locks = cfg.get("locks", {})
    if section == "admin":
        text = (
            " <b>𝐠𝐫𝐨𝐮𝐩 𝐚𝐝𝐦𝐢𝐧𝐢s𝐭𝐫𝐚𝐭𝐢𝐨𝐧 𝐜𝐨𝐦𝐦𝐚𝐧𝐝s</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━\n"
            "• <code>/promote @user [title]</code> — 𝐩𝐫𝐨𝐦𝐨𝐭𝐞 𝐦𝐞𝐦𝐛𝐞𝐫 𝐭𝐨 𝐚𝐝𝐦𝐢𝐧\n"
            "• <code>/fullpromote @user [title]</code> — 𝐩𝐫𝐨𝐦𝐨𝐭𝐞 𝐰𝐢𝐭𝐡 𝐟𝐮𝐥𝐥 𝐫𝐢𝐠𝐡𝐭s\n"
            "• <code>/demote @user</code> — 𝐫𝐞𝐦𝐨𝐯𝐞 𝐚𝐝𝐦𝐢𝐧 𝐩𝐫𝐢𝐯𝐢𝐥𝐞𝐠𝐞s\n"
            "• <code>/title @admin &lt;title&gt;</code> — s𝐞𝐭 𝐜𝐮s𝐭𝐨𝐦 𝐚𝐝𝐦𝐢𝐧 𝐭𝐢𝐭𝐥𝐞\n"
            "• <code>/pin [loud]</code> — 𝐩𝐢𝐧 𝐫𝐞𝐩𝐥𝐢𝐞𝐝 𝐦𝐞ss𝐚𝐠𝐞\n"
            "• <code>/unpin</code> │ <code>/unpinall</code> — 𝐮𝐧𝐩𝐢𝐧 𝐦𝐞ss𝐚𝐠𝐞(s)\n"
            "• <code>/adminlist</code> │ <code>/staff</code> │ <code>/admins</code> — 𝐥𝐢s𝐭 𝐠𝐫𝐨𝐮𝐩 𝐚𝐝𝐦𝐢𝐧s\n"
            "• <code>/setgtitle &lt;name&gt;</code> — 𝐜𝐡𝐚𝐧𝐠𝐞 𝐠𝐫𝐨𝐮𝐩 𝐭𝐢𝐭𝐥𝐞\n"
            "• <code>/setgdesc &lt;text&gt;</code> — 𝐜𝐡𝐚𝐧𝐠𝐞 𝐠𝐫𝐨𝐮𝐩 𝐝𝐞s𝐜𝐫𝐢𝐩𝐭𝐢𝐨𝐧\n"
            "• <code>/setgpic</code> │ <code>/delgpic</code> — s𝐞𝐭 𝐨𝐫 𝐝𝐞𝐥𝐞𝐭𝐞 𝐠𝐫𝐨𝐮𝐩 𝐩𝐡𝐨𝐭𝐨\n"
            "• <code>/slowmode &lt;seconds&gt;</code> — 𝐜𝐨𝐧𝐟𝐢𝐠𝐮𝐫𝐞 s𝐥𝐨𝐰 𝐦𝐨𝐝𝐞\n"
            "• <code>/invitelink [request]</code> │ <code>/revokelink</code> — 𝐦𝐚𝐧𝐚𝐠𝐞 𝐢𝐧𝐯𝐢𝐭𝐞 𝐥𝐢𝐧𝐤s\n"
            "• <code>/groupstats</code> — 𝐯𝐢𝐞𝐰 𝐠𝐫𝐨𝐮𝐩 𝐢𝐧𝐟𝐨 &amp; s𝐭𝐚𝐭𝐢s𝐭𝐢𝐜s\n"
            "• <code>/gsettings</code> — 𝐢𝐧𝐭𝐞𝐫𝐚𝐜𝐭𝐢𝐯𝐞 𝐠𝐫𝐨𝐮𝐩 𝐟𝐞𝐚𝐭𝐮𝐫𝐞 &amp; 𝐥𝐢𝐦𝐢𝐭 𝐞𝐝𝐢𝐭𝐨𝐫\n"
            "• <code>/editstudio</code> │ <code>/editpost</code> │ <code>/editbuttons</code> — 𝐥𝐢𝐯𝐞 𝐩𝐨s𝐭 𝐞𝐝𝐢𝐭𝐨𝐫\n"
            "• <code>/gbackup</code> │ <code>/grestore</code> — 𝐟𝐮𝐥𝐥 𝐠𝐫𝐨𝐮𝐩 𝐣s𝐨𝐧 𝐛𝐚𝐜𝐤𝐮𝐩 &amp; 𝐫𝐞s𝐭𝐨𝐫𝐞"
        )
    elif section == "members":
        text = (
            " <b>𝐦𝐞𝐦𝐛𝐞𝐫 𝐦𝐚𝐧𝐚𝐠𝐞𝐦𝐞𝐧𝐭 &amp; 𝐚𝐩𝐩𝐫𝐨𝐯𝐚𝐥s</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━\n"
            "• <code>/ban @user [reason]</code> — 𝐩𝐞𝐫𝐦𝐚𝐧𝐞𝐧𝐭𝐥𝐲 𝐛𝐚𝐧 𝐦𝐞𝐦𝐛𝐞𝐫\n"
            "• <code>/tban @user 1h [reason]</code> — 𝐭𝐞𝐦𝐩𝐨𝐫𝐚𝐫𝐲 𝐛𝐚𝐧 (m/h/d/w)\n"
            "• <code>/unban @user</code> — 𝐮𝐧𝐛𝐚𝐧 𝐦𝐞𝐦𝐛𝐞𝐫\n"
            "• <code>/kick @user [reason]</code> — 𝐤𝐢𝐜𝐤 𝐦𝐞𝐦𝐛𝐞𝐫 𝐟𝐫𝐨𝐦 𝐠𝐫𝐨𝐮𝐩\n"
            "• <code>/mute @user [reason]</code> — 𝐦𝐮𝐭𝐞 𝐦𝐞𝐦𝐛𝐞𝐫 𝐢𝐧𝐝𝐞𝐟𝐢𝐧𝐢𝐭𝐞𝐥𝐲\n"
            "• <code>/tmute @user 30m [reason]</code> — 𝐭𝐞𝐦𝐩𝐨𝐫𝐚𝐫𝐲 𝐦𝐮𝐭𝐞\n"
            "• <code>/unmute @user</code> — 𝐮𝐧𝐦𝐮𝐭𝐞 𝐦𝐞𝐦𝐛𝐞𝐫\n"
            "• <code>/restrict @user [1h]</code> — 𝐫𝐞s𝐭𝐫𝐢𝐜𝐭 𝐦𝐞𝐝𝐢𝐚 &amp; 𝐥𝐢𝐧𝐤s\n"
            "• <code>/unrestrict @user</code> — 𝐫𝐞s𝐭𝐨𝐫𝐞 𝐟𝐮𝐥𝐥 𝐩𝐞𝐫𝐦𝐢ss𝐢𝐨𝐧s\n"
            "• <code>/approve @user</code> — 𝐚𝐩𝐩𝐫𝐨𝐯𝐞 𝐣𝐨𝐢𝐧 𝐫𝐞𝐪𝐮𝐞s𝐭 &amp; 𝐰𝐡𝐢𝐭𝐞𝐥𝐢s𝐭\n"
            "• <code>/unapprove @user</code> — 𝐫𝐞𝐦𝐨𝐯𝐞 𝐚𝐩𝐩𝐫𝐨𝐯𝐚𝐥 / 𝐝𝐞𝐜𝐥𝐢𝐧𝐞\n"
            "• <code>/approved</code> — 𝐯𝐢𝐞𝐰 𝐚𝐩𝐩𝐫𝐨𝐯𝐞𝐝 𝐦𝐞𝐦𝐛𝐞𝐫s\n"
            "• <code>/info @user</code> │ <code>/id</code> — 𝐢𝐧s𝐩𝐞𝐜𝐭 𝐦𝐞𝐦𝐛𝐞𝐫 𝐩𝐫𝐨𝐟𝐢𝐥𝐞"
        )
    elif section == "moderation":
        text = (
            " <b>𝐚𝐝𝐯𝐚𝐧𝐜𝐞𝐝 𝐦𝐨𝐝𝐞𝐫𝐚𝐭𝐢𝐨𝐧 &amp; 𝐰𝐚𝐫𝐧𝐢𝐧𝐠s</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━\n"
            "• <code>/del</code> — 𝐝𝐞𝐥𝐞𝐭𝐞 𝐫𝐞𝐩𝐥𝐢𝐞𝐝 𝐦𝐞ss𝐚𝐠𝐞\n"
            "• <code>/purge [count]</code> — 𝐛𝐮𝐥𝐤-𝐝𝐞𝐥𝐞𝐭𝐞 𝐦𝐞ss𝐚𝐠𝐞s 𝐰𝐢𝐭𝐡 s𝐚𝐟𝐞𝐭𝐲 𝐜𝐨𝐧𝐟𝐢𝐫𝐦\n"
            "• <code>/warn @user [reason]</code> │ <code>/unwarn @user</code> — 𝐚𝐝𝐝 𝐨𝐫 𝐫𝐞𝐦𝐨𝐯𝐞 1 𝐰𝐚𝐫𝐧𝐢𝐧𝐠\n"
            "• <code>/resetwarns @user</code> │ <code>/warns @user</code> — 𝐜𝐥𝐞𝐚𝐫 𝐨𝐫 𝐯𝐢𝐞𝐰 𝐰𝐚𝐫𝐧𝐢𝐧𝐠s\n"
            "• <code>/setwarnlimit &lt;1-20&gt;</code> │ <code>/setwarnmode &lt;ban|mute|kick&gt;</code>\n"
            "• <code>/spam on|off</code> │ <code>/spam limit &lt;2-20&gt;</code> │ <code>/spam window &lt;5-600&gt;</code>\n"
            "• <code>/autobannow</code> │ <code>/autobanstats</code> — s𝐜𝐚𝐧 &amp; 𝐛𝐚𝐧 𝐝𝐞𝐥𝐞𝐭𝐞𝐝 𝐚𝐜𝐜𝐨𝐮𝐧𝐭s\n"
            "• <code>/report</code> 𝐨𝐫 <code>@admin</code> — 𝐫𝐞𝐩𝐨𝐫𝐭 𝐦𝐞ss𝐚𝐠𝐞 𝐭𝐨 𝐚𝐝𝐦𝐢𝐧s\n"
            "• <code>/welcome on|off</code> │ <code>/setwelcome &lt;text&gt;</code> │ <code>/resetwelcome</code>\n"
            "• <code>/rules</code> │ <code>/setrules &lt;text&gt;</code> │ <code>/clearrules</code>\n"
            "• <code>/mutechat</code> │ <code>/unmutechat</code> │ <code>/cleanservice on|off</code>\n"
            "• <code>/setlog &lt;channel_id&gt;</code> │ <code>/unsetlog</code>\n"
            "• <code>/setwelcomebutton</code> │ <code>/setrulesbutton</code> │ <code>/stafftitle</code>"
        )
    elif section == "security":
        text = (
            " <b>𝐠𝐫𝐨𝐮𝐩 s𝐞𝐜𝐮𝐫𝐢𝐭𝐲, 𝐥𝐨𝐜𝐤s &amp; 𝐚𝐧𝐭𝐢-𝐟𝐥𝐨𝐨𝐝</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━\n"
            "• <code>/lock &lt;type&gt;</code> — 𝐥𝐨𝐜𝐤 𝐩𝐞𝐫𝐦𝐢ss𝐢𝐨𝐧 𝐨𝐫 𝐦𝐞𝐝𝐢𝐚 𝐭𝐲𝐩𝐞\n"
            "• <code>/unlock &lt;type&gt;</code> — 𝐮𝐧𝐥𝐨𝐜𝐤 𝐩𝐞𝐫𝐦𝐢ss𝐢𝐨𝐧 𝐨𝐫 𝐦𝐞𝐝𝐢𝐚 𝐭𝐲𝐩𝐞\n"
            "• <code>/locks</code> — 𝐯𝐢𝐞𝐰 𝐚𝐥𝐥 20 s𝐞𝐜𝐮𝐫𝐢𝐭𝐲 𝐥𝐨𝐜𝐤 s𝐭𝐚𝐭𝐞s\n"
            "• <b>𝐥𝐨𝐜𝐤 𝐭𝐲𝐩𝐞s:</b> <code>all, button, emoji, forward, url, username, msg, media, document, photo, video, audio, voice, links, stickers, gifs, polls, inline, bots, contact</code>\n"
            "• <code>/spam on|off</code> │ <code>/spam limit &lt;2-20&gt;</code> │ <code>/spam window &lt;5-600&gt;</code>\n"
            "• <code>/setflood 5 5 mute</code> — 𝐜𝐨𝐧𝐟𝐢𝐠𝐮𝐫𝐞 𝐚𝐧𝐭𝐢-𝐟𝐥𝐨𝐨𝐝\n"
            "• <code>/antiflood &lt;on|off&gt;</code> — 𝐭𝐨𝐠𝐠𝐥𝐞 𝐚𝐧𝐭𝐢-𝐟𝐥𝐨𝐨𝐝\n"
            "• <code>/raidmode &lt;on|off&gt;</code> — 𝐞𝐦𝐞𝐫𝐠𝐞𝐧𝐜𝐲 𝐚𝐧𝐭𝐢-𝐫𝐚𝐢𝐝 s𝐡𝐢𝐞𝐥𝐝\n\n"
            " <i>𝐭𝐚𝐩 𝐭𝐡𝐞 𝐛𝐮𝐭𝐭𝐨𝐧s 𝐛𝐞𝐥𝐨𝐰 𝐭𝐨 𝐭𝐨𝐠𝐠𝐥𝐞 𝐥𝐢𝐯𝐞 𝐠𝐫𝐨𝐮𝐩 𝐥𝐨𝐜𝐤s:</i>"
        )
        lock_rows: List[List[InlineKeyboardButton]] = []
        quick_locks = ["media", "document", "links", "stickers", "gifs", "polls", "forward", "all"]
        for i in range(0, len(quick_locks), 2):
            pair = quick_locks[i : i + 2]
            row = []
            for lk in pair:
                st = "" if locks.get(lk) else ""
                row.append(InlineKeyboardButton(f"{st} {lk.upper()}", callback_data=f"hdesk{HD_SEP}tlock{HD_SEP}{lk}"))
            lock_rows.append(row)
        lock_rows.append([
            InlineKeyboardButton(
                f" 𝐚𝐧𝐭𝐢-𝐟𝐥𝐨𝐨𝐝: {' 𝐨𝐧' if cfg.get('antiflood_enabled') else ' 𝐨𝐟𝐟'}",
                callback_data=f"hdesk{HD_SEP}tcfg{HD_SEP}antiflood_enabled",
            ),
            InlineKeyboardButton(
                f" 𝐫𝐚𝐢𝐝 𝐦𝐨𝐝𝐞: {' 𝐨𝐧' if cfg.get('raid_mode') else ' 𝐨𝐟𝐟'}",
                callback_data=f"hdesk{HD_SEP}tcfg{HD_SEP}raid_mode",
            ),
        ])
        lock_rows.append([
            InlineKeyboardButton(" 𝐛𝐚𝐜𝐤", callback_data=f"hdesk{HD_SEP}home"),
            InlineKeyboardButton(" 𝐡𝐨𝐦𝐞", callback_data="nav_home"),
            InlineKeyboardButton(" 𝐜𝐥𝐨s𝐞", callback_data="close_data"),
        ])
        return text, InlineKeyboardMarkup(lock_rows)
    elif section == "settings":
        text = (
            " <b>𝐠𝐫𝐨𝐮𝐩 𝐡𝐞𝐥𝐩𝐝𝐞s𝐤 𝐥𝐢𝐯𝐞 s𝐞𝐭𝐭𝐢𝐧𝐠s</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━\n"
            f"• <b>𝐰𝐞𝐥𝐜𝐨𝐦𝐞 𝐦s𝐠:</b> <code>{' 𝐨𝐧' if cfg.get('welcome_enabled', True) else ' 𝐨𝐟𝐟'}</code>\n"
            f"• <b>𝐠𝐨𝐨𝐝𝐛𝐲𝐞 𝐦s𝐠:</b> <code>{' 𝐨𝐧' if cfg.get('goodbye_enabled', False) else ' 𝐨𝐟𝐟'}</code>\n"
            f"• <b>𝐚𝐧𝐭𝐢-𝐟𝐥𝐨𝐨𝐝:</b> <code>{' 𝐨𝐧' if cfg.get('antiflood_enabled', False) else ' 𝐨𝐟𝐟'} ({cfg.get('flood_limit', 5)}/{cfg.get('flood_window', 5)}s)</code>\n"
            f"• <b>𝐚𝐧𝐭𝐢-s𝐩𝐚𝐦:</b> <code>{' 𝐨𝐧' if cfg.get('antispam_enabled', False) else ' 𝐨𝐟𝐟'}</code>\n"
            f"• <b>𝐚𝐧𝐭𝐢-𝐝𝐮𝐩𝐥𝐢𝐜𝐚𝐭𝐞:</b> <code>{' 𝐨𝐧' if cfg.get('antidup_enabled', False) else ' 𝐨𝐟𝐟'}</code>\n"
            f"• <b>𝐫𝐚𝐢𝐝 𝐦𝐨𝐝𝐞:</b> <code>{' 𝐨𝐧' if cfg.get('raid_mode', False) else ' 𝐨𝐟𝐟'}</code>\n"
            f"• <b>𝐯𝐞𝐫𝐢𝐟𝐲 𝐧𝐞𝐰 𝐦𝐞𝐦𝐛𝐞𝐫s:</b> <code>{' 𝐨𝐧' if cfg.get('verify_new_members', False) else ' 𝐨𝐟𝐟'}</code>\n"
            f"• <b>𝐰𝐚𝐫𝐧 𝐥𝐢𝐦𝐢𝐭:</b> <code>{cfg.get('warn_limit', 3)} ({cfg.get('warn_action', 'ban').upper()})</code>\n\n"
            " <i>𝐭𝐚𝐩 𝐛𝐞𝐥𝐨𝐰 𝐭𝐨 𝐭𝐨𝐠𝐠𝐥𝐞 𝐠𝐫𝐨𝐮𝐩 𝐩𝐫𝐨𝐭𝐞𝐜𝐭𝐢𝐨𝐧s 𝐢𝐧s𝐭𝐚𝐧𝐭𝐥𝐲:</i>"
        )
        s_rows = [
            [
                InlineKeyboardButton(
                    f" 𝐰𝐞𝐥𝐜𝐨𝐦𝐞: {'' if cfg.get('welcome_enabled', True) else ''}",
                    callback_data=f"hdesk{HD_SEP}tcfg{HD_SEP}welcome_enabled",
                ),
                InlineKeyboardButton(
                    f" 𝐠𝐨𝐨𝐝𝐛𝐲𝐞: {'' if cfg.get('goodbye_enabled', False) else ''}",
                    callback_data=f"hdesk{HD_SEP}tcfg{HD_SEP}goodbye_enabled",
                ),
            ],
            [
                InlineKeyboardButton(
                    f" 𝐚𝐧𝐭𝐢-𝐟𝐥𝐨𝐨𝐝: {'' if cfg.get('antiflood_enabled', False) else ''}",
                    callback_data=f"hdesk{HD_SEP}tcfg{HD_SEP}antiflood_enabled",
                ),
                InlineKeyboardButton(
                    f" 𝐚𝐧𝐭𝐢-s𝐩𝐚𝐦: {'' if cfg.get('antispam_enabled', False) else ''}",
                    callback_data=f"hdesk{HD_SEP}tcfg{HD_SEP}antispam_enabled",
                ),
            ],
            [
                InlineKeyboardButton(
                    f" 𝐚𝐧𝐭𝐢-𝐝𝐮𝐩: {'' if cfg.get('antidup_enabled', False) else ''}",
                    callback_data=f"hdesk{HD_SEP}tcfg{HD_SEP}antidup_enabled",
                ),
                InlineKeyboardButton(
                    f" 𝐯𝐞𝐫𝐢𝐟𝐲 𝐣𝐨𝐢𝐧s: {'' if cfg.get('verify_new_members', False) else ''}",
                    callback_data=f"hdesk{HD_SEP}tcfg{HD_SEP}verify_new_members",
                ),
            ],
            [
                InlineKeyboardButton(
                    f" 𝐫𝐚𝐢𝐝 𝐦𝐨𝐝𝐞: {'' if cfg.get('raid_mode', False) else ''}",
                    callback_data=f"hdesk{HD_SEP}tcfg{HD_SEP}raid_mode",
                ),
                InlineKeyboardButton(
                    f" 𝐜𝐥𝐞𝐚𝐧 s𝐞𝐫𝐯𝐢𝐜𝐞: {'' if cfg.get('clean_service', False) else ''}",
                    callback_data=f"hdesk{HD_SEP}tcfg{HD_SEP}clean_service",
                ),
            ],
            [
                InlineKeyboardButton(" 𝐛𝐚𝐜𝐤", callback_data=f"hdesk{HD_SEP}home"),
                InlineKeyboardButton(" 𝐡𝐨𝐦𝐞", callback_data="nav_home"),
                InlineKeyboardButton(" 𝐜𝐥𝐨s𝐞", callback_data="close_data"),
            ],
        ]
        return text, InlineKeyboardMarkup(s_rows)
    elif section == "notes_help":
        text = (
            " <b>𝐧𝐨𝐭𝐞s, 𝐚𝐮𝐭𝐨-𝐟𝐢𝐥𝐭𝐞𝐫s, 𝐛𝐥𝐚𝐜𝐤𝐥𝐢s𝐭, 𝐚𝐟𝐤 &amp; 𝐭𝐚𝐠𝐚𝐥𝐥</b> \n"
            "━━━━━━━━━━━━━━━━━━━━━━\n"
            " <b>𝐠𝐫𝐨𝐮𝐩 &amp; 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐧𝐨𝐭𝐞s:</b>\n"
            "• <code>/save &lt;name&gt; &lt;text&gt;</code> — s𝐚𝐯𝐞 𝐚 𝐧𝐨𝐭𝐞 (𝐨𝐫 𝐫𝐞𝐩𝐥𝐲 𝐭𝐨 𝐦𝐞𝐝𝐢𝐚/𝐭𝐞x𝐭)\n"
            "• <code>/get &lt;name&gt;</code> 𝐨𝐫 <code>#name</code> — 𝐟𝐞𝐭𝐜𝐡 s𝐚𝐯𝐞𝐝 𝐧𝐨𝐭𝐞\n"
            "• <code>/notes</code> │ <code>/saved</code> — 𝐥𝐢s𝐭 𝐚𝐥𝐥 𝐧𝐨𝐭𝐞s 𝐢𝐧 𝐜𝐡𝐚𝐭\n"
            "• <code>/clear &lt;name&gt;</code> │ <code>/clearall</code> — 𝐝𝐞𝐥𝐞𝐭𝐞 𝐧𝐨𝐭𝐞(s)\n\n"
            " <b>𝐜𝐮s𝐭𝐨𝐦 𝐚𝐮𝐭𝐨-𝐟𝐢𝐥𝐭𝐞𝐫s (𝐤𝐞𝐲𝐰𝐨𝐫𝐝 𝐫𝐞𝐩𝐥𝐢𝐞s):</b>\n"
            "• <code>/filter &lt;keyword&gt; &lt;reply&gt;</code> — 𝐚𝐝𝐝 𝐚𝐮𝐭𝐨-𝐫𝐞𝐩𝐥𝐲 𝐟𝐢𝐥𝐭𝐞𝐫\n"
            "• <code>/filters</code> — 𝐥𝐢s𝐭 𝐚𝐜𝐭𝐢𝐯𝐞 𝐟𝐢𝐥𝐭𝐞𝐫s\n"
            "• <code>/stop &lt;keyword&gt;</code> │ <code>/stopall</code> — 𝐫𝐞𝐦𝐨𝐯𝐞 𝐟𝐢𝐥𝐭𝐞𝐫(s)\n\n"
            " <b>𝐰𝐨𝐫𝐝 𝐛𝐥𝐚𝐜𝐤𝐥𝐢s𝐭 &amp; 𝐜𝐞𝐧s𝐨𝐫:</b>\n"
            "• <code>/addblacklist &lt;word&gt;</code> │ <code>/rmblacklist &lt;word&gt;</code>\n"
            "• <code>/blacklist</code> │ <code>/unblacklistall</code>\n"
            "• <code>/blacklistmode &lt;delete|warn|mute|ban|kick&gt;</code>\n\n"
            " <b>𝐚𝐟𝐤, 𝐭𝐚𝐠𝐚𝐥𝐥, 𝐩𝐨𝐥𝐥s &amp; 𝐜𝐥𝐞𝐚𝐧𝐞𝐫:</b>\n"
            "• <code>/afk [reason]</code> — s𝐞𝐭 𝐚𝐰𝐚𝐲 s𝐭𝐚𝐭𝐮s 𝐰𝐢𝐭𝐡 𝐚𝐮𝐭𝐨-𝐫𝐞𝐩𝐥𝐲\n"
            "• <code>/tagall [text]</code> │ <code>/mentionall</code> │ <code>/canceltag</code>\n"
            "• <code>/zombies</code> — 𝐟𝐢𝐧𝐝 &amp; 𝐜𝐥𝐞𝐚𝐧 𝐝𝐞𝐥𝐞𝐭𝐞𝐝 𝐚𝐜𝐜𝐨𝐮𝐧𝐭s\n"
            "• <code>/bots</code> — 𝐥𝐢s𝐭 𝐛𝐨𝐭s │ <code>/poll Q | Opt1 | Opt2</code>"
        )
    elif section == "web_help":
        text = (
            " <b>24/7 𝐮𝐩𝐭𝐢𝐦𝐞 𝐦𝐨𝐧𝐢𝐭𝐨𝐫 &amp; 𝐰𝐞𝐛 𝐮𝐭𝐢𝐥𝐢𝐭𝐢𝐞s</b> \n"
            "━━━━━━━━━━━━━━━━━━━━━━\n"
            " <b>24/7 𝐮𝐩𝐭𝐢𝐦𝐞 &amp; 𝐰𝐞𝐛 𝐭𝐨𝐨𝐥s:</b>\n"
            "• <code>/uptime &lt;url&gt;</code> │ <code>/listup</code> │ <code>/revoke</code>\n"
            "• <code>/web &lt;url&gt;</code> │ <code>/webss &lt;url&gt;</code> │ <code>/fwebss &lt;url&gt;</code>\n"
            "• <code>/tr &lt;lang&gt;</code> │ <code>/paste</code> │ <code>/calc</code> │ <code>/qr</code> │ <code>/stickerid</code>"
        )
    else:
        text = (
            " <b>𝐦𝐦𝐰 𝐛𝐨𝐭𝐳 𝐩𝐫𝐨 𝐞x𝐭𝐫𝐚 𝐠𝐫𝐨𝐮𝐩 &amp; 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐡𝐞𝐥𝐩𝐝𝐞s𝐤</b> \n"
            "━━━━━━━━━━━━━━━━━━━━━━\n"
            " <b>𝐫𝐞𝐪𝐮𝐢𝐫𝐞𝐦𝐞𝐧𝐭:</b> 𝐚𝐝𝐝 𝐭𝐡𝐞 𝐛𝐨𝐭 𝐚s <b>𝐚𝐝𝐦𝐢𝐧</b> 𝐢𝐧 𝐲𝐨𝐮𝐫 𝐠𝐫𝐨𝐮𝐩 𝐨𝐫 𝐜𝐡𝐚𝐧𝐧𝐞𝐥.\n"
            " <b>𝐚𝐜𝐜𝐞ss:</b> 𝐠𝐫𝐨𝐮𝐩/𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐨𝐰𝐧𝐞𝐫 • 𝐚𝐝𝐦𝐢𝐧s • 𝐦𝐦𝐰 𝐛𝐨𝐭𝐳 𝐚𝐝𝐦𝐢𝐧s\n\n"
            " <b>𝐜𝐨𝐦𝐩𝐥𝐞𝐭𝐞 𝐦𝐨𝐝𝐮𝐥𝐞s:</b>\n"
            "•  <b>𝐠𝐫𝐨𝐮𝐩 𝐚𝐝𝐦𝐢𝐧:</b> 𝐩𝐫𝐨𝐦𝐨𝐭𝐞, 𝐝𝐞𝐦𝐨𝐭𝐞, 𝐭𝐢𝐭𝐥𝐞, 𝐩𝐢𝐧, 𝐮𝐧𝐩𝐢𝐧, s𝐭𝐚𝐟𝐟, 𝐢𝐧𝐯𝐢𝐭𝐞s\n"
            "•  <b>𝐦𝐞𝐦𝐛𝐞𝐫s:</b> 𝐛𝐚𝐧, 𝐭𝐛𝐚𝐧, 𝐤𝐢𝐜𝐤, 𝐦𝐮𝐭𝐞, 𝐭𝐦𝐮𝐭𝐞, 𝐫𝐞s𝐭𝐫𝐢𝐜𝐭, 𝐚𝐩𝐩𝐫𝐨𝐯𝐞\n"
            "•  <b>𝐦𝐨𝐝𝐞𝐫𝐚𝐭𝐢𝐨𝐧:</b> 𝐩𝐮𝐫𝐠𝐞, 𝐝𝐞𝐥, 𝐰𝐚𝐫𝐧 s𝐲s𝐭𝐞𝐦, 𝐫𝐞𝐩𝐨𝐫𝐭s, 𝐫𝐮𝐥𝐞s, 𝐥𝐨𝐠s\n"
            "•  <b>s𝐞𝐜𝐮𝐫𝐢𝐭𝐲:</b> 16 𝐥𝐨𝐜𝐤s, 𝐚𝐧𝐭𝐢-𝐟𝐥𝐨𝐨𝐝, 𝐚𝐧𝐭𝐢-s𝐩𝐚𝐦, 𝐫𝐚𝐢𝐝 𝐦𝐨𝐝𝐞, 𝐯𝐞𝐫𝐢𝐟𝐲\n"
            "•  <b>𝐧𝐨𝐭𝐞s &amp; 𝐟𝐢𝐥𝐭𝐞𝐫s:</b> s𝐚𝐯𝐞𝐝 𝐧𝐨𝐭𝐞s, 𝐚𝐮𝐭𝐨-𝐟𝐢𝐥𝐭𝐞𝐫s, 𝐛𝐥𝐚𝐜𝐤𝐥𝐢s𝐭, 𝐚𝐟𝐤, 𝐭𝐚𝐠𝐚𝐥𝐥\n"
            "•  <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐡𝐞𝐥𝐩𝐞𝐫:</b> 𝐜𝐨𝐧𝐧𝐞𝐜𝐭, 𝐜𝐩𝐨s𝐭, 𝐜𝐞𝐝𝐢𝐭, 𝐚𝐮𝐭𝐨-𝐟𝐨𝐨𝐭𝐞𝐫, 𝐜s𝐭𝐚𝐭s\n\n"
            " <b>s𝐞𝐥𝐞𝐜𝐭 𝐚 𝐜𝐚𝐭𝐞𝐠𝐨𝐫𝐲 𝐛𝐞𝐥𝐨𝐰:</b>"
        )

    bottom_row = (
        [
            InlineKeyboardButton(" 𝐛𝐚𝐜𝐤 𝐭𝐨 𝐡𝐨𝐦𝐞", callback_data="nav_home"),
            InlineKeyboardButton(" 𝐜𝐥𝐨s𝐞", callback_data="close_data"),
        ]
        if section == "home"
        else [
            InlineKeyboardButton(" 𝐛𝐚𝐜𝐤", callback_data=f"hdesk{HD_SEP}home"),
            InlineKeyboardButton(" 𝐡𝐨𝐦𝐞", callback_data="nav_home"),
            InlineKeyboardButton(" 𝐜𝐥𝐨s𝐞", callback_data="close_data"),
        ]
    )
    nav_buttons = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(" 𝐠𝐫𝐨𝐮𝐩 𝐚𝐝𝐦𝐢𝐧", callback_data=f"hdesk{HD_SEP}admin"),
            InlineKeyboardButton(" 𝐦𝐞𝐦𝐛𝐞𝐫s", callback_data=f"hdesk{HD_SEP}members"),
        ],
        [
            InlineKeyboardButton(" 𝐦𝐨𝐝𝐞𝐫𝐚𝐭𝐢𝐨𝐧", callback_data=f"hdesk{HD_SEP}moderation"),
            InlineKeyboardButton(" s𝐞𝐜𝐮𝐫𝐢𝐭𝐲 & 𝐥𝐨𝐜𝐤s", callback_data=f"hdesk{HD_SEP}security"),
        ],
        [
            InlineKeyboardButton(" 𝐧𝐨𝐭𝐞s & 𝐟𝐢𝐥𝐭𝐞𝐫s", callback_data=f"hdesk{HD_SEP}notes_help"),
            InlineKeyboardButton(" 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐡𝐞𝐥𝐩𝐞𝐫", callback_data="chdesk|home"),
        ],
        [
            InlineKeyboardButton(" 𝐥𝐢𝐯𝐞 𝐠𝐫𝐨𝐮𝐩 s𝐞𝐭𝐭𝐢𝐧𝐠s", callback_data=f"hdesk{HD_SEP}settings"),
            InlineKeyboardButton(" 𝐟𝐞𝐚𝐭𝐮𝐫𝐞 & 𝐥𝐢𝐦𝐢𝐭 𝐞𝐝𝐢𝐭𝐨𝐫", callback_data="gfeat|open"),
        ],
        [
            InlineKeyboardButton(" 𝐩𝐨s𝐭 & 𝐛𝐮𝐭𝐭𝐨𝐧 s𝐭𝐮𝐝𝐢𝐨", callback_data="postedit|home"),
            InlineKeyboardButton(" 𝐮𝐩𝐭𝐢𝐦𝐞 & 𝐰𝐞𝐛 𝐭𝐨𝐨𝐥s", callback_data=f"hdesk{HD_SEP}web_help"),
        ],
        bottom_row,
    ])
    return text, nav_buttons


@Client.on_message(filters.command(["helpdesk", "ghelp", "modhelp", "grphelp"], prefixes=COMMAND_PREFIXES))
async def hd_helpdesk_cmd(client: Client, message: Message):
    cfg = {}
    if message.chat.type in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP):
        cfg = await db.get_helpdesk_config(message.chat.id)
    text, markup = build_helpdesk_menu_view("home", cfg)
    await message.reply_text(
        text,
        reply_markup=markup,
        quote=True,
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_callback_query(filters.regex(r"^hdesk\|"))
async def hd_callback_router(client: Client, query: CallbackQuery):
    parts = query.data.split(HD_SEP)
    action = parts[1] if len(parts) > 1 else "home"
    chat_id = query.message.chat.id if query.message else 0
    caller_id = query.from_user.id if query.from_user else 0

    if action == "verify_me":
        target_uid = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
        if caller_id != target_uid and not await is_user_group_or_global_admin(client, chat_id, caller_id):
            return await query.answer(" 𝐭𝐡𝐢s 𝐯𝐞𝐫𝐢𝐟𝐢𝐜𝐚𝐭𝐢𝐨𝐧 𝐛𝐮𝐭𝐭𝐨𝐧 𝐢s 𝐧𝐨𝐭 𝐟𝐨𝐫 𝐲𝐨𝐮!", show_alert=True)
        task = _PENDING_VERIFICATIONS.pop((chat_id, target_uid), None)
        if task:
            task.cancel()
        try:
            await client.restrict_chat_member(chat_id, target_uid, permissions=UNMUTE_PERMS)
        except Exception:
            pass
        await query.answer(" 𝐯𝐞𝐫𝐢𝐟𝐢𝐞𝐝! 𝐲𝐨𝐮 𝐜𝐚𝐧 𝐧𝐨𝐰 𝐜𝐡𝐚𝐭.", show_alert=True)
        try:
            await query.message.edit_text(
                f" <b>𝐦𝐞𝐦𝐛𝐞𝐫 <a href='tg://user?id={target_uid}'>{target_uid}</a> 𝐯𝐞𝐫𝐢𝐟𝐢𝐞𝐝 s𝐮𝐜𝐜𝐞ss𝐟𝐮𝐥𝐥𝐲!</b>",
                parse_mode=enums.ParseMode.HTML,
            )
        except Exception:
            pass
        return

    if action in ("home", "admin", "members", "moderation", "security", "settings", "notes_help", "web_help"):
        cfg = await db.get_helpdesk_config(chat_id) if chat_id < 0 else {}
        text, markup = build_helpdesk_menu_view(action, cfg)
        await query.answer()
        try:
            await safe_edit_message(query.message, text, reply_markup=markup, parse_mode=enums.ParseMode.HTML)
        except MessageNotModified:
            pass
        return

    if chat_id < 0 and not await is_user_group_or_global_admin(client, chat_id, caller_id):
        return await query.answer(" 𝐚𝐝𝐦𝐢𝐧s 𝐨𝐧𝐥𝐲!", show_alert=True)

    if action == "tlock" and len(parts) > 2:
        if chat_id >= 0:
            return await query.answer(" 𝐨𝐩𝐞𝐧 /helpdesk 𝐢𝐧s𝐢𝐝𝐞 𝐚 𝐠𝐫𝐨𝐮𝐩 𝐭𝐨 𝐭𝐨𝐠𝐠𝐥𝐞 𝐥𝐨𝐜𝐤s!", show_alert=True)
        lk = parts[2]
        cfg = await db.get_helpdesk_config(chat_id)
        curr_locked = bool(cfg.get("locks", {}).get(lk, False))
        cfg = await db.set_group_lock(chat_id, lk, not curr_locked)
        await query.answer(f"{' 𝐥𝐨𝐜𝐤𝐞𝐝' if not curr_locked else ' 𝐮𝐧𝐥𝐨𝐜𝐤𝐞𝐝'}: {lk.upper()}")
        text, markup = build_helpdesk_menu_view("security", cfg)
        try:
            await safe_edit_message(query.message, text, reply_markup=markup, parse_mode=enums.ParseMode.HTML)
        except MessageNotModified:
            pass
        return

    if action == "tcfg" and len(parts) > 2:
        if chat_id >= 0:
            return await query.answer(" 𝐨𝐩𝐞𝐧 /helpdesk 𝐢𝐧s𝐢𝐝𝐞 𝐚 𝐠𝐫𝐨𝐮𝐩 𝐭𝐨 𝐜𝐡𝐚𝐧𝐠𝐞 𝐠𝐫𝐨𝐮𝐩 s𝐞𝐭𝐭𝐢𝐧𝐠s!", show_alert=True)
        field = parts[2]
        cfg = await db.get_helpdesk_config(chat_id)
        new_val = not bool(cfg.get(field, False))
        cfg = await db.update_helpdesk_config(chat_id, {field: new_val})
        await query.answer(f" {field.upper()}: {'𝐨𝐧' if new_val else '𝐨𝐟𝐟'}")
        text, markup = build_helpdesk_menu_view("settings", cfg)
        try:
            await safe_edit_message(query.message, text, reply_markup=markup, parse_mode=enums.ParseMode.HTML)
        except MessageNotModified:
            pass
        return

    if action == "confirm_unpinall":
        try:
            await client.unpin_all_chat_messages(chat_id)
            await query.answer(" 𝐚𝐥𝐥 𝐦𝐞ss𝐚𝐠𝐞s 𝐮𝐧𝐩𝐢𝐧𝐧𝐞𝐝!", show_alert=True)
            await query.message.edit_text(" <b>𝐚𝐥𝐥 𝐩𝐢𝐧𝐧𝐞𝐝 𝐦𝐞ss𝐚𝐠𝐞s 𝐡𝐚𝐯𝐞 𝐛𝐞𝐞𝐧 𝐮𝐧𝐩𝐢𝐧𝐧𝐞𝐝!</b>", parse_mode=enums.ParseMode.HTML)
        except Exception as e:
            await query.answer(f" {e}", show_alert=True)
        return

    if action == "confirm_purge" and len(parts) > 2:
        pid = parts[2]
        pinfo = _PENDING_PURGES.pop(pid, None)
        if not pinfo:
            return await query.answer("ℹ 𝐩𝐮𝐫𝐠𝐞 s𝐞ss𝐢𝐨𝐧 𝐞x𝐩𝐢𝐫𝐞𝐝.", show_alert=True)
        ids = list(range(pinfo["start_id"], pinfo["end_id"] + 1))[:200]
        await query.answer(" 𝐩𝐮𝐫𝐠𝐢𝐧𝐠 𝐦𝐞ss𝐚𝐠𝐞s...")
        try:
            for i in range(0, len(ids), 100):
                await client.delete_messages(chat_id, ids[i : i + 100])
            await query.message.edit_text(f" <b>𝐩𝐮𝐫𝐠𝐞𝐝 <code>{len(ids)}</code> 𝐦𝐞ss𝐚𝐠𝐞s!</b>", parse_mode=enums.ParseMode.HTML)
        except Exception as e:
            await query.message.edit_text(f" <b>𝐩𝐮𝐫𝐠𝐞 𝐞𝐫𝐫𝐨𝐫:</b> <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)
        return

    if action == "unban" and len(parts) > 2:
        uid = int(parts[2])
        try:
            await client.unban_chat_member(chat_id, uid)
            await query.answer(" 𝐮s𝐞𝐫 𝐮𝐧𝐛𝐚𝐧𝐧𝐞𝐝!", show_alert=True)
            await query.message.edit_text(f" <b>𝐮s𝐞𝐫 <code>{uid}</code> 𝐮𝐧𝐛𝐚𝐧𝐧𝐞𝐝 𝐛𝐲 {query.from_user.mention}!</b>", parse_mode=enums.ParseMode.HTML)
        except Exception as e:
            await query.answer(f" {e}", show_alert=True)
        return

    if action == "unmute" and len(parts) > 2:
        uid = int(parts[2])
        try:
            await client.restrict_chat_member(chat_id, uid, permissions=UNMUTE_PERMS)
            await query.answer(" 𝐮s𝐞𝐫 𝐮𝐧𝐦𝐮𝐭𝐞𝐝!", show_alert=True)
            await query.message.edit_text(f" <b>𝐮s𝐞𝐫 <code>{uid}</code> 𝐮𝐧𝐦𝐮𝐭𝐞𝐝 𝐛𝐲 {query.from_user.mention}!</b>", parse_mode=enums.ParseMode.HTML)
        except Exception as e:
            await query.answer(f" {e}", show_alert=True)
        return

    if action == "ban" and len(parts) > 2:
        uid = int(parts[2])
        try:
            await client.ban_chat_member(chat_id, uid)
            await query.answer(" 𝐮s𝐞𝐫 𝐛𝐚𝐧𝐧𝐞𝐝!", show_alert=True)
            await query.message.edit_text(f" <b>𝐮s𝐞𝐫 <code>{uid}</code> 𝐛𝐚𝐧𝐧𝐞𝐝 𝐛𝐲 {query.from_user.mention}!</b>", parse_mode=enums.ParseMode.HTML)
        except Exception as e:
            await query.answer(f" {e}", show_alert=True)
        return

    if action == "mute" and len(parts) > 2:
        uid = int(parts[2])
        try:
            await client.restrict_chat_member(chat_id, uid, permissions=MUTE_PERMS)
            await query.answer(" 𝐮s𝐞𝐫 𝐦𝐮𝐭𝐞𝐝!", show_alert=True)
            await query.message.edit_text(f" <b>𝐮s𝐞𝐫 <code>{uid}</code> 𝐦𝐮𝐭𝐞𝐝 𝐛𝐲 {query.from_user.mention}!</b>", parse_mode=enums.ParseMode.HTML)
        except Exception as e:
            await query.answer(f" {e}", show_alert=True)
        return

    if action == "warn" and len(parts) > 2:
        uid = int(parts[2])
        cnt, _ = await db.add_warning(chat_id, uid, "Reported message violation", caller_id)
        await query.answer(f" 𝐰𝐚𝐫𝐧𝐞𝐝 ({cnt})!", show_alert=True)
        await query.message.edit_text(f" <b>𝐮s𝐞𝐫 <code>{uid}</code> 𝐰𝐚𝐫𝐧𝐞𝐝 ({cnt}) 𝐛𝐲 {query.from_user.mention}!</b>", parse_mode=enums.ParseMode.HTML)
        return

    if action == "resetwarn" and len(parts) > 2:
        uid = int(parts[2])
        await db.reset_warnings(chat_id, uid)
        await query.answer(" 𝐰𝐚𝐫𝐧𝐢𝐧𝐠s 𝐜𝐥𝐞𝐚𝐫𝐞𝐝!", show_alert=True)
        await query.message.edit_text(f" <b>𝐰𝐚𝐫𝐧𝐢𝐧𝐠s 𝐜𝐥𝐞𝐚𝐫𝐞𝐝 𝐟𝐨𝐫 <code>{uid}</code>!</b>", parse_mode=enums.ParseMode.HTML)
        return

    if action == "delmsg" and len(parts) > 2:
        mid = int(parts[2])
        try:
            await client.delete_messages(chat_id, [mid])
            await query.answer(" 𝐫𝐞𝐩𝐨𝐫𝐭𝐞𝐝 𝐦𝐞ss𝐚𝐠𝐞 𝐝𝐞𝐥𝐞𝐭𝐞𝐝!", show_alert=True)
            await query.message.edit_text(" <b>𝐫𝐞𝐩𝐨𝐫𝐭𝐞𝐝 𝐦𝐞ss𝐚𝐠𝐞 𝐝𝐞𝐥𝐞𝐭𝐞𝐝 𝐛𝐲 𝐚𝐝𝐦𝐢𝐧.</b>", parse_mode=enums.ParseMode.HTML)
        except Exception as e:
            await query.answer(f" {e}", show_alert=True)
        return

    if action == "jreq_ok" and len(parts) > 2:
        uid = int(parts[2])
        try:
            await client.approve_chat_join_request(chat_id, uid)
            await db.add_approved_user(chat_id, uid)
            await query.answer(" 𝐣𝐨𝐢𝐧 𝐫𝐞𝐪𝐮𝐞s𝐭 𝐚𝐩𝐩𝐫𝐨𝐯𝐞𝐝!", show_alert=True)
            await query.message.edit_text(f" <b>𝐣𝐨𝐢𝐧 𝐫𝐞𝐪𝐮𝐞s𝐭 𝐟𝐨𝐫 <code>{uid}</code> 𝐚𝐩𝐩𝐫𝐨𝐯𝐞𝐝 𝐛𝐲 {query.from_user.mention}!</b>", parse_mode=enums.ParseMode.HTML)
        except Exception as e:
            await query.answer(f" {e}", show_alert=True)
        return

    if action == "jreq_no" and len(parts) > 2:
        uid = int(parts[2])
        try:
            await client.decline_chat_join_request(chat_id, uid)
            await query.answer(" 𝐣𝐨𝐢𝐧 𝐫𝐞𝐪𝐮𝐞s𝐭 𝐝𝐞𝐜𝐥𝐢𝐧𝐞𝐝!", show_alert=True)
            await query.message.edit_text(f" <b>𝐣𝐨𝐢𝐧 𝐫𝐞𝐪𝐮𝐞s𝐭 𝐟𝐨𝐫 <code>{uid}</code> 𝐝𝐞𝐜𝐥𝐢𝐧𝐞𝐝 𝐛𝐲 {query.from_user.mention}!</b>", parse_mode=enums.ParseMode.HTML)
        except Exception as e:
            await query.answer(f" {e}", show_alert=True)
        return


@Client.on_chat_join_request(group=1)
async def hd_join_request_watchdog(client: Client, request: ChatJoinRequest):
    chat = request.chat
    user = request.from_user
    if not chat or not user:
        return

    cfg = await db.get_helpdesk_config(chat.id)
    if cfg.get("raid_mode"):
        try:
            await client.decline_chat_join_request(chat.id, user.id)
        except Exception:
            pass
        return
    try:
        from plugins.core_db import chat_repo
        chat_doc = await chat_repo.get_or_create_chat(chat.id, chat.title or "Chat", str(chat.type))
        if chat_doc.get("auto_approve_joins", True):
            return
    except Exception:
        pass

    btn = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(" 𝐚𝐩𝐩𝐫𝐨𝐯𝐞", callback_data=f"hdesk{HD_SEP}jreq_ok{HD_SEP}{user.id}"),
            InlineKeyboardButton(" 𝐝𝐞𝐜𝐥𝐢𝐧𝐞", callback_data=f"hdesk{HD_SEP}jreq_no{HD_SEP}{user.id}"),
        ]
    ])
    try:
        await client.send_message(
            chat.id,
            f" <b>𝐧𝐞𝐰 𝐣𝐨𝐢𝐧 𝐫𝐞𝐪𝐮𝐞s𝐭</b>\n"
            f"• <b>𝐮s𝐞𝐫:</b> {user.mention} (<code>{user.id}</code>)\n"
            f"• <b>𝐚𝐝𝐦𝐢𝐧s:</b> 𝐭𝐚𝐩 𝐛𝐞𝐥𝐨𝐰 𝐨𝐫 𝐮s𝐞 <code>/approve {user.id}</code>",
            reply_markup=btn,
            parse_mode=enums.ParseMode.HTML,
        )
    except Exception:
        pass


@Client.on_message(filters.group & filters.new_chat_members, group=2)
async def hd_welcome_and_raid_handler(client: Client, message: Message):
    chat_id = message.chat.id
    cfg = await db.get_helpdesk_config(chat_id)
    locks = cfg.get("locks", {})

    if cfg.get("clean_service"):
        try:
            await message.delete()
        except Exception:
            pass

    for u in message.new_chat_members:
        if u.id == temp.ME:
            continue

        if u.is_bot and locks.get("bots"):
            adder_id = message.from_user.id if message.from_user else 0
            if not await is_user_group_or_global_admin(client, chat_id, adder_id):
                try:
                    await client.ban_chat_member(chat_id, u.id)
                    await message.reply_text(f" <b>𝐮𝐧𝐚𝐮𝐭𝐡𝐨𝐫𝐢𝐳𝐞𝐝 𝐛𝐨𝐭 {u.mention} 𝐫𝐞𝐦𝐨𝐯𝐞𝐝 (𝐛𝐨𝐭 𝐥𝐨𝐜𝐤 𝐚𝐜𝐭𝐢𝐯𝐞)!</b>", parse_mode=enums.ParseMode.HTML)
                except Exception:
                    pass
                continue

        if cfg.get("raid_mode"):
            try:
                await client.ban_chat_member(chat_id, u.id, until_date=datetime.now() + timedelta(hours=1))
                continue
            except Exception:
                pass

        if cfg.get("verify_new_members") and not u.is_bot:
            try:
                await client.restrict_chat_member(chat_id, u.id, permissions=MUTE_PERMS)
                vbtn = InlineKeyboardMarkup([
                    [InlineKeyboardButton(" 𝐢 𝐚𝐦 𝐡𝐮𝐦𝐚𝐧 (𝐭𝐚𝐩 𝐭𝐨 𝐯𝐞𝐫𝐢𝐟𝐲)", callback_data=f"hdesk{HD_SEP}verify_me{HD_SEP}{u.id}")]
                ])
                vmsg = await message.reply_text(
                    f" <b>𝐰𝐞𝐥𝐜𝐨𝐦𝐞 {u.mention}!</b>\n"
                    " <i>𝐩𝐥𝐞𝐚s𝐞 𝐭𝐚𝐩 𝐭𝐡𝐞 𝐛𝐮𝐭𝐭𝐨𝐧 𝐛𝐞𝐥𝐨𝐰 𝐰𝐢𝐭𝐡𝐢𝐧 120 s𝐞𝐜𝐨𝐧𝐝s 𝐭𝐨 𝐯𝐞𝐫𝐢𝐟𝐲 𝐚𝐧𝐝 𝐮𝐧𝐥𝐨𝐜𝐤 𝐜𝐡𝐚𝐭𝐭𝐢𝐧𝐠.</i>",
                    reply_markup=vbtn,
                    parse_mode=enums.ParseMode.HTML,
                )

                async def _expire_verification(cid: int, uid: int, msg_obj: Message):
                    try:
                        await asyncio.sleep(120)
                        _PENDING_VERIFICATIONS.pop((cid, uid), None)
                        await msg_obj.delete()
                    except Exception:
                        pass

                _PENDING_VERIFICATIONS[(chat_id, u.id)] = asyncio.create_task(_expire_verification(chat_id, u.id, vmsg))
                continue
            except Exception:
                pass

        if cfg.get("welcome_enabled", True):
            tpl = cfg.get("welcome_text") or " 𝐡𝐞𝐲 {mention}, 𝐰𝐞𝐥𝐜𝐨𝐦𝐞 𝐭𝐨 <b>{chat_title}</b>!"
            mem_count = 0
            if "{count}" in tpl:
                try:
                    mem_count = await client.get_chat_members_count(chat_id)
                except Exception:
                    mem_count = 0
            chat_title_esc = html.escape(message.chat.title or "Group")
            rendered = (
                tpl.replace("{mention}", u.mention)
                .replace("{first}", html.escape(u.first_name or "Member"))
                .replace("{id}", str(u.id))
                .replace("{chat_title}", chat_title_esc)
                .replace("{chat}", chat_title_esc)
                .replace("{count}", str(mem_count))
            )
            if temp.MELCOW.get(chat_id):
                try:
                    await temp.MELCOW[chat_id].delete()
                except Exception:
                    pass
            try:
                temp.MELCOW[chat_id] = await message.reply_text(
                    rendered,
                    reply_markup=InlineKeyboardMarkup([
                        [InlineKeyboardButton(" 𝐠𝐫𝐨𝐮𝐩 𝐫𝐮𝐥𝐞s", callback_data=f"hdesk{HD_SEP}moderation")]
                    ]),
                    parse_mode=enums.ParseMode.HTML,
                )
            except Exception:
                pass


@Client.on_message(filters.group & filters.left_chat_member, group=2)
async def hd_goodbye_handler(client: Client, message: Message):
    cfg = await db.get_helpdesk_config(message.chat.id)
    if cfg.get("clean_service"):
        try:
            await message.delete()
        except Exception:
            pass
    if cfg.get("goodbye_enabled") and message.left_chat_member and message.left_chat_member.id != temp.ME:
        u = message.left_chat_member
        tpl = cfg.get("goodbye_text") or " 𝐠𝐨𝐨𝐝𝐛𝐲𝐞 {mention}!"
        rendered = (
            tpl.replace("{mention}", u.mention)
            .replace("{first}", html.escape(u.first_name or "Member"))
            .replace("{chat_title}", html.escape(message.chat.title or "Group"))
        )
        try:
            await message.reply_text(rendered, parse_mode=enums.ParseMode.HTML)
        except Exception:
            pass


def _check_message_violates_locks(message: Message, locks: Dict[str, Any]) -> Optional[str]:
    if locks.get("all") or locks.get("msg"):
        return "all messages"
    if locks.get("forward") and (message.forward_date or message.forward_from or message.forward_from_chat):
        return "forwarded messages"
    if locks.get("via_bot") or (locks.get("inline") and message.via_bot):
        return "inline bots"
    if locks.get("polls") and message.poll:
        return "polls"
    if locks.get("stickers") and message.sticker:
        return "stickers"
    if locks.get("gifs") and message.animation:
        return "GIFs"
    if locks.get("document") and message.document:
        return "documents"
    if locks.get("photo") and message.photo:
        return "photos"
    if locks.get("video") and (message.video or message.video_note):
        return "videos"
    if locks.get("audio") and message.audio:
        return "audio files"
    if locks.get("voice") and message.voice:
        return "voice notes"
    if locks.get("contact") and message.contact:
        return "contacts"
    if locks.get("media") and (
        message.photo or message.video or message.audio or message.document or message.voice or message.video_note
    ):
        return "media"
    if locks.get("button") and message.reply_markup and getattr(message.reply_markup, "inline_keyboard", None):
        return "inline buttons"
    txt = message.text or message.caption or ""
    ents = list(message.entities or []) + list(message.caption_entities or [])
    if locks.get("emoji"):
        if getattr(message, "dice", None) or EMOJI_DETECTOR_RE.search(txt):
            return "emojis"
        custom_emoji_type = getattr(enums.MessageEntityType, "CUSTOM_EMOJI", None)
        if custom_emoji_type and any(ent.type == custom_emoji_type for ent in ents):
            return "emojis"
    if locks.get("username"):
        if USERNAME_DETECTOR_RE.search(txt) or any(ent.type == enums.MessageEntityType.MENTION for ent in ents):
            return "usernames"
    if locks.get("links") or locks.get("url"):
        if URL_DETECTOR_RE.search(txt):
            return "urls/links"
        for ent in ents:
            if ent.type in (enums.MessageEntityType.URL, enums.MessageEntityType.TEXT_LINK):
                return "urls/links"
    return None


@Client.on_message(filters.group & filters.incoming & ~filters.service, group=3)
async def hd_security_and_flood_watchdog(client: Client, message: Message):
    if not message.from_user or getattr(message.from_user, "is_self", False):
        return

    chat_id = message.chat.id
    user_id = message.from_user.id

    cfg = await db.get_helpdesk_config(chat_id)
    react_emoji = (cfg.get("auto_react_emoji") or "").strip()
    if react_emoji:
        try:
            await client.send_reaction(chat_id, message.id, react_emoji)
        except Exception:
            pass
    if cfg.get("clean_commands") and message.text and message.text.startswith(tuple(COMMAND_PREFIXES)):
        async def _del_cmd_later(msg_obj: Message):
            await asyncio.sleep(8)
            try:
                await msg_obj.delete()
            except Exception:
                pass
        asyncio.create_task(_del_cmd_later(message))
    locks = cfg.get("locks", {})
    any_lock = any(locks.values())
    antiflood = cfg.get("antiflood_enabled", False)
    antidup = cfg.get("antidup_enabled", False)
    antispam = cfg.get("antispam_enabled", False)

    if not (any_lock or antiflood or antidup or antispam):
        return

    if await db.is_user_approved(chat_id, user_id):
        return
    if await is_user_group_or_global_admin(client, chat_id, user_id):
        return

    if any_lock:
        violated = _check_message_violates_locks(message, locks)
        if violated:
            try:
                await message.delete()
            except Exception:
                pass
            return

    raw_txt = (message.text or message.caption or "").strip()
    if antispam and raw_txt and SPAM_PATTERNS_RE.search(raw_txt):
        try:
            await message.delete()
        except Exception:
            pass
        return

    now = time.monotonic()
    if antidup and len(raw_txt) >= 1:
        s_limit = max(2, int(cfg.get("spam_limit", 3) or 3))
        s_window = max(5, float(cfg.get("spam_window", 30) or 30))
        prev = _LAST_MSG_HASH.get((chat_id, user_id))
        if prev and prev[0] == raw_txt.lower() and (now - prev[1]) < s_window:
            count_dup = prev[2] + 1
            _LAST_MSG_HASH[(chat_id, user_id)] = (raw_txt.lower(), prev[1], count_dup)
            if count_dup >= s_limit:
                _LAST_MSG_HASH.pop((chat_id, user_id), None)
                try:
                    await message.delete()
                except Exception:
                    pass
                w_cnt, _ = await db.add_warning(chat_id, user_id, "Repeating identical spam messages", 0)
                if w_cnt >= 2:
                    await db.reset_warnings(chat_id, user_id)
                    try:
                        await client.ban_chat_member(chat_id, user_id)
                        await client.send_message(
                            chat_id,
                            f" {message.from_user.mention} <b>𝐛𝐚𝐧𝐧𝐞𝐝 𝐟𝐨𝐫 𝐫𝐞𝐩𝐞𝐚𝐭𝐞𝐝 s𝐩𝐚𝐦 𝐦𝐞ss𝐚𝐠𝐞s!</b>",
                            parse_mode=enums.ParseMode.HTML,
                        )
                    except Exception:
                        pass
                else:
                    try:
                        await client.send_message(
                            chat_id,
                            f" {message.from_user.mention} <b>𝐰𝐚𝐫𝐧𝐞𝐝 (1/2) 𝐟𝐨𝐫 𝐫𝐞𝐩𝐞𝐚𝐭𝐢𝐧𝐠 𝐭𝐡𝐞 s𝐚𝐦𝐞 𝐦𝐞ss𝐚𝐠𝐞! 𝐧𝐞x𝐭 𝐯𝐢𝐨𝐥𝐚𝐭𝐢𝐨𝐧 𝐰𝐢𝐥𝐥 𝐛𝐚𝐧.</b>",
                            parse_mode=enums.ParseMode.HTML,
                        )
                    except Exception:
                        pass
                return
        else:
            _LAST_MSG_HASH[(chat_id, user_id)] = (raw_txt.lower(), now, 1)

    if antiflood:
        flimit = int(cfg.get("flood_limit", 5) or 5)
        fwin = float(cfg.get("flood_window", 5) or 5)
        faction = str(cfg.get("flood_action", "mute")).lower()
        dq = _FLOOD_TRACKER[(chat_id, user_id)]
        dq.append(now)
        while dq and (now - dq[0]) > fwin:
            dq.popleft()
        if len(dq) >= flimit:
            dq.clear()
            try:
                await message.delete()
            except Exception:
                pass
            try:
                if faction == "ban":
                    await client.ban_chat_member(chat_id, user_id)
                    act_lbl = " 𝐛𝐚𝐧𝐧𝐞𝐝"
                elif faction == "kick":
                    await client.ban_chat_member(chat_id, user_id)
                    await asyncio.sleep(0.5)
                    await client.unban_chat_member(chat_id, user_id)
                    act_lbl = " 𝐤𝐢𝐜𝐤𝐞𝐝"
                else:
                    await client.restrict_chat_member(
                        chat_id,
                        user_id,
                        permissions=MUTE_PERMS,
                        until_date=datetime.now() + timedelta(minutes=15),
                    )
                    act_lbl = " 𝐦𝐮𝐭𝐞𝐝 (15𝐦)"
                await client.send_message(
                    chat_id,
                    f" <b>𝐚𝐧𝐭𝐢-𝐟𝐥𝐨𝐨𝐝 𝐭𝐫𝐢𝐠𝐠𝐞𝐫𝐞𝐝!</b>\n"
                    f"• <b>𝐮s𝐞𝐫:</b> {message.from_user.mention} (<code>{user_id}</code>)\n"
                    f"• <b>𝐚𝐜𝐭𝐢𝐨𝐧:</b> <b>{act_lbl}</b>",
                    parse_mode=enums.ParseMode.HTML,
                )
            except Exception:
                pass


@Client.on_message(filters.command(["nightmode", "gautoreact", "cleanblue"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def hd_extra_pro_group_cmds(client: Client, message: Message):
    """Toggle Night Mode (media/sticker/link lock), Group Auto-Reaction, or Clean Blue Command Deletion."""
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, require_bot_admin=False, allow_channel=False
    )
    if not ok:
        return

    chat_id = message.chat.id
    cfg = await db.get_helpdesk_config(chat_id)
    cmd = message.command[0].lower()
    msg_txt = getattr(message, "text", None) or getattr(message, "caption", None) or ""
    arg = msg_txt.split(None, 1)[1].strip() if msg_txt and len(msg_txt.split(None, 1)) > 1 else ""

    if cmd == "nightmode":
        nm = not bool(cfg.get("nightmode_enabled", False)) if not arg else (arg.lower() in ("on", "true", "1", "yes", "enable"))
        await db.update_helpdesk_config(
            chat_id,
            {
                "nightmode_enabled": nm,
                "locks": {"media": nm, "stickers": nm, "gifs": nm, "links": nm},
            },
        )
        return await message.reply_text(
            f" <b>𝐠𝐫𝐨𝐮𝐩 𝐧𝐢𝐠𝐡𝐭 𝐦𝐨𝐝𝐞:</b> <code>{' 𝐞𝐧𝐚𝐛𝐥𝐞𝐝 (𝐦𝐞𝐝𝐢𝐚/s𝐭𝐢𝐜𝐤𝐞𝐫s/𝐥𝐢𝐧𝐤s 𝐥𝐨𝐜𝐤𝐞𝐝)' if nm else ' 𝐝𝐢s𝐚𝐛𝐥𝐞𝐝'}</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    if cmd == "gautoreact":
        if not arg or arg.lower() in ("off", "none", "disable"):
            await db.update_helpdesk_config(chat_id, {"auto_react_emoji": ""})
            return await message.reply_text(" <b>𝐠𝐫𝐨𝐮𝐩 𝐚𝐮𝐭𝐨-𝐫𝐞𝐚𝐜𝐭 𝐝𝐢s𝐚𝐛𝐥𝐞𝐝!</b>", quote=True, parse_mode=enums.ParseMode.HTML)
        emoji_val = arg.split()[0][:4]
        await db.update_helpdesk_config(chat_id, {"auto_react_emoji": emoji_val})
        return await message.reply_text(
            f" <b>𝐠𝐫𝐨𝐮𝐩 𝐚𝐮𝐭𝐨-𝐫𝐞𝐚𝐜𝐭 s𝐞𝐭 𝐭𝐨:</b> {html.escape(emoji_val)}",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    if cmd == "cleanblue":
        cb = not bool(cfg.get("clean_commands", False)) if not arg else (arg.lower() in ("on", "true", "1", "yes", "enable"))
        await db.update_helpdesk_config(chat_id, {"clean_commands": cb})
        return await message.reply_text(
            f" <b>𝐚𝐮𝐭𝐨-𝐜𝐥𝐞𝐚𝐧 𝐜𝐨𝐦𝐦𝐚𝐧𝐝 𝐦𝐞ss𝐚𝐠𝐞s:</b> <code>{' 𝐞𝐧𝐚𝐛𝐥𝐞𝐝' if cb else ' 𝐝𝐢s𝐚𝐛𝐥𝐞𝐝'}</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
