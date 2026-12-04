import gc
import html
import io
import os
import platform
import time
from typing import Any, Dict, List

try:
    import psutil
except ImportError:
    psutil = None

from pyrogram import Client, enums, filters
from pyrogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from config import Config
from database.users_chats_db import db
from info import BOT_START_TIME, COMMAND_PREFIXES
from plugins.core_db import mongo
from plugins.core_utils import (
    ERROR_LOG_FILE_PATH,
    FLOODWAIT_STATS,
    cache,
    clear_bug_reports,
    execute_with_floodwait,
    flush_bug_reports_to_log_channel,
    format_watermark_html,
    get_bug_report_summary,
    humanbytes,
    logger,
    rate_limit_manager,
    redact_secrets,
    safe_reply_text,
    task_manager,
    time_formatter,
    to_smallcaps,
)
from utils import (
    format_uptime_short,
    get_bot_uptime,
    is_admin_sync,
    is_chat_or_global_admin,
    safe_edit_message,
)


def _sc(text: str) -> str:
    return to_smallcaps(text)


def _build_quickhub_markup(is_adm: bool = False) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(f"👤 {_sc('user card')}", callback_data="hub_pro#usercard"),
            InlineKeyboardButton(f"📖 {_sc('bot guide')}", callback_data="hub_pro#guide_user"),
        ],
        [
            InlineKeyboardButton(f"🛡️ {_sc('group mod')}", callback_data="hub_pro#guide_group"),
            InlineKeyboardButton(f"📢 {_sc('channel suite')}", callback_data="hub_pro#guide_channel"),
        ],
        [
            InlineKeyboardButton(f"🎬 {_sc('media studio')}", callback_data="hub_pro#guide_media"),
            InlineKeyboardButton(f"📊 {_sc('live uptime')}", callback_data="hub_pro#uptime"),
        ],
    ]
    if is_adm:
        rows.append([
            InlineKeyboardButton(f"🐞 {_sc('bug log')}", callback_data="bug_act#refresh"),
            InlineKeyboardButton(f"⚡ {_sc('sys perf')}", callback_data="bug_act#sysperf"),
        ])
    rows.append([InlineKeyboardButton(f"❌ {_sc('close')}", callback_data="hub_pro#close")])
    return InlineKeyboardMarkup(rows)


def _build_guide_markup(section: str = "user") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                f"{'🔹 ' if section == 'user' else ''}👤 {_sc('user')}",
                callback_data="hub_pro#guide_user",
            ),
            InlineKeyboardButton(
                f"{'🔹 ' if section == 'media' else ''}🎬 {_sc('media')}",
                callback_data="hub_pro#guide_media",
            ),
        ],
        [
            InlineKeyboardButton(
                f"{'🔹 ' if section == 'group' else ''}🛡️ {_sc('group')}",
                callback_data="hub_pro#guide_group",
            ),
            InlineKeyboardButton(
                f"{'🔹 ' if section == 'channel' else ''}📢 {_sc('channel')}",
                callback_data="hub_pro#guide_channel",
            ),
        ],
        [
            InlineKeyboardButton(f"🔙 {_sc('quick hub')}", callback_data="hub_pro#home"),
            InlineKeyboardButton(f"❌ {_sc('close')}", callback_data="hub_pro#close"),
        ],
    ])


def _render_guide_text(section: str) -> str:
    sec = (section or "user").lower().strip()
    if sec == "media":
        return (
            f"🎬 <b>{_sc('media, stream & recovery commands')}</b>\n\n"
            f"• ⚡ <code>/autoset</code> — {_sc('auto caption, rename & stream panel')}\n"
            f"• 🗜️ <code>/compress</code> — {_sc('fast ffmpeg media compression')}\n"
            f"• 🌐 <code>/stream</code> — {_sc('instant http 206 player links')}\n"
            f"• ✏️ <code>/rename</code> — {_sc('custom filename & thumbnail')}\n"
            f"• 🔄 <code>/taskreport</code> — {_sc('active & recovered tasks')}"
            f"{format_watermark_html()}"
        )
    if sec == "group":
        return (
            f"🛡️ <b>{_sc('group admin & owner commands')}</b>\n\n"
            f"• 📊 <code>/modsummary</code> — {_sc('live bot rights & mod overview')}\n"
            f"• 🚫 <code>/antispaminfo</code> — {_sc('antiflood, locks & blacklist status')}\n"
            f"• 📌 <code>/pininfo</code> — {_sc('inspect or unpin pinned message')}\n"
            f"• 👮 <code>/helpdesk</code> — {_sc('70+ moderation & 16 lock tools')}\n"
            f"• 📝 <code>/notes</code> / <code>/filter</code> — {_sc('group notes & auto-filters')}"
            f"{format_watermark_html()}"
        )
    if sec == "channel":
        return (
            f"📢 <b>{_sc('channel admin & owner commands')}</b>\n\n"
            f"• 📈 <code>/channelstats</code> — {_sc('channel analytics & admin readiness')}\n"
            f"• 🧩 <code>/channelhelp</code> — {_sc('post, schedule & template suite')}\n"
            f"• 🔗 <code>/connect</code> — {_sc('link channel to pm control')}\n"
            f"• 📝 <code>/cautocaption</code> — {_sc('auto-caption channel posts')}\n"
            f"• 🌐 <code>/cautostream</code> — {_sc('auto-stream channel media')}"
            f"{format_watermark_html()}"
        )
    return (
        f"👤 <b>{_sc('user quick commands')}</b>\n\n"
        f"• 🚀 <code>/quickhub</code> — {_sc('all-in-one interactive quick hub')}\n"
        f"• 🪪 <code>/usercard</code> — {_sc('your profile, dc & chat card')}\n"
        f"• 📖 <code>/botguide</code> — {_sc('categorized command explorer')}\n"
        f"• ⏱️ <code>/uptime</code> / <code>/ping</code> — {_sc('live latency & uptime')}\n"
        f"• 🆘 <code>/help</code> — {_sc('full bot module directory')}"
        f"{format_watermark_html()}"
    )


async def _render_usercard_text(user: Any, chat: Any) -> str:
    if not user:
        return f"⚠️ <b>{_sc('user details unavailable for anonymous sender.')}</b>"
    uid = int(getattr(user, "id", 0) or 0)
    uname = f"@{user.username}" if getattr(user, "username", None) else _sc("none")
    full_name = html.escape(
        f"{getattr(user, 'first_name', '') or ''} {getattr(user, 'last_name', '') or ''}".strip() or "User"
    )
    dc_id = getattr(user, "dc_id", None) or "N/A"
    role = f"👑 {_sc('bot admin')}" if is_admin_sync(uid) else f"👤 {_sc('standard user')}"
    chat_title = html.escape(str(getattr(chat, "title", None) or _sc("private chat")))
    chat_id = int(getattr(chat, "id", 0) or 0)
    chat_type = str(getattr(getattr(chat, "type", None), "name", "PRIVATE")).lower()
    return (
        f"🪪 <b>{_sc('user & chat profile card')}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"• ✨ <b>{_sc('name')}:</b> {full_name}\n"
        f"• 🆔 <b>{_sc('user id')}:</b> <code>{uid}</code>\n"
        f"• 🔗 <b>{_sc('username')}:</b> <code>{html.escape(str(uname))}</code>\n"
        f"• 🌐 <b>{_sc('dc id')}:</b> <code>{dc_id}</code>\n"
        f"• 🎖️ <b>{_sc('role')}:</b> {role}\n\n"
        f"💬 <b>{_sc('current chat')}:</b> {chat_title}\n"
        f"• 📌 <b>{_sc('chat id')}:</b> <code>{chat_id}</code> │ 🏷️ <code>{_sc(chat_type)}</code>"
        f"{format_watermark_html()}"
    )


async def _build_modsummary_text(client: Client, chat_id: int, chat_title: str) -> str:
    settings = await db.get_settings(chat_id) if hasattr(db, "get_settings") else {}
    if not isinstance(settings, dict):
        settings = {}
    members_cnt = "N/A"
    slowmode_s = 0
    bot_rights: List[str] = []
    try:
        chat_obj = await client.get_chat(chat_id)
        members_cnt = str(getattr(chat_obj, "members_count", "N/A") or "N/A")
        slowmode_s = int(getattr(chat_obj, "slow_mode_delay", 0) or 0)
    except Exception as e:
        logger.debug("modsummary get_chat %s notice: %s", chat_id, e)

    try:
        me = await client.get_me()
        bot_mem = await client.get_chat_member(chat_id, me.id)
        priv = getattr(bot_mem, "privileges", None)
        if priv:
            if getattr(priv, "can_delete_messages", False):
                bot_rights.append("🗑️ Delete")
            if getattr(priv, "can_restrict_members", False):
                bot_rights.append("🔨 Restrict")
            if getattr(priv, "can_pin_messages", False):
                bot_rights.append("📌 Pin")
            if getattr(priv, "can_promote_members", False):
                bot_rights.append("👑 Promote")
            if getattr(priv, "can_post_messages", False):
                bot_rights.append("📢 Post")
    except Exception as e:
        logger.debug("modsummary bot_mem %s notice: %s", chat_id, e)

    rights_txt = ", ".join(bot_rights) if bot_rights else _sc("standard / non-admin")
    welcome_on = "✅" if settings.get("welcome", True) else "❌"
    autodel_val = int(settings.get("auto_delete", 0) or 0)
    antiflood_val = settings.get("antiflood", False)
    antilink_val = settings.get("antilink", False)

    return (
        f"🛡️ <b>{_sc('group & channel moderation summary')}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"• 💬 <b>{_sc('chat')}:</b> {html.escape(chat_title)} (<code>{chat_id}</code>)\n"
        f"• 👥 <b>{_sc('members')}:</b> <code>{members_cnt}</code> │ ⏱️ <b>{_sc('slowmode')}:</b> <code>{slowmode_s}s</code>\n"
        f"• 🤖 <b>{_sc('bot rights')}:</b> {_sc(rights_txt)}\n\n"
        f"⚙️ <b>{_sc('active protections')}:</b>\n"
        f"• 👋 <b>{_sc('welcome')}:</b> {welcome_on} │ 🗑️ <b>{_sc('auto-delete')}:</b> <code>{autodel_val}s</code>\n"
        f"• 🌊 <b>{_sc('anti-flood')}:</b> {'✅' if antiflood_val else '❌'} │ 🔗 <b>{_sc('anti-link')}:</b> {'✅' if antilink_val else '❌'}"
        f"{format_watermark_html()}"
    )


def _render_buglog_text(limit: int = 12) -> str:
    rep = get_bug_report_summary(limit=limit)
    st = rep.get("stats", {})
    items = rep.get("items", [])
    fw = rate_limit_manager.get_stats()

    header = (
        f"🐞 <b>{_sc('expanded error & bug inspector')}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"• 📦 <b>{_sc('captured')}:</b> <code>{st.get('total_captured', 0)}</code> │ "
        f"🔎 <b>{_sc('unique')}:</b> <code>{st.get('unique_signatures', 0)}</code>\n"
        f"• 📄 <b>{_sc('error log file')}:</b> <code>{rep.get('error_file_kb', 0.0)} KB</code> │ "
        f"🛡️ <b>{_sc('floodwaits')}:</b> <code>{fw.get('total_events', 0)}</code> (<code>{fw.get('total_slept_seconds', 0)}s</code>)\n\n"
    )
    if not items:
        return header + f"✅ <b>{_sc('zero active errors or bugs recorded!')}</b>" + format_watermark_html()

    rows: List[str] = []
    for idx, it in enumerate(items[:8], 1):
        ts_str = time.strftime("%H:%M:%S", time.localtime(it.get("last_ts", time.time())))
        src = html.escape(str(it.get("source", "core"))[:36])
        etype = html.escape(str(it.get("error_type", "Err"))[:28])
        msg = html.escape(redact_secrets(str(it.get("message", "")))[:120])
        rows.append(
            f"{idx}. <b>[{html.escape(it.get('level', 'ERR'))}]</b> <code>{src}</code> ×<code>{it.get('count', 1)}</code> (<code>{ts_str}</code>)\n"
            f"   <code>{etype}: {msg}</code>"
        )
    return (header + "\n".join(rows))[:3950] + format_watermark_html()


def _build_buglog_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(f"🔄 {_sc('refresh')}", callback_data="bug_act#refresh"),
            InlineKeyboardButton(f"📥 {_sc('download log')}", callback_data="bug_act#download"),
        ],
        [
            InlineKeyboardButton(f"📤 {_sc('send digest')}", callback_data="bug_act#digest"),
            InlineKeyboardButton(f"🧹 {_sc('clear errors')}", callback_data="bug_act#clear"),
        ],
        [
            InlineKeyboardButton(f"⚡ {_sc('sys perf')}", callback_data="bug_act#sysperf"),
            InlineKeyboardButton(f"❌ {_sc('close')}", callback_data="bug_act#close"),
        ],
    ])


async def _render_sysperf_text() -> str:
    uptime_s = int(time.time() - BOT_START_TIME)
    cpu_str = "N/A"
    ram_str = "N/A"
    if psutil is not None:
        try:
            cpu_str = f"{psutil.cpu_percent(interval=None):.1f}%"
            vm = psutil.virtual_memory()
            ram_str = f"{humanbytes(vm.used)} / {humanbytes(vm.total)} ({vm.percent:.0f}%)"
        except Exception as e:
            logger.debug("sysperf psutil notice: %s", e)

    c_stats = await cache.get_stats()
    fw = rate_limit_manager.get_stats()
    rec = task_manager.get_recovery_report()
    db_mode = "MongoDB" if getattr(mongo, "db", None) is not None else "In-Memory"

    return (
        f"⚡ <b>{_sc('system performance & health')}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"• 🐍 <b>{_sc('python')}:</b> <code>{platform.python_version()}</code> │ ⏱️ <b>{_sc('uptime')}:</b> <code>{format_uptime_short(uptime_s)}</code>\n"
        f"• 🖥️ <b>{_sc('cpu / ram')}:</b> <code>{cpu_str}</code> │ <code>{ram_str}</code>\n"
        f"• 💾 <b>{_sc('database')}:</b> <code>{_sc(db_mode)}</code>\n"
        f"• 🧠 <b>{_sc('ram cache')}:</b> <code>{c_stats.get('cached_keys', 0)}</code> {_sc('keys')} (<code>{c_stats.get('hit_ratio_percent', 100)}%</code>)\n"
        f"• 🔄 <b>{_sc('tasks')}:</b> <code>{task_manager.active_count}</code> / <code>{Config.MAX_CONCURRENT_TASKS}</code> │ "
        f"{_sc('recovered')}: <code>{rec.get('recovered_tasks', 0)}</code>\n"
        f"• 🛡️ <b>{_sc('floodwait coalesced')}:</b> <code>{fw.get('coalesced_progress_edits', 0)}</code> │ "
        f"<b>{_sc('events')}:</b> <code>{fw.get('total_events', 0)}</code>"
        f"{format_watermark_html()}"
    )


def _build_sysperf_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(f"🔄 {_sc('refresh')}", callback_data="bug_act#sysperf"),
            InlineKeyboardButton(f"🗑️ {_sc('run gc')}", callback_data="bug_act#gc"),
        ],
        [
            InlineKeyboardButton(f"🐞 {_sc('bug log')}", callback_data="bug_act#refresh"),
            InlineKeyboardButton(f"❌ {_sc('close')}", callback_data="bug_act#close"),
        ],
    ])


@Client.on_message(filters.command(["quickhub"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def quickhub_command(client: Client, message: Message):
    uid = message.from_user.id if message.from_user else 0
    is_adm = is_admin_sync(uid)
    txt = (
        f"🚀 <b>{_sc('multi task bot – mmw botz ™ quick hub')}</b>\n\n"
        f"✨ {_sc('tap any button below for instant user, group, channel, or admin tools.')}"
        f"{format_watermark_html()}"
    )
    await safe_reply_text(
        message,
        txt,
        reply_markup=_build_quickhub_markup(is_adm=is_adm),
        parse_mode=enums.ParseMode.HTML,
        quote=True,
    )


@Client.on_message(filters.command(["usercard"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def usercard_command(client: Client, message: Message):
    target_user = message.reply_to_message.from_user if (message.reply_to_message and message.reply_to_message.from_user) else message.from_user
    txt = await _render_usercard_text(target_user, message.chat)
    markup = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(f"🔄 {_sc('refresh')}", callback_data="hub_pro#usercard"),
            InlineKeyboardButton(f"🚀 {_sc('quick hub')}", callback_data="hub_pro#home"),
        ],
        [InlineKeyboardButton(f"❌ {_sc('close')}", callback_data="hub_pro#close")],
    ])
    await safe_reply_text(message, txt, reply_markup=markup, parse_mode=enums.ParseMode.HTML, quote=True)


@Client.on_message(filters.command(["botguide"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def botguide_command(client: Client, message: Message):
    txt = _render_guide_text("user")
    await safe_reply_text(
        message,
        txt,
        reply_markup=_build_guide_markup("user"),
        parse_mode=enums.ParseMode.HTML,
        quote=True,
    )


@Client.on_message(filters.command(["modsummary", "antispaminfo"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def modsummary_command(client: Client, message: Message):
    if message.chat.type == enums.ChatType.PRIVATE:
        return await safe_reply_text(
            message,
            f"ℹ️ <b>{_sc('use this command inside a group or channel!')}</b>",
            parse_mode=enums.ParseMode.HTML,
            quote=True,
        )
    uid = message.from_user.id if message.from_user else 0
    sc_id = message.sender_chat.id if message.sender_chat else 0
    if not await is_chat_or_global_admin(client, message.chat.id, uid, sc_id):
        return await safe_reply_text(
            message,
            f"🚫 <b>{_sc('group/channel admins or owner only!')}</b>",
            parse_mode=enums.ParseMode.HTML,
            quote=True,
        )
    txt = await _build_modsummary_text(client, message.chat.id, message.chat.title or "Chat")
    markup = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(f"🔄 {_sc('refresh')}", callback_data="hub_pro#modsummary"),
            InlineKeyboardButton(f"📌 {_sc('pin info')}", callback_data="hub_pro#pininfo"),
        ],
        [InlineKeyboardButton(f"❌ {_sc('close')}", callback_data="hub_pro#close")],
    ])
    await safe_reply_text(message, txt, reply_markup=markup, parse_mode=enums.ParseMode.HTML, quote=True)


@Client.on_message(filters.command(["channelstats"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def channelstats_command(client: Client, message: Message):
    if message.chat.type == enums.ChatType.PRIVATE:
        return await safe_reply_text(
            message,
            f"📢 <b>{_sc('use this command inside a channel or supergroup!')}</b>",
            parse_mode=enums.ParseMode.HTML,
            quote=True,
        )
    uid = message.from_user.id if message.from_user else 0
    sc_id = message.sender_chat.id if message.sender_chat else 0
    if not await is_chat_or_global_admin(client, message.chat.id, uid, sc_id):
        return await safe_reply_text(
            message,
            f"🚫 <b>{_sc('channel/group admins or owner only!')}</b>",
            parse_mode=enums.ParseMode.HTML,
            quote=True,
        )
    chat_obj = await client.get_chat(message.chat.id)
    title = html.escape(str(getattr(chat_obj, "title", None) or "Channel"))
    subs = getattr(chat_obj, "members_count", "N/A") or "N/A"
    uname = f"@{chat_obj.username}" if getattr(chat_obj, "username", None) else _sc("private")
    linked = getattr(chat_obj, "linked_chat", None)
    linked_txt = html.escape(str(linked.title)) if linked else _sc("none")
    txt = (
        f"📢 <b>{_sc('channel & supergroup analytics')}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"• 📌 <b>{_sc('title')}:</b> {title}\n"
        f"• 🆔 <b>{_sc('chat id')}:</b> <code>{message.chat.id}</code>\n"
        f"• 👥 <b>{_sc('members / subs')}:</b> <code>{subs}</code>\n"
        f"• 🔗 <b>{_sc('username')}:</b> <code>{html.escape(str(uname))}</code>\n"
        f"• 💬 <b>{_sc('linked chat')}:</b> {linked_txt}"
        f"{format_watermark_html()}"
    )
    markup = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(f"🛡️ {_sc('mod summary')}", callback_data="hub_pro#modsummary"),
            InlineKeyboardButton(f"📌 {_sc('pin info')}", callback_data="hub_pro#pininfo"),
        ],
        [InlineKeyboardButton(f"❌ {_sc('close')}", callback_data="hub_pro#close")],
    ])
    await safe_reply_text(message, txt, reply_markup=markup, parse_mode=enums.ParseMode.HTML, quote=True)


@Client.on_message(filters.command(["pininfo"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def pininfo_command(client: Client, message: Message):
    if message.chat.type == enums.ChatType.PRIVATE:
        return await safe_reply_text(
            message,
            f"📌 <b>{_sc('use this command in a group or channel!')}</b>",
            parse_mode=enums.ParseMode.HTML,
            quote=True,
        )
    chat_obj = await client.get_chat(message.chat.id)
    pinned = getattr(chat_obj, "pinned_message", None)
    if not pinned:
        return await safe_reply_text(
            message,
            f"📌 <b>{_sc('no pinned message found in this chat.')}</b>",
            parse_mode=enums.ParseMode.HTML,
            quote=True,
        )
    preview = html.escape(str(getattr(pinned, "text", None) or getattr(pinned, "caption", None) or _sc("media message"))[:240])
    link = getattr(pinned, "link", "") or ""
    link_line = f"\n• 🔗 <a href='{link}'>{_sc('jump to pinned message')}</a>" if link else ""
    txt = (
        f"📌 <b>{_sc('current pinned message')}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"• 🆔 <b>{_sc('msg id')}:</b> <code>{pinned.id}</code>\n"
        f"• 📝 <b>{_sc('preview')}:</b> <i>{preview}</i>"
        f"{link_line}"
        f"{format_watermark_html()}"
    )
    markup = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(f"🔄 {_sc('refresh')}", callback_data="hub_pro#pininfo"),
            InlineKeyboardButton(f"🔓 {_sc('unpin')}", callback_data="hub_pro#unpin"),
        ],
        [InlineKeyboardButton(f"❌ {_sc('close')}", callback_data="hub_pro#close")],
    ])
    await safe_reply_text(message, txt, reply_markup=markup, parse_mode=enums.ParseMode.HTML, quote=True)


@Client.on_message(filters.command(["buglog", "errorlog"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def buglog_command(client: Client, message: Message):
    uid = message.from_user.id if message.from_user else 0
    if not is_admin_sync(uid):
        return await safe_reply_text(
            message,
            f"🚫 <b>{_sc('this command is restricted to bot admins only.')}</b>",
            parse_mode=enums.ParseMode.HTML,
            quote=True,
        )
    await safe_reply_text(
        message,
        _render_buglog_text(),
        reply_markup=_build_buglog_markup(),
        parse_mode=enums.ParseMode.HTML,
        quote=True,
    )


@Client.on_message(filters.command(["logdigest"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def logdigest_command(client: Client, message: Message):
    uid = message.from_user.id if message.from_user else 0
    if not is_admin_sync(uid):
        return await safe_reply_text(
            message,
            f"🚫 <b>{_sc('bot admins only.')}</b>",
            parse_mode=enums.ParseMode.HTML,
            quote=True,
        )
    sent = await flush_bug_reports_to_log_channel(client, force=True)
    status_txt = _sc("coalesced digest sent to log channel!") if sent else _sc("no pending errors/bugs or log channel not configured.")
    await safe_reply_text(
        message,
        f"📤 <b>{status_txt}</b>",
        parse_mode=enums.ParseMode.HTML,
        quote=True,
    )


@Client.on_message(filters.command(["clearerrors"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def clearerrors_command(client: Client, message: Message):
    uid = message.from_user.id if message.from_user else 0
    if not is_admin_sync(uid):
        return await safe_reply_text(
            message,
            f"🚫 <b>{_sc('bot admins only.')}</b>",
            parse_mode=enums.ParseMode.HTML,
            quote=True,
        )
    cleared = clear_bug_reports()
    await safe_reply_text(
        message,
        f"🧹 <b>{_sc('cleared')} <code>{cleared}</code> {_sc('error signatures & truncated errors_bugs.log!')}</b>",
        parse_mode=enums.ParseMode.HTML,
        quote=True,
    )


@Client.on_message(filters.command(["sysperf"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def sysperf_command(client: Client, message: Message):
    uid = message.from_user.id if message.from_user else 0
    if not is_admin_sync(uid):
        return await safe_reply_text(
            message,
            f"🚫 <b>{_sc('bot admins only.')}</b>",
            parse_mode=enums.ParseMode.HTML,
            quote=True,
        )
    await safe_reply_text(
        message,
        await _render_sysperf_text(),
        reply_markup=_build_sysperf_markup(),
        parse_mode=enums.ParseMode.HTML,
        quote=True,
    )


@Client.on_callback_query(filters.regex(r"^hub_pro#"))
async def hub_pro_callback(client: Client, query: CallbackQuery):
    act = query.data.split("#", 1)[1]
    uid = query.from_user.id if query.from_user else 0
    is_adm = is_admin_sync(uid)

    if act == "close":
        await query.answer(f"✅ {_sc('closed')}")
        try:
            await query.message.delete()
        except Exception as e:
            logger.debug("hub_pro close delete notice: %s", e)
        return

    if act == "home":
        await query.answer()
        txt = (
            f"🚀 <b>{_sc('multi task bot – mmw botz ™ quick hub')}</b>\n\n"
            f"✨ {_sc('tap any button below for instant user, group, channel, or admin tools.')}"
            f"{format_watermark_html()}"
        )
        await safe_edit_message(query.message, txt, reply_markup=_build_quickhub_markup(is_adm=is_adm), parse_mode=enums.ParseMode.HTML)
        return

    if act == "usercard":
        await query.answer()
        txt = await _render_usercard_text(query.from_user, query.message.chat)
        markup = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(f"🔄 {_sc('refresh')}", callback_data="hub_pro#usercard"),
                InlineKeyboardButton(f"🔙 {_sc('quick hub')}", callback_data="hub_pro#home"),
            ],
            [InlineKeyboardButton(f"❌ {_sc('close')}", callback_data="hub_pro#close")],
        ])
        await safe_edit_message(query.message, txt, reply_markup=markup, parse_mode=enums.ParseMode.HTML)
        return

    if act.startswith("guide_"):
        sec = act.split("_", 1)[1]
        await query.answer()
        await safe_edit_message(
            query.message,
            _render_guide_text(sec),
            reply_markup=_build_guide_markup(sec),
            parse_mode=enums.ParseMode.HTML,
        )
        return

    if act == "uptime":
        up = await get_bot_uptime()
        await query.answer(f"⏱️ {_sc('uptime')}: {up}", show_alert=True)
        return

    if act == "modsummary":
        if query.message.chat.type == enums.ChatType.PRIVATE:
            return await query.answer(f"ℹ️ {_sc('group/channel only')}", show_alert=True)
        if not await is_chat_or_global_admin(client, query.message.chat.id, uid):
            return await query.answer(f"🚫 {_sc('admins only!')}", show_alert=True)
        await query.answer()
        txt = await _build_modsummary_text(client, query.message.chat.id, query.message.chat.title or "Chat")
        markup = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(f"🔄 {_sc('refresh')}", callback_data="hub_pro#modsummary"),
                InlineKeyboardButton(f"📌 {_sc('pin info')}", callback_data="hub_pro#pininfo"),
            ],
            [InlineKeyboardButton(f"❌ {_sc('close')}", callback_data="hub_pro#close")],
        ])
        await safe_edit_message(query.message, txt, reply_markup=markup, parse_mode=enums.ParseMode.HTML)
        return

    if act == "pininfo":
        if query.message.chat.type == enums.ChatType.PRIVATE:
            return await query.answer(f"ℹ️ {_sc('group/channel only')}", show_alert=True)
        await query.answer()
        chat_obj = await client.get_chat(query.message.chat.id)
        pinned = getattr(chat_obj, "pinned_message", None)
        if not pinned:
            return await safe_edit_message(
                query.message,
                f"📌 <b>{_sc('no pinned message found in this chat.')}</b>",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(f"❌ {_sc('close')}", callback_data="hub_pro#close")]]),
                parse_mode=enums.ParseMode.HTML,
            )
        preview = html.escape(str(getattr(pinned, "text", None) or getattr(pinned, "caption", None) or _sc("media message"))[:240])
        txt = (
            f"📌 <b>{_sc('current pinned message')}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"• 🆔 <b>{_sc('msg id')}:</b> <code>{pinned.id}</code>\n"
            f"• 📝 <b>{_sc('preview')}:</b> <i>{preview}</i>"
            f"{format_watermark_html()}"
        )
        markup = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(f"🔄 {_sc('refresh')}", callback_data="hub_pro#pininfo"),
                InlineKeyboardButton(f"🔓 {_sc('unpin')}", callback_data="hub_pro#unpin"),
            ],
            [InlineKeyboardButton(f"❌ {_sc('close')}", callback_data="hub_pro#close")],
        ])
        await safe_edit_message(query.message, txt, reply_markup=markup, parse_mode=enums.ParseMode.HTML)
        return

    if act == "unpin":
        if query.message.chat.type == enums.ChatType.PRIVATE:
            return await query.answer(f"ℹ️ {_sc('group/channel only')}", show_alert=True)
        if not await is_chat_or_global_admin(client, query.message.chat.id, uid):
            return await query.answer(f"🚫 {_sc('admins only!')}", show_alert=True)
        try:
            chat_obj = await client.get_chat(query.message.chat.id)
            pinned = getattr(chat_obj, "pinned_message", None)
            if pinned:
                await execute_with_floodwait(pinned.unpin)
                await query.answer(f"🔓 {_sc('unpinned!')}", show_alert=True)
            else:
                await query.answer(f"ℹ️ {_sc('nothing pinned')}", show_alert=True)
        except Exception as e:
            await query.answer(f"⚠️ {e}", show_alert=True)
        return


@Client.on_callback_query(filters.regex(r"^bug_act#"))
async def bug_act_callback(client: Client, query: CallbackQuery):
    uid = query.from_user.id if query.from_user else 0
    if not is_admin_sync(uid):
        return await query.answer(f"🚫 {_sc('bot admins only!')}", show_alert=True)

    act = query.data.split("#", 1)[1]
    if act == "close":
        await query.answer(f"✅ {_sc('closed')}")
        try:
            await query.message.delete()
        except Exception as e:
            logger.debug("bug_act close delete notice: %s", e)
        return

    if act == "refresh":
        await query.answer(f"🔄 {_sc('refreshed')}")
        await safe_edit_message(query.message, _render_buglog_text(), reply_markup=_build_buglog_markup(), parse_mode=enums.ParseMode.HTML)
        return

    if act == "sysperf":
        await query.answer(f"⚡ {_sc('system perf')}")
        await safe_edit_message(query.message, await _render_sysperf_text(), reply_markup=_build_sysperf_markup(), parse_mode=enums.ParseMode.HTML)
        return

    if act == "gc":
        collected = gc.collect()
        await query.answer(f"🗑️ {_sc('gc freed')}: {collected} {_sc('objects')}", show_alert=True)
        await safe_edit_message(query.message, await _render_sysperf_text(), reply_markup=_build_sysperf_markup(), parse_mode=enums.ParseMode.HTML)
        return

    if act == "digest":
        ok = await flush_bug_reports_to_log_channel(client, force=True)
        await query.answer(f"📤 {_sc('digest sent') if ok else _sc('nothing pending / no log channel')}", show_alert=True)
        return

    if act == "clear":
        cleared = clear_bug_reports()
        await query.answer(f"🧹 {_sc('cleared')} {cleared} {_sc('errors')}", show_alert=True)
        await safe_edit_message(query.message, _render_buglog_text(), reply_markup=_build_buglog_markup(), parse_mode=enums.ParseMode.HTML)
        return

    if act == "download":
        content = ""
        if os.path.isfile(ERROR_LOG_FILE_PATH) and os.path.getsize(ERROR_LOG_FILE_PATH) > 0:
            with open(ERROR_LOG_FILE_PATH, "r", encoding="utf-8", errors="ignore") as fh:
                content = redact_secrets(fh.read())
        else:
            rep = get_bug_report_summary(limit=50)
            content = "\n".join(
                f"[{it['level']}] {it['source']} x{it['count']}: {it['error_type']} - {it['message']}\n{it.get('traceback', '')}"
                for it in rep.get("items", [])
            )
        if not content.strip():
            return await query.answer(f"✅ {_sc('no errors logged yet!')}", show_alert=True)
        await query.answer(f"📥 {_sc('sending error log...')}")
        bio = io.BytesIO(content.encode("utf-8"))
        bio.name = "errors_bugs_redacted.txt"
        await execute_with_floodwait(
            query.message.reply_document,
            document=bio,
            caption=f"🐞 <b>{_sc('expanded error & bug log (secrets redacted)')}</b>",
            parse_mode=enums.ParseMode.HTML,
        )
