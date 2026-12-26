from info import COMMAND_PREFIXES
from pyrogram import Client, filters
from pyrogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from plugins.core_db import task_repo
from plugins.core_utils import cache, task_manager, to_smallcaps, format_watermark
from plugins.session import cleanup_sess_client
from plugins.torrent import stop_user_torrent_tasks
from utils import safe_edit_message

_ACTIVE_PENDING_STATUSES = [
    "queued", "running", "downloading", "downloaded", "encoding",
    "encoded", "uploading", "forwarding", "scanning", "interrupted", "retrying",
]


@Client.on_message(filters.private & filters.command("cancel", prefixes=COMMAND_PREFIXES))
async def cancel_command_handler(client: Client, message: Message):
    user_id = message.from_user.id if message.from_user else 0
    for key_prefix in (
        "waiting_rename_",
        "waiting_addaudio_",
        "waiting_addsub_",
        "waiting_trim_",
        "waiting_custom_comp_",
    ):
        await cache.delete(f"{key_prefix}{user_id}")
    try:
        store = getattr(cache, "_store", None)
        if isinstance(store, dict):
            suffix = f"_{user_id}"
            for k in [k for k in list(store.keys()) if isinstance(k, str) and k.startswith("waiting_") and k.endswith(suffix)]:
                await cache.delete(k)
    except Exception:
        pass
    try:
        from plugins.compressor import _ADMIN_REC_SEARCH_STATE
        _ADMIN_REC_SEARCH_STATE.pop(user_id, None)
    except Exception:
        pass
    await cleanup_sess_client(user_id)

    media_stopped = await task_manager.cancel_user_tasks(user_id)
    tor_stopped = await stop_user_torrent_tasks(user_id)

    fwd_stopped = 0
    try:
        from plugins.forward import SHIFT_JOBS, USER_ACTIVE_SHIFT
        for jid, job in list(SHIFT_JOBS.items()):
            if int(getattr(job, "owner_id", 0) or 0) == int(user_id):
                job.stop_event.set()
                job.pause_event.set()
                job.phase = "stopped"
                if job.worker_task and not job.worker_task.done():
                    job.worker_task.cancel()
                SHIFT_JOBS.pop(jid, None)
                fwd_stopped += 1
        USER_ACTIVE_SHIFT.pop(user_id, None)
    except Exception:
        pass

    fwdp_stopped = 0
    try:
        from plugins.forward_panel import (
            _FWD_JOBS,
            _ACTIVE_FWD_LOCKS,
            _TARGET_CHAT_LOCKS,
            _UNEQUIFY_JOBS,
            _USER_STATES,
            _LOGIN_SESSIONS,
        )
        for jid, job in list(_FWD_JOBS.items()):
            if int(getattr(job, "user_id", 0) or 0) == int(user_id):
                job.cancel_event.set()
                job.status = "cancelled"
                if job.worker_task and not job.worker_task.done():
                    job.worker_task.cancel()
                _TARGET_CHAT_LOCKS.pop(getattr(job, "target_id", None), None)
                _FWD_JOBS.pop(jid, None)
                fwdp_stopped += 1
        _ACTIVE_FWD_LOCKS.pop(user_id, None)
        uj = _UNEQUIFY_JOBS.pop(user_id, None)
        if uj and uj.get("cancel"):
            uj["cancel"].set()
            fwdp_stopped += 1
        if _USER_STATES.pop(user_id, None) is not None:
            fwdp_stopped += 1
        _LOGIN_SESSIONS.pop(user_id, None)
    except Exception:
        pass

    db_stopped = 0
    try:
        cancelled_docs = await task_repo.clear_tasks(
            user_id=user_id,
            statuses=_ACTIVE_PENDING_STATUSES,
            mark_cancelled=True,
        )
        db_stopped = len(cancelled_docs)
    except Exception:
        pass

    cancelled_tasks = media_stopped + tor_stopped + fwd_stopped + fwdp_stopped + db_stopped

    btn = [[
        InlineKeyboardButton(f"🔙 {to_smallcaps('back to home')}", callback_data="nav_home"),
        InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data="close_data"),
    ]]
    await message.reply_text(
        f"🛑 <b>{to_smallcaps('all operations cancelled')}</b>\n\n"
        f"• 🧲 <b>{to_smallcaps('torrent / join')}</b> : <code>{tor_stopped}</code>\n"
        f"• 🗜 <b>{to_smallcaps('compress / rename')}</b> : <code>{media_stopped}</code>\n"
        f"• ⏩ <b>{to_smallcaps('forward')}</b> : <code>{fwd_stopped}</code> │ 🚀 <b>{to_smallcaps('fwd panel')}</b> : <code>{fwdp_stopped}</code>\n"
        f"• 📋 <b>{to_smallcaps('pending queue cleared')}</b> : <code>{db_stopped}</code>\n"
        f"• ✅ <b>{to_smallcaps('total stopped')}</b> : <code>{cancelled_tasks}</code>\n\n"
        f"💡 {to_smallcaps('all active tasks, forward jobs, and pending prompts are cancelled.')}"
        f"{format_watermark()}",
        reply_markup=InlineKeyboardMarkup(btn),
    )


@Client.on_callback_query(filters.regex(r"^cancel_op$"))
async def cancel_callback_handler(client: Client, query: CallbackQuery):
    user_id = query.from_user.id if query.from_user else 0
    for key_prefix in (
        "waiting_rename_",
        "waiting_addaudio_",
        "waiting_addsub_",
        "waiting_trim_",
        "waiting_custom_comp_",
    ):
        await cache.delete(f"{key_prefix}{user_id}")
    try:
        store = getattr(cache, "_store", None)
        if isinstance(store, dict):
            suffix = f"_{user_id}"
            for k in [k for k in list(store.keys()) if isinstance(k, str) and k.startswith("waiting_") and k.endswith(suffix)]:
                await cache.delete(k)
    except Exception:
        pass
    try:
        from plugins.compressor import _ADMIN_REC_SEARCH_STATE
        _ADMIN_REC_SEARCH_STATE.pop(user_id, None)
    except Exception:
        pass
    await cleanup_sess_client(user_id)

    media_stopped = await task_manager.cancel_user_tasks(user_id)
    tor_stopped = await stop_user_torrent_tasks(user_id)

    fwd_stopped = 0
    try:
        from plugins.forward import SHIFT_JOBS, USER_ACTIVE_SHIFT
        for jid, job in list(SHIFT_JOBS.items()):
            if int(getattr(job, "owner_id", 0) or 0) == int(user_id):
                job.stop_event.set()
                job.pause_event.set()
                job.phase = "stopped"
                if job.worker_task and not job.worker_task.done():
                    job.worker_task.cancel()
                SHIFT_JOBS.pop(jid, None)
                fwd_stopped += 1
        USER_ACTIVE_SHIFT.pop(user_id, None)
    except Exception:
        pass

    fwdp_stopped = 0
    try:
        from plugins.forward_panel import (
            _FWD_JOBS,
            _ACTIVE_FWD_LOCKS,
            _TARGET_CHAT_LOCKS,
            _UNEQUIFY_JOBS,
            _USER_STATES,
            _LOGIN_SESSIONS,
        )
        for jid, job in list(_FWD_JOBS.items()):
            if int(getattr(job, "user_id", 0) or 0) == int(user_id):
                job.cancel_event.set()
                job.status = "cancelled"
                if job.worker_task and not job.worker_task.done():
                    job.worker_task.cancel()
                _TARGET_CHAT_LOCKS.pop(getattr(job, "target_id", None), None)
                _FWD_JOBS.pop(jid, None)
                fwdp_stopped += 1
        _ACTIVE_FWD_LOCKS.pop(user_id, None)
        uj = _UNEQUIFY_JOBS.pop(user_id, None)
        if uj and uj.get("cancel"):
            uj["cancel"].set()
            fwdp_stopped += 1
        if _USER_STATES.pop(user_id, None) is not None:
            fwdp_stopped += 1
        _LOGIN_SESSIONS.pop(user_id, None)
    except Exception:
        pass

    db_stopped = 0
    try:
        cancelled_docs = await task_repo.clear_tasks(
            user_id=user_id,
            statuses=_ACTIVE_PENDING_STATUSES,
            mark_cancelled=True,
        )
        db_stopped = len(cancelled_docs)
    except Exception:
        pass

    total_stopped = media_stopped + tor_stopped + fwd_stopped + fwdp_stopped + db_stopped
    await query.answer(f"🛑 {to_smallcaps(f'cancelled all ({total_stopped} stopped)!')}", show_alert=True)

    btn = [[
        InlineKeyboardButton(f"🔙 {to_smallcaps('back to home')}", callback_data="nav_home"),
        InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data="close_data"),
    ]]
    await safe_edit_message(
        query.message,
        f"🛑 <b>{to_smallcaps('all operations cancelled')}</b>\n\n"
        f"• 🧲 <b>{to_smallcaps('torrent / join')}</b> : <code>{tor_stopped}</code>\n"
        f"• 🗜 <b>{to_smallcaps('compress / rename')}</b> : <code>{media_stopped}</code>\n"
        f"• ⏩ <b>{to_smallcaps('forward')}</b> : <code>{fwd_stopped}</code> │ 🚀 <b>{to_smallcaps('fwd panel')}</b> : <code>{fwdp_stopped}</code>\n"
        f"• 📋 <b>{to_smallcaps('pending queue cleared')}</b> : <code>{db_stopped}</code>\n\n"
        f"💡 {to_smallcaps('all active tasks, forward jobs, and pending prompts are cancelled.')}"
        f"{format_watermark()}",
        reply_markup=InlineKeyboardMarkup(btn),
    )
