import gc
import html
import os
import time
from typing import Any, Dict, Tuple

from pyrogram import Client, enums, filters
from pyrogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from config import Config
from database.users_chats_db import db
from info import ADMINS, COMMAND_PREFIXES
from utils import safe_edit_message
from plugins.core_utils import (
    FLOODWAIT_STATS,
    log_action,
    rate_limit_manager,
    safe_answer_callback,
    safe_reply_text,
    styled_button,
    to_smallcaps,
)

_DEFAULT_MODES = ("manual", "auto_rename", "auto_compress", "auto_stream")
_MODE_LABELS = {
    "manual": "🎛️ Manual Menu",
    "auto_rename": "✏️ Auto Rename",
    "auto_compress": "🗜️ Auto Compress",
    "auto_stream": "⚡ Auto Fast Stream",
}


def _is_admin(uid: int) -> bool:
    u = int(uid or 0)
    return bool(u and (u == int(getattr(Config, "OWNER_ID", 0) or 0) or u in ADMINS or u in getattr(Config, "ADMINS", ())))


def _get_bool(attr: str, default: bool = True) -> bool:
    return bool(getattr(Config, attr, default))


def _set_cfg(attr: str, value: Any) -> None:
    setattr(Config, attr, value)


def _get_ram_mb() -> float:
    try:
        with open("/proc/self/status", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    return round(int(line.split()[1]) / 1024.0, 1)
    except Exception:
        pass
    return 0.0


def build_admin_custom_view() -> Tuple[str, InlineKeyboardMarkup]:
    wm = str(getattr(Config, "WATERMARK", "MMW BOTZ ™"))
    wm_url = str(getattr(Config, "WATERMARK_URL", "https://t.me/mallumovieworldmain2"))
    def_mode = str(getattr(Config, "DEFAULT_FILE_MODE", "manual")).lower()
    if def_mode not in _DEFAULT_MODES:
        def_mode = "manual"

    c_btn = _get_bool("BTN_COLOR_AUTO_ENABLED", True)
    c_run = _get_bool("CODE_RUNNER_PUBLIC", True)
    f_str = _get_bool("FAST_STREAM_ENABLED", True)
    maint = _get_bool("MAINTENANCE_MODE", False)

    text = (
        f"🛠️ <b>{to_smallcaps('owner & admin pro customization studio')}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🏷️ <b>{to_smallcaps('watermark')}:</b> <code>{html.escape(wm)}</code>\n"
        f"🔗 <b>{to_smallcaps('watermark url')}:</b> <code>{html.escape(wm_url)}</code>\n"
        f"🎛️ <b>{to_smallcaps('default file mode')}:</b> <b>{_MODE_LABELS[def_mode]}</b>\n\n"
        f"⚡ <b>{to_smallcaps('quick owner commands')}:</b>\n"
        f"• <code>/adminsettings</code> — {to_smallcaps('mega owner & admin settings')}\n"
        f"• <code>/setwatermark New Brand ™</code>\n"
        f"• <code>/setwmurl https://t.me/yourchannel</code>\n"
        f"• <code>/setdefaultmode manual|auto_rename|auto_compress|auto_stream</code>\n"
        f"• <code>/syshealth</code> • <code>/gc</code> • <code>/whois &lt;user_id&gt;</code>"
    )

    kb = InlineKeyboardMarkup([
        [
            styled_button(f"{'✅ ' if def_mode == 'manual' else ''}🎛️ {to_smallcaps('manual')}", callback_data="admpro|mode|manual", style="success" if def_mode == "manual" else "primary"),
            styled_button(f"{'✅ ' if def_mode == 'auto_rename' else ''}✏️ {to_smallcaps('auto rename')}", callback_data="admpro|mode|auto_rename", style="success" if def_mode == "auto_rename" else "primary"),
        ],
        [
            styled_button(f"{'✅ ' if def_mode == 'auto_compress' else ''}🗜️ {to_smallcaps('auto compress')}", callback_data="admpro|mode|auto_compress", style="success" if def_mode == "auto_compress" else "primary"),
            styled_button(f"{'✅ ' if def_mode == 'auto_stream' else ''}⚡ {to_smallcaps('auto stream')}", callback_data="admpro|mode|auto_stream", style="success" if def_mode == "auto_stream" else "primary"),
        ],
        [
            styled_button(f"🎨 {to_smallcaps('color btns')}: {'ᴏɴ' if c_btn else 'ᴏꜰꜰ'}", callback_data="admpro|toggle|BTN_COLOR_AUTO_ENABLED", style="success" if c_btn else "danger"),
            styled_button(f"💻 {to_smallcaps('public runner')}: {'ᴏɴ' if c_run else 'ᴏꜰꜰ'}", callback_data="admpro|toggle|CODE_RUNNER_PUBLIC", style="success" if c_run else "danger"),
        ],
        [
            styled_button(f"🚀 {to_smallcaps('fast stream')}: {'ᴏɴ' if f_str else 'ᴏꜰꜰ'}", callback_data="admpro|toggle|FAST_STREAM_ENABLED", style="success" if f_str else "danger"),
            styled_button(f"🚧 {to_smallcaps('maintenance')}: {'ᴏɴ' if maint else 'ᴏꜰꜰ'}", callback_data="admpro|toggle|MAINTENANCE_MODE", style="danger" if maint else "success"),
        ],
        [
            styled_button(f"⚙️ {to_smallcaps('global toggles')}", callback_data="adm_panel#global_cfg", style="primary"),
            styled_button(f"🔧 {to_smallcaps('engine tuner')}", callback_data="adm_panel#engine_hub", style="primary"),
        ],
        [
            styled_button(f"📊 {to_smallcaps('live health & fw')}", callback_data="admpro|health", style="primary"),
            styled_button(f"🧹 {to_smallcaps('flush ram & cache')}", callback_data="admpro|flush_ram", style="danger"),
        ],
        [
            styled_button(f"👑 {to_smallcaps('admin panel')}", callback_data="adm_panel#home", style="primary"),
            styled_button(f"🏠 {to_smallcaps('home')}", callback_data="nav_home", style="primary"),
        ],
    ])
    return text, kb


def _build_health_text() -> str:
    ram_mb = _get_ram_mb()
    fw_stats = rate_limit_manager.get_stats()
    stream_stats: Dict[str, Any] = {}
    try:
        from plugins.core_web import STREAM_CHUNK_CACHE
        stream_stats = STREAM_CHUNK_CACHE.stats()
    except Exception:
        pass
    return (
        f"📊 <b>{to_smallcaps('live system health & floodwait telemetry')}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"• 🧠 <b>{to_smallcaps('process ram')}:</b> <code>{ram_mb} MB</code>\n"
        f"• ⚡ <b>{to_smallcaps('stream cache')}:</b> <code>{stream_stats.get('used_mb', 0)} / {stream_stats.get('max_mb', 0)} MB</code> (<code>{stream_stats.get('entries', 0)}</code> chunks)\n"
        f"• 🌊 <b>{to_smallcaps('floodwait events')}:</b> <code>{FLOODWAIT_STATS.get('total_events', 0)}</code>\n"
        f"• ⏳ <b>{to_smallcaps('total fw slept')}:</b> <code>{FLOODWAIT_STATS.get('total_slept_seconds', 0)}s</code>\n"
        f"• 🛡️ <b>{to_smallcaps('last fw method')}:</b> <code>{html.escape(str(FLOODWAIT_STATS.get('last_method', 'none')))}</code>\n"
        f"• 🎯 <b>{to_smallcaps('active cooldown')}:</b> <code>{fw_stats.get('active_cooldown_s', 0)}s</code>\n"
        f"• 📉 <b>{to_smallcaps('backoff factor')}:</b> <code>{fw_stats.get('adaptive_backoff_factor', 1.0)}x</code>"
    )


_OWNER_ADMINS = list(
    dict.fromkeys(
        ([int(getattr(Config, "OWNER_ID", 0) or 0)] if getattr(Config, "OWNER_ID", 0) else [])
        + list(ADMINS or [])
        + list(getattr(Config, "ADMINS", []) or [])
    )
)


@Client.on_message(filters.command(["admincustom", "botcustom", "setcustom"], prefixes=COMMAND_PREFIXES) & filters.user(_OWNER_ADMINS))
async def admin_custom_studio_cmd(client: Client, message: Message):
    text, kb = build_admin_custom_view()
    await safe_reply_text(message, text, reply_markup=kb, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command(["setwatermark", "setwm"], prefixes=COMMAND_PREFIXES) & filters.user(_OWNER_ADMINS))
async def set_watermark_cmd(client: Client, message: Message):
    parts = message.text.split(None, 1) if message.text else []
    if len(parts) < 2 or not parts[1].strip():
        return await safe_reply_text(
            message,
            f"⚠️ <b>{to_smallcaps('usage')}:</b> <code>/setwatermark MMW BOTZ ™</code>\n"
            f"• <b>{to_smallcaps('current')}:</b> <code>{html.escape(str(getattr(Config, 'WATERMARK', '')))}</code>",
            parse_mode=enums.ParseMode.HTML,
        )
    new_wm = parts[1].strip()[:120]
    _set_cfg("WATERMARK", new_wm)
    try:
        await db.set_bot_setting("watermark", new_wm)
    except Exception:
        pass
    log_action("admin_set_watermark", user_id=message.from_user.id if message.from_user else 0, status="ok", detail=new_wm)
    await safe_reply_text(
        message,
        f"✅ <b>{to_smallcaps('watermark updated live!')}</b>\n• 🏷️ <code>{html.escape(new_wm)}</code>",
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_message(filters.command(["setwmurl", "setwatermarkurl"], prefixes=COMMAND_PREFIXES) & filters.user(_OWNER_ADMINS))
async def set_watermark_url_cmd(client: Client, message: Message):
    parts = message.text.split(None, 1) if message.text else []
    if len(parts) < 2 or not parts[1].strip().startswith(("http://", "https://", "t.me/")):
        return await safe_reply_text(
            message,
            f"⚠️ <b>{to_smallcaps('usage')}:</b> <code>/setwmurl https://t.me/mallumovieworldmain2</code>",
            parse_mode=enums.ParseMode.HTML,
        )
    new_url = parts[1].strip()
    if new_url.startswith("t.me/"):
        new_url = "https://" + new_url
    _set_cfg("WATERMARK_URL", new_url)
    try:
        await db.set_bot_setting("watermark_url", new_url)
    except Exception:
        pass
    log_action("admin_set_wm_url", user_id=message.from_user.id if message.from_user else 0, status="ok", detail=new_url)
    await safe_reply_text(
        message,
        f"✅ <b>{to_smallcaps('watermark url updated live!')}</b>\n• 🔗 <code>{html.escape(new_url)}</code>",
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_message(filters.command(["setdefaultmode", "setmode"], prefixes=COMMAND_PREFIXES) & filters.user(_OWNER_ADMINS))
async def set_default_mode_cmd(client: Client, message: Message):
    parts = message.text.split(None, 1) if message.text else []
    mode = parts[1].strip().lower() if len(parts) > 1 else ""
    if mode not in _DEFAULT_MODES:
        return await safe_reply_text(
            message,
            f"⚠️ <b>{to_smallcaps('usage')}:</b> <code>/setdefaultmode manual|auto_rename|auto_compress|auto_stream</code>\n"
            f"• <b>{to_smallcaps('current')}:</b> <code>{getattr(Config, 'DEFAULT_FILE_MODE', 'manual')}</code>",
            parse_mode=enums.ParseMode.HTML,
        )
    _set_cfg("DEFAULT_FILE_MODE", mode)
    try:
        await db.set_bot_setting("default_file_mode", mode)
    except Exception:
        pass
    log_action("admin_set_default_mode", user_id=message.from_user.id if message.from_user else 0, status="ok", detail=mode)
    await safe_reply_text(
        message,
        f"✅ <b>{to_smallcaps('default file mode updated!')}</b>\n• 🎛️ <b>{_MODE_LABELS[mode]}</b>",
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_message(filters.command(["syshealth", "fwstats", "prohealth"], prefixes=COMMAND_PREFIXES) & filters.user(_OWNER_ADMINS))
async def sys_health_cmd(client: Client, message: Message):
    kb = InlineKeyboardMarkup([[
        styled_button(f"🔄 {to_smallcaps('refresh')}", callback_data="admpro|health", style="primary"),
        styled_button(f"🧹 {to_smallcaps('flush ram')}", callback_data="admpro|flush_ram", style="danger"),
        styled_button(f"🛠️ {to_smallcaps('studio')}", callback_data="admpro|home", style="success"),
    ]])
    await safe_reply_text(message, _build_health_text(), reply_markup=kb, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command(["gc", "flushram"], prefixes=COMMAND_PREFIXES) & filters.user(_OWNER_ADMINS))
async def force_gc_cmd(client: Client, message: Message):
    before = _get_ram_mb()
    cleared_chunks = 0
    try:
        from plugins.core_web import STREAM_CHUNK_CACHE
        cleared_chunks = STREAM_CHUNK_CACHE.stats().get("entries", 0)
        STREAM_CHUNK_CACHE.clear()
    except Exception:
        pass
    collected = gc.collect()
    after = _get_ram_mb()
    await safe_reply_text(
        message,
        f"🧹 <b>{to_smallcaps('memory & stream cache flushed!')}</b>\n"
        f"• 🧠 <b>{to_smallcaps('ram')}:</b> <code>{before} MB → {after} MB</code>\n"
        f"• ⚡ <b>{to_smallcaps('stream chunks cleared')}:</b> <code>{cleared_chunks}</code>\n"
        f"• ♻️ <b>{to_smallcaps('gc objects freed')}:</b> <code>{collected}</code>",
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_message(filters.command(["whois"], prefixes=COMMAND_PREFIXES) & filters.user(_OWNER_ADMINS))
async def admin_whois_cmd(client: Client, message: Message):
    target_id = 0
    if message.reply_to_message and message.reply_to_message.from_user:
        target_id = message.reply_to_message.from_user.id
    elif len(message.command) >= 2 and message.command[1].lstrip("-").isdigit():
        target_id = int(message.command[1])
    if not target_id:
        return await safe_reply_text(message, f"⚠️ <b>{to_smallcaps('usage')}:</b> <code>/whois &lt;user_id&gt;</code> {to_smallcaps('or reply to a user')}", parse_mode=enums.ParseMode.HTML)
    try:
        u = await client.get_users(target_id)
        name = html.escape(f"{u.first_name or ''} {u.last_name or ''}".strip() or "User")
        uname = f"@{u.username}" if u.username else "None"
        is_prem = "Yes ⭐" if getattr(u, "is_premium", False) else "No"
        txt = (
            f"🔍 <b>{to_smallcaps('user inspector')}</b>\n"
            f"• 🆔 <b>ID:</b> <code>{u.id}</code>\n"
            f"• 👤 <b>{to_smallcaps('name')}:</b> {name}\n"
            f"• 🏷️ <b>{to_smallcaps('username')}:</b> <code>{html.escape(uname)}</code>\n"
            f"• ⭐ <b>{to_smallcaps('telegram premium')}:</b> <code>{is_prem}</code>\n"
            f"• 🤖 <b>{to_smallcaps('bot')}:</b> <code>{'Yes' if u.is_bot else 'No'}</code>"
        )
        await safe_reply_text(message, txt, parse_mode=enums.ParseMode.HTML)
    except Exception as exc:
        await safe_reply_text(message, f"❌ <b>{to_smallcaps('lookup failed')}:</b> <code>{html.escape(str(exc))}</code>", parse_mode=enums.ParseMode.HTML)


@Client.on_callback_query(filters.regex(r"^admpro\|"))
async def admin_pro_callback_router(client: Client, query: CallbackQuery):
    uid = query.from_user.id if query.from_user else 0
    if not _is_admin(uid):
        return await safe_answer_callback(query, "🚫 Bot ADMINS only!", show_alert=True)

    parts = query.data.split("|")
    action = parts[1] if len(parts) > 1 else "home"

    if action == "home":
        await safe_answer_callback(query, "🛠️ Admin Pro Customization Studio", show_alert=True)
        text, kb = build_admin_custom_view()
        return await safe_edit_message(query.message, text, reply_markup=kb, parse_mode=enums.ParseMode.HTML)

    if action == "mode" and len(parts) > 2:
        mode = parts[2].strip().lower()
        if mode in _DEFAULT_MODES:
            _set_cfg("DEFAULT_FILE_MODE", mode)
            try:
                await db.set_bot_setting("default_file_mode", mode)
            except Exception:
                pass
            log_action("admin_set_default_mode", user_id=uid, status="ok", detail=mode)
            await safe_answer_callback(query, f"✅ Default Mode: {_MODE_LABELS[mode]}", show_alert=True)
        text, kb = build_admin_custom_view()
        return await safe_edit_message(query.message, text, reply_markup=kb, parse_mode=enums.ParseMode.HTML)

    if action == "toggle" and len(parts) > 2:
        key = parts[2].strip()
        allowed = {
            "BTN_COLOR_AUTO_ENABLED",
            "CODE_RUNNER_PUBLIC",
            "FAST_STREAM_ENABLED",
            "MAINTENANCE_MODE",
        }
        if key in allowed:
            new_val = not _get_bool(key, key != "MAINTENANCE_MODE")
            _set_cfg(key, new_val)
            try:
                await db.set_bot_setting(key.lower(), new_val)
            except Exception:
                pass
            log_action("admin_toggle_cfg", user_id=uid, status="ok", detail=f"{key}={new_val}")
            await safe_answer_callback(query, f"✅ {key}: {'ON' if new_val else 'OFF'}", show_alert=True)
        text, kb = build_admin_custom_view()
        return await safe_edit_message(query.message, text, reply_markup=kb, parse_mode=enums.ParseMode.HTML)

    if action == "health":
        await safe_answer_callback(query, "📊 Refreshed Live Health", show_alert=True)
        kb = InlineKeyboardMarkup([[
            styled_button(f"🔄 {to_smallcaps('refresh')}", callback_data="admpro|health", style="primary"),
            styled_button(f"🧹 {to_smallcaps('flush ram')}", callback_data="admpro|flush_ram", style="danger"),
            styled_button(f"🛠️ {to_smallcaps('studio')}", callback_data="admpro|home", style="success"),
        ]])
        return await safe_edit_message(query.message, _build_health_text(), reply_markup=kb, parse_mode=enums.ParseMode.HTML)

    if action == "flush_ram":
        before = _get_ram_mb()
        try:
            from plugins.core_web import STREAM_CHUNK_CACHE
            STREAM_CHUNK_CACHE.clear()
        except Exception:
            pass
        gc.collect()
        after = _get_ram_mb()
        await safe_answer_callback(query, f"🧹 Flushed! RAM: {before}MB → {after}MB", show_alert=True)
        text, kb = build_admin_custom_view()
        return await safe_edit_message(query.message, text, reply_markup=kb, parse_mode=enums.ParseMode.HTML)
