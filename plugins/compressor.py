import os, re, html, time, secrets, asyncio
from typing import Tuple, Optional, Dict, Any
from pyrogram import Client, filters
from pyrogram.errors import FloodWait
from pyrogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery, ForceReply
from config import Config
from info import COMMAND_PREFIXES, LOG_CHANNEL
from plugins.core_db import user_repo, file_repo, task_repo
from plugins.core_utils import cache, to_smallcaps, format_watermark, humanbytes, time_formatter, clean_temp_files, sanitize_filename, safe_temp_filepath, progress_for_pyrogram, safe_edit_text, safe_reply_text, safe_send_message, safe_forward_message, bounded_media_job, execute_with_floodwait, safe_send_document, pro_floodwait_sleep, _flood_wait_seconds, task_manager, spawn_mega_task
from plugins.core_services import get_media_attributes, get_detailed_mediainfo, telegram_media_metadata, compress_media, compress_audio, compress_to_target_size, remux_container, validate_media_output, check_media_streams, resolve_thumbnail, extract_and_format_caption, schedule_deletion, download_media_with_auth_recovery, get_ffmpeg_status, optimize_code_file, compress_file_to_zip
from plugins.media_types import is_code_file, detect_code_language, is_audio_mime, is_video_mime, normalize_mime, extract_message_media

MAX_BOT_FILE_SIZE = int(getattr(Config, "LARGE_FILE_THRESHOLD_BYTES", 2 * 1024 * 1024 * 1024))
_RECOVERY_LOCK = None
_RECOVERY_LOCK_LOOP = None
def _get_recovery_lock():
    global _RECOVERY_LOCK, _RECOVERY_LOCK_LOOP
    try: loop = asyncio.get_running_loop()
    except RuntimeError: loop = None
    if _RECOVERY_LOCK is None or _RECOVERY_LOCK_LOOP is not loop:
        _RECOVERY_LOCK = asyncio.Lock(); _RECOVERY_LOCK_LOOP = loop
    return _RECOVERY_LOCK
_IN_FLIGHT: Dict[str, str] = {}

@Client.on_message(filters.command(["ffmpeg"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def ffmpeg_status_cmd(client, message):
    st = await get_ffmpeg_status()
    rep = task_manager.get_recovery_report()
    badge = " READY" if st.get("ok") else " NOT FOUND"
    await safe_reply_text(message, f" <b>{to_smallcaps('ffmpeg & media encoder status')}</b>\n\n• <b>{to_smallcaps('status')}</b> : <code>{badge}</code>\n• <b>{to_smallcaps('ffmpeg binary')}</b> : <code>{st.get('ffmpeg_bin','ffmpeg')}</code>\n• <b>{to_smallcaps('ffprobe binary')}</b> : <code>{st.get('ffprobe_bin','ffprobe')}</code>\n• <b>{to_smallcaps('version')}</b> : <code>{st.get('version','Unknown')}</code>\n• <b>{to_smallcaps('video codecs')}</b> : <code>libx264 • {'libx265 • ' if st.get('has_h265') else ''}yuv420p • +faststart</code>\n• <b>{to_smallcaps('audio codecs')}</b> : <code>AAC • libmp3lame</code>\n• <b>{to_smallcaps('task recovery')}</b> : <code>Active (Completed: {rep['completed_tasks']} • Recovered: {rep['recovered_tasks']})</code>\n\n {to_smallcaps('use /compress or /autocompress!')}{format_watermark()}", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(f"♻️ {to_smallcaps('recovery report')}", callback_data="task_rec#report"), InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home"), InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data="close_data")]]))

_ADMIN_REC_SEARCH_STATE: Dict[int, float] = {}
_TASK_TYPE_META: Dict[str, Tuple[str, str]] = {
    "compress": ("🗜", "compress"),
    "rename": ("✏️", "rename"),
    "forward": ("⏩", "forward"),
    "forward_panel": ("🚀", "fwd panel"),
    "torrent": ("🧲", "torrent extraction"),
    "adderfile": ("🔗", "file join"),
}


def _is_bot_admin(user_id: int) -> bool:
    uid = int(user_id or 0)
    if uid <= 0:
        return False
    owner_id = int(getattr(Config, "OWNER_ID", 0) or 0)
    return uid in Config.ADMINS or (owner_id > 0 and uid == owner_id)


async def _resolve_user_label(user_id: int) -> str:
    uid = int(user_id or 0)
    if uid <= 0:
        return "Unknown"
    try:
        u = await user_repo.get_user(uid)
        if u:
            fname = str(u.get("first_name") or u.get("name") or "").strip()
            uname = str(u.get("username") or "").strip()
            if fname and uname:
                return f"{fname} (@{uname})"
            if fname:
                return fname
            if uname:
                return f"@{uname}"
    except Exception:
        pass
    return f"User {uid}"


def _build_recovery_keyboard(user_id: int = 0, is_admin: bool = False, target_uid: Optional[int] = None):
    if is_admin and target_uid is not None:
        tuid = int(target_uid)
        return InlineKeyboardMarkup([
            [
                InlineKeyboardButton(f"♻️ {to_smallcaps('recover all user tasks')}", callback_data=f"task_rec#urec#{tuid}#all"),
                InlineKeyboardButton(f"🔄 {to_smallcaps('refresh')}", callback_data=f"task_rec#user#{tuid}"),
            ],
            [
                InlineKeyboardButton(f"🗜 {to_smallcaps('compress')}", callback_data=f"task_rec#urec#{tuid}#compress"),
                InlineKeyboardButton(f"✏️ {to_smallcaps('rename')}", callback_data=f"task_rec#urec#{tuid}#rename"),
            ],
            [
                InlineKeyboardButton(f"⏩ {to_smallcaps('forward')}", callback_data=f"task_rec#urec#{tuid}#forward"),
                InlineKeyboardButton(f"🚀 {to_smallcaps('fwd panel')}", callback_data=f"task_rec#urec#{tuid}#forward_panel"),
            ],
            [
                InlineKeyboardButton(f"🧲 {to_smallcaps('torrent')}", callback_data=f"task_rec#urec#{tuid}#torrent"),
                InlineKeyboardButton(f"🛑 {to_smallcaps('stop user tasks')}", callback_data=f"task_rec#ustop#{tuid}"),
            ],
            [
                InlineKeyboardButton(f"🎯 {to_smallcaps('select task')}", callback_data=f"task_rec#upick#{tuid}#0"),
                InlineKeyboardButton(f"🧹 {to_smallcaps('clear finished')}", callback_data=f"task_rec#uclear#{tuid}"),
            ],
            [
                InlineKeyboardButton(f"👥 {to_smallcaps('all users')}", callback_data="task_rec#users#0"),
                InlineKeyboardButton(f"👑 {to_smallcaps('global hub')}", callback_data="task_rec#report"),
                InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data="close_data"),
            ],
        ])

    if is_admin:
        return InlineKeyboardMarkup([
            [
                InlineKeyboardButton(f"👑 {to_smallcaps('recover all users')}", callback_data="task_rec#admin_all"),
                InlineKeyboardButton(f"♻️ {to_smallcaps('my tasks only')}", callback_data="task_rec#run_mine"),
            ],
            [
                InlineKeyboardButton(f"👥 {to_smallcaps('select user (id/name)')}", callback_data="task_rec#users#0"),
                InlineKeyboardButton(f"🔎 {to_smallcaps('search user')}", callback_data="task_rec#search_user"),
            ],
            [
                InlineKeyboardButton(f"🗜 {to_smallcaps('compress')}", callback_data="task_rec#type#compress"),
                InlineKeyboardButton(f"✏️ {to_smallcaps('rename')}", callback_data="task_rec#type#rename"),
            ],
            [
                InlineKeyboardButton(f"⏩ {to_smallcaps('forward')}", callback_data="task_rec#type#forward"),
                InlineKeyboardButton(f"🚀 {to_smallcaps('fwd panel')}", callback_data="task_rec#type#forward_panel"),
            ],
            [
                InlineKeyboardButton(f"🧲 {to_smallcaps('torrent')}", callback_data="task_rec#type#torrent"),
                InlineKeyboardButton(f"🛑 {to_smallcaps('stop my tasks')}", callback_data="task_rec#stop#mine"),
            ],
            [
                InlineKeyboardButton(f"🎯 {to_smallcaps('pick task')}", callback_data="task_rec#pick#0"),
                InlineKeyboardButton(f"🔄 {to_smallcaps('refresh')}", callback_data="task_rec#report"),
            ],
            [
                InlineKeyboardButton(f"🧹 {to_smallcaps('clear finished')}", callback_data="task_rec#clear#global"),
                InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home"),
                InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data="close_data"),
            ],
        ])

    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(f"♻️ {to_smallcaps('resume my tasks')}", callback_data="task_rec#run"),
            InlineKeyboardButton(f"🔄 {to_smallcaps('refresh')}", callback_data="task_rec#report"),
        ],
        [
            InlineKeyboardButton(f"🗜 {to_smallcaps('compress')}", callback_data="task_rec#type#compress"),
            InlineKeyboardButton(f"✏️ {to_smallcaps('rename')}", callback_data="task_rec#type#rename"),
        ],
        [
            InlineKeyboardButton(f"⏩ {to_smallcaps('forward')}", callback_data="task_rec#type#forward"),
            InlineKeyboardButton(f"🚀 {to_smallcaps('fwd panel')}", callback_data="task_rec#type#forward_panel"),
        ],
        [
            InlineKeyboardButton(f"🧲 {to_smallcaps('torrent')}", callback_data="task_rec#type#torrent"),
            InlineKeyboardButton(f"🛑 {to_smallcaps('stop my tasks')}", callback_data="task_rec#stop#mine"),
        ],
        [
            InlineKeyboardButton(f"🎯 {to_smallcaps('select my task')}", callback_data="task_rec#pick#0"),
            InlineKeyboardButton(f"🧹 {to_smallcaps('clear finished')}", callback_data="task_rec#clear#mine"),
        ],
        [
            InlineKeyboardButton(f"📋 {to_smallcaps('my task list')}", callback_data="task_rec#list#mine"),
            InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home"),
            InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data="close_data"),
        ],
    ])


async def _render_admin_users_selector(page: int = 0) -> Tuple[str, InlineKeyboardMarkup]:
    summary = await task_repo.get_task_users_summary(limit=200)
    per_page = 6
    total_users = len(summary)
    total_pages = max(1, (total_users + per_page - 1) // per_page)
    page = max(0, min(page, total_pages - 1))
    chunk = summary[page * per_page : (page + 1) * per_page]

    lines = [
        f"👥 <b>{to_smallcaps('admin selectable user task recovery')}</b>",
        f"• <b>{to_smallcaps('users with tasks')}</b> : <code>{total_users}</code> │ <b>{to_smallcaps('page')}</b> : <code>{page + 1}/{total_pages}</code>\n",
    ]
    buttons = []
    if not chunk:
        lines.append(f"ℹ <i>{to_smallcaps('no user tasks recorded yet.')}</i>")
    else:
        for idx, item in enumerate(chunk, start=page * per_page + 1):
            tuid = int(item["user_id"])
            label = await _resolve_user_label(tuid)
            pend = int(item.get("pending", 0))
            tot = int(item.get("total", 0))
            types_str = ", ".join(item.get("types") or ["compress"])
            lines.append(
                f"{idx}. <b>{html.escape(label[:28])}</b> (<code>{tuid}</code>)\n"
                f"   └ ⏳ <code>{pend}</code> │ 📦 <code>{tot}</code> │ <code>{html.escape(types_str)}</code>"
            )
            short_name = label.split("(")[0].strip()[:16] or str(tuid)
            buttons.append([
                InlineKeyboardButton(
                    f"👤 {short_name} ({tuid}) • {pend}⏳/{tot}",
                    callback_data=f"task_rec#user#{tuid}",
                ),
                InlineKeyboardButton(
                    f"♻️ {to_smallcaps('recover')}",
                    callback_data=f"task_rec#urec#{tuid}#all",
                ),
            ])

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(f"⬅️ {to_smallcaps('prev')}", callback_data=f"task_rec#users#{page - 1}"))
    if page + 1 < total_pages:
        nav.append(InlineKeyboardButton(f"{to_smallcaps('next')} ➡️", callback_data=f"task_rec#users#{page + 1}"))
    if nav:
        buttons.append(nav)
    buttons.append([
        InlineKeyboardButton(f"🔎 {to_smallcaps('search by name / id')}", callback_data="task_rec#search_user"),
        InlineKeyboardButton(f"👑 {to_smallcaps('global hub')}", callback_data="task_rec#report"),
    ])
    buttons.append([
        InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home"),
        InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data="close_data"),
    ])
    lines.append(f"\n💡 {to_smallcaps('tip')}: <code>/recover &lt;user_id or name&gt;</code>{format_watermark()}")
    return "\n".join(lines), InlineKeyboardMarkup(buttons)


async def _render_selectable_tasks_view(
    viewer_uid: int,
    is_admin: bool,
    target_uid: Optional[int] = None,
    page: int = 0,
) -> Tuple[str, InlineKeyboardMarkup]:
    effective_uid = target_uid if is_admin else viewer_uid
    if effective_uid is not None:
        all_tasks = await task_repo.get_user_tasks(int(effective_uid), limit=120)
        owner_label = await _resolve_user_label(int(effective_uid)) if (is_admin and target_uid is not None) else "Your Tasks"
        scope_txt = f"{owner_label} ({effective_uid})" if (is_admin and target_uid is not None) else "YOUR PERSONAL TASKS"
    else:
        all_tasks = await task_repo.get_all_tasks(limit=120)
        scope_txt = "GLOBAL ADMIN TASKS"

    recoverable_statuses = {
        "queued", "running", "downloading", "downloaded", "encoding",
        "encoded", "uploading", "forwarding", "scanning", "interrupted", "retrying", "failed",
    }
    sorted_tasks = sorted(
        all_tasks,
        key=lambda d: (0 if str(d.get("status", "")).lower() in recoverable_statuses else 1, -float(d.get("updated_at") or 0.0)),
    )
    per_page = 6
    total_pages = max(1, (len(sorted_tasks) + per_page - 1) // per_page)
    page = max(0, min(page, total_pages - 1))
    chunk = sorted_tasks[page * per_page : (page + 1) * per_page]

    lines = [
        f"🎯 <b>{to_smallcaps('selectable task recovery')}</b> (<code>{html.escape(scope_txt)}</code>)",
        f"• <b>{to_smallcaps('tasks')}</b> : <code>{len(sorted_tasks)}</code> │ <b>{to_smallcaps('page')}</b> : <code>{page + 1}/{total_pages}</code>\n",
    ]
    buttons = []
    if not chunk:
        lines.append(f"ℹ <i>{to_smallcaps('no tasks found in this scope.')}</i>")
    else:
        for idx, t in enumerate(chunk, start=page * per_page + 1):
            tid = str(t.get("task_id") or "")
            ttype = str(t.get("task_type") or "compress").lower()
            icon, tlabel = _TASK_TYPE_META.get(ttype, ("📦", ttype))
            st = str(t.get("status") or "unknown").upper()
            fname = html.escape(str(t.get("file_name") or "Media")[:28])
            t_uid = int(t.get("user_id") or 0)
            uid_tag = f" │ 👤<code>{t_uid}</code>" if (is_admin and target_uid is None) else ""
            lines.append(f"{idx}. {icon} <code>{tid[:14]}</code> │ <b>{st}</b>{uid_tag}\n   └ <code>{fname}</code>")
            buttons.append([
                InlineKeyboardButton(
                    f"♻️ {icon} {to_smallcaps(tlabel)}: {str(t.get('file_name') or tid)[:16]}",
                    callback_data=f"task_rec#one#{tid}",
                ),
                InlineKeyboardButton("🗑️", callback_data=f"task_del#{tid}"),
            ])

    nav = []
    if target_uid is not None and is_admin:
        if page > 0:
            nav.append(InlineKeyboardButton(f"⬅️ {to_smallcaps('prev')}", callback_data=f"task_rec#upick#{target_uid}#{page - 1}"))
        if page + 1 < total_pages:
            nav.append(InlineKeyboardButton(f"{to_smallcaps('next')} ➡️", callback_data=f"task_rec#upick#{target_uid}#{page + 1}"))
        if nav:
            buttons.append(nav)
        buttons.append([
            InlineKeyboardButton(f"⬅️ {to_smallcaps('user summary')}", callback_data=f"task_rec#user#{target_uid}"),
            InlineKeyboardButton(f"👥 {to_smallcaps('all users')}", callback_data="task_rec#users#0"),
        ])
    else:
        if page > 0:
            nav.append(InlineKeyboardButton(f"⬅️ {to_smallcaps('prev')}", callback_data=f"task_rec#pick#{page - 1}"))
        if page + 1 < total_pages:
            nav.append(InlineKeyboardButton(f"{to_smallcaps('next')} ➡️", callback_data=f"task_rec#pick#{page + 1}"))
        if nav:
            buttons.append(nav)
        buttons.append([
            InlineKeyboardButton(f"⬅️ {to_smallcaps('recovery hub')}", callback_data="task_rec#report"),
            InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home"),
            InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data="close_data"),
        ])
    lines.append(format_watermark())
    return "\n".join(lines), InlineKeyboardMarkup(buttons)


async def _render_admin_user_search_results(query_text: str) -> Tuple[str, InlineKeyboardMarkup]:
    q = str(query_text or "").strip()
    matched_uids: Dict[int, str] = {}
    if q.lstrip("@").isdigit():
        uid_num = int(q.lstrip("@"))
        matched_uids[uid_num] = await _resolve_user_label(uid_num)
    try:
        found_users = await user_repo.search_users(q, limit=12)
        for u in found_users:
            uid_v = int(u.get("user_id") or u.get("id") or 0)
            if uid_v > 0:
                fn = str(u.get("first_name") or u.get("name") or f"User {uid_v}").strip()
                un = str(u.get("username") or "").strip()
                matched_uids[uid_v] = f"{fn} (@{un})" if un else fn
    except Exception:
        pass

    summary = await task_repo.get_task_users_summary(limit=200)
    summary_map = {int(s["user_id"]): s for s in summary}
    q_low = q.lstrip("@").lower()
    for uid_v in list(summary_map.keys()):
        if uid_v not in matched_uids:
            lbl = await _resolve_user_label(uid_v)
            if q_low in str(uid_v) or q_low in lbl.lower():
                matched_uids[uid_v] = lbl

    lines = [
        f"🔎 <b>{to_smallcaps('admin user recovery search')}</b>",
        f"• <b>{to_smallcaps('query')}</b> : <code>{html.escape(q)}</code>\n",
    ]
    buttons = []
    if not matched_uids:
        lines.append(f"❌ <i>{to_smallcaps('no matching users found.')}</i>")
    else:
        for idx, (tuid, lbl) in enumerate(list(matched_uids.items())[:10], 1):
            st = summary_map.get(tuid) or {"pending": 0, "total": 0}
            pend = int(st.get("pending", 0))
            tot = int(st.get("total", 0))
            lines.append(f"{idx}. <b>{html.escape(lbl[:30])}</b> (<code>{tuid}</code>) — ⏳ <code>{pend}</code> / 📦 <code>{tot}</code>")
            short_n = lbl.split("(")[0].strip()[:16] or str(tuid)
            buttons.append([
                InlineKeyboardButton(f"👤 {short_n} ({tuid}) • {pend}⏳/{tot}", callback_data=f"task_rec#user#{tuid}"),
                InlineKeyboardButton(f"♻️ {to_smallcaps('recover')}", callback_data=f"task_rec#urec#{tuid}#all"),
            ])
    buttons.append([
        InlineKeyboardButton(f"🔎 {to_smallcaps('search again')}", callback_data="task_rec#search_user"),
        InlineKeyboardButton(f"👥 {to_smallcaps('all users')}", callback_data="task_rec#users#0"),
        InlineKeyboardButton(f"👑 {to_smallcaps('global hub')}", callback_data="task_rec#report"),
    ])
    lines.append(format_watermark())
    return "\n".join(lines), InlineKeyboardMarkup(buttons)


@Client.on_message(filters.command(["recover", "taskreport"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def task_recovery_report_cmd(client, message):
    if not message.from_user:
        return
    uid = int(message.from_user.id)
    is_admin = _is_bot_admin(uid)
    cmd = message.command[0].lower()
    arg = " ".join(message.command[1:]).strip() if len(message.command) > 1 else ""

    if arg and is_admin:
        if arg.lower() == "all":
            status = await safe_reply_text(
                message,
                f"👑 <b>{to_smallcaps('global admin recovery launched in background...')}</b>",
                reply_markup=_build_recovery_keyboard(uid, is_admin=True),
            )
            async def _bg_all():
                report = await recover_and_complete_pending_tasks(client, trigger_source="admin_manual_all", user_id=None)
                await safe_edit_text(status, format_task_execution_report_text(report), reply_markup=_build_recovery_keyboard(uid, is_admin=True))
            spawn_mega_task(_bg_all(), name=f"recover-admin-all-{message.id}")
            return
        if arg.lstrip("@").isdigit():
            tuid = int(arg.lstrip("@"))
            if cmd == "recover":
                status = await safe_reply_text(
                    message,
                    f"♻️ <b>{to_smallcaps(f'recovering tasks for user {tuid}...')}</b>",
                    reply_markup=_build_recovery_keyboard(uid, is_admin=True, target_uid=tuid),
                )
                async def _bg_u():
                    report = await recover_and_complete_pending_tasks(client, trigger_source=f"admin_cmd_user_{tuid}", user_id=tuid)
                    await safe_edit_text(status, format_task_execution_report_text(report), reply_markup=_build_recovery_keyboard(uid, is_admin=True, target_uid=tuid))
                spawn_mega_task(_bg_u(), name=f"recover-admin-u-{tuid}-{message.id}")
                return
            report = await generate_task_execution_report(user_id=tuid)
            await safe_reply_text(message, format_task_execution_report_text(report), reply_markup=_build_recovery_keyboard(uid, is_admin=True, target_uid=tuid))
            return
        txt, kb = await _render_admin_user_search_results(arg)
        await safe_reply_text(message, txt, reply_markup=kb)
        return

    if cmd == "recover":
        scope_uid = None if is_admin else uid
        lbl = "admin global recovery launched..." if is_admin else "resuming your pending tasks..."
        status = await safe_reply_text(
            message,
            f"♻️ <b>{to_smallcaps(lbl)}</b>",
            reply_markup=_build_recovery_keyboard(uid, is_admin=is_admin),
        )
        async def _bg():
            report = await recover_and_complete_pending_tasks(client, trigger_source="manual_command", user_id=scope_uid)
            await safe_edit_text(status, format_task_execution_report_text(report), reply_markup=_build_recovery_keyboard(uid, is_admin=is_admin))
        spawn_mega_task(_bg(), name=f"recover-cmd-{uid}-{message.id}")
        return

    report = await generate_task_execution_report(user_id=(None if is_admin else uid))
    await safe_reply_text(message, format_task_execution_report_text(report), reply_markup=_build_recovery_keyboard(uid, is_admin=is_admin))


@Client.on_message(filters.private & filters.text & filters.incoming & ~filters.regex(r"^[/.!]"), group=-2)
async def _admin_recovery_search_reply_handler(client, message):
    if not message.from_user:
        return
    uid = int(message.from_user.id)
    ts = _ADMIN_REC_SEARCH_STATE.get(uid)
    if not ts:
        return
    if (time.monotonic() - ts) > 180.0:
        _ADMIN_REC_SEARCH_STATE.pop(uid, None)
        return
    if not _is_bot_admin(uid):
        _ADMIN_REC_SEARCH_STATE.pop(uid, None)
        return
    q = str(message.text or "").strip()
    if not q or q.startswith("/"):
        return
    _ADMIN_REC_SEARCH_STATE.pop(uid, None)
    txt, kb = await _render_admin_user_search_results(q)
    await safe_reply_text(message, txt, reply_markup=kb)


@Client.on_callback_query(filters.regex(r"^task_rec#(.+)$"))
async def task_recovery_callback(client, query):
    uid = int(query.from_user.id) if query.from_user else 0
    is_admin = _is_bot_admin(uid)
    raw = query.matches[0].group(1)
    parts = raw.split("#")
    act = parts[0]

    if act == "report":
        await query.answer(to_smallcaps("admin global recovery" if is_admin else "your personal task recovery"))
        rep = await generate_task_execution_report(user_id=(None if is_admin else uid))
        return await safe_edit_text(query.message, format_task_execution_report_text(rep), reply_markup=_build_recovery_keyboard(uid, is_admin=is_admin))

    if act in ("run", "run_mine", "dl", "proc"):
        target_scope = uid if (not is_admin or act == "run_mine") else None
        stage = None if act in ("run", "run_mine") else ("downloading" if act == "dl" else "processing")
        label = (
            "resuming your personal tasks..."
            if target_scope is not None
            else ("resuming all pending tasks..." if act == "run" else ("completing downloads..." if act == "dl" else "completing compress/rename..."))
        )
        await query.answer(to_smallcaps(label), show_alert=True)
        await safe_edit_text(query.message, f"♻️ <b>{to_smallcaps(label)}</b>", reply_markup=_build_recovery_keyboard(uid, is_admin=is_admin))
        async def _bg():
            rep = await recover_and_complete_pending_tasks(client, trigger_source=f"callback_{act}", stage_filter=stage, user_id=target_scope)
            await safe_edit_text(query.message, format_task_execution_report_text(rep), reply_markup=_build_recovery_keyboard(uid, is_admin=is_admin))
        spawn_mega_task(_bg(), name=f"recover-cb-{act}-{query.id}")
        return

    if act == "admin_all":
        if not is_admin:
            return await query.answer(to_smallcaps("bot admins only!"), show_alert=True)
        await query.answer(to_smallcaps("recovering all users tasks..."), show_alert=True)
        await safe_edit_text(query.message, f"👑 <b>{to_smallcaps('recovering all users tasks in background...')}</b>", reply_markup=_build_recovery_keyboard(uid, is_admin=True))
        async def _bg_all():
            rep = await recover_and_complete_pending_tasks(client, trigger_source="admin_cb_all", user_id=None)
            await safe_edit_text(query.message, format_task_execution_report_text(rep), reply_markup=_build_recovery_keyboard(uid, is_admin=True))
        spawn_mega_task(_bg_all(), name=f"recover-admin-all-{query.id}")
        return

    if act == "type" and len(parts) >= 2:
        ttype = parts[1].lower()
        if ttype not in _TASK_TYPE_META:
            return await query.answer(to_smallcaps("unknown task category!"), show_alert=True)
        target_scope = None if is_admin else uid
        icon, tlabel = _TASK_TYPE_META[ttype]
        await query.answer(to_smallcaps(f"recovering {tlabel} tasks..."), show_alert=True)
        await safe_edit_text(query.message, f"{icon} <b>{to_smallcaps(f'recovering {tlabel} tasks...')}</b>", reply_markup=_build_recovery_keyboard(uid, is_admin=is_admin))
        req_types = ["torrent", "adderfile"] if ttype == "torrent" else [ttype]
        async def _bg_type():
            rep = await recover_and_complete_pending_tasks(client, trigger_source=f"callback_type_{ttype}", user_id=target_scope, task_types=req_types)
            await safe_edit_text(query.message, format_task_execution_report_text(rep), reply_markup=_build_recovery_keyboard(uid, is_admin=is_admin))
        spawn_mega_task(_bg_type(), name=f"recover-type-{ttype}-{query.id}")
        return

    if act in ("stop", "ustop"):
        if act == "ustop":
            if not is_admin or len(parts) < 2 or not parts[1].isdigit():
                return await query.answer(to_smallcaps("bot admins only!"), show_alert=True)
            target_uid = int(parts[1])
            target_kb_uid = target_uid
        else:
            target_uid = uid
            target_kb_uid = None
        media_s = await task_manager.cancel_user_tasks(target_uid)
        tor_s = 0
        try:
            from plugins.torrent import stop_user_torrent_tasks
            tor_s = await stop_user_torrent_tasks(target_uid)
        except Exception:
            pass
        fwd_s = 0
        try:
            from plugins.forward import SHIFT_JOBS, USER_ACTIVE_SHIFT
            for jid, job in list(SHIFT_JOBS.items()):
                if int(getattr(job, "owner_id", 0) or 0) == target_uid:
                    job.stop_event.set()
                    job.pause_event.set()
                    job.phase = "stopped"
                    if job.worker_task and not job.worker_task.done():
                        job.worker_task.cancel()
                    SHIFT_JOBS.pop(jid, None)
                    fwd_s += 1
            USER_ACTIVE_SHIFT.pop(target_uid, None)
        except Exception:
            pass
        fwdp_s = 0
        try:
            from plugins.forward_panel import _FWD_JOBS, _ACTIVE_FWD_LOCKS, _TARGET_CHAT_LOCKS, _UNEQUIFY_JOBS, _USER_STATES
            for jid, job in list(_FWD_JOBS.items()):
                if int(getattr(job, "user_id", 0) or 0) == target_uid:
                    job.cancel_event.set()
                    job.status = "cancelled"
                    if job.worker_task and not job.worker_task.done():
                        job.worker_task.cancel()
                    _TARGET_CHAT_LOCKS.pop(getattr(job, "target_id", None), None)
                    _FWD_JOBS.pop(jid, None)
                    fwdp_s += 1
            _ACTIVE_FWD_LOCKS.pop(target_uid, None)
            uj = _UNEQUIFY_JOBS.pop(target_uid, None)
            if uj and uj.get("cancel"):
                uj["cancel"].set()
                fwdp_s += 1
            _USER_STATES.pop(target_uid, None)
        except Exception:
            pass
        db_s = 0
        try:
            pend_st = [
                "queued", "running", "downloading", "downloaded", "encoding",
                "encoded", "uploading", "forwarding", "scanning", "interrupted", "retrying",
            ]
            db_s = len(await task_repo.clear_tasks(user_id=target_uid, statuses=pend_st, mark_cancelled=True))
        except Exception:
            pass
        tot_s = media_s + tor_s + fwd_s + fwdp_s + db_s
        await query.answer(f"🛑 {to_smallcaps(f'stopped {tot_s} active & pending task(s)!')}", show_alert=True)
        rep = await generate_task_execution_report(user_id=(target_uid if target_kb_uid is not None else (None if is_admin else uid)))
        return await safe_edit_text(query.message, format_task_execution_report_text(rep), reply_markup=_build_recovery_keyboard(uid, is_admin=is_admin, target_uid=target_kb_uid))

    if act == "users":
        if not is_admin:
            return await query.answer(to_smallcaps("bot admins only!"), show_alert=True)
        page = int(parts[1]) if (len(parts) >= 2 and parts[1].isdigit()) else 0
        await query.answer(to_smallcaps("loading users..."))
        txt, kb = await _render_admin_users_selector(page=page)
        return await safe_edit_text(query.message, txt, reply_markup=kb)

    if act == "search_user":
        if not is_admin:
            return await query.answer(to_smallcaps("bot admins only!"), show_alert=True)
        _ADMIN_REC_SEARCH_STATE[uid] = time.monotonic()
        await query.answer(to_smallcaps("send user id or name"), show_alert=True)
        await safe_send_message(
            client,
            chat_id=query.message.chat.id,
            text=(
                f"🔎 <b>{to_smallcaps('admin user task search')}</b>\n\n"
                f"• {to_smallcaps('reply with a user id, username, or first name to select and recover their tasks.')}\n"
                f"• {to_smallcaps('example')}: <code>1892771262</code> {to_smallcaps('or')} <code>Rahul</code>"
                f"{format_watermark()}"
            ),
            reply_markup=ForceReply(selective=True, placeholder="Enter User ID or Name..."),
        )
        return

    if act == "user" and len(parts) >= 2 and parts[1].isdigit():
        if not is_admin:
            return await query.answer(to_smallcaps("bot admins only!"), show_alert=True)
        tuid = int(parts[1])
        await query.answer(to_smallcaps(f"loading user {tuid}"))
        rep = await generate_task_execution_report(user_id=tuid)
        return await safe_edit_text(query.message, format_task_execution_report_text(rep), reply_markup=_build_recovery_keyboard(uid, is_admin=True, target_uid=tuid))

    if act == "urec" and len(parts) >= 3 and parts[1].isdigit():
        if not is_admin:
            return await query.answer(to_smallcaps("bot admins only!"), show_alert=True)
        tuid = int(parts[1])
        mode = parts[2].lower()
        ttypes = None if mode == "all" else (["torrent", "adderfile"] if mode == "torrent" else [mode])
        await query.answer(to_smallcaps(f"recovering user {tuid} ({mode})..."), show_alert=True)
        await safe_edit_text(
            query.message,
            f"♻️ <b>{to_smallcaps(f'recovering {mode} tasks for user {tuid}...')}</b>",
            reply_markup=_build_recovery_keyboard(uid, is_admin=True, target_uid=tuid),
        )
        async def _bg_urec():
            rep = await recover_and_complete_pending_tasks(client, trigger_source=f"admin_user_{tuid}_{mode}", user_id=tuid, task_types=ttypes)
            await safe_edit_text(query.message, format_task_execution_report_text(rep), reply_markup=_build_recovery_keyboard(uid, is_admin=True, target_uid=tuid))
        spawn_mega_task(_bg_urec(), name=f"recover-urec-{tuid}-{query.id}")
        return

    if act == "uclear" and len(parts) >= 2 and parts[1].isdigit():
        if not is_admin:
            return await query.answer(to_smallcaps("bot admins only!"), show_alert=True)
        tuid = int(parts[1])
        deleted = await task_repo.clear_tasks(user_id=tuid, statuses=["completed", "failed", "cancelled", "skipped"])
        for d in deleted:
            _safe_cleanup_task_workdir(d.get("work_dir"))
        await query.answer(to_smallcaps(f"cleared {len(deleted)} task(s) for {tuid}!"), show_alert=True)
        rep = await generate_task_execution_report(user_id=tuid)
        return await safe_edit_text(query.message, format_task_execution_report_text(rep), reply_markup=_build_recovery_keyboard(uid, is_admin=True, target_uid=tuid))

    if act == "pick":
        page = int(parts[1]) if (len(parts) >= 2 and parts[1].isdigit()) else 0
        await query.answer(to_smallcaps("select a task to recover"))
        txt, kb = await _render_selectable_tasks_view(uid, is_admin=is_admin, target_uid=None, page=page)
        return await safe_edit_text(query.message, txt, reply_markup=kb)

    if act == "upick" and len(parts) >= 3 and parts[1].isdigit():
        if not is_admin:
            return await query.answer(to_smallcaps("bot admins only!"), show_alert=True)
        tuid = int(parts[1])
        page = int(parts[2]) if parts[2].isdigit() else 0
        await query.answer(to_smallcaps(f"tasks for {tuid}"))
        txt, kb = await _render_selectable_tasks_view(uid, is_admin=True, target_uid=tuid, page=page)
        return await safe_edit_text(query.message, txt, reply_markup=kb)

    if act == "one" and len(parts) >= 2:
        tid = parts[1].strip()
        doc = await task_repo.get_task(tid)
        if not doc:
            return await query.answer(to_smallcaps("task not found!"), show_alert=True)
        owner_uid = int(doc.get("user_id") or 0)
        if owner_uid != uid and not is_admin:
            return await query.answer(to_smallcaps("you can only recover your own tasks!"), show_alert=True)
        await query.answer(to_smallcaps(f"recovering task {tid[:12]}..."), show_alert=True)
        target_kb_uid = owner_uid if (is_admin and owner_uid != uid) else None
        await safe_edit_text(
            query.message,
            f"♻️ <b>{to_smallcaps('recovering selected task')}</b> <code>{html.escape(tid)}</code>...",
            reply_markup=_build_recovery_keyboard(uid, is_admin=is_admin, target_uid=target_kb_uid),
        )
        async def _bg_one():
            rep = await recover_and_complete_pending_tasks(client, trigger_source=f"single_{tid}", user_id=owner_uid, task_id=tid)
            await safe_edit_text(query.message, format_task_execution_report_text(rep), reply_markup=_build_recovery_keyboard(uid, is_admin=is_admin, target_uid=target_kb_uid))
        spawn_mega_task(_bg_one(), name=f"recover-one-{tid}-{query.id}")
        return

    if act == "clear" and len(parts) >= 2:
        scope_arg = parts[1].lower()
        if scope_arg == "global":
            if not is_admin:
                return await query.answer(to_smallcaps("bot admins only!"), show_alert=True)
            deleted = await task_repo.clear_tasks(user_id=None, statuses=["completed", "failed", "cancelled", "skipped"])
        else:
            deleted = await task_repo.clear_tasks(user_id=uid, statuses=["completed", "failed", "cancelled", "skipped"])
        for d in deleted:
            _safe_cleanup_task_workdir(d.get("work_dir"))
        await query.answer(to_smallcaps(f"cleared {len(deleted)} finished task(s)!"), show_alert=True)
        rep = await generate_task_execution_report(user_id=(None if is_admin else uid))
        return await safe_edit_text(query.message, format_task_execution_report_text(rep), reply_markup=_build_recovery_keyboard(uid, is_admin=is_admin))

    if act == "list":
        await query.answer(to_smallcaps("loading task list..."))
        txt, kb = await _render_tasks_list_view(uid)
        return await safe_edit_text(query.message, txt, reply_markup=kb)

    await query.answer(to_smallcaps("task recovery ready"))


@Client.on_message(filters.private & filters.command(["autocompress"], prefixes=COMMAND_PREFIXES))
async def toggle_autocompress_cmd(client, message):
    uid = message.from_user.id
    u = await user_repo.get_or_create(uid, message.from_user.first_name, message.from_user.username)
    new = not bool(u.get("auto_compress", False))
    if len(message.command) > 1: new = message.command[1].strip().lower() in ("on","true","1","yes","enable")
    await user_repo.update_user(uid, {"auto_compress": new})
    await safe_reply_text(message, f" <b>{to_smallcaps('auto-compressor mode')}</b>\n\n• <b>{to_smallcaps('status')}</b> : <code>{' ENABLED' if new else ' DISABLED'}</code>\n• <b>{to_smallcaps('default preset')}</b> : <code>720p HD (Superfast CRF 28)</code>{format_watermark()}", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(f"⚙️ {to_smallcaps('settings')}", callback_data="nav_settings"), InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home")]]))

async def run_auto_compress_workflow(client, media_msg, user_id):
    u = await user_repo.get_user(user_id)
    res = str((u.get("resolution") if u else "720p") or "720p").lower().replace("p","").strip()
    scale_h = int(res) if res.isdigit() else 720
    preset = str((u.get("compression_preset") if u else "turbo") or "turbo").lower()
    if preset not in ("hyper","turbo","ultrafast","superfast","veryfast","fast","hevc"): preset="turbo"
    status = await safe_reply_text(media_msg, f" <b>{to_smallcaps(f'auto-compressing media ({scale_h}p {preset})...')}</b>")
    return await perform_compression_job(client, media_msg, status, user_id, scale_h, 28, preset, False, None)

_RE_RES = re.compile(r"\b(240|360|480|540|720|1080)p\b")
_RE_CRF = re.compile(r"\bcrf\s*(\d{2})\b")
_RE_AUD = re.compile(r"\b(48k|64k|96k|128k|160k|192k|copy)\b")
_RE_SPD = re.compile(r"\b(hyper|turbo|ultrafast|superfast|veryfast|fast|quality|hevc)\b")
_RE_PCT = re.compile(r"\b(\d{1,2}(?:\.\d+)?)\s*%")
_RE_GB = re.compile(r"\b(\d+(?:\.\d+)?)\s*(?:gb|g)\b")
_RE_MB = re.compile(r"\b(\d+(?:\.\d+)?)\s*(?:mb|m)?\b")
def parse_custom_compress_input(text: str, orig_size_bytes: int = 0) -> Dict[str, Any]:
    raw = (text or "").strip().lower()
    r: Dict[str, Any] = {"target_mb": None, "scale_h": None, "speed": None, "audio_br": None, "crf": None, "has_custom_res": False}
    if not raw: return r
    m = _RE_RES.search(raw)
    if m: r["scale_h"]=int(m.group(1)); r["has_custom_res"]=True; raw=raw[:m.start()]+" "+raw[m.end():]
    elif "auto" in raw: r["scale_h"]=0
    m = _RE_CRF.search(raw)
    if m: r["crf"]=max(16,min(40,int(m.group(1)))); raw=raw[:m.start()]+" "+raw[m.end():]
    m = _RE_AUD.search(raw)
    if m: r["audio_br"]=m.group(1); raw=raw[:m.start()]+" "+raw[m.end():]
    m = _RE_SPD.search(raw)
    if m:
        t=m.group(1); r["speed"]="superfast" if t=="quality" else ("hyper" if t=="ultrafast" else t); raw=raw[:m.start()]+" "+raw[m.end():]
    m = _RE_PCT.search(raw)
    if m and orig_size_bytes>0:
        pct=max(5.0,min(95.0,float(m.group(1)))); orig_mb=orig_size_bytes/1048576.0
        r["target_mb"]=round(max(1.0,min(1900.0,orig_mb*pct/100.0)),1); raw=raw[:m.start()]+" "+raw[m.end():]
    if r["target_mb"] is None:
        m=_RE_GB.search(raw)
        if m: r["target_mb"]=round(max(1.0,min(1900.0,float(m.group(1))*1024.0)),1)
        else:
            m=_RE_MB.search(raw)
            if m:
                v=float(m.group(1))
                if v<=4.0 and "." in m.group(1): v*=1024.0
                if v>=1.0: r["target_mb"]=round(max(1.0,min(1900.0,v)),1)
    return r

async def _get_or_init_custom_comp_cfg(user_id, msg_id, orig_size_bytes, duration_sec=0):
    key=f"custcomp_cfg_{user_id}_{msg_id}"
    cfg=await cache.get(key)
    if isinstance(cfg, dict) and cfg.get("target_mb"): return cfg
    orig_mb=orig_size_bytes/1048576.0 if orig_size_bytes>0 else 1000.0
    if orig_mb>2000: d=700.0
    elif orig_mb>1000: d=450.0
    elif orig_mb>400: d=250.0
    else: d=max(1.0,round(orig_mb*0.45,1))
    long_or_big = duration_sec>=2400 or orig_mb>=1200
    cfg={"target_mb":float(d),"scale_h":480 if long_or_big else 0,"speed":"hyper","audio_br":"auto","crf":28,"has_custom_res":bool(long_or_big)}
    await cache.set(key,cfg,ttl=1800); return cfg

@Client.on_message(filters.private & filters.command(["compress","customcompress","fastcompress"], prefixes=COMMAND_PREFIXES))
async def compress_command_handler(client, message):
    from plugins.rename import resolve_target_media_message
    uid=message.from_user.id if message.from_user else message.chat.id
    target=await resolve_target_media_message(client, message, user_id=uid)
    if not target or extract_message_media(target)[0] is None:
        return await safe_reply_text(message, f" <b>{to_smallcaps('please reply to a video or audio file to compress.')}</b>\n• {to_smallcaps('usage')}: <code>/compress 450MB 480p</code>{format_watermark()}")
    cmd=(message.command[0] if message.command else "compress").lower()
    raw_args=message.text.split(None,1)[1].strip() if (message.text and len(message.text.split(None,1))>1) else ""
    media=extract_message_media(target)[0]; orig=int(getattr(media,"file_size",0) or 0); dur=int(getattr(media,"duration",0) or 0)
    if cmd in ("customcompress","ccomp","fastcompress") or raw_args.lower()=="custom":
        if raw_args and raw_args.lower()!="custom":
            p=parse_custom_compress_input(raw_args,orig); cfg=await _get_or_init_custom_comp_cfg(uid,target.id,orig,dur)
            if p.get("target_mb"): cfg["target_mb"]=p["target_mb"]
            if p.get("scale_h") is not None: cfg["scale_h"]=p["scale_h"]; cfg["has_custom_res"]=bool(p["scale_h"]>0)
            if p.get("speed"): cfg["speed"]=p["speed"]
            if p.get("audio_br"): cfg["audio_br"]=p["audio_br"]
            await cache.set(f"custcomp_cfg_{uid}_{target.id}",cfg,ttl=1800)
        return await show_custom_compress_menu(target,message,user_id=uid,is_callback=False)
    target_mb=None
    if raw_args:
        p=parse_custom_compress_input(raw_args,orig); target_mb=p.get("target_mb")
        if target_mb or p.get("scale_h") is not None:
            cfg=await _get_or_init_custom_comp_cfg(uid,target.id,orig,dur)
            if target_mb: cfg["target_mb"]=target_mb; await cache.set(f"comp_target_{uid}_{target.id}",target_mb,ttl=600)
            if p.get("scale_h") is not None: cfg["scale_h"]=p["scale_h"]; cfg["has_custom_res"]=bool(p["scale_h"]>0)
            if p.get("speed"): cfg["speed"]=p["speed"]
            await cache.set(f"custcomp_cfg_{uid}_{target.id}",cfg,ttl=1800)
    await show_compression_menu(target,message,custom_target_mb=target_mb)

@Client.on_callback_query(filters.regex(r"^compress_menu_(\d+)"))
async def compress_menu_callback(client, query):
    mid=int(query.matches[0].group(1)); orig=await client.get_messages(query.message.chat.id,mid)
    if not orig or not orig.media: return await query.answer(to_smallcaps("media not found!"),show_alert=True)
    await query.answer(" FFMPEG COMPRESSOR"); await show_compression_menu(orig,query.message,is_callback=True)

async def show_compression_menu(media_msg, target_msg, is_callback=False, custom_target_mb=None):
    mid=media_msg.id; media=extract_message_media(media_msg)[0]
    fname=sanitize_filename(getattr(media,"file_name",None) or "video.mp4").replace("`","'")
    fsize=int(getattr(media,"file_size",0) or 0); dur=int(getattr(media,"duration",0) or 0)
    mime=normalize_mime(getattr(media,"mime_type","")); is_code=is_code_file(getattr(media,"file_name",""),mime)
    is_va=bool(media_msg.video or media_msg.audio or is_video_mime(mime) or is_audio_mime(mime)) and not is_code
    btn=[]
    if is_code:
        lang=detect_code_language(getattr(media,"file_name",""),mime).upper()
        btn.append([InlineKeyboardButton(f" MINIFY & OPTIMIZE {lang} CODE",callback_data=f"do_comp_{mid}_0_0_codeopt")])
        btn.append([InlineKeyboardButton(" COMPRESS TO .ZIP (L9)",callback_data=f"do_comp_{mid}_0_0_zip"),InlineKeyboardButton(" CODE PRO STUDIO",callback_data=f"codepro_menu_{mid}")])
    elif not is_va: btn.append([InlineKeyboardButton(" COMPRESS FILE TO .ZIP (FAST L9)",callback_data=f"do_comp_{mid}_0_0_zip")])
    btn.append([InlineKeyboardButton(" CUSTOM COMPRESS (SIZE & QUALITY 5-10M)",callback_data=f"custcomp_open_{mid}")])
    if fsize>MAX_BOT_FILE_SIZE: btn.append([InlineKeyboardButton(" AUTO-FIT < 2GB (1.85 GB FFMPEG)",callback_data=f"do_comptarget_{mid}_1850")])
    btn.extend([ [InlineKeyboardButton(" 5-MIN TURBO COMPRESS (FASTEST)",callback_data=f"do_comp_{mid}_480_30_hyper")], [InlineKeyboardButton(" FAST (720P HD)",callback_data=f"do_comp_{mid}_720_28_superfast"),InlineKeyboardButton(" 480P SD (ULTRA FAST)",callback_data=f"do_comp_{mid}_480_30_ultrafast")], [InlineKeyboardButton(" SMALL SIZE (360P)",callback_data=f"do_comp_{mid}_360_32_hyper"),InlineKeyboardButton(" 1080P (FULL HD)",callback_data=f"do_comp_{mid}_1080_24_veryfast")], [InlineKeyboardButton(" BALANCED (CRF 24)",callback_data=f"do_comp_{mid}_0_24_fast"),InlineKeyboardButton(" HIGH QUALITY (CRF 20)",callback_data=f"do_comp_{mid}_0_20_fast")], [InlineKeyboardButton(" H.265 HEVC (720P)",callback_data=f"do_comp_{mid}_720_28_hevc"),InlineKeyboardButton(" FAST REMUX (MP4)",callback_data=f"do_comp_{mid}_0_0_remux")], [InlineKeyboardButton(" TARGET: 700 MB",callback_data=f"do_comptarget_{mid}_700"),InlineKeyboardButton(" TARGET: 350 MB",callback_data=f"do_comptarget_{mid}_350")] ])
    t_mb=custom_target_mb or await cache.get(f"comp_target_{target_msg.chat.id}_{mid}")
    if t_mb and int(t_mb) not in (1850,700,350): btn.append([InlineKeyboardButton(f" CUSTOM TARGET: {int(t_mb)} MB",callback_data=f"do_comptarget_{mid}_{int(t_mb)}")])
    btn.append([InlineKeyboardButton(f"🎬 {to_smallcaps('file stream link')}",callback_data=f"stream_{mid}"),InlineKeyboardButton(f"🔙 {to_smallcaps('back')}",callback_data=f"back_to_media_{mid}")])
    btn.append([InlineKeyboardButton(f"🏠 {to_smallcaps('home')}",callback_data="nav_home"),InlineKeyboardButton(f"❌ {to_smallcaps('close')}",callback_data="close_data")])
    note=f"\n <b>{to_smallcaps('oversized file (> 2gb) detected')}</b>\n" if fsize>MAX_BOT_FILE_SIZE else ""
    text=f" <b>{to_smallcaps('ffmpeg pro video & audio compressor')}</b>\n\n• <b>{to_smallcaps('file name')}</b> : <code>{fname}</code>\n• <b>{to_smallcaps('current size')}</b> : <code>{humanbytes(fsize)}</code>\n• ⏱ <b>{to_smallcaps('duration')}</b> : <code>{time_formatter(seconds=dur) if dur>0 else 'Auto-Detect'}</code>\n{note}\n <b>{to_smallcaps('tap custom compress to choose exact size & quality, or pick a preset:')}</b>{format_watermark()}"
    if is_callback: await safe_edit_text(target_msg,text,reply_markup=InlineKeyboardMarkup(btn))
    else: await safe_reply_text(target_msg,text,reply_markup=InlineKeyboardMarkup(btn))

async def show_custom_compress_menu(media_msg, target_msg, user_id, is_callback=True):
    mid=media_msg.id; media=extract_message_media(media_msg)[0]
    fname=sanitize_filename(getattr(media,"file_name",None) or "video.mp4").replace("`","'")
    orig=int(getattr(media,"file_size",0) or 0); dur=int(getattr(media,"duration",0) or 0)

    orig_mb=orig/1048576.0 if orig>0 else 1000.0
    est_dur=max(60,dur) if dur>0 else (max(60,int(orig/(280*1024))) if orig>5242880 else 1800)
    dur_str=time_formatter(seconds=dur) if dur>0 else (f"~{time_formatter(seconds=est_dur)} (Auto)" if orig>5242880 else "Auto-Detect")
    cfg=await _get_or_init_custom_comp_cfg(user_id,mid,orig,dur)
    target_mb=float(cfg.get("target_mb") or 500.0); scale_h=int(cfg.get("scale_h") or 0); speed=str(cfg.get("speed") or "hyper"); audio_br=str(cfg.get("audio_br") or "auto")
    saved=round(max(0.0,(1.0-target_mb/max(0.1,orig_mb))*100.0),1) if orig_mb>target_mb else 0.0
    total_kbps=int(target_mb*8192.0*0.94/max(1,est_dur)); v_kbps=max(65,total_kbps-64)
    res_label=f"{scale_h}p" if scale_h>0 else "Auto Smart"
    labels={"hyper":" 5–10 Min Hyper Turbo","turbo":" 10–15 Min Fast Turbo","superfast":" 15–20 Min HD Quality"}
    short={"hyper":" 5-10m","turbo":" 10-15m","superfast":" 15-20m"}.get(speed," 5-10m")
    chk=lambda c:" " if c else ""
    btn=[[InlineKeyboardButton(f" START CUSTOM COMPRESS ({int(target_mb) if target_mb>=5 else target_mb}MB • {res_label} • {short})",callback_data=f"custcomp_run_{mid}")],[InlineKeyboardButton(" TYPE CUSTOM SIZE / QUALITY (E.G. 450MB 480p)",callback_data=f"custcomp_ask_{mid}")],
    [InlineKeyboardButton(f"{chk(int(target_mb)==150)}150MB",callback_data=f"custcomp_sz_{mid}_150"),InlineKeyboardButton(f"{chk(int(target_mb)==250)}250MB",callback_data=f"custcomp_sz_{mid}_250"),InlineKeyboardButton(f"{chk(int(target_mb)==400)}400MB",callback_data=f"custcomp_sz_{mid}_400"),InlineKeyboardButton(f"{chk(int(target_mb)==500)}500MB",callback_data=f"custcomp_sz_{mid}_500")],
    [InlineKeyboardButton(f"{chk(int(target_mb)==700)}700MB",callback_data=f"custcomp_sz_{mid}_700"),InlineKeyboardButton(f"{chk(int(target_mb)==1000)}1.0GB",callback_data=f"custcomp_sz_{mid}_1000"),InlineKeyboardButton(f"{chk(int(target_mb)==1400)}1.4GB",callback_data=f"custcomp_sz_{mid}_1400"),InlineKeyboardButton(f"{chk(int(target_mb)==1850)}1.85GB",callback_data=f"custcomp_sz_{mid}_1850")],
    [InlineKeyboardButton(" 25% SIZE",callback_data=f"custcomp_pct_{mid}_25"),InlineKeyboardButton(" 40% SIZE",callback_data=f"custcomp_pct_{mid}_40"),InlineKeyboardButton(" 50% SIZE",callback_data=f"custcomp_pct_{mid}_50"),InlineKeyboardButton(" 70% SIZE",callback_data=f"custcomp_pct_{mid}_70")],
    [InlineKeyboardButton(f"{chk(scale_h==0)}AUTO",callback_data=f"custcomp_res_{mid}_0"),InlineKeyboardButton(f"{chk(scale_h==360)}360P",callback_data=f"custcomp_res_{mid}_360"),InlineKeyboardButton(f"{chk(scale_h==480)}480P",callback_data=f"custcomp_res_{mid}_480"),InlineKeyboardButton(f"{chk(scale_h==540)}540P",callback_data=f"custcomp_res_{mid}_540"),InlineKeyboardButton(f"{chk(scale_h==720)}720P",callback_data=f"custcomp_res_{mid}_720"),InlineKeyboardButton(f"{chk(scale_h==1080)}1080P",callback_data=f"custcomp_res_{mid}_1080")],
    [InlineKeyboardButton(f"{chk(speed=='hyper')} 5-10M HYPER",callback_data=f"custcomp_spd_{mid}_hyper"),InlineKeyboardButton(f"{chk(speed=='turbo')} 10-15M FAST",callback_data=f"custcomp_spd_{mid}_turbo"),InlineKeyboardButton(f"{chk(speed=='superfast')} 15-20M HD",callback_data=f"custcomp_spd_{mid}_superfast")],
    [InlineKeyboardButton(f"{chk(audio_br=='auto')} AUTO",callback_data=f"custcomp_aud_{mid}_auto"),InlineKeyboardButton(f"{chk(audio_br=='64k')}64K",callback_data=f"custcomp_aud_{mid}_64k"),InlineKeyboardButton(f"{chk(audio_br=='96k')}96K",callback_data=f"custcomp_aud_{mid}_96k"),InlineKeyboardButton(f"{chk(audio_br=='128k')}128K",callback_data=f"custcomp_aud_{mid}_128k"),InlineKeyboardButton(f"{chk(audio_br=='copy')}COPY",callback_data=f"custcomp_aud_{mid}_copy")],
    [InlineKeyboardButton(" 1-TAP: 350MB • 360P (5M)",callback_data=f"custcomp_quick_{mid}_350_360_hyper"),InlineKeyboardButton(" 1-TAP: 500MB • 480P (7M)",callback_data=f"custcomp_quick_{mid}_500_480_hyper")],
    [InlineKeyboardButton(f"🔙 {to_smallcaps('back to presets')}",callback_data=f"compress_menu_{mid}"),InlineKeyboardButton(f"🏠 {to_smallcaps('home')}",callback_data="nav_home"),InlineKeyboardButton(f"❌ {to_smallcaps('close')}",callback_data="close_data")]]
    text=f" <b>{to_smallcaps('custom ultra-fast compressor studio (5–10 min)')}</b>\n\n• <b>{to_smallcaps('file name')}</b> : <code>{fname}</code>\n• <b>{to_smallcaps('original size')}</b> : <code>{humanbytes(orig)}</code> | ⏱ <b>{to_smallcaps('duration')}</b> : <code>{dur_str}</code>\n• <b>{to_smallcaps('target size')}</b> : <code>{int(target_mb) if target_mb>=5 else target_mb} MB</code> (<code>-{saved}%</code> {to_smallcaps('reduction')})\n• <b>{to_smallcaps('quality / res')}</b> : <code>{res_label}</code> (<code>~{v_kbps} kbps</code> video)\n• <b>{to_smallcaps('audio mode')}</b> : <code>{audio_br.upper()}</code>\n• <b>{to_smallcaps('speed engine')}</b> : <code>{labels.get(speed,labels['hyper'])}</code>\n\n <b>{to_smallcaps('select size, resolution & speed below, then tap start:')}</b>{format_watermark()}"
    if is_callback: await safe_edit_text(target_msg,text,reply_markup=InlineKeyboardMarkup(btn))
    else: await safe_reply_text(target_msg,text,reply_markup=InlineKeyboardMarkup(btn))

@Client.on_callback_query(filters.regex(r"^custcomp_(open|sz|pct|res|spd|aud|ask|run|quick)_(\d+)(?:_([a-zA-Z0-9.]+))?(?:_(\d+)_([a-z]+))?$"))
async def custom_compress_callback_handler(client, query):
    action=query.matches[0].group(1); mid=int(query.matches[0].group(2)); a1=query.matches[0].group(3); a2=query.matches[0].group(4); a3=query.matches[0].group(5)
    uid=query.from_user.id if query.from_user else query.message.chat.id
    orig_msg=await client.get_messages(query.message.chat.id,mid)
    if not orig_msg or not orig_msg.media: return await query.answer(to_smallcaps("original media not found!"),show_alert=True)
    media=extract_message_media(orig_msg)[0]; orig=int(getattr(media,"file_size",0) or 0); dur=int(getattr(media,"duration",0) or 0)
    cfg=await _get_or_init_custom_comp_cfg(uid,mid,orig,dur)
    if action=="open": await query.answer(" CUSTOM ULTRA-FAST COMPRESSOR"); return await show_custom_compress_menu(orig_msg,query.message,uid,is_callback=True)
    if action in ("sz","pct","res","spd","aud") and a1 is not None:
        if action=="sz": cfg["target_mb"]=max(1.0,min(1900.0,float(a1)))
        elif action=="pct":
            pct=max(10.0,min(90.0,float(a1))); cfg["target_mb"]=round(max(1.0,min(1900.0,(orig/1048576.0 if orig>0 else 1000.0)*pct/100.0)),1)
        elif action=="res": cfg["scale_h"]=int(a1); cfg["has_custom_res"]=bool(int(a1)>0)
        elif action=="spd": cfg["speed"]=str(a1).lower()
        elif action=="aud": cfg["audio_br"]=str(a1).lower()
        await cache.set(f"custcomp_cfg_{uid}_{mid}",cfg,ttl=1800); await query.answer(" UPDATED")
        return await show_custom_compress_menu(orig_msg,query.message,uid,is_callback=True)
    if action=="ask":
        await query.answer(" TYPE CUSTOM SIZE & QUALITY")
        await cache.set(f"waiting_custom_comp_{uid}",{"msg_id":mid,"orig_size":orig,"menu_msg_id":query.message.id},ttl=900)
        await safe_send_message(client,chat_id=query.message.chat.id,text=f" <b>{to_smallcaps('enter custom size & quality')}</b>\n\n• <code>450MB 480p</code> • <code>700MB 720p</code> • <code>40%</code>\n {to_smallcaps('send')} <code>/cancel</code> {to_smallcaps('to abort.')}{format_watermark()}",reply_markup=ForceReply(placeholder="e.g. 450MB 480p"))
        return
    if action=="quick" and a1 and a2 and a3: target_mb=max(1.0,min(1900.0,float(a1))); scale_h=int(a2); speed=str(a3).lower(); audio_br=str(cfg.get("audio_br") or "auto"); respect=bool(scale_h>0)
    else: target_mb=max(1.0,min(1900.0,float(cfg.get("target_mb") or 500.0))); scale_h=int(cfg.get("scale_h") or 0); speed=str(cfg.get("speed") or "hyper"); audio_br=str(cfg.get("audio_br") or "auto"); respect=bool(cfg.get("has_custom_res") and scale_h>0)
    await query.answer(f" STARTING {int(target_mb)}MB ULTRA-FAST COMPRESSION...")
    cancel=InlineKeyboardMarkup([[InlineKeyboardButton(f"❌ {to_smallcaps('cancel compression')}",callback_data="cancel_op")]])
    status=await safe_edit_text(query.message,f" <b>{to_smallcaps('initializing custom ultra-fast ffmpeg engine...')}</b>\n• <b>{to_smallcaps('target size')}</b> : <code>{target_mb} MB</code>\n• <b>{to_smallcaps('quality / res')}</b> : <code>{f'{scale_h}p' if scale_h>0 else 'Auto Smart'}</code>",reply_markup=cancel)
    await perform_compression_job(client,orig_msg,status,uid,scale_h,int(cfg.get("crf") or 28),speed,True,target_mb,audio_br,respect)

async def handle_custom_compress_text_input(client, message, wait_data):
    uid=message.from_user.id if message.from_user else message.chat.id
    mid=int(wait_data.get("msg_id",0)) if isinstance(wait_data,dict) else int(wait_data or 0)
    orig=int(wait_data.get("orig_size",0)) if isinstance(wait_data,dict) else 0
    orig_msg=await client.get_messages(message.chat.id,mid)
    if not orig_msg or not orig_msg.media: return await safe_reply_text(message,f" <b>{to_smallcaps('original media no longer exists!')}</b>")
    media=extract_message_media(orig_msg)[0]
    if orig<=0: orig=int(getattr(media,"file_size",0) or 0)
    dur=int(getattr(media,"duration",0) or 0); cfg=await _get_or_init_custom_comp_cfg(uid,mid,orig,dur)
    p=parse_custom_compress_input(message.text or "",orig)
    if p.get("target_mb") is not None: cfg["target_mb"]=p["target_mb"]
    if p.get("scale_h") is not None: cfg["scale_h"]=p["scale_h"]; cfg["has_custom_res"]=bool(p["scale_h"]>0)
    if p.get("speed"): cfg["speed"]=p["speed"]
    if p.get("audio_br"): cfg["audio_br"]=p["audio_br"]
    if p.get("crf"): cfg["crf"]=p["crf"]
    await cache.set(f"custcomp_cfg_{uid}_{mid}",cfg,ttl=1800)
    target_mb=max(1.0,min(1900.0,float(cfg.get("target_mb") or 500.0))); scale_h=int(cfg.get("scale_h") or 0); speed=str(cfg.get("speed") or "hyper"); audio_br=str(cfg.get("audio_br") or "auto"); respect=bool(cfg.get("has_custom_res") and scale_h>0)
    is_target=True
    if p.get("target_mb") is None and p.get("crf") is not None: is_target=False
    cancel=InlineKeyboardMarkup([[InlineKeyboardButton(f"❌ {to_smallcaps('cancel compression')}",callback_data="cancel_op")]])
    status=await safe_reply_text(message,f" <b>{to_smallcaps('starting custom ultra-fast compression...')}</b>\n• <b>{to_smallcaps('target size')}</b> : <code>{target_mb} MB</code>\n• <b>{to_smallcaps('quality / res')}</b> : <code>{f'{scale_h}p' if scale_h>0 else 'Auto Smart'}</code>",reply_markup=cancel)
    return await perform_compression_job(client,orig_msg,status,uid,scale_h,int(cfg.get("crf") or 28),speed,is_target,target_mb if is_target else None,audio_br,respect)

@Client.on_callback_query(filters.regex(r"^do_comp(target)?_(\d+)_(\d+)(?:_(\d+)_([a-z]+))?"))
async def execute_compression(client, query):
    is_target=bool(query.matches[0].group(1)); mid=int(query.matches[0].group(2)); uid=query.from_user.id
    if is_target: target_mb=min(1900.0,float(query.matches[0].group(3))); scale_h=0; crf=28; preset="hyper"
    else: scale_h=int(query.matches[0].group(3)); crf=int(query.matches[0].group(4)); preset=query.matches[0].group(5); target_mb=None
    orig_msg=await client.get_messages(query.message.chat.id,mid)
    if not orig_msg or not orig_msg.media: return await query.answer(to_smallcaps("original media not found!"),show_alert=True)
    await query.answer(" STARTING FFMPEG COMPRESSION...")
    cancel=InlineKeyboardMarkup([[InlineKeyboardButton(f"❌ {to_smallcaps('cancel compression')}",callback_data="cancel_op")]])
    status=await safe_edit_text(query.message,f"⏳ <b>{to_smallcaps('initializing ffmpeg compression workflow...')}</b>",reply_markup=cancel)
    await perform_compression_job(client,orig_msg,status,uid,scale_h,crf,preset,is_target,target_mb,bool(scale_h>0))

@bounded_media_job
async def perform_compression_job(client, original_msg, status, user_id, scale_h, crf, preset, is_target_mode=False, target_mb=None, task_id=None, is_recovery=False, audio_bitrate="auto", respect_custom_height=False):
    mid=original_msg.id; chat_id=original_msg.chat.id if original_msg.chat else user_id
    media=extract_message_media(original_msg)[0]; clean_name=sanitize_filename(getattr(media,"file_name",None) or f"video_{mid}.mp4")
    exp_size=int(getattr(media,"file_size",0) or 0); mime=getattr(media,"mime_type","video/mp4") or "video/mp4"; tg_fid=getattr(media,"file_id",None)
    key=f"compress:{chat_id}:{mid}:{scale_h}:{crf}:{preset}:{int(target_mb or 0)}"
    if not is_recovery and not task_id:
        infl=_IN_FLIGHT.get(key)
        if infl and task_manager.get_task(infl): task_manager.record_metric(skipped=1); return await task_repo.get_task(infl)
        doc=await task_repo.find_by_idempotency_key(key)
        if doc and doc.get("status")=="completed" and doc.get("output_message_id"):
            try:
                out=await client.get_messages(chat_id,int(doc["output_message_id"]))
                if out and out.media:
                    task_manager.record_metric(skipped=1)
                    if status: await safe_edit_text(status,f" <b>{to_smallcaps('this compression task was already completed!')}</b>\n• 🆔 <code>{doc['task_id']}</code>{format_watermark()}")
                    return doc
            except Exception: pass
    if not task_id: task_id=f"comp_{user_id}_{mid}_{scale_h}_{preset}_{secrets.token_hex(3)}"; task_manager.record_metric(detected=1)
    _IN_FLIGHT[key]=task_id
    existing=await task_repo.get_task(task_id)
    dl_dir=existing["work_dir"] if (existing and existing.get("work_dir")) else os.path.abspath(os.path.join(Config.DOWNLOAD_DIR,"persistent_tasks",task_id))
    os.makedirs(dl_dir,exist_ok=True)
    input_path=existing.get("input_path") if (existing and existing.get("input_path")) else safe_temp_filepath(dl_dir, clean_name, prefix="in_")
    u=await user_repo.get_user(user_id)
    from plugins.core_utils import clean_display_filename
    prefix=str((u.get("prefix") if u else "") or "").strip(); suffix=str((u.get("suffix") if u else "") or "").strip()
    base=clean_display_filename(clean_name,preserve_ext=False)
    if prefix and not base.startswith(prefix): base=f"{prefix} {base}"
    if suffix and not base.endswith(suffix): base=f"{base} {suffix}"
    is_hevc=(preset=="hevc"); eff="ultrafast" if is_hevc else preset; vcodec="libx265" if is_hevc else "libx264"
    res_tag=f"{scale_h}p " if scale_h>0 else ""; codec_tag="HEVC " if is_hevc else ""; ext=os.path.splitext(clean_name)[1] or ".mp4"; is_code=is_code_file(clean_name,mime)
    if u and u.get("auto_rename"):
        from plugins.rename import apply_rename_template
        ren=apply_rename_template(clean_name,u,media); rbase,_=os.path.splitext(ren)
        default_out_name=sanitize_filename(f"{rbase}{ext}") if (preset=="codeopt" or (is_code and preset not in ("zip","remux") and not is_target_mode)) else sanitize_filename(f"{rbase}.zip") if preset=="zip" else sanitize_filename(f"{rbase}.mp4")
    elif preset=="codeopt" or (is_code and preset not in ("zip","remux") and not is_target_mode): default_out_name=sanitize_filename(f"optimized {base}{ext}")
    elif preset=="zip": default_out_name=sanitize_filename(f"compressed {base}.zip")
    elif is_target_mode and target_mb: default_out_name=sanitize_filename(f"compressed {int(min(1900.0,float(target_mb)))}MB {res_tag}{base}.mp4")
    elif preset=="remux": default_out_name=sanitize_filename(f"remuxed {base}.mp4")
    else: default_out_name=sanitize_filename(f"compressed {codec_tag}{res_tag or 'CRF '}{base}.mp4")
    output_path=existing.get("output_path") if (existing and existing.get("output_path")) else safe_temp_filepath(dl_dir, default_out_name)
    status_chat=status.chat.id if (status and getattr(status,"chat",None)) else chat_id; status_id=status.id if status else 0
    params={"scale_h":scale_h,"crf":crf,"preset":preset,"is_target_mode":is_target_mode,"target_mb":target_mb,"audio_bitrate":audio_bitrate,"respect_custom_height":respect_custom_height,"clean_name":clean_name,"expected_input_size":exp_size}
    if not existing: await task_repo.create_task(task_id=task_id,task_type="compress",user_id=user_id,chat_id=chat_id,original_message_id=mid,status_chat_id=status_chat,status_message_id=status_id,file_name=clean_name,file_size=exp_size,mime_type=mime,tg_file_id=tg_fid,work_dir=dl_dir,input_path=input_path,output_path=output_path,params=params,idempotency_key=key,max_retries=Config.TASK_MAX_RETRIES)
    else: await task_repo.update_task(task_id,{"status":"running","recovered":bool(is_recovery or existing.get("recovered",False)),"recovery_count":int(existing.get("recovery_count",0))+(1 if is_recovery else 0),"work_dir":dl_dir,"input_path":input_path,"output_path":output_path})
    await task_manager.register_task(task_id=task_id,user_id=user_id,task_type="compress",work_dir=dl_dir,asyncio_task=asyncio.current_task(),stage=existing.get("stage","initialized") if existing else "initialized",params=params)
    max_retries=int((existing or {}).get("max_retries",Config.TASK_MAX_RETRIES) or 4); start=time.time()
    try:
        saved_stage=str((existing or {}).get("stage") or "").lower(); already=False
        if os.path.exists(output_path) and os.path.getsize(output_path)>0:
            already=True if (preset in ("codeopt","zip") or is_code) else await validate_media_output(output_path)
        inp_exists=os.path.exists(input_path) and os.path.getsize(input_path)>0
        inp_ok=(exp_size<=0 or os.path.getsize(input_path)>=int(exp_size*0.99) or saved_stage in ("downloaded","encoding","encoded","uploading")) if inp_exists else False
        if not (already or (inp_exists and inp_ok)):
            task_manager.update_stage(task_id,"downloading","running"); await task_repo.update_task(task_id,{"status":"running","stage":"downloading"})
            if status is None:
                status=await safe_reply_text(original_msg,f" <b>{to_smallcaps('downloading media for ffmpeg')}</b>... <code>0%</code>")
                if status: await task_repo.update_task(task_id,{"status_message_id":status.id})
            else: await safe_edit_text(status,f" <b>{to_smallcaps('downloading media for ffmpeg')}</b>...\n[▱▱▱▱▱▱▱▱▱▱] <code>0%</code>\n <b>{to_smallcaps('file')}</b> : <code>{clean_name}</code>{format_watermark()}")
            ok=False; last_err=None
            for a in range(max_retries):
                try:
                    if a > 0:
                        try:
                            refreshed_m = await client.get_messages(chat_id, mid)
                            if refreshed_m and not getattr(refreshed_m, "empty", False):
                                original_msg = refreshed_m
                        except Exception:
                            pass
                    dl_res = await download_media_with_auth_recovery(client=client,message=original_msg,file_name=input_path,progress=progress_for_pyrogram,progress_args=(" downloading media for ffmpeg",status,start))
                    if dl_res and os.path.exists(dl_res) and os.path.getsize(dl_res) > 0:
                        if os.path.abspath(dl_res) != os.path.abspath(input_path):
                            try:
                                os.replace(dl_res, input_path)
                            except OSError:
                                input_path = dl_res
                                await task_repo.update_task(task_id, {"input_path": input_path})
                        ok = True
                        break
                    if os.path.exists(input_path) and os.path.getsize(input_path) > 0:
                        ok = True
                        break
                    last_err = RuntimeError("Downloaded file was empty or unavailable after Telegram fetch")
                except asyncio.CancelledError: raise
                except Exception as e:
                    last_err=e; task_manager.record_metric(retries=1,error=str(e)); await task_repo.record_task_error(task_id,f"Download attempt {a+1} failed: {e}",stage="downloading"); await task_repo.update_task(task_id,{"retry_count":a+1,"status":"retrying"})
                    await asyncio.sleep(min(2.0 * (a + 1), 6.0))
            if not ok:
                cur=await task_repo.get_task(task_id) or {}
                if int(cur.get("recovery_count",0))<max_retries: await task_repo.update_task(task_id,{"status":"interrupted","stage":"downloading"}); await safe_edit_text(status,f"⏳ <b>{to_smallcaps('download interrupted; queued for auto-resume')}</b> : <code>{last_err or 'retrying'}</code>")
                else: await task_repo.update_task(task_id,{"status":"failed","stage":"downloading","retry_count":max_retries}); task_manager.record_metric(failed=1,error=str(last_err)); clean_temp_files(input_path,dl_dir); await safe_edit_text(status,f" <b>{to_smallcaps('download failed')}</b> : <code>{last_err or 'file missing'}</code>")
                return await task_repo.get_task(task_id)
            await task_repo.update_task(task_id,{"status":"running","stage":"downloaded","progress_pct":25.0,"file_size":os.path.getsize(input_path)}); task_manager.update_stage(task_id,"downloaded","running")
        orig_size=os.path.getsize(input_path) if os.path.exists(input_path) else int(exp_size or os.path.getsize(output_path))
        is_doc=bool(preset in ("codeopt","zip") or is_code)
        if not is_doc:
            if os.path.exists(input_path):
                from plugins.core_services import validate_source_media
                src_probe = await validate_source_media(input_path)
                if not src_probe.get('ok') and src_probe.get('error_type') == 'corrupt_source':
                    await task_repo.update_task(task_id, {'status': 'failed', 'stage': 'validation'})
                    task_manager.record_metric(failed=1, error=src_probe.get('error_detail', 'corrupt source'))
                    clean_temp_files(input_path, output_path, dl_dir)
                    await safe_edit_text(status, f"❌ <b>{to_smallcaps('corrupt source media detected by ffprobe!')}</b>\n• <code>{src_probe.get('error_detail', 'unreadable media')}</code>{format_watermark()}")
                    return await task_repo.get_task(task_id)
                streams=src_probe.get('streams') or await check_media_streams(input_path); attrs=await get_media_attributes(input_path)
            else: streams=await check_media_streams(output_path); attrs=await get_media_attributes(output_path)
            if not streams.get("has_video") and not streams.get("has_audio"): is_doc=True
        else: streams={"has_video":False,"has_audio":False,"duration":0}; attrs={"width":0,"height":0,"duration":0}
        tg_dur=int(streams.get("duration") or attrs.get("duration") or getattr(media,"duration",0) or 0); is_audio=(not is_doc) and (not streams["has_video"]) and streams["has_audio"]
        if is_doc and not already:
            out_name=sanitize_filename(f"{os.path.splitext(default_out_name)[0]}{ext if (preset=='codeopt' or (is_code and preset!='zip')) else ext+'.zip'}") if (u and u.get("auto_rename")) else sanitize_filename(f"optimized {base}{ext}") if (preset=="codeopt" or (is_code and preset!="zip")) else sanitize_filename(f"compressed {base}.zip")
            output_path=os.path.join(dl_dir,out_name); await task_repo.update_task(task_id,{"output_path":output_path})
        elif is_audio and not already:
            out_name=sanitize_filename(f"{os.path.splitext(default_out_name)[0]}.m4a") if (u and u.get("auto_rename")) else sanitize_filename(f"compressed {base}.m4a")
            output_path=os.path.join(dl_dir,out_name); await task_repo.update_task(task_id,{"output_path":output_path})
        else: out_name=os.path.basename(output_path)
        if not already:
            task_manager.update_stage(task_id,"encoding","running"); await task_repo.update_task(task_id,{"status":"running","stage":"encoding","progress_pct":35.0})
            success=False
            for a in range(max_retries):
                try:
                    if os.path.exists(output_path): clean_temp_files(output_path)
                    if is_doc:
                        if preset=="codeopt" or (is_code and preset!="zip"):
                            await safe_edit_text(status,f" <b>{to_smallcaps('optimizing code file...')}</b>"); success=await optimize_code_file(input_path,output_path,clean_name)
                        else: await safe_edit_text(status,f" <b>{to_smallcaps('compressing file to .zip...')}</b>"); success=await compress_file_to_zip(input_path,output_path,clean_name)
                    elif is_audio:
                        abr=str(audio_bitrate if audio_bitrate not in ("auto","copy") else "96k"); await safe_edit_text(status,f" <b>{to_smallcaps(f'compressing audio (aac {abr})...')}</b>"); success=await compress_audio(input_path,output_path,bitrate=abr)
                    elif is_target_mode and target_mb:
                        stm=min(1900.0,float(target_mb)); await safe_edit_text(status,f" <b>{to_smallcaps('encoding video to target size')}</b> (<code>{stm} MB • {f'{scale_h}p' if scale_h>0 else 'Auto Smart'}</code>)")
                        success=await compress_to_target_size(input_path,output_path,stm,tg_dur,scale_h,status,task_id,eff if a==0 else "hyper",audio_bitrate,respect_custom_height)
                    elif preset=="remux" and a==0:
                        await safe_edit_text(status,f" <b>{to_smallcaps('fast remuxing to mp4...')}</b>"); success=await remux_container(input_path,output_path)
                        if not success: success=await compress_media(input_path,output_path,26,"hyper",scale_h,status,tg_dur,task_id)
                    else:
                        max_mb=1880.0 if orig_size>MAX_BOT_FILE_SIZE else None; vc=vcodec if a==0 else "libx264"; pr=eff if a==0 else "hyper"
                        await safe_edit_text(status,f" <b>{to_smallcaps('encoding video with ffmpeg')} ({'H.265' if vc=='libx265' else 'H.264'})...</b>\n• <b>{to_smallcaps('resolution')}</b> : <code>{scale_h if scale_h>0 else 'Auto/Original'}p</code>\n• <b>{to_smallcaps('preset')}</b> : <code>{pr}</code> (CRF <code>{crf}</code>)")
                        success=await compress_media(input_path,output_path,crf,pr,scale_h,status,tg_dur,max_mb,vc,audio_bitrate,task_id,respect_custom_height)
                    if success and ((is_doc and os.path.exists(output_path) and os.path.getsize(output_path)>0) or await validate_media_output(output_path)): break
                    success=False; await task_repo.record_task_error(task_id,f"Encode attempt {a+1}/{max_retries} failed",stage="encoding"); await task_repo.update_task(task_id,{"retry_count":a+1,"status":"retrying"})
                    pass
                except asyncio.CancelledError: raise
                except Exception as e:
                    success=False; await task_repo.record_task_error(task_id,f"Encode exception: {e}",stage="encoding"); await task_repo.update_task(task_id,{"retry_count":a+1,"status":"retrying"})
                    pass
            if not success or not ((is_doc and os.path.exists(output_path) and os.path.getsize(output_path)>0) or await validate_media_output(output_path)):
                await task_repo.update_task(task_id,{"status":"failed","stage":"encoding"}); task_manager.record_metric(failed=1,error="encode failed"); clean_temp_files(input_path,output_path,dl_dir)
                await safe_edit_text(status,f" <b>{to_smallcaps('ffmpeg compression failed!')}</b>{format_watermark()}",reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(f"🔙 {to_smallcaps('back to media')}",callback_data=f"back_to_media_{mid}"),InlineKeyboardButton(f"🏠 {to_smallcaps('home')}",callback_data="nav_home")]]))
                return await task_repo.get_task(task_id)
            comp_size=os.path.getsize(output_path)
            if comp_size>MAX_BOT_FILE_SIZE and not is_audio and os.path.exists(input_path):
                await safe_edit_text(status,f" <b>{to_smallcaps('output exceeded 2gb; auto-fit pass (< 1.85 gb)...')}</b>")
                refit=os.path.join(dl_dir,f"fit_{out_name}"); fit=await compress_to_target_size(input_path,refit,1850.0,tg_dur,min(scale_h if scale_h>0 else 480,720),status,task_id,"hyper")
                if fit and os.path.exists(refit): os.replace(refit,output_path)
            await task_repo.update_task(task_id,{"status":"running","stage":"encoded","progress_pct":80.0}); task_manager.update_stage(task_id,"encoded","running")
        comp_size=os.path.getsize(output_path); diff=orig_size-comp_size
        if diff>=0: saved_pct=round(diff/orig_size*100,1) if orig_size>0 else 0.0; delta=f"-{saved_pct}% {to_smallcaps('saved')}"
        else: inc=round(abs(diff)/orig_size*100,1) if orig_size>0 else 0.0; saved_pct=-inc; delta=f"+{inc}% ({to_smallcaps('input already compressed')})"
        probe_info,thumb_path=await asyncio.gather(asyncio.create_task(get_detailed_mediainfo(output_path)),asyncio.create_task(resolve_thumbnail(client,user_id,dl_dir,output_path,tg_dur)))
        vs=(probe_info or {}).get("video_streams") or []; dur=int((probe_info or {}).get("duration") or tg_dur); w=int(vs[0].get("width") if vs and vs[0].get("width") else 1280); h=int(vs[0].get("height") if vs and vs[0].get("height") else 720)
        if not isinstance(thumb_path,str) or not os.path.exists(thumb_path): thumb_path=None
        base_cap=await extract_and_format_caption(user_id,file_path=output_path,original_caption=original_msg.caption or "",file_id=str(mid),metadata=probe_info)
        footer=f"\n\n <b>{to_smallcaps('ffmpeg compression stats')}</b> :\n• <code>{clean_name}</code>  <code>{out_name}</code>\n• <code>{humanbytes(orig_size)}</code>  <code>{humanbytes(comp_size)}</code> (<code>{delta}</code>)"
        final_cap=base_cap+footer if len(base_cap)+len(footer)<=1024 else base_cap
        task_manager.update_stage(task_id,"uploading","running"); await task_repo.update_task(task_id,{"status":"running","stage":"uploading","progress_pct":85.0})
        up_start=time.time(); await safe_edit_text(status,f" <b>{to_smallcaps('uploading compressed media...')}</b>")
        target_chat=status.chat.id if (status and getattr(status,"chat",None)) else chat_id; sent=None; last_err=None
        from utils import temp as _t
        attach=bool(_t.BOT_CONFIG.get("auto_stream_global",True) and u and u.get("auto_stream",False)); fid=secrets.token_urlsafe(10) if attach else ""; w_url=f"{Config.BASE_URL}/watch/{fid}" if fid else ""; d_url=f"{Config.BASE_URL}/download/{fid}" if fid else ""
        cur_thumb=thumb_path
        for a in range(max_retries):
            try:
                if is_doc: sent=await safe_send_document(client,target_chat,output_path,out_name,final_cap,cur_thumb,True,progress_for_pyrogram,(" uploading compressed file",status,up_start))
                elif is_audio: sent=await execute_with_floodwait(client.send_audio,chat_id=target_chat,audio=output_path,file_name=out_name,caption=final_cap,duration=dur,thumb=cur_thumb,progress=progress_for_pyrogram,progress_args=(" uploading compressed audio",status,up_start))
                else:
                    try: sent=await execute_with_floodwait(client.send_video,chat_id=target_chat,video=output_path,file_name=out_name,caption=final_cap,duration=dur,width=w,height=h,thumb=cur_thumb,supports_streaming=True,progress=progress_for_pyrogram,progress_args=(" uploading compressed video",status,up_start))
                    except FloodWait as fw: await pro_floodwait_sleep(_flood_wait_seconds(fw),f"compress_upload#{a+1}",chat_id=target_chat); continue
                    except Exception: sent=await safe_send_document(client,target_chat,output_path,out_name,final_cap,None,True,progress_for_pyrogram,(" uploading compressed file",status,up_start))
                if sent is not None: break
            except FloodWait as fw: await pro_floodwait_sleep(_flood_wait_seconds(fw),f"compress_upload_outer#{a+1}",chat_id=target_chat); continue
            except asyncio.CancelledError: raise
            except Exception as e:
                cur_thumb=None; last_err=e; await task_repo.record_task_error(task_id,f"Upload attempt {a+1} failed: {e}",stage="uploading"); await task_repo.update_task(task_id,{"retry_count":a+1,"status":"retrying"})
                pass
        if sent is None: await task_repo.update_task(task_id,{"status":"interrupted","stage":"encoded"}); await safe_edit_text(status,f" <b>{to_smallcaps('upload delayed; queued for auto-recovery')}</b> : <code>{last_err}</code>"); return await task_repo.get_task(task_id)
        if sent:
            try:
                if attach and fid:
                    out_media=extract_message_media(sent)[0]
                    await file_repo.save_file(file_id=fid,chat_id=sent.chat.id,message_id=sent.id,file_name=out_name,file_size=getattr(out_media,"file_size",comp_size),mime_type=getattr(out_media,"mime_type","video/mp4"),user_id=user_id,metadata=telegram_media_metadata(out_media,sent),tg_file_id=getattr(out_media,"file_id",None))
                    kb=InlineKeyboardMarkup([[InlineKeyboardButton(f" {to_smallcaps('watch (4 players)')}",url=w_url),InlineKeyboardButton(f"⬇ {to_smallcaps('fast download')}",url=d_url)],[InlineKeyboardButton(f"🎬 {to_smallcaps('stream card')}",callback_data=f"stream_{sent.id}"),InlineKeyboardButton(f"✏️ {to_smallcaps('rename')}",callback_data=f"rename_{sent.id}")]])
                    await sent.edit_reply_markup(reply_markup=kb)
                    bin_chan=Config.BIN_CHANNEL if Config.BIN_CHANNEL!=0 else sent.chat.id
                    if bin_chan!=sent.chat.id:
                        async def _bg_fwd(fid_val,s_msg,b_ch):
                            try:
                                fwd=await safe_forward_message(s_msg,b_ch)
                                if fwd and getattr(fwd,"chat",None): await file_repo.update_file(fid_val,{"chat_id":fwd.chat.id,"message_id":fwd.id})
                            except Exception: pass
                        spawn_mega_task(_bg_fwd(fid,sent,bin_chan),name="mmw-comp-fwd")
                else:
                    btns=[InlineKeyboardButton(f"🎬 {to_smallcaps('generate file stream')}",callback_data=f"stream_{sent.id}")]
                    if comp_size<=MAX_BOT_FILE_SIZE: btns.append(InlineKeyboardButton(f"✏️ {to_smallcaps('rename')}",callback_data=f"rename_{sent.id}"))
                    await sent.edit_reply_markup(reply_markup=InlineKeyboardMarkup([btns]))
            except Exception: pass
        doc=await task_repo.update_task(task_id,{"status":"completed","stage":"completed","progress_pct":100.0,"output_message_id":getattr(sent,"id",0),"output_file_id":fid,"completed_at":float(time.time())})
        task_manager.update_stage(task_id,"completed","completed"); task_manager.record_metric(completed=1,recovered=(1 if is_recovery else 0))
        clean_temp_files(input_path,output_path,thumb_path,dl_dir)
        if status:
            try: await status.delete()
            except Exception: pass
        del_time=u.get("auto_delete_time",0) if u else 0
        if del_time>0 and sent: await schedule_deletion(sent.chat.id,sent.id,del_time)
        return doc
    except asyncio.CancelledError:
        t=task_manager.get_task(task_id)
        if t and t.is_cancelled: await task_repo.update_task(task_id,{"status":"cancelled","stage":"cancelled"}); clean_temp_files(input_path,output_path,dl_dir)
        else: await task_repo.update_task(task_id,{"status":"interrupted"})
        raise
    finally:
        _IN_FLIGHT.pop(key,None); t=task_manager.get_task(task_id); preserve=bool(t and not t.is_cancelled and t.status!="completed"); await task_manager.cleanup_task(task_id,preserve_workspace=preserve)

async def checkpoint_active_tasks_before_shutdown(reason="restart"):
    n=0
    for tid,mt in list(task_manager._tasks.items()):
        if mt.is_cancelled or mt.status in ("completed","cancelled","skipped"): continue
        if mt.process and mt.process.returncode is None:
            try: mt.process.terminate()
            except Exception: pass
        await task_repo.update_task(tid,{"status":"interrupted","stage":mt.stage or "encoding","last_error":f"Interrupted by {reason}; preserved for recovery"}); n+=1
    try:
        from plugins.torrent import checkpoint_torrent_tasks_before_shutdown
        n += await checkpoint_torrent_tasks_before_shutdown(reason)
    except Exception:
        pass
    return n

async def _recover_single_task(bot, doc):
    tid = str(doc.get("task_id", ""))
    ttype = str(doc.get("task_type", "compress")).lower()
    uid = int(doc.get("user_id", 0) or 0)
    chat_id = int(doc.get("chat_id", 0) or uid)
    orig_id = int(doc.get("original_message_id", 0) or 0)
    status_chat = int(doc.get("status_chat_id", 0) or chat_id)
    status_id = int(doc.get("status_message_id", 0) or 0)
    params = dict(doc.get("params") or {})
    if task_manager.get_task(tid):
        return "skipped"
    try:
        from plugins.torrent import _ACTIVE_TORRENT_TASKS
        if tid in _ACTIVE_TORRENT_TASKS:
            return "skipped"
    except Exception:
        pass
    try:
        from plugins.forward import SHIFT_JOBS
        raw_fid = tid[4:] if tid.startswith("fwd_") else tid
        if raw_fid in SHIFT_JOBS and SHIFT_JOBS[raw_fid].phase in ("scanning", "running", "paused"):
            return "skipped"
    except Exception:
        pass
    try:
        from plugins.forward_panel import _FWD_JOBS
        raw_fpid = tid[5:] if tid.startswith("fwdp_") else tid
        if raw_fpid in _FWD_JOBS and _FWD_JOBS[raw_fpid].status == "running":
            return "skipped"
    except Exception:
        pass
    if doc.get("status") == "completed" and (doc.get("output_message_id") or ttype in ("forward", "forward_panel", "torrent", "adderfile")):
        task_manager.record_metric(skipped=1)
        return "skipped"

    if ttype == "forward":
        from plugins.forward import recover_shift_forward_task
        res = await recover_shift_forward_task(bot, doc)
        final = res or await task_repo.get_task(tid) or {}
        if final.get("status") == "completed":
            task_manager.record_metric(completed=1, recovered=1)
            return "completed"
        return "failed"

    if ttype == "forward_panel":
        from plugins.forward_panel import recover_forward_panel_task
        res = await recover_forward_panel_task(bot, doc)
        final = res or await task_repo.get_task(tid) or {}
        if final.get("status") == "completed":
            task_manager.record_metric(completed=1, recovered=1)
            return "completed"
        return "failed"

    if ttype == "torrent":
        from plugins.torrent import recover_torrent_task
        res = await recover_torrent_task(bot, doc)
        final = res or await task_repo.get_task(tid) or {}
        if final.get("status") == "completed":
            task_manager.record_metric(completed=1, recovered=1)
            return "completed"
        return "failed"

    if ttype == "adderfile":
        from plugins.torrent import recover_adderfile_task
        res = await recover_adderfile_task(bot, doc)
        final = res or await task_repo.get_task(tid) or {}
        if final.get("status") == "completed":
            task_manager.record_metric(completed=1, recovered=1)
            return "completed"
        return "failed"

    orig = None
    if bot and getattr(bot, "is_connected", False) and chat_id and orig_id:
        try:
            orig = await bot.get_messages(chat_id, orig_id)
        except Exception:
            pass
    status_msg = None
    if bot and getattr(bot, "is_connected", False) and status_chat and status_id:
        try:
            status_msg = await bot.get_messages(status_chat, status_id)
        except Exception:
            pass
    inp = doc.get("input_path", "")
    out = doc.get("output_path", "")
    has_local = (inp and os.path.exists(inp)) or (out and os.path.exists(out))
    if (not orig or not getattr(orig, "media", None)) and not has_local:
        await task_repo.record_task_error(tid, "Original message and local media unavailable", stage="recovery")
        await task_repo.update_task(tid, {"status": "failed", "retry_count": int(doc.get("max_retries", Config.TASK_MAX_RETRIES))})
        task_manager.record_metric(failed=1, error="source unavailable")
        return "failed"
    if orig is None and has_local:
        class _Local:
            def __init__(self, d):
                self.id = int(d.get("original_message_id", 1) or 1)
                self.chat = type("Chat", (), {"id": int(d.get("chat_id", 0) or uid)})()
                self.caption = d.get("params", {}).get("caption", "")
                mv = str(d.get("mime_type", "video/mp4") or "").lower()
                m = type("M", (), {
                    "file_name": d.get("file_name", "file.mp4"),
                    "file_size": int(d.get("file_size", 0) or 0),
                    "mime_type": d.get("mime_type", "video/mp4"),
                    "duration": int(d.get("params", {}).get("duration", 0) or 0),
                    "width": 1280,
                    "height": 720,
                    "file_id": d.get("tg_file_id"),
                    "thumbs": None,
                })()
                self.video = m if mv.startswith("video/") else None
                self.audio = m if mv.startswith("audio/") else None
                self.document = m if (not self.video and not self.audio) else None
                self.media = True
        orig = _Local(doc)
    if ttype == "rename":
        from plugins.rename import run_rename_workflow
        res = await run_rename_workflow(
            client=bot,
            original_msg=orig,
            reply_msg=status_msg or orig,
            user_id=uid,
            target_id=orig_id,
            new_name=params.get("new_name") or doc.get("file_name", "renamed.mp4"),
            upload_type=params.get("upload_type", "vid"),
            is_edit=bool(status_msg),
            task_id=tid,
            is_recovery=True,
        )
    else:
        res = await perform_compression_job(
            client=bot,
            original_msg=orig,
            status=status_msg,
            user_id=uid,
            scale_h=int(params.get("scale_h", 720)),
            crf=int(params.get("crf", 28)),
            preset=str(params.get("preset", "turbo")),
            is_target_mode=bool(params.get("is_target_mode", False)),
            target_mb=params.get("target_mb"),
            task_id=tid,
            is_recovery=True,
            audio_bitrate=str(params.get("audio_bitrate", "auto")),
            respect_custom_height=bool(params.get("respect_custom_height", False)),
        )
    final = res or await task_repo.get_task(tid) or {}
    return "completed" if final.get("status") == "completed" else "failed"


async def recover_and_complete_pending_tasks(
    bot,
    trigger_source="startup",
    stage_filter=None,
    user_id: Optional[int] = None,
    task_types: Optional[list] = None,
    task_id: Optional[str] = None,
):
    if not getattr(Config, "TASK_RECOVERY_ENABLED", True):
        return await generate_task_execution_report(user_id=user_id, task_types=task_types)
    async with _get_recovery_lock():
        task_manager._recovery_metrics["last_recovery_run_ts"] = float(time.time())
        task_manager._recovery_metrics["status"] = f"recovering ({trigger_source})"
        if task_id:
            one = await task_repo.get_task(str(task_id))
            rec = [one] if one else []
            if user_id is not None:
                rec = [t for t in rec if int(t.get("user_id") or 0) == int(user_id)]
        else:
            rec = await task_repo.get_recoverable_tasks(user_id=user_id, task_types=task_types)
        if stage_filter == "downloading":
            rec = [t for t in rec if str(t.get("stage") or "initialized").lower() in ("initialized", "queued", "downloading", "recovery")]
        elif stage_filter == "processing":
            rec = [t for t in rec if str(t.get("stage") or "").lower() in ("downloaded", "encoding", "renaming", "encoded", "uploading", "forwarding")]
        if not rec:
            task_manager._recovery_metrics["status"] = "completed_all_healthy"
            return await generate_task_execution_report(user_id=user_id, task_types=task_types)
        outcomes = await asyncio.gather(*(_recover_single_task(bot, t) for t in rec), return_exceptions=True)
        for t, out in zip(rec, outcomes):
            if isinstance(out, Exception):
                await task_repo.record_task_error(t.get("task_id", "unknown"), f"Recovery exception: {out}", stage="recovery")
                task_manager.record_metric(failed=1, error=str(out))
        report = await generate_task_execution_report(user_id=user_id, task_types=task_types)
        if LOG_CHANNEL and bot and getattr(bot, "is_connected", False) and rec and user_id is None:
            try:
                await safe_send_message(bot, chat_id=int(LOG_CHANNEL), text=format_task_execution_report_text(report))
            except Exception:
                pass
        return report


async def generate_task_execution_report(user_id: Optional[int] = None, task_types: Optional[list] = None):
    await task_repo.load_journal_into_db()
    if user_id is not None:
        all_t = await task_repo.get_user_tasks(int(user_id), limit=250)
    else:
        all_t = await task_repo.get_all_tasks(limit=500)
    if task_types:
        allowed = {str(x).lower() for x in task_types}
        all_t = [t for t in all_t if str(t.get("task_type") or "compress").lower() in allowed]

    active_states = {
        "queued", "running", "downloading", "downloaded", "encoding",
        "encoded", "uploading", "forwarding", "scanning", "interrupted", "retrying",
    }
    total = len(all_t)
    comp = sum(1 for t in all_t if t.get("status") == "completed")
    recov = sum(1 for t in all_t if t.get("status") == "completed" and t.get("recovered"))
    fail = sum(1 for t in all_t if t.get("status") == "failed" and int(t.get("retry_count", 0)) >= int(t.get("max_retries", Config.TASK_MAX_RETRIES)))
    skip = sum(1 for t in all_t if t.get("status") in ("skipped", "cancelled"))
    pend = sum(
        1 for t in all_t
        if t.get("status") in active_states
        or (t.get("status") == "failed" and int(t.get("retry_count", 0)) < int(t.get("max_retries", Config.TASK_MAX_RETRIES)))
    )
    retries = sum(int(t.get("retry_count", 0)) for t in all_t)
    errs = [f"{t.get('task_id')}: {t.get('last_error')}" for t in all_t if t.get("status") == "failed" and t.get("last_error")]

    by_type = {k: {"total": 0, "pending": 0} for k in ("compress", "rename", "forward", "forward_panel", "torrent", "adderfile")}
    for t in all_t:
        tt = str(t.get("task_type") or "compress").lower()
        if tt not in by_type:
            tt = "compress"
        by_type[tt]["total"] += 1
        if t.get("status") in active_states or (t.get("status") == "failed" and int(t.get("retry_count", 0)) < int(t.get("max_retries", Config.TASK_MAX_RETRIES))):
            by_type[tt]["pending"] += 1

    ok = (pend == 0 and fail == 0)
    status = "ALL_TASKS_COMPLETED_SUCCESSFULLY" if ok else ("PROCESSING_ACTIVE_TASKS" if pend > 0 else "COMPLETED_WITH_ERRORS")

    if user_id is None:
        mem = task_manager.get_recovery_report()
        task_manager._recovery_metrics["status"] = status
        unique_users = len({int(t.get("user_id") or 0) for t in all_t if int(t.get("user_id") or 0) > 0})
        return {
            "scope": "global_admin",
            "scope_label": "GLOBAL ADMIN HUB (ALL USERS)",
            "target_user_id": None,
            "target_user_name": "",
            "unique_users": unique_users,
            "by_type": by_type,
            "total_tasks_detected": max(total, int(mem.get("total_detected", 0))),
            "completed_tasks": max(comp, int(mem.get("completed_tasks", 0))),
            "recovered_tasks": max(recov, int(mem.get("recovered_tasks", 0))),
            "failed_tasks": fail,
            "skipped_tasks": max(skip, int(mem.get("skipped_tasks", 0))),
            "in_progress_tasks": pend,
            "retry_counts": max(retries, int(mem.get("total_retries", 0))),
            "processing_status": status,
            "remaining_errors": errs[:15],
            "all_tasks_completed": ok,
            "timestamp": float(time.time()),
        }

    owner_name = await _resolve_user_label(int(user_id))
    return {
        "scope": "personal",
        "scope_label": f"{owner_name} ({int(user_id)})",
        "target_user_id": int(user_id),
        "target_user_name": owner_name,
        "unique_users": 1,
        "by_type": by_type,
        "total_tasks_detected": total,
        "completed_tasks": comp,
        "recovered_tasks": recov,
        "failed_tasks": fail,
        "skipped_tasks": skip,
        "in_progress_tasks": pend,
        "retry_counts": retries,
        "processing_status": status,
        "remaining_errors": errs[:10],
        "all_tasks_completed": ok,
        "timestamp": float(time.time()),
    }


def format_task_execution_report_text(report):
    errs = report.get("remaining_errors") or []
    err_str = "\n".join(f"  • <code>{html.escape(str(e)[:120])}</code>" for e in errs[:5]) if errs else "  • <code>None (0 errors)</code>"
    confirm = (
        f"✅ <b>{to_smallcaps('all tasks in this scope are healthy!')}</b>"
        if report.get("all_tasks_completed")
        else f"⏳ <b>{to_smallcaps('pending / recoverable tasks')}: <code>{report.get('in_progress_tasks', 0)}</code></b>"
    )
    scope_lbl = html.escape(str(report.get("scope_label") or "PERSONAL SCOPE"))
    is_global = report.get("scope") == "global_admin"
    header_icon = "👑" if is_global else "👤"
    bt = report.get("by_type") or {}
    c_b = bt.get("compress") or {"total": 0, "pending": 0}
    r_b = bt.get("rename") or {"total": 0, "pending": 0}
    f_b = bt.get("forward") or {"total": 0, "pending": 0}
    fp_b = bt.get("forward_panel") or {"total": 0, "pending": 0}
    t_b = bt.get("torrent") or {"total": 0, "pending": 0}
    a_b = bt.get("adderfile") or {"total": 0, "pending": 0}
    tor_pend = int(t_b.get("pending", 0)) + int(a_b.get("pending", 0))
    tor_tot = int(t_b.get("total", 0)) + int(a_b.get("total", 0))
    users_line = f"• 👥 <b>{to_smallcaps('active task users')}</b> : <code>{report.get('unique_users', 0)}</code>\n" if is_global else ""
    return (
        f"{header_icon} <b>{to_smallcaps('persistent task recovery & execution hub')}</b>\n"
        f"• 🎯 <b>{to_smallcaps('scope')}</b> : <code>{scope_lbl}</code>\n"
        f"{users_line}\n"
        f"📊 <b>{to_smallcaps('task breakdown')}</b>\n"
        f"• 🧲 <b>{to_smallcaps('torrent extraction')}</b> : <code>{tor_pend}</code> ⏳ / <code>{tor_tot}</code>\n"
        f"• 🗜 <b>{to_smallcaps('compress')}</b> : <code>{c_b['pending']}</code> ⏳ / <code>{c_b['total']}</code>\n"
        f"• ✏️ <b>{to_smallcaps('rename')}</b> : <code>{r_b['pending']}</code> ⏳ / <code>{r_b['total']}</code>\n"
        f"• ⏩ <b>{to_smallcaps('forward')}</b> : <code>{f_b['pending']}</code> ⏳ / <code>{f_b['total']}</code>\n"
        f"• 🚀 <b>{to_smallcaps('forward panel')}</b> : <code>{fp_b['pending']}</code> ⏳ / <code>{fp_b['total']}</code>\n\n"
        f"📈 <b>{to_smallcaps('summary')}</b>\n"
        f"• 📦 <b>{to_smallcaps('total')}</b> : <code>{report.get('total_tasks_detected', 0)}</code> │ ✅ <b>{to_smallcaps('done')}</b> : <code>{report.get('completed_tasks', 0)}</code>\n"
        f"• ♻️ <b>{to_smallcaps('recovered')}</b> : <code>{report.get('recovered_tasks', 0)}</code> │ ❌ <b>{to_smallcaps('failed')}</b> : <code>{report.get('failed_tasks', 0)}</code>\n"
        f"• ⏭ <b>{to_smallcaps('skipped')}</b> : <code>{report.get('skipped_tasks', 0)}</code> │ 🔁 <b>{to_smallcaps('retries')}</b> : <code>{report.get('retry_counts', 0)}</code>\n\n"
        f"⚠️ <b>{to_smallcaps('remaining errors')}</b> :\n{err_str}\n\n"
        f"{confirm}{format_watermark()}"
    )


async def run_task_recovery_watchdog(bot, interval=None):
    eff=max(5,int(interval or getattr(Config,"TASK_WATCHDOG_INTERVAL",15))); _wd_ev=asyncio.Event()
    try: await recover_and_complete_pending_tasks(bot,trigger_source="startup_recovery")
    except asyncio.CancelledError: raise
    except Exception: pass
    while True:
        try:
            try:
                await asyncio.wait_for(_wd_ev.wait(), timeout=eff)
                break
            except asyncio.TimeoutError:
                pass
            rec = await task_repo.get_recoverable_tasks(sync_journal=False)
            live_tor = set()
            live_fwd = set()
            live_fwdp = set()
            try:
                from plugins.torrent import _ACTIVE_TORRENT_TASKS
                live_tor = set(_ACTIVE_TORRENT_TASKS.keys())
            except Exception:
                pass
            try:
                from plugins.forward import SHIFT_JOBS
                live_fwd = {f"fwd_{k}" for k, v in SHIFT_JOBS.items() if v.phase in ("scanning", "running", "paused")} | set(SHIFT_JOBS.keys())
            except Exception:
                pass
            try:
                from plugins.forward_panel import _FWD_JOBS
                live_fwdp = {f"fwdp_{k}" for k, v in _FWD_JOBS.items() if v.status == "running"} | set(_FWD_JOBS.keys())
            except Exception:
                pass
            need_rec = [
                t for t in rec
                if str(t.get("task_id", "")) not in live_tor
                and str(t.get("task_id", "")) not in live_fwd
                and str(t.get("task_id", "")) not in live_fwdp
                and not task_manager.get_task(str(t.get("task_id", "")))
            ]
            if need_rec:
                await recover_and_complete_pending_tasks(bot, trigger_source="watchdog")
        except asyncio.CancelledError: raise
        except Exception: pass

def _safe_cleanup_task_workdir(work_dir):
    if not work_dir: return
    try:
        base=os.path.abspath(Config.DOWNLOAD_DIR); target=os.path.abspath(str(work_dir))
        if target!=base and target.startswith(base+os.sep) and os.path.exists(target): clean_temp_files(target)
    except Exception: pass

async def _delete_single_task_safely(task_id):
    doc = await task_repo.get_task(task_id)
    if not doc:
        return False, "Task ID not found."
    await task_manager.cancel_task(task_id)
    try:
        from plugins.torrent import stop_user_torrent_tasks
        await stop_user_torrent_tasks(int(doc.get("user_id") or 0), task_id=str(task_id))
    except Exception:
        pass
    await task_repo.delete_task(task_id)
    _safe_cleanup_task_workdir(doc.get("work_dir"))
    return True, f"Task {task_id} deleted and workspace cleaned."

async def _render_tasks_list_view(user_id):
    is_admin = _is_bot_admin(user_id)
    tasks = await (task_repo.get_all_tasks(limit=12) if is_admin else task_repo.get_user_tasks(user_id, limit=12))
    scope = "GLOBAL ADMIN VIEW" if is_admin else "YOUR PERSONAL TASKS"
    if not tasks:
        btns = [[
            InlineKeyboardButton(f"♻️ {to_smallcaps('recovery hub')}", callback_data="task_rec#report"),
            InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home"),
        ]]
        if is_admin:
            btns.insert(0, [InlineKeyboardButton(f"👥 {to_smallcaps('select user (id/name)')}", callback_data="task_rec#users#0")])
        return f"📋 <b>{to_smallcaps('persistent task manager')}</b> (<code>{scope}</code>)\n\nℹ <b>{to_smallcaps('no persistent tasks found.')}</b>{format_watermark()}", InlineKeyboardMarkup(btns)

    lines = [
        f"📋 <b>{to_smallcaps('persistent task manager')}</b> (<code>{scope}</code>)\n",
        f"• <b>{to_smallcaps('showing')}</b> : <code>{len(tasks)}</code> {to_smallcaps('recent task(s)')}\n",
    ]
    buttons = []
    for t in tasks[:8]:
        tid = str(t.get("task_id", ""))
        ttype = str(t.get("task_type", "compress")).lower()
        icon, tlabel = _TASK_TYPE_META.get(ttype, ("📦", ttype))
        st = str(t.get("status", "unknown")).upper()
        fname = html.escape(str(t.get("file_name", "Media"))[:28])
        owner_tag = f" │ 👤<code>{int(t.get('user_id') or 0)}</code>" if is_admin else ""
        lines.append(f"• {icon} <code>{tid[:14]}</code> │ <b>{st}</b>{owner_tag} │ <code>{fname}</code>")
        buttons.append([
            InlineKeyboardButton(f"♻️ {icon} {to_smallcaps(tlabel)} {tid[:10]}", callback_data=f"task_rec#one#{tid}"),
            InlineKeyboardButton(f"🗑️ {to_smallcaps('del')}", callback_data=f"task_del#{tid}"),
        ])
    lines.append(f"\n💡 {to_smallcaps('commands')}: <code>/delete_task &lt;id&gt;</code> • <code>/clear_tasks</code> • <code>/recover</code>{format_watermark()}")
    clear = [InlineKeyboardButton(f"🧹 {to_smallcaps('clear finished')}", callback_data="task_clear#mine")]
    if is_admin:
        clear.append(InlineKeyboardButton(f"🧹 {to_smallcaps('clear all global')}", callback_data="task_clear#global"))
    buttons.append(clear)
    if is_admin:
        buttons.append([
            InlineKeyboardButton(f"👥 {to_smallcaps('select user')}", callback_data="task_rec#users#0"),
            InlineKeyboardButton(f"🔎 {to_smallcaps('search user')}", callback_data="task_rec#search_user"),
        ])
    buttons.append([
        InlineKeyboardButton(f"♻️ {to_smallcaps('recovery hub')}", callback_data="task_rec#report"),
        InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home"),
        InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data="close_data"),
    ])
    return "\n".join(lines), InlineKeyboardMarkup(buttons)


@Client.on_message(filters.command(["tasks"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def list_tasks_command(client, message):
    if not message.from_user:
        return
    text, kb = await _render_tasks_list_view(message.from_user.id)
    await safe_reply_text(message, text, reply_markup=kb)


@Client.on_message(filters.command(["delete_task"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def delete_task_command(client, message):
    if not message.from_user:
        return
    uid = message.from_user.id
    if len(message.command) < 2:
        return await safe_reply_text(message, f" <b>{to_smallcaps('usage')}</b> : <code>/delete_task &lt;task_id&gt;</code>{format_watermark()}")
    tid = message.command[1].strip()
    doc = await task_repo.get_task(tid)
    if not doc:
        return await safe_reply_text(message, f" <b>{to_smallcaps('task not found')}</b> : <code>{tid}</code>{format_watermark()}")
    if int(doc.get("user_id") or 0) != uid and not _is_bot_admin(uid):
        return await safe_reply_text(message, f" <b>{to_smallcaps('you are not authorized to delete this task!')}</b>{format_watermark()}")
    ok, msg = await _delete_single_task_safely(tid)
    await safe_reply_text(message, f"{'✅' if ok else '❌'} <b>{to_smallcaps(msg)}</b>{format_watermark()}")


@Client.on_message(filters.command(["clear_tasks"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def clear_tasks_command(client, message):
    if not message.from_user:
        return
    uid = message.from_user.id
    is_admin = _is_bot_admin(uid)
    arg = message.command[1].strip().lower() if len(message.command) > 1 else "finished"
    statuses = None if arg == "all" else (["failed", "cancelled"] if arg == "failed" else (["completed"] if arg == "completed" else ["completed", "failed", "cancelled", "skipped"]))
    target = None if (is_admin and arg == "all") else uid
    deleted = await task_repo.clear_tasks(user_id=target, statuses=statuses)
    for d in deleted:
        if d.get("task_id"):
            await task_manager.cancel_task(str(d["task_id"]))
        _safe_cleanup_task_workdir(d.get("work_dir"))
    await safe_reply_text(message, f"🧹 <b>{to_smallcaps('task cleanup completed')}</b>\n\n• <b>{to_smallcaps('removed records')}</b> : <code>{len(deleted)}</code>\n• <b>{to_smallcaps('scope')}</b> : <code>{'Global' if target is None else 'Personal'} ({arg})</code>{format_watermark()}")


@Client.on_callback_query(filters.regex(r"^task_(del|clear)#(.+)$"))
async def task_management_callback(client, query):
    uid = query.from_user.id if query.from_user else 0
    is_admin = _is_bot_admin(uid)
    action = query.matches[0].group(1)
    payload = query.matches[0].group(2)
    if action == "del":
        doc = await task_repo.get_task(payload)
        if not doc:
            return await query.answer(to_smallcaps("task already removed!"), show_alert=True)
        if int(doc.get("user_id") or 0) != uid and not is_admin:
            return await query.answer(to_smallcaps("unauthorized!"), show_alert=True)
        await _delete_single_task_safely(payload)
        await query.answer(to_smallcaps("task deleted!"), show_alert=True)
    else:
        if payload == "global":
            if not is_admin:
                return await query.answer(to_smallcaps("admins only!"), show_alert=True)
            deleted = await task_repo.clear_tasks(user_id=None, statuses=["completed", "failed", "cancelled", "skipped"])
        else:
            deleted = await task_repo.clear_tasks(user_id=uid, statuses=["completed", "failed", "cancelled", "skipped"])
        for d in deleted:
            _safe_cleanup_task_workdir(d.get("work_dir"))
        await query.answer(to_smallcaps(f"cleared {len(deleted)} task(s)!"), show_alert=True)
    text, kb = await _render_tasks_list_view(uid)
    await safe_edit_text(query.message, text, reply_markup=kb)
