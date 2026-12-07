import html
import secrets
from urllib.parse import quote
from pyrogram import Client, filters, enums
from pyrogram.types import (
    Message,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    CallbackQuery,
)
from config import Config
from info import COMMAND_PREFIXES
from plugins.core_db import file_repo, user_repo
from plugins.core_utils import (
    cache,
    to_smallcaps,
    format_watermark,
    format_watermark_html,
    humanbytes,
    time_formatter,
    logger,
    safe_forward_message,
    safe_edit_text,
    safe_reply_text,
    execute_with_floodwait,
    make_link_preview_options,
)
from plugins.media_types import is_code_file, extract_message_media
from plugins.core_services import telegram_media_metadata


_EXT_MIME_MAP = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mkv": "video/x-matroska",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".avi": "video/x-msvideo",
    ".ts": "video/mp2t",
    ".flv": "video/x-flv",
    ".3gp": "video/3gpp",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".flac": "audio/flac",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".opus": "audio/ogg",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".pdf": "application/pdf",
}


def _build_stream_urls(file_id: str, is_code: bool = False) -> dict:
    base = str(getattr(Config, "BASE_URL", "") or "").strip().rstrip("/")
    if base and not base.startswith(("http://", "https://")):
        base = f"https://{base}"
    if not base:
        base = f"http://127.0.0.1:{getattr(Config, 'PORT', 8080)}"
    fid = quote(str(file_id or "").strip(), safe="")
    return {
        "watch_url": f"{base}/watch/{fid}",
        "stream_url": f"{base}/stream/{fid}",
        "dl_hub_url": f"{base}/dl/{fid}",
        "download_url": f"{base}/dl/{fid}?raw=1",
        "code_url": f"{base}/code/{fid}" if is_code else "",
    }


def _resolve_tg_mime_fallback(file_name: str, mime_type: str) -> str:
    if mime_type and mime_type != "application/octet-stream":
        return mime_type
    lower = str(file_name or "").strip().lower()
    for ext, mapped in _EXT_MIME_MAP.items():
        if lower.endswith(ext):
            return mapped
    return mime_type or "application/octet-stream"


async def get_cached_user_autostream(user_id: int):
    return await cache.get(f"autostream_state_{user_id}")


async def set_cached_user_autostream(user_id: int, state: bool):
    await cache.set(f"autostream_state_{user_id}", bool(state), ttl=120)


async def get_cached_stream_file_id(chat_id: int, message_id: int):
    return await cache.get(f"media_fid_{chat_id}_{message_id}")


async def set_cached_stream_file_id(chat_id: int, message_id: int, file_id: str):
    await cache.set(f"media_fid_{chat_id}_{message_id}", str(file_id), ttl=600)


async def invalidate_stream_bot_cache(file_id: str):
    for key in (f"file_doc_{file_id}", f"meta_view_{file_id}", f"api_info_{file_id}", f"tg_msg_{file_id}"):
        await cache.delete(key)
    cache.auto_clear_after_response_sync(preserve_workflows=True)


@Client.on_message(filters.command(["autostream", "auto_stream"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def toggle_autostream_cmd(client: Client, message: Message):
    if not message.from_user:
        return
    uid = message.from_user.id
    u = await user_repo.get_or_create(uid, message.from_user.first_name, message.from_user.username)
    current = await get_cached_user_autostream(uid)
    if current is None:
        current = bool(u.get("auto_stream", False))
    new_state = not bool(current)
    if len(message.command) > 1:
        arg = message.command[1].strip().lower()
        new_state = arg in ("on", "true", "1", "yes", "enable")
    await user_repo.update_user(uid, {"auto_stream": new_state})
    await set_cached_user_autostream(uid, new_state)
    badge = "✅ ᴇɴᴀʙʟᴇᴅ" if new_state else "❌ ᴅɪꜱᴀʙʟᴇᴅ"
    logger.info(" /autostream ᴛᴏɢɢʟᴇᴅ › ᴜꜱᴇʀ=%s ꜱᴛᴀᴛᴇ=%s", uid, new_state)
    await safe_reply_text(
        message,
        f"🎬 <b>{to_smallcaps('auto-stream & 8 players mode')}</b>\n\n"
        f"<blockquote>• ⚡ <b>{to_smallcaps('status')}</b> : <code>{badge}</code>\n"
        f"• 🎥 <b>{to_smallcaps('players')}</b> : <code>Movi • PLAYit • MX • VLC • nPlayer • KM • Pot • S Player</code></blockquote>\n\n"
        f"<i>{to_smallcaps('when enabled, every file you send or rename automatically gets instant HTTP 206 byte-range stream & 8 external player links + Movi Player!')}</i>"
        f"{format_watermark_html()}",
        parse_mode=enums.ParseMode.HTML,
        link_preview_options=make_link_preview_options(True),
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton(f"🎬 {to_smallcaps('disable auto-stream')}" if new_state else f"🎬 {to_smallcaps('enable auto-stream')}", callback_data="autostream_toggle_cb")],
            [
                InlineKeyboardButton(f"⚙️ {to_smallcaps('settings')}", callback_data="nav_settings"),
                InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home"),
            ],
        ]),
    )
    cache.auto_clear_after_response_sync(preserve_workflows=True)


@Client.on_callback_query(filters.regex(r"^autostream_toggle_cb$"))
async def autostream_toggle_callback(client: Client, query: CallbackQuery):
    if not query.from_user:
        return await query.answer(to_smallcaps("user not found!"), show_alert=True)
    uid = query.from_user.id
    u = await user_repo.get_or_create(uid, query.from_user.first_name, query.from_user.username)
    new_state = not bool(u.get("auto_stream", False))
    await user_repo.update_user(uid, {"auto_stream": new_state})
    await set_cached_user_autostream(uid, new_state)
    badge = "✅ ᴇɴᴀʙʟᴇᴅ" if new_state else "❌ ᴅɪꜱᴀʙʟᴇᴅ"
    tbtn = f"🎬 {to_smallcaps('disable auto-stream')}" if new_state else f"🎬 {to_smallcaps('enable auto-stream')}"
    await query.answer(to_smallcaps(f"auto-stream {'enabled' if new_state else 'disabled'}!"))
    await safe_edit_text(
        query.message,
        f"🎬 <b>{to_smallcaps('auto-stream & 8 players mode')}</b>\n\n"
        f"<blockquote>• ⚡ <b>{to_smallcaps('status')}</b> : <code>{badge}</code>\n"
        f"• 🎥 <b>{to_smallcaps('players')}</b> : <code>Movi • PLAYit • MX • VLC • nPlayer • KM • Pot • S Player</code></blockquote>\n\n"
        f"<i>{to_smallcaps('when enabled, every file you send or rename automatically gets instant HTTP 206 byte-range stream & 8 external player links + Movi Player!')}</i>"
        f"{format_watermark_html()}",
        parse_mode=enums.ParseMode.HTML,
        link_preview_options=make_link_preview_options(True),
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton(tbtn, callback_data="autostream_toggle_cb")],
            [
                InlineKeyboardButton(f"⚙️ {to_smallcaps('settings')}", callback_data="nav_settings"),
                InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home"),
            ],
        ]),
    )
    cache.auto_clear_after_response_sync(preserve_workflows=True)


@Client.on_message(filters.command(["stream", "filestream", "link"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def stream_command_entry(client: Client, message: Message):
    from plugins.rename import resolve_target_media_message
    user_id = message.from_user.id if message.from_user else message.chat.id
    media_msg = await resolve_target_media_message(client, message, user_id=user_id)
    if not media_msg or not media_msg.media:
        return await safe_reply_text(
            message,
            f"⚠️ <b>{to_smallcaps('please reply to a video, audio, or document to generate an adaptive range stream link.')}</b>\n\n"
            f"<blockquote>• 💡 <b>{to_smallcaps('usage')}</b> : <i>{to_smallcaps('reply to any media with')}</i> <code>/stream</code> <i>{to_smallcaps('or')}</i> <code>/filestream</code></blockquote>"
            f"{format_watermark_html()}",
            parse_mode=enums.ParseMode.HTML,
            link_preview_options=make_link_preview_options(True),
        )
    logger.info(" /stream ɪɴᴠᴏᴋᴇᴅ › ᴜꜱᴇʀ=%s ᴄʜᴀᴛ=%s ᴍꜱɢ=%s", user_id, message.chat.id, media_msg.id)
    await generate_stream_response(client, media_msg, message, is_callback=False)


@Client.on_callback_query(filters.regex(r"^stream_(\d+)$"))
async def stream_callback_entry(client: Client, query: CallbackQuery):
    msg_id = int(query.matches[0].group(1))
    original = await client.get_messages(query.message.chat.id, msg_id)
    if not original or not original.media:
        return await query.answer(to_smallcaps("media not found!"), show_alert=True)
    await query.answer(to_smallcaps("generating stream link..."))
    await generate_stream_response(client, original, query.message, is_callback=True)


async def generate_stream_response(client: Client, media_msg: Message, target_reply: Message, is_callback: bool = False):
    status = await (safe_edit_text if is_callback else safe_reply_text)(
        target_reply,
        f"⚡ <b>{to_smallcaps('generating zero-buffer stream link...')}</b>",
        parse_mode=enums.ParseMode.HTML,
    )

    bin_chan = Config.BIN_CHANNEL if Config.BIN_CHANNEL != 0 else media_msg.chat.id
    log_msg = await safe_forward_message(media_msg, bin_chan) if bin_chan != media_msg.chat.id else media_msg
    if log_msg is None:
        logger.warning(" ꜱᴛʀᴇᴀᴍ ᴀʀᴄʜɪᴠᴇ ꜰᴏʀᴡᴀʀᴅ ꜰᴀɪʟᴇᴅ; ᴜꜱɪɴɢ ᴏʀɪɢɪɴᴀʟ ᴍᴇᴅɪᴀ ᴍᴇꜱꜱᴀɢᴇ")
        log_msg = media_msg

    media, raw_name, file_size, raw_mime, duration_val = extract_message_media(media_msg)
    if media is None:
        err_txt = f"⚠️ <b>{to_smallcaps('media not found or unsupported!')}</b>{format_watermark_html()}"
        if status is not None:
            await safe_edit_text(status, err_txt, parse_mode=enums.ParseMode.HTML, link_preview_options=make_link_preview_options(True))
        else:
            await safe_reply_text(target_reply, err_txt, parse_mode=enums.ParseMode.HTML, link_preview_options=make_link_preview_options(True))
        return

    file_name = raw_name.replace("`", "'")
    mime_type = _resolve_tg_mime_fallback(file_name, raw_mime)
    duration = time_formatter(seconds=duration_val) if duration_val > 0 else "Undetermined"
    tg_file_id = getattr(media, "file_id", None)

    thumb_id = getattr(media.thumbs[0], "file_id", None) if getattr(media, "thumbs", None) else None
    metadata = telegram_media_metadata(media, media_msg)
    metadata["mime_type"] = mime_type

    user_id = media_msg.from_user.id if media_msg.from_user else (target_reply.from_user.id if target_reply.from_user else 0)

    cached_fid = await get_cached_stream_file_id(media_msg.chat.id, media_msg.id)
    existing_doc = None
    if cached_fid:
        cand = await file_repo.get_file(str(cached_fid))
        if cand and not cand.get("is_revoked"):
            existing_doc = cand
    if not existing_doc:
        cand = await file_repo.find_existing_file(log_msg.chat.id, log_msg.id, tg_file_id)
        if cand and not cand.get("is_revoked"):
            existing_doc = cand

    if existing_doc and existing_doc.get("file_id"):
        file_id = str(existing_doc["file_id"])
    else:
        file_id = secrets.token_urlsafe(12)
        await file_repo.save_file(
            file_id=file_id,
            chat_id=log_msg.chat.id,
            message_id=log_msg.id,
            file_name=file_name,
            file_size=file_size,
            mime_type=mime_type,
            user_id=user_id,
            metadata=metadata,
            thumb_id=thumb_id,
            tg_file_id=tg_file_id,
        )
    await set_cached_stream_file_id(media_msg.chat.id, media_msg.id, file_id)

    urls = _build_stream_urls(file_id, is_code=is_code_file(file_name, mime_type))
    watch_url = urls["watch_url"]
    stream_url = urls["stream_url"]
    download_url = urls["download_url"]
    dl_hub_url = urls["dl_hub_url"]
    code_url = urls["code_url"]
    logger.info(" ꜱᴛʀᴇᴀᴍ ʟɪɴᴋ ɢᴇɴᴇʀᴀᴛᴇᴅ (ᴀɴʏ ꜱɪᴢᴇ) › ꜰɪʟᴇ_ɪᴅ=%s ɴᴀᴍᴇ=%s ꜱɪᴢᴇ=%s", file_id, file_name, file_size)

    safe_fname = html.escape(file_name)
    safe_mime = html.escape(mime_type)
    safe_dur = html.escape(str(duration))
    safe_fid = html.escape(file_id)
    safe_watch = html.escape(watch_url, quote=True)
    safe_stream = html.escape(stream_url, quote=True)
    safe_dl_hub = html.escape(dl_hub_url, quote=True)
    safe_download = html.escape(download_url, quote=True)

    text = (
        f"🎬 <b>{to_smallcaps('zero-buffer file stream link')}</b>\n\n"
        f"<blockquote>• 📂 <b>{to_smallcaps('file name')}</b> : <code>{safe_fname}</code>\n"
        f"• 💾 <b>{to_smallcaps('file size')}</b> : <code>{humanbytes(file_size)}</code> <i>({to_smallcaps('any size supported')})</i>\n"
        f"• ⚡ <b>{to_smallcaps('stream mode')}</b> : <code>HTTP 206 Byte-Range</code>\n"
        f"• 🧾 <b>{to_smallcaps('mime type')}</b> : <code>{safe_mime}</code>\n"
        f"• ⏱ <b>{to_smallcaps('duration')}</b> : <code>{safe_dur}</code>\n"
        f"• 🆔 <b>{to_smallcaps('file id')}</b> : <code>{safe_fid}</code></blockquote>\n\n"
        f"<blockquote expandable>🎥 <b>{to_smallcaps('movi player + 8 external players')}</b> :\n"
        f"<code>1.</code> ▶ {to_smallcaps('playit')} · <code>2.</code> {to_smallcaps('mx player')} · <code>3.</code> {to_smallcaps('vlc')} · <code>4.</code> {to_smallcaps('nplayer')}\n"
        f"<code>5.</code> {to_smallcaps('kmplayer')} · <code>6.</code> {to_smallcaps('potplayer')} · <code>7.</code> {to_smallcaps('s player')} · <code>8.</code> {to_smallcaps('mpv / infuse')}</blockquote>\n\n"
        f"🎬 <b>{to_smallcaps('watch url')}</b> : <a href=\"{safe_watch}\">{to_smallcaps('open watch player')}</a>\n"
        f"<code>{html.escape(watch_url)}</code>\n\n"
        f"⚡ <b>{to_smallcaps('stream url')}</b> : <a href=\"{safe_stream}\">{to_smallcaps('open direct stream')}</a>\n"
        f"<code>{html.escape(stream_url)}</code>\n\n"
        f"📥 <b>{to_smallcaps('download (dl) url')}</b> : <a href=\"{safe_dl_hub}\">{to_smallcaps('open download hub')}</a> · <a href=\"{safe_download}\">{to_smallcaps('direct file')}</a>\n"
        f"<code>{html.escape(dl_hub_url)}</code>"
        f"{format_watermark_html()}"
    )

    buttons = [
        [
            InlineKeyboardButton(f"🎬 {to_smallcaps('watch & 8 players')}", url=watch_url),
            InlineKeyboardButton(f"⚡ {to_smallcaps('direct stream')}", url=stream_url),
        ],
        [
            InlineKeyboardButton(f"⬇ {to_smallcaps('fast download')}", url=download_url),
            InlineKeyboardButton(f"📥 {to_smallcaps('download hub')}", url=dl_hub_url),
        ],
        [
            InlineKeyboardButton(f"📦 {to_smallcaps('get file')}", callback_data=f"getfile_{file_id}"),
            InlineKeyboardButton(f"🗑️ {to_smallcaps('revoke link')}", callback_data=f"revoke_{file_id}"),
        ],
        [
            InlineKeyboardButton(f"🔙 {to_smallcaps('back to media')}", callback_data=f"back_to_media_{media_msg.id}"),
            InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home"),
            InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data="close_data"),
        ],
    ]

    if code_url:
        buttons.insert(2, [InlineKeyboardButton(f"💻 {to_smallcaps('live code viewer')}", url=code_url)])

    if status is not None:
        await safe_edit_text(
            status,
            text,
            reply_markup=InlineKeyboardMarkup(buttons),
            parse_mode=enums.ParseMode.HTML,
            link_preview_options=make_link_preview_options(True),
        )
    else:
        await safe_reply_text(
            target_reply,
            text,
            reply_markup=InlineKeyboardMarkup(buttons),
            parse_mode=enums.ParseMode.HTML,
            link_preview_options=make_link_preview_options(True),
        )
    cache.auto_clear_after_response_sync(preserve_workflows=True)


@Client.on_message(filters.private & filters.command(["getfile", "file"], prefixes=COMMAND_PREFIXES))
async def get_file_command_handler(client: Client, message: Message):
    if len(message.command) < 2:
        return await safe_reply_text(
            message,
            f"📦 <b>{to_smallcaps('usage')}</b> : <code>/getfile [file_id]</code>\n\n"
            f"<blockquote>• <i>{to_smallcaps('retrieves and sends the original media file directly to you.')}</i></blockquote>"
            f"{format_watermark_html()}",
            parse_mode=enums.ParseMode.HTML,
            link_preview_options=make_link_preview_options(True),
        )
    file_id = message.command[1].strip()
    await send_streamed_file_to_user(client, message.chat.id, file_id, message)


@Client.on_callback_query(filters.regex(r"^getfile_([a-zA-Z0-9_-]+)$"))
async def get_file_callback_entry(client: Client, query: CallbackQuery):
    file_id = query.matches[0].group(1)
    await query.answer(to_smallcaps("sending file to you..."))
    await send_streamed_file_to_user(client, query.message.chat.id, file_id, query.message)


async def send_streamed_file_to_user(client: Client, chat_id: int, file_id: str, reply_target: Message):
    file_doc = await cache.get(f"file_doc_{file_id}")
    if not file_doc:
        file_doc = await file_repo.get_file(file_id)
    if not file_doc or file_doc.get("is_revoked"):
        return await safe_reply_text(
            reply_target,
            f"⚠️ <b>{to_smallcaps('file not found or stream link has been revoked!')}</b>\n\n"
            f"<i>{to_smallcaps('this stream link may have expired or been deleted.')}</i>"
            f"{format_watermark_html()}",
            parse_mode=enums.ParseMode.HTML,
            link_preview_options=make_link_preview_options(True),
        )

    try:
        msg = await execute_with_floodwait(client.get_messages, file_doc["chat_id"], file_doc["message_id"])
        if msg and msg.media:
            await execute_with_floodwait(msg.copy, chat_id=chat_id)
        else:
            await safe_reply_text(
                reply_target,
                f"⚠️ <b>{to_smallcaps('original media no longer exists in storage channel!')}</b>{format_watermark_html()}",
                parse_mode=enums.ParseMode.HTML,
                link_preview_options=make_link_preview_options(True),
            )
    except Exception as e:
        logger.error(f"Error copying media file for file_id {file_id}: {e}", exc_info=True)
        await safe_reply_text(
            reply_target,
            f"❌ <b>{to_smallcaps('failed to send file')}</b> : <code>{html.escape(str(e))}</code>{format_watermark_html()}",
            parse_mode=enums.ParseMode.HTML,
            link_preview_options=make_link_preview_options(True),
        )
    finally:
        cache.auto_clear_after_response_sync(preserve_workflows=True)


async def revoke_stream_by_id(message: Message, file_id: str) -> bool:
    file_doc = await file_repo.get_file(file_id, include_revoked=True)
    if not file_doc:
        return False

    user_id = message.from_user.id if message.from_user else 0
    if file_doc.get("user_id") and file_doc["user_id"] != user_id and user_id not in Config.ADMINS:
        await safe_reply_text(
            message,
            f"🚫 <b>{to_smallcaps('you are not authorized to revoke this stream link!')}</b>{format_watermark_html()}",
            parse_mode=enums.ParseMode.HTML,
            link_preview_options=make_link_preview_options(True),
        )
        return True

    await file_repo.revoke_file(file_id)
    await invalidate_stream_bot_cache(file_id)
    logger.info(" ꜱᴛʀᴇᴀᴍ ʟɪɴᴋ ʀᴇᴠᴏᴋᴇᴅ › ꜰɪʟᴇ_ɪᴅ=%s ʙʏ=%s", file_id, user_id)
    await safe_reply_text(
        message,
        f"🗑️ <b>{to_smallcaps('stream link revoked')}</b>\n\n"
        f"<blockquote>• 📂 <b>{to_smallcaps('file name')}</b> : <code>{html.escape(str(file_doc.get('file_name', 'Media')))}</code>\n"
        f"• 🆔 <b>{to_smallcaps('file id')}</b> : <code>{html.escape(file_id)}</code></blockquote>\n\n"
        f"<i>{to_smallcaps('this stream link has been permanently revoked & disabled.')}</i>"
        f"{format_watermark_html()}",
        parse_mode=enums.ParseMode.HTML,
        link_preview_options=make_link_preview_options(True),
    )
    return True


@Client.on_message(filters.private & filters.command(["delfile", "revokestream"], prefixes=COMMAND_PREFIXES))
async def revoke_stream_command_handler(client: Client, message: Message):
    if len(message.command) < 2:
        return await safe_reply_text(
            message,
            f"🗑️ <b>{to_smallcaps('usage')}</b> : <code>/revokestream [file_id]</code>\n\n"
            f"<blockquote>• <i>{to_smallcaps('permanently disables the streaming link for this file.')}</i></blockquote>"
            f"{format_watermark_html()}",
            parse_mode=enums.ParseMode.HTML,
            link_preview_options=make_link_preview_options(True),
        )
    file_id = message.command[1].strip()
    found = await revoke_stream_by_id(message, file_id)
    if not found:
        await safe_reply_text(
            message,
            f"⚠️ <b>{to_smallcaps('file id not found!')}</b>{format_watermark_html()}",
            parse_mode=enums.ParseMode.HTML,
            link_preview_options=make_link_preview_options(True),
        )


@Client.on_callback_query(filters.regex(r"^revoke_([a-zA-Z0-9_-]+)$"))
async def revoke_callback_entry(client: Client, query: CallbackQuery):
    if not query.from_user:
        return await query.answer(to_smallcaps("user not found!"), show_alert=True)
    file_id = query.matches[0].group(1)
    file_doc = await file_repo.get_file(file_id, include_revoked=True)
    if not file_doc:
        return await query.answer(to_smallcaps("file not found!"), show_alert=True)

    user_id = query.from_user.id
    if file_doc.get("user_id") and file_doc["user_id"] != user_id and user_id not in Config.ADMINS:
        return await query.answer(to_smallcaps("you are not authorized to revoke this link!"), show_alert=True)

    await file_repo.revoke_file(file_id)
    await invalidate_stream_bot_cache(file_id)
    await query.answer(to_smallcaps("stream link revoked!"), show_alert=True)

    await safe_edit_text(
        query.message,
        f"🗑️ <b>{to_smallcaps('stream link revoked')}</b>\n\n"
        f"<blockquote>• 📂 <b>{to_smallcaps('file name')}</b> : <code>{html.escape(str(file_doc.get('file_name', 'Media')))}</code>\n"
        f"• 🆔 <b>{to_smallcaps('file id')}</b> : <code>{html.escape(file_id)}</code></blockquote>\n\n"
        f"<i>{to_smallcaps('this stream link has been permanently revoked & disabled.')}</i>"
        f"{format_watermark_html()}",
        parse_mode=enums.ParseMode.HTML,
        link_preview_options=make_link_preview_options(True),
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home"),
            InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data="close_data"),
        ]]),
    )
