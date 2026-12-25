import datetime
import html
import inspect
import os
import platform
import secrets
import shutil
import time
from typing import Any, Dict, List, Tuple

from pyrogram import Client, filters
from pyrogram.enums import ChatMemberStatus, ChatMembersFilter, ChatType
from pyrogram.types import (
    CallbackQuery,
    ChatPermissions,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from config import Config
from info import COMMAND_PREFIXES
from plugins.core_db import file_repo, mongo, task_repo, user_repo
from plugins.core_services import telegram_media_metadata
from plugins.core_utils import (
    FLOODWAIT_STATS,
    cache,
    execute_with_floodwait,
    format_watermark,
    humanbytes,
    log_action,
    safe_edit_text,
    safe_reply_text,
    task_manager,
    time_formatter,
    to_smallcaps,
)
from plugins.media_types import extract_message_media

try:
    import psutil
except Exception:
    psutil = None

_BOOT_MONO = time.monotonic()

def _is_bot_admin(user_id: int) -> bool:
    return bool(user_id and (int(user_id) in Config.ADMINS or int(user_id) == int(Config.OWNER_ID)))

async def _is_chat_admin_or_owner(client: Client, chat_id: int, user_id: int) -> Tuple[bool, str]:
    if _is_bot_admin(user_id):
        return True, "bot_admin"
    try:
        member = await execute_with_floodwait(client.get_chat_member, chat_id=chat_id, user_id=user_id)
        status = getattr(member, "status", None)
        if status == ChatMemberStatus.OWNER:
            return True, "owner"
        if status == ChatMemberStatus.ADMINISTRATOR:
            return True, "administrator"
    except Exception:
        pass
    return False, "member"

def _fmt_bool(val: Any) -> str:
    return "✅" if bool(val) else "❌"

def _build_external_player_buttons(fid: str, file_name: str = "media") -> List[List[InlineKeyboardButton]]:
    base = Config.BASE_URL.rstrip("/")
    watch_url = f"{base}/watch/{fid}"
    dl_url = f"{base}/dl/{fid}?raw=1"
    stream_url = f"{base}/stream/{fid}"
    return [
        [
            InlineKeyboardButton(f"▶ {to_smallcaps('Watch Online')}", url=watch_url),
            InlineKeyboardButton(f"⬇ {to_smallcaps('Direct Download')}", url=dl_url),
        ],
        [
            InlineKeyboardButton(f"🎬 {to_smallcaps('Download Page')}", url=f"{base}/dl/{fid}"),
            InlineKeyboardButton(f"⚡ {to_smallcaps('Stream URL')}", url=stream_url),
        ],
    ]

@Client.on_message(filters.command(["minfo"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def media_quick_info_cmd(client: Client, message: Message):
    uid = message.from_user.id if message.from_user else 0
    target = message.reply_to_message if message.reply_to_message else message
    media, fname, fsize, mime, dur = extract_message_media(target)
    if not media:
        await safe_reply_text(message,
            f"ℹ️ <b>{to_smallcaps('Reply to any video, audio, photo, or document with /minfo to inspect its metadata.')}</b>"
            f"{format_watermark()}"
        )
        return

    meta = telegram_media_metadata(media, target) or {}
    mtype = meta.get("media_kind") or mime
    dur = int(dur or meta.get("duration", 0) or 0)
    width = int(getattr(media, "width", 0) or meta.get("width", 0) or 0)
    height = int(getattr(media, "height", 0) or meta.get("height", 0) or 0)

    lines = [
        f"🔎 <b>{to_smallcaps('Media Inspector')}</b>\n",
        f"• <b>{to_smallcaps('File Name')}</b> : <code>{fname}</code>",
        f"• <b>{to_smallcaps('Media Type')}</b> : <code>{mtype}</code>",
        f"• <b>{to_smallcaps('MIME Type')}</b> : <code>{mime}</code>",
        f"• <b>{to_smallcaps('File Size')}</b> : <code>{humanbytes(fsize)}</code>",
    ]
    if width and height:
        lines.append(f"• <b>{to_smallcaps('Resolution')}</b> : <code>{width}x{height}</code>")
    if dur > 0:
        lines.append(f"• <b>{to_smallcaps('Duration')}</b> : <code>{time_formatter(seconds=dur)}</code>")
        if fsize > 0:
            kbps = int((fsize * 8) / max(1, dur) / 1000)
            lines.append(f"• <b>{to_smallcaps('Est. Bitrate')}</b> : <code>{kbps} kbps</code>")
    lines.append(f"• <b>{to_smallcaps('Message ID')}</b> : <code>{target.id}</code>")

    kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(f"▶ {to_smallcaps('Stream Link')}", callback_data=f"stream_{target.id}"),
            InlineKeyboardButton(f"✏ {to_smallcaps('Rename')}", callback_data=f"rename_{target.id}"),
        ],
        [
            InlineKeyboardButton(f"🗜 {to_smallcaps('Compress')}", callback_data=f"compress_menu_{target.id}"),
            InlineKeyboardButton(f"🔗 {to_smallcaps('Quick Link')}", callback_data=f"ptk|qlink|{target.id}"),
        ],
    ])
    log_action("minfo", user_id=uid, chat_id=message.chat.id, status="ok", detail=f"msg={target.id} type={mtype}")
    await safe_reply_text(message, "\n".join(lines) + format_watermark(), reply_markup=kb)

@Client.on_message(filters.command(["quicklink"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def quicklink_cmd(client: Client, message: Message):
    uid = message.from_user.id if message.from_user else message.chat.id
    target = message.reply_to_message if message.reply_to_message else message
    media, fname, fsize, mime, _ = extract_message_media(target)
    if not media:
        await safe_reply_text(message,
            f"🔗 <b>{to_smallcaps('Reply to any media or file with /quicklink to generate instant watch & download links.')}</b>"
            f"{format_watermark()}"
        )
        return
    fid = secrets.token_urlsafe(10)
    await file_repo.save_file(
        file_id=fid,
        chat_id=target.chat.id,
        message_id=target.id,
        file_name=fname,
        file_size=fsize,
        mime_type=mime,
        user_id=uid,
        metadata=telegram_media_metadata(media, target),
        tg_file_id=getattr(media, "file_id", None),
    )
    base = Config.BASE_URL.rstrip("/")
    text = (
        f"⚡ <b>{to_smallcaps('Instant Stream & Download Links')}</b>\n\n"
        f"• <b>{to_smallcaps('File')}</b> : <code>{fname}</code>\n"
        f"• <b>{to_smallcaps('Size')}</b> : <code>{humanbytes(fsize)}</code>\n"
        f"• <b>{to_smallcaps('Watch')}</b> : <code>{base}/watch/{fid}</code>\n"
        f"• <b>{to_smallcaps('Download')}</b> : <code>{base}/dl/{fid}?raw=1</code>"
        f"{format_watermark()}"
    )
    log_action("quicklink", user_id=uid, chat_id=message.chat.id, status="ok", detail=f"fid={fid}")
    await safe_reply_text(message, text, reply_markup=InlineKeyboardMarkup(_build_external_player_buttons(fid, fname)))

async def _render_user_queue(uid: int) -> Tuple[str, InlineKeyboardMarkup]:
    tasks: List[Dict[str, Any]] = []
    try:
        if hasattr(task_repo, "get_user_tasks"):
            tasks = await task_repo.get_user_tasks(uid, limit=10)
        elif hasattr(task_repo, "get_all_tasks"):
            all_t = await task_repo.get_all_tasks(limit=50)
            tasks = [t for t in all_t if int(t.get("user_id", 0) or 0) == int(uid)][:10]
    except Exception:
        tasks = []

    active = [t for t in tasks if str(t.get("status", "")).lower() in ("queued", "running", "retrying", "interrupted")]
    done = [t for t in tasks if str(t.get("status", "")).lower() == "completed"]
    failed = [t for t in tasks if str(t.get("status", "")).lower() == "failed"]

    lines = [
        f"📋 <b>{to_smallcaps('Your Task Queue')}</b>\n",
        f"• <b>{to_smallcaps('Active / Queued')}</b> : <code>{len(active)}</code>",
        f"• <b>{to_smallcaps('Completed')}</b> : <code>{len(done)}</code>",
        f"• <b>{to_smallcaps('Failed')}</b> : <code>{len(failed)}</code>",
        f"• <b>{to_smallcaps('Engine Active Jobs')}</b> : <code>{task_manager.active_count}</code>\n",
    ]
    if not tasks:
        lines.append(f"ℹ️ {to_smallcaps('No recent tasks found. Send a media file to compress, rename, or stream.')}")
    else:
        for t in tasks[:6]:
            tid = str(t.get("task_id", "n/a"))[:12]
            st = str(t.get("status", "unknown"))
            stage = str(t.get("stage", "queued"))
            pct = float(t.get("progress_pct", 0.0) or 0.0)
            lines.append(f"• <code>{tid}</code> — <code>{st}</code> ({stage}, <code>{pct:.0f}%</code>)")

    kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(f"🔄 {to_smallcaps('Refresh Queue')}", callback_data=f"ptk|myq|{uid}"),
            InlineKeyboardButton(f"⚙ {to_smallcaps('Settings')}", callback_data="nav_settings"),
        ],
    ])
    return "\n".join(lines) + format_watermark(), kb

@Client.on_message(filters.command(["myqueue"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def myqueue_cmd(client: Client, message: Message):
    if not message.from_user:
        return
    uid = message.from_user.id
    text, kb = await _render_user_queue(uid)
    log_action("myqueue", user_id=uid, chat_id=message.chat.id, status="ok")
    await safe_reply_text(message, text, reply_markup=kb)

async def _render_syshealth() -> Tuple[str, InlineKeyboardMarkup]:
    uptime_s = int(time.monotonic() - _BOOT_MONO)
    disk = shutil.disk_usage(Config.DOWNLOAD_DIR if os.path.exists(Config.DOWNLOAD_DIR) else ".")
    disk_free = humanbytes(disk.free)
    disk_total = humanbytes(disk.total)

    cpu_str = "N/A"
    ram_str = "N/A"
    if psutil is not None:
        try:
            cpu_str = f"{psutil.cpu_percent(interval=None):.1f}%"
            vm = psutil.virtual_memory()
            ram_str = f"{humanbytes(vm.used)} / {humanbytes(vm.total)} ({vm.percent:.0f}%)"
        except Exception:
            pass

    c_stats = await cache.get_stats()
    db_mode = "MongoDB" if getattr(mongo, "db", None) is not None else "In-Memory Fallback"

    chunk_info = "N/A"
    try:
        from plugins.core_web import STREAM_CHUNK_CACHE
        if hasattr(STREAM_CHUNK_CACHE, "stats"):
            sc = STREAM_CHUNK_CACHE.stats()
            chunk_info = f"{sc.get('items', 0)} items ({sc.get('used_mb', 0.0)}/{sc.get('max_mb', 0.0)} MB, {sc.get('hit_ratio_percent', 0.0)}% hit)"
        else:
            c_bytes = getattr(STREAM_CHUNK_CACHE, "_total_bytes", 0)
            c_items = len(getattr(STREAM_CHUNK_CACHE, "_store", {}))
            chunk_info = f"{c_items} items ({humanbytes(c_bytes)})"
    except Exception:
        pass

    text = (
        f"🩺 <b>{to_smallcaps('System & Bot Health Dashboard')}</b>\n\n"
        f"• <b>{to_smallcaps('Python')}</b> : <code>{platform.python_version()}</code>\n"
        f"• <b>{to_smallcaps('Uptime')}</b> : <code>{time_formatter(seconds=uptime_s)}</code>\n"
        f"• <b>{to_smallcaps('CPU / RAM')}</b> : <code>{cpu_str}</code> | <code>{ram_str}</code>\n"
        f"• <b>{to_smallcaps('Disk Free')}</b> : <code>{disk_free} / {disk_total}</code>\n"
        f"• <b>{to_smallcaps('Database')}</b> : <code>{db_mode}</code>\n"
        f"• <b>{to_smallcaps('Memory Cache')}</b> : <code>{c_stats.get('cached_keys', 0)}</code> keys (<code>{c_stats.get('hit_ratio_percent', 100)}%</code> hit)\n"
        f"• <b>{to_smallcaps('Stream Cache')}</b> : <code>{chunk_info}</code>\n"
        f"• <b>{to_smallcaps('Active Tasks')}</b> : <code>{task_manager.active_count}</code> / <code>{'∞' if int(getattr(Config, 'MAX_CONCURRENT_TASKS', 0) or 0) == 0 else Config.MAX_CONCURRENT_TASKS}</code>\n"
        f"• <b>{to_smallcaps('FloodWait Events')}</b> : <code>{FLOODWAIT_STATS.get('total_events', 0)}</code> (<code>{FLOODWAIT_STATS.get('total_slept_seconds', 0)}s</code>)"
        f"{format_watermark()}"
    )
    kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(f"🔄 {to_smallcaps('Refresh')}", callback_data="ptk|syshealth|refresh"),
            InlineKeyboardButton(f"🧹 {to_smallcaps('Clear Cache')}", callback_data="ptk|syshealth|clearcache"),
        ],
        [
            InlineKeyboardButton(f"💾 {to_smallcaps('Checkpoint Tasks')}", callback_data="ptk|syshealth|checkpoint"),
            InlineKeyboardButton(f"📋 {to_smallcaps('All Tasks')}", callback_data="ptk|taskq|refresh"),
        ],
        [
            InlineKeyboardButton(f"♻️ {to_smallcaps('Admin Recovery Hub')}", callback_data="task_rec#report"),
            InlineKeyboardButton(f"👥 {to_smallcaps('Select User')}", callback_data="task_rec#users#0"),
        ],
    ])
    return text, kb

@Client.on_message(filters.command(["syshealth"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def syshealth_cmd(client: Client, message: Message):
    uid = message.from_user.id if message.from_user else 0
    if not _is_bot_admin(uid):
        await safe_reply_text(message, f"🔒 <b>{to_smallcaps('Admin access required.')}</b>")
        return
    text, kb = await _render_syshealth()
    log_action("syshealth", user_id=uid, chat_id=message.chat.id, status="ok")
    await safe_reply_text(message, text, reply_markup=kb)

async def _render_global_taskqueue() -> Tuple[str, InlineKeyboardMarkup]:
    tasks: List[Dict[str, Any]] = []
    try:
        if hasattr(task_repo, "get_all_tasks"):
            tasks = await task_repo.get_all_tasks(limit=25)
    except Exception:
        tasks = []
    counts = {"queued": 0, "running": 0, "completed": 0, "failed": 0, "other": 0}
    for t in tasks:
        st = str(t.get("status", "other")).lower()
        if st in counts:
            counts[st] += 1
        else:
            counts["other"] += 1

    lines = [
        f"🗂 <b>{to_smallcaps('Admin Global Task Queue')}</b>\n",
        f"• <b>{to_smallcaps('Running')}</b> : <code>{counts['running']}</code> | <b>{to_smallcaps('Queued')}</b> : <code>{counts['queued']}</code>",
        f"• <b>{to_smallcaps('Completed')}</b> : <code>{counts['completed']}</code> | <b>{to_smallcaps('Failed')}</b> : <code>{counts['failed']}</code>\n",
    ]
    for t in tasks[:8]:
        tid = str(t.get("task_id", "n/a"))[:12]
        u = t.get("user_id", 0)
        st = t.get("status", "unknown")
        stg = t.get("stage", "queued")
        pct = float(t.get("progress_pct", 0.0) or 0.0)
        lines.append(f"• <code>{tid}</code> | U:<code>{u}</code> | <code>{st}/{stg}</code> (<code>{pct:.0f}%</code>)")
    if not tasks:
        lines.append(f"ℹ️ {to_smallcaps('No tasks currently recorded in the task journal.')}")

    kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(f"🔄 {to_smallcaps('Refresh')}", callback_data="ptk|taskq|refresh"),
            InlineKeyboardButton(f"💾 {to_smallcaps('Checkpoint All')}", callback_data="ptk|syshealth|checkpoint"),
        ],
        [
            InlineKeyboardButton(f"♻️ {to_smallcaps('Recovery Hub')}", callback_data="task_rec#report"),
            InlineKeyboardButton(f"👥 {to_smallcaps('Select User')}", callback_data="task_rec#users#0"),
        ],
        [
            InlineKeyboardButton(f"🩺 {to_smallcaps('System Health')}", callback_data="ptk|syshealth|refresh"),
        ],
    ])
    return "\n".join(lines) + format_watermark(), kb

@Client.on_message(filters.command(["taskqueue"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def admin_taskqueue_cmd(client: Client, message: Message):
    uid = message.from_user.id if message.from_user else 0
    if not _is_bot_admin(uid):
        await safe_reply_text(message, f"🔒 <b>{to_smallcaps('Admin access required.')}</b>")
        return
    text, kb = await _render_global_taskqueue()
    log_action("taskqueue", user_id=uid, chat_id=message.chat.id, status="ok")
    await safe_reply_text(message, text, reply_markup=kb)

async def _render_userlookup_card(target_uid: int) -> Tuple[str, InlineKeyboardMarkup]:
    udoc = await user_repo.get_user(target_uid) if hasattr(user_repo, "get_user") else None
    if not udoc:
        return "", InlineKeyboardMarkup([])
    ban_info = udoc.get("ban_status") if isinstance(udoc.get("ban_status"), dict) else {}
    banned = bool(udoc.get("is_banned", False) or udoc.get("banned", False) or ban_info.get("is_banned", False))
    name = html.escape(str(udoc.get("first_name") or udoc.get("name") or "Unknown"))
    uname_raw = str(udoc.get("username") or "").lstrip("@")
    uname = f"@{html.escape(uname_raw)}" if uname_raw else "None"
    autostream = bool(udoc.get("auto_stream", False))

    text = (
        f"👤 <b>{to_smallcaps('Admin User Lookup')}</b>\n\n"
        f"• <b>{to_smallcaps('User ID')}</b> : <code>{target_uid}</code>\n"
        f"• <b>{to_smallcaps('Name')}</b> : <code>{name}</code>\n"
        f"• <b>{to_smallcaps('Username')}</b> : <code>{uname}</code>\n"
        f"• <b>{to_smallcaps('Banned')}</b> : {_fmt_bool(banned)}\n"
        f"• <b>{to_smallcaps('Auto-Stream')}</b> : {_fmt_bool(autostream)}"
        f"{format_watermark()}"
    )
    kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(f"🛠 {to_smallcaps('Open User Panel')}", callback_data=f"upannel#{target_uid}#home"),
            InlineKeyboardButton(
                f"🔓 {to_smallcaps('Unban')}" if banned else f"🚫 {to_smallcaps('Ban')}",
                callback_data=f"ptk|toggleban|{target_uid}",
            ),
        ],
        [
            InlineKeyboardButton(f"♻️ {to_smallcaps('User Tasks')}", callback_data=f"task_rec#uview#{target_uid}"),
            InlineKeyboardButton(f"🔄 {to_smallcaps('Refresh')}", callback_data=f"ptk|ulookup|{target_uid}"),
        ],
    ])
    return text, kb

@Client.on_message(filters.command(["userlookup"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def userlookup_cmd(client: Client, message: Message):
    uid = message.from_user.id if message.from_user else 0
    if not _is_bot_admin(uid):
        await safe_reply_text(message, f"🔒 <b>{to_smallcaps('Admin access required.')}</b>")
        return

    target_uid = 0
    if message.reply_to_message and message.reply_to_message.from_user:
        target_uid = message.reply_to_message.from_user.id
    elif len(message.command) > 1:
        raw = message.command[1].strip()
        if raw.lstrip("-").isdigit():
            target_uid = int(raw)
        else:
            try:
                uobj = await execute_with_floodwait(client.get_users, raw)
                target_uid = int(getattr(uobj, "id", 0) or 0)
            except Exception:
                target_uid = 0

    if not target_uid:
        await safe_reply_text(message, f"ℹ️ <b>{to_smallcaps('Usage: /userlookup <user_id or @username> (or reply to a user).')}</b>")
        return

    text, kb = await _render_userlookup_card(target_uid)
    if not text:
        await safe_reply_text(message, f"⚠️ <b>{to_smallcaps('User record not found in database for ID')}</b> <code>{target_uid}</code>.")
        return
    log_action("userlookup", user_id=uid, chat_id=message.chat.id, status="ok", detail=f"target={target_uid}")
    await safe_reply_text(message, text, reply_markup=kb)

async def _render_chataudit(client: Client, chat_id: int) -> Tuple[str, InlineKeyboardMarkup]:
    chat = await execute_with_floodwait(client.get_chat, chat_id)
    me = await execute_with_floodwait(client.get_chat_member, chat_id, "me")
    priv = getattr(me, "privileges", None)
    status = getattr(me, "status", None)
    is_admin = status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)

    checks = [
        ("Delete Messages", getattr(priv, "can_delete_messages", False)),
        ("Pin Messages", getattr(priv, "can_pin_messages", False)),
        ("Invite Users", getattr(priv, "can_invite_users", False)),
        ("Restrict Members", getattr(priv, "can_restrict_members", False)),
        ("Promote Members", getattr(priv, "can_promote_members", False)),
        ("Manage Chat", getattr(priv, "can_manage_chat", False)),
        ("Post Messages", getattr(priv, "can_post_messages", False)),
        ("Edit Messages", getattr(priv, "can_edit_messages", False)),
    ]
    missing = [label for label, ok in checks if not ok]
    lines = [
        f"🛡 <b>{to_smallcaps('Chat & Bot Permission Audit')}</b>\n",
        f"• <b>{to_smallcaps('Chat')}</b> : <code>{getattr(chat, 'title', None) or chat_id}</code>",
        f"• <b>{to_smallcaps('Chat ID')}</b> : <code>{chat_id}</code>",
        f"• <b>{to_smallcaps('Type')}</b> : <code>{getattr(chat.type, 'value', str(chat.type))}</code>",
        f"• <b>{to_smallcaps('Members')}</b> : <code>{getattr(chat, 'members_count', 'N/A')}</code>",
        f"• <b>{to_smallcaps('Bot Admin')}</b> : {_fmt_bool(is_admin)}\n",
    ]
    for label, ok in checks:
        lines.append(f"  {_fmt_bool(ok)} {to_smallcaps(label)}")
    if missing:
        lines.append(f"\n⚠️ {to_smallcaps('Missing')}: <code>{', '.join(missing[:4])}</code>")

    kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(f"🔄 {to_smallcaps('Re-Audit')}", callback_data=f"ptk|audit|{chat_id}"),
            InlineKeyboardButton(f"🔒 {to_smallcaps('Lock Panel')}", callback_data=f"ptk|lockview|{chat_id}"),
        ],
    ])
    return "\n".join(lines) + format_watermark(), kb

@Client.on_message(filters.command(["chataudit"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def chataudit_cmd(client: Client, message: Message):
    if message.chat.type == ChatType.PRIVATE:
        await safe_reply_text(message, f"ℹ️ <b>{to_smallcaps('Run /chataudit inside a group or channel to inspect bot permissions.')}</b>")
        return
    uid = message.from_user.id if message.from_user else 0
    ok, _ = await _is_chat_admin_or_owner(client, message.chat.id, uid)
    if not ok:
        await safe_reply_text(message, f"🔒 <b>{to_smallcaps('Only group/channel admins or owners can run /chataudit.')}</b>")
        return
    try:
        text, kb = await _render_chataudit(client, message.chat.id)
        log_action("chataudit", user_id=uid, chat_id=message.chat.id, status="ok")
        await safe_reply_text(message, text, reply_markup=kb)
    except Exception as e:
        await safe_reply_text(message, f"⚠️ <b>{to_smallcaps('Audit failed')}</b> : <code>{e}</code>")

def _extract_perms_dict(perms: Any) -> Dict[str, bool]:
    media_val = getattr(perms, "can_send_media_messages", None)
    if media_val is None:
        granular = [
            getattr(perms, k, None)
            for k in ("can_send_photos", "can_send_videos", "can_send_documents", "can_send_audios")
        ]
        granular_bools = [bool(x) for x in granular if x is not None]
        media_val = any(granular_bools) if granular_bools else True
    return {
        "msg": bool(getattr(perms, "can_send_messages", True)),
        "media": bool(media_val),
        "polls": bool(getattr(perms, "can_send_polls", True)),
        "web": bool(getattr(perms, "can_add_web_page_previews", True)),
        "invite": bool(getattr(perms, "can_invite_users", True)),
        "pin": bool(getattr(perms, "can_pin_messages", False)),
    }

def _build_safe_chat_permissions(p: Dict[str, bool]) -> ChatPermissions:
    candidate = {
        "can_send_messages": p["msg"],
        "can_send_media_messages": p["media"],
        "can_send_photos": p["media"],
        "can_send_videos": p["media"],
        "can_send_documents": p["media"],
        "can_send_audios": p["media"],
        "can_send_video_notes": p["media"],
        "can_send_voice_notes": p["media"],
        "can_send_other_messages": p["media"],
        "can_send_polls": p["polls"],
        "can_add_web_page_previews": p["web"],
        "can_invite_users": p["invite"],
        "can_pin_messages": p["pin"],
    }
    try:
        params = inspect.signature(ChatPermissions.__init__).parameters
        filtered = {k: v for k, v in candidate.items() if k in params}
        return ChatPermissions(**filtered)
    except Exception:
        return ChatPermissions(
            can_send_messages=p["msg"],
            can_send_polls=p["polls"],
            can_add_web_page_previews=p["web"],
            can_invite_users=p["invite"],
            can_pin_messages=p["pin"],
        )

async def _render_chatlock_panel(client: Client, chat_id: int) -> Tuple[str, InlineKeyboardMarkup]:
    chat = await execute_with_floodwait(client.get_chat, chat_id)
    p = _extract_perms_dict(getattr(chat, "permissions", None))
    text = (
        f"🔒 <b>{to_smallcaps('Group Permission Lock Panel')}</b>\n\n"
        f"• <b>{to_smallcaps('Chat')}</b> : <code>{getattr(chat, 'title', chat_id)}</code>\n"
        f"• <b>{to_smallcaps('Send Messages')}</b> : {_fmt_bool(p['msg'])}\n"
        f"• <b>{to_smallcaps('Send Media')}</b> : {_fmt_bool(p['media'])}\n"
        f"• <b>{to_smallcaps('Send Polls')}</b> : {_fmt_bool(p['polls'])}\n"
        f"• <b>{to_smallcaps('Web Previews')}</b> : {_fmt_bool(p['web'])}\n"
        f"• <b>{to_smallcaps('Invite Users')}</b> : {_fmt_bool(p['invite'])}\n"
        f"• <b>{to_smallcaps('Pin Messages')}</b> : {_fmt_bool(p['pin'])}"
        f"{format_watermark()}"
    )
    kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(f"{_fmt_bool(p['msg'])} {to_smallcaps('Messages')}", callback_data=f"ptk|lock|{chat_id}|msg"),
            InlineKeyboardButton(f"{_fmt_bool(p['media'])} {to_smallcaps('Media')}", callback_data=f"ptk|lock|{chat_id}|media"),
        ],
        [
            InlineKeyboardButton(f"{_fmt_bool(p['polls'])} {to_smallcaps('Polls')}", callback_data=f"ptk|lock|{chat_id}|polls"),
            InlineKeyboardButton(f"{_fmt_bool(p['web'])} {to_smallcaps('Links')}", callback_data=f"ptk|lock|{chat_id}|web"),
        ],
        [
            InlineKeyboardButton(f"{_fmt_bool(p['invite'])} {to_smallcaps('Invite')}", callback_data=f"ptk|lock|{chat_id}|invite"),
            InlineKeyboardButton(f"{_fmt_bool(p['pin'])} {to_smallcaps('Pin')}", callback_data=f"ptk|lock|{chat_id}|pin"),
        ],
        [
            InlineKeyboardButton(f"🔐 {to_smallcaps('Lock All')}", callback_data=f"ptk|lock|{chat_id}|lockall"),
            InlineKeyboardButton(f"🔓 {to_smallcaps('Unlock All')}", callback_data=f"ptk|lock|{chat_id}|unlockall"),
        ],
    ])
    return text, kb

@Client.on_message(filters.command(["chatlock"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def chatlock_cmd(client: Client, message: Message):
    if message.chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await safe_reply_text(message, f"ℹ️ <b>{to_smallcaps('/chatlock works in groups and supergroups.')}</b>")
        return
    uid = message.from_user.id if message.from_user else 0
    ok, _ = await _is_chat_admin_or_owner(client, message.chat.id, uid)
    if not ok:
        await safe_reply_text(message, f"🔒 <b>{to_smallcaps('Only group admins or owners can manage chat locks.')}</b>")
        return
    try:
        text, kb = await _render_chatlock_panel(client, message.chat.id)
        log_action("chatlock", user_id=uid, chat_id=message.chat.id, status="ok")
        await safe_reply_text(message, text, reply_markup=kb)
    except Exception as e:
        await safe_reply_text(message, f"⚠️ <b>{to_smallcaps('Could not load chat permissions')}</b> : <code>{e}</code>")

@Client.on_message(filters.command(["adminslist"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def adminslist_cmd(client: Client, message: Message):
    if message.chat.type == ChatType.PRIVATE:
        await safe_reply_text(message, f"ℹ️ <b>{to_smallcaps('Use /adminslist inside a group or channel.')}</b>")
        return
    owners: List[str] = []
    admins: List[str] = []
    bots: List[str] = []
    try:
        async for member in client.get_chat_members(message.chat.id, filter=ChatMembersFilter.ADMINISTRATORS):
            u = member.user
            if not u:
                continue
            label = f"{u.first_name}" + (f" (@{u.username})" if u.username else f" (<code>{u.id}</code>)")
            if member.custom_title:
                label += f" — _{member.custom_title}_"
            if member.status == ChatMemberStatus.OWNER:
                owners.append(f"👑 {label}")
            elif u.is_bot:
                bots.append(f"🤖 {label}")
            else:
                admins.append(f"⭐ {label}")
    except Exception as e:
        await safe_reply_text(message, f"⚠️ <b>{to_smallcaps('Unable to fetch chat administrators')}</b> : <code>{e}</code>")
        return

    lines = [
        f"🛡 <b>{to_smallcaps('Chat Staff Roster')}</b> — <code>{message.chat.title or message.chat.id}</code>\n",
        f"• <b>{to_smallcaps('Owner')}</b> : <code>{len(owners)}</code> | <b>{to_smallcaps('Admins')}</b> : <code>{len(admins)}</code> | <b>{to_smallcaps('Bots')}</b> : <code>{len(bots)}</code>\n",
    ]
    lines.extend(owners)
    lines.extend(admins[:25])
    if bots:
        lines.append(f"\n<b>{to_smallcaps('Admin Bots')}</b>:")
        lines.extend(bots[:10])
    await safe_reply_text(message, "\n".join(lines) + format_watermark())

@Client.on_message(filters.command(["newinvite"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def newinvite_cmd(client: Client, message: Message):
    if message.chat.type == ChatType.PRIVATE:
        await safe_reply_text(message, f"ℹ️ <b>{to_smallcaps('Use /newinvite in a group or channel.')}</b>")
        return
    uid = message.from_user.id if message.from_user else 0
    ok, _ = await _is_chat_admin_or_owner(client, message.chat.id, uid)
    if not ok:
        await safe_reply_text(message, f"🔒 <b>{to_smallcaps('Only chat admins or owners can generate invite links.')}</b>")
        return
    kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(f"⏱ {to_smallcaps('1 Hour Link')}", callback_data=f"ptk|inv|{message.chat.id}|1h"),
            InlineKeyboardButton(f"📅 {to_smallcaps('24 Hour Link')}", callback_data=f"ptk|inv|{message.chat.id}|24h"),
        ],
        [
            InlineKeyboardButton(f"👥 {to_smallcaps('10 Uses Limit')}", callback_data=f"ptk|inv|{message.chat.id}|10u"),
            InlineKeyboardButton(f"♾ {to_smallcaps('Unlimited')}", callback_data=f"ptk|inv|{message.chat.id}|inf"),
        ],
    ])
    await safe_reply_text(message,
        f"🔗 <b>{to_smallcaps('Invite Link Generator')}</b>\n\n{to_smallcaps('Select an invite preset below:')}{format_watermark()}",
        reply_markup=kb,
    )

@Client.on_message(filters.command(["announce"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def announce_cmd(client: Client, message: Message):
    if message.chat.type == ChatType.PRIVATE:
        await safe_reply_text(message, f"ℹ️ <b>{to_smallcaps('Use /announce &lt;text&gt; in a group or channel.')}</b>")
        return
    uid = message.from_user.id if message.from_user else 0
    ok, _ = await _is_chat_admin_or_owner(client, message.chat.id, uid)
    if not ok:
        await safe_reply_text(message, f"🔒 <b>{to_smallcaps('Only chat admins or owners can post announcements.')}</b>")
        return
    body = message.text.split(None, 1)[1].strip() if len(message.command) > 1 else ""
    if not body and message.reply_to_message:
        body = (message.reply_to_message.text or message.reply_to_message.caption or "").strip()
    if not body:
        await safe_reply_text(message, f"ℹ️ <b>{to_smallcaps('Usage: /announce <message text>')}</b>")
        return
    ann_text = f"📢 <b>{to_smallcaps('Announcement')}</b>\n\n{body}{format_watermark()}"
    sent = await execute_with_floodwait(
        client.send_message,
        chat_id=message.chat.id,
        text=ann_text,
        reply_markup=InlineKeyboardMarkup([
            [
                InlineKeyboardButton(f"📌 {to_smallcaps('Pin')}", callback_data=f"ptk|annpin|{message.chat.id}"),
                InlineKeyboardButton(f"🗑 {to_smallcaps('Delete')}", callback_data=f"ptk|anndel|{message.chat.id}"),
            ]
        ]),
    )
    log_action("announce", user_id=uid, chat_id=message.chat.id, status="ok", detail=f"msg={getattr(sent, 'id', 0)}")

@Client.on_callback_query(filters.regex(r"^ptk\|"))
async def pro_toolkit_callbacks(client: Client, query: CallbackQuery):
    uid = query.from_user.id if query.from_user else 0
    parts = str(query.data or "").split("|")
    action = parts[1] if len(parts) > 1 else ""

    if action == "myq":
        target_uid = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else uid
        if target_uid != uid and not _is_bot_admin(uid):
            await query.answer(to_smallcaps("Not your queue."), show_alert=True)
            return
        text, kb = await _render_user_queue(target_uid)
        await safe_edit_text(query.message, text, reply_markup=kb)
        await query.answer(to_smallcaps("Queue refreshed"))
        return

    if action == "qlink":
        msg_id = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
        if not msg_id:
            await query.answer(to_smallcaps("Invalid media reference"), show_alert=True)
            return
        try:
            target = await execute_with_floodwait(client.get_messages, query.message.chat.id, msg_id)
            media, fname, fsize, mime, _ = extract_message_media(target)
            if not media:
                await query.answer(to_smallcaps("Media no longer accessible"), show_alert=True)
                return
            fid = secrets.token_urlsafe(10)
            await file_repo.save_file(
                file_id=fid,
                chat_id=target.chat.id,
                message_id=target.id,
                file_name=fname,
                file_size=fsize,
                mime_type=mime,
                user_id=uid,
                metadata=telegram_media_metadata(media, target),
                tg_file_id=getattr(media, "file_id", None),
            )
            base = Config.BASE_URL.rstrip("/")
            await safe_edit_text(
                query.message,
                f"⚡ <b>{to_smallcaps('Quick Links Ready')}</b>\n\n• <code>{fname}</code> (<code>{humanbytes(fsize)}</code>)\n• <code>{base}/watch/{fid}</code>{format_watermark()}",
                reply_markup=InlineKeyboardMarkup(_build_external_player_buttons(fid, fname)),
            )
            await query.answer(to_smallcaps("Links generated"))
        except Exception as e:
            await query.answer(f"Error: {str(e)[:120]}", show_alert=True)
        return

    if action == "syshealth":
        if not _is_bot_admin(uid):
            await query.answer(to_smallcaps("Admin only"), show_alert=True)
            return
        sub = parts[2] if len(parts) > 2 else "refresh"
        if sub == "clearcache":
            await cache.clear()
            try:
                from plugins.core_web import STREAM_CHUNK_CACHE
                STREAM_CHUNK_CACHE.clear()
            except Exception:
                pass
            await query.answer(to_smallcaps("Memory & stream cache cleared"))
        elif sub == "checkpoint":
            try:
                from plugins.compressor import checkpoint_active_tasks_before_shutdown
                await checkpoint_active_tasks_before_shutdown("admin_manual_checkpoint")
            except Exception:
                pass
            await query.answer(to_smallcaps("Active tasks checkpointed"))
        else:
            await query.answer(to_smallcaps("Refreshed"))
        text, kb = await _render_syshealth()
        await safe_edit_text(query.message, text, reply_markup=kb)
        return

    if action == "taskq":
        if not _is_bot_admin(uid):
            await query.answer(to_smallcaps("Admin only"), show_alert=True)
            return
        text, kb = await _render_global_taskqueue()
        await safe_edit_text(query.message, text, reply_markup=kb)
        await query.answer(to_smallcaps("Task queue refreshed"))
        return

    if action == "ulookup":
        if not _is_bot_admin(uid):
            await query.answer(to_smallcaps("Admin only"), show_alert=True)
            return
        target_uid = int(parts[2]) if len(parts) > 2 and parts[2].lstrip("-").isdigit() else 0
        text, kb = await _render_userlookup_card(target_uid)
        if not text:
            await query.answer(to_smallcaps("User not found"), show_alert=True)
            return
        await safe_edit_text(query.message, text, reply_markup=kb)
        await query.answer(to_smallcaps("User profile refreshed"))
        return

    if action == "toggleban":
        if not _is_bot_admin(uid):
            await query.answer(to_smallcaps("Admin only"), show_alert=True)
            return
        target_uid = int(parts[2]) if len(parts) > 2 and parts[2].lstrip("-").isdigit() else 0
        if not target_uid or _is_bot_admin(target_uid):
            await query.answer(to_smallcaps("Cannot ban an admin"), show_alert=True)
            return
        udoc = await user_repo.get_user(target_uid) if hasattr(user_repo, "get_user") else {}
        ban_info = (udoc or {}).get("ban_status") if isinstance((udoc or {}).get("ban_status"), dict) else {}
        was_banned = bool((udoc or {}).get("is_banned", False) or (udoc or {}).get("banned", False) or ban_info.get("is_banned", False))
        new_ban = not was_banned
        if new_ban and hasattr(user_repo, "ban_user"):
            await user_repo.ban_user(target_uid, ban_reason="Banned by admin via userlookup")
        elif (not new_ban) and hasattr(user_repo, "unban_user"):
            await user_repo.unban_user(target_uid)
        else:
            await user_repo.update_user(target_uid, {"is_banned": new_ban})
        log_action("admin_toggle_ban", user_id=uid, status="ok", detail=f"target={target_uid} banned={new_ban}")
        text, kb = await _render_userlookup_card(target_uid)
        if text:
            await safe_edit_text(query.message, text, reply_markup=kb)
        await query.answer(to_smallcaps("User banned" if new_ban else "User unbanned"), show_alert=True)
        return

    if action in ("audit", "lockview", "lock", "inv", "annpin", "anndel"):
        chat_id = int(parts[2]) if len(parts) > 2 and parts[2].lstrip("-").isdigit() else query.message.chat.id
        ok, _ = await _is_chat_admin_or_owner(client, chat_id, uid)
        if not ok:
            await query.answer(to_smallcaps("Chat admin or owner required"), show_alert=True)
            return

        if action == "audit":
            text, kb = await _render_chataudit(client, chat_id)
            await safe_edit_text(query.message, text, reply_markup=kb)
            await query.answer(to_smallcaps("Audit refreshed"))
            return

        if action == "lockview":
            text, kb = await _render_chatlock_panel(client, chat_id)
            await safe_edit_text(query.message, text, reply_markup=kb)
            await query.answer(to_smallcaps("Lock panel loaded"))
            return

        if action == "lock":
            key = parts[3] if len(parts) > 3 else ""
            try:
                chat = await execute_with_floodwait(client.get_chat, chat_id)
                p = _extract_perms_dict(getattr(chat, "permissions", None))
                if key == "lockall":
                    for k in p:
                        p[k] = False
                elif key == "unlockall":
                    for k in p:
                        p[k] = True
                elif key in p:
                    p[key] = not p[key]
                new_perms = _build_safe_chat_permissions(p)
                await execute_with_floodwait(client.set_chat_permissions, chat_id=chat_id, permissions=new_perms)
                text, kb = await _render_chatlock_panel(client, chat_id)
                await safe_edit_text(query.message, text, reply_markup=kb)
                log_action("chatlock_update", user_id=uid, chat_id=chat_id, status="ok", detail=f"toggle={key}")
                await query.answer(to_smallcaps("Permissions updated"))
            except Exception as e:
                await query.answer(f"Failed: {str(e)[:120]}", show_alert=True)
            return

        if action == "inv":
            preset = parts[3] if len(parts) > 3 else "inf"
            kwargs: Dict[str, Any] = {"chat_id": chat_id}
            label = "Unlimited"
            if preset == "1h":
                kwargs["expire_date"] = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=1)
                label = "1 Hour"
            elif preset == "24h":
                kwargs["expire_date"] = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=24)
                label = "24 Hours"
            elif preset == "10u":
                kwargs["member_limit"] = 10
                label = "10 Uses"
            try:
                inv = await execute_with_floodwait(client.create_chat_invite_link, **kwargs)
                url = getattr(inv, "invite_link", "")
                await safe_edit_text(
                    query.message,
                    f"🔗 <b>{to_smallcaps('Invite Link Created')}</b> (<code>{label}</code>)\n\n<code>{url}</code>{format_watermark()}",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(f"🔗 {to_smallcaps('Open Link')}", url=url)]]),
                )
                log_action("newinvite_created", user_id=uid, chat_id=chat_id, status="ok", detail=f"preset={preset}")
                await query.answer(to_smallcaps("Invite link created"))
            except Exception as e:
                await query.answer(f"Failed: {str(e)[:120]}", show_alert=True)
            return

        if action == "annpin":
            try:
                await execute_with_floodwait(client.pin_chat_message, chat_id=chat_id, message_id=query.message.id, disable_notification=False)
                await query.answer(to_smallcaps("Announcement pinned"))
            except Exception as e:
                await query.answer(f"Pin failed: {str(e)[:120]}", show_alert=True)
            return

        if action == "anndel":
            try:
                await query.message.delete()
                await query.answer(to_smallcaps("Deleted"))
            except Exception as e:
                await query.answer(f"Delete failed: {str(e)[:120]}", show_alert=True)
            return
