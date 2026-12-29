import asyncio
from pyrogram.errors import FloodWait
from plugins.core_utils import pro_floodwait_sleep
from info import COMMAND_PREFIXES
import os
import time
import secrets
from pyrogram import Client, ContinuePropagation, filters
from pyrogram.types import (
    Message,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    CallbackQuery,
    ForceReply
)
from config import Config
from plugins.core_utils import (
    cache,
    to_smallcaps,
    format_watermark,
    humanbytes,
    time_formatter,
    clean_temp_files,
    sanitize_filename,
    progress_for_pyrogram,
    logger,
    safe_edit_text,
    safe_reply_text,
    execute_with_floodwait,
    safe_send_document,
)
from plugins.core_services import (
    get_media_attributes,
    get_detailed_mediainfo,
    extract_all_audio_tracks,
    extract_all_subtitle_tracks,
    add_audio_to_video,
    add_subtitle_to_video,
    trim_video,
    parse_time_range,
    resolve_thumbnail,
    download_media_with_auth_recovery,
    generate_video_screenshots,
    generate_video_sample,
    strip_video_audio,
    remux_container,
    analyze_code_file,
    optimize_code_file,
    compress_file_to_zip,
)
from plugins.media_types import is_code_file, detect_code_language

MAX_BOT_FILE_SIZE = 2000 * 1024 * 1024

@Client.on_message(filters.private & filters.command(["pro"], prefixes=COMMAND_PREFIXES))
async def file_pro_command_entry(client: Client, message: Message):
    from plugins.rename import resolve_target_media_message
    target = await resolve_target_media_message(client, message)
    if not target or not (target.video or target.document or target.audio):
        return await message.reply_text(
            f" <b>{to_smallcaps('please reply to a video, audio or document file!')}</b>\n\n"
            f"• <b>{to_smallcaps('usage')}</b> : {to_smallcaps('reply to any media with')} <code>/pro</code>"
            f"{format_watermark()}"
        )
    await show_file_pro_menu(target, message)

@Client.on_callback_query(filters.regex(r"^pro_menu_(\d+)"))
async def file_pro_menu_callback(client: Client, query: CallbackQuery):
    msg_id = int(query.matches[0].group(1))
    original_msg = await client.get_messages(query.message.chat.id, msg_id)
    if not original_msg or not original_msg.media:
        return await query.answer(to_smallcaps("media no longer exists!"), show_alert=True)
    await query.answer()
    await show_file_pro_menu(original_msg, query.message, is_callback=True)

async def show_file_pro_menu(media_msg: Message, target_msg: Message, is_callback: bool = False):
    msg_id = media_msg.id
    media = media_msg.video or media_msg.document or media_msg.audio
    file_name = getattr(media, "file_name", None) or f"media_{msg_id}"
    file_size_bytes = getattr(media, "file_size", 0)
    file_size = humanbytes(file_size_bytes)
    dur = getattr(media, "duration", 0)
    dur_str = time_formatter(seconds=dur) if dur > 0 else "N/A"

    text = (
        f" <b>{to_smallcaps('file pro media studio')}</b> \n\n"
        f"•  <b>{to_smallcaps('file name')}</b> : <code>{file_name}</code>\n"
        f"•  <b>{to_smallcaps('file size')}</b> : <code>{file_size}</code>\n"
        f"• ⏱ <b>{to_smallcaps('duration')}</b> : <code>{dur_str}</code>\n\n"
        f" <b>{to_smallcaps('choose a file pro advance feature below:')}</b>"
        f"{format_watermark()}"
    )

    buttons = [
        [
            InlineKeyboardButton(f"📊 {to_smallcaps('mediainfo')}", callback_data=f"pro_mediainfo_{msg_id}"),
            InlineKeyboardButton(f"🔹 {to_smallcaps('screenshots')}", callback_data=f"pro_ss_{msg_id}"),
        ],
        [
            InlineKeyboardButton(f"🎵 {to_smallcaps('extract all audio')}", callback_data=f"pro_extaudio_{msg_id}"),
            InlineKeyboardButton(f"💬 {to_smallcaps('extract all subtitle')}", callback_data=f"pro_extsub_{msg_id}")
        ],
        [
            InlineKeyboardButton(f"🎵 {to_smallcaps('add audio')}", callback_data=f"pro_addaudio_ask_{msg_id}"),
            InlineKeyboardButton(f"💬 {to_smallcaps('add subtitle')}", callback_data=f"pro_addsub_ask_{msg_id}")
        ],
        [
            InlineKeyboardButton(f"✂️ {to_smallcaps('trim video')}", callback_data=f"pro_trim_ask_{msg_id}"),
            InlineKeyboardButton(f"🎞️ {to_smallcaps('15s sample')}", callback_data=f"pro_sample_{msg_id}"),
        ],
        [
            InlineKeyboardButton(f"🎵 {to_smallcaps('mute audio')}", callback_data=f"pro_mute_{msg_id}"),
            InlineKeyboardButton(f"🔄 {to_smallcaps('remux mp4/mkv')}", callback_data=f"pro_remux_{msg_id}"),
        ],
        [
            InlineKeyboardButton(f"🔙 {to_smallcaps('back')}", callback_data=f"back_to_media_{msg_id}"),
            InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home"),
            InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data="close_data")
        ]
    ]

    if is_callback:
        await safe_edit_text(target_msg, text, reply_markup=InlineKeyboardMarkup(buttons))
    else:
        await safe_reply_text(target_msg, text, reply_markup=InlineKeyboardMarkup(buttons))

@Client.on_callback_query(filters.regex(r"^pro_mediainfo_(\d+)"))
async def pro_mediainfo_callback(client: Client, query: CallbackQuery):
    msg_id = int(query.matches[0].group(1))
    original = await client.get_messages(query.message.chat.id, msg_id)
    if not original or not original.media:
        return await query.answer(to_smallcaps("media not found!"), show_alert=True)
    await query.answer(" ᴇxᴛʀᴀᴄᴛɪɴɢ ᴍᴇᴅɪᴀɪɴꜰᴏ...")
    status = await safe_edit_text(query.message, f" <b>{to_smallcaps('generating detailed mediainfo...')}</b>")

    media = original.video or original.document or original.audio
    raw_name = getattr(media, "file_name", None) or f"media_{msg_id}.mp4"
    clean_name = sanitize_filename(raw_name)

    unique_token = secrets.token_hex(4)
    download_dir = os.path.join(Config.DOWNLOAD_DIR, f"{query.from_user.id}_info_{unique_token}")
    os.makedirs(download_dir, exist_ok=True)
    temp_path = os.path.join(download_dir, clean_name)

    try:
        await download_media_with_auth_recovery(
            client, original, file_name=temp_path,
            progress=progress_for_pyrogram,
            progress_args=(" downloading header", status, time.time())
        )
    except Exception as e:
        clean_temp_files(temp_path, download_dir)
        return await safe_edit_text(status, f" <b>{to_smallcaps('download failed')}</b> : <code>{e}</code>")

    if is_code_file(clean_name, getattr(media, "mime_type", "")):
        cinfo = await analyze_code_file(temp_path, clean_name)
        clean_temp_files(temp_path, download_dir)
        st_badge = " ᴠᴀʟɪᴅ" if cinfo.get("syntax_ok") else " ꜱʏɴᴛᴀx ᴇʀʀᴏʀ"
        txt = (
            f" <b>{to_smallcaps('code file analysis & metadata')}</b>  \n\n"
            f"•  <b>{to_smallcaps('file name')}</b> : <code>{clean_name}</code>\n"
            f"•  <b>{to_smallcaps('file size')}</b> : <code>{humanbytes(cinfo.get('size_bytes', 0))}</code>\n"
            f"•  <b>{to_smallcaps('language')}</b> : <code>{cinfo.get('language', 'code').upper()}</code>\n"
            f"•  <b>{to_smallcaps('lines')}</b> : <code>{cinfo.get('lines', 0)}</code> (<code>{cinfo.get('active_lines', 0)}</code> active)\n"
            f"•  <b>{to_smallcaps('syntax status')}</b> : <code>{st_badge}</code>\n"
            f"•  <b>{to_smallcaps('details')}</b> : <code>{cinfo.get('syntax_detail', 'N/A')}</code>"
            f"{format_watermark()}"
        )
        btn = [
            [
                InlineKeyboardButton(f"💻 {to_smallcaps('code pro studio')}", callback_data=f"codepro_menu_{msg_id}"),
                InlineKeyboardButton(f"🔹 {to_smallcaps('media studio')}", callback_data=f"back_to_media_{msg_id}"),
            ],
            [
                InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home"),
                InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data="close_data"),
            ]
        ]
        return await safe_edit_text(status, txt, reply_markup=InlineKeyboardMarkup(btn))

    info = await get_detailed_mediainfo(temp_path)
    clean_temp_files(temp_path, download_dir)

    if not info:
        return await safe_edit_text(status, f" <b>{to_smallcaps('failed to extract media information.')}</b>")

    txt = f" <b>{to_smallcaps('media information')}</b> \n\n"
    txt += f"•  <b>{to_smallcaps('file name')}</b> : <code>{clean_name}</code>\n"
    txt += f"•  <b>{to_smallcaps('file size')}</b> : <code>{humanbytes(info.get('size', 0))}</code>\n"
    txt += f"• ⏱ <b>{to_smallcaps('duration')}</b> : <code>{time_formatter(seconds=info.get('duration', 0))}</code>\n"
    txt += f"•  <b>{to_smallcaps('container')}</b> : <code>{info.get('container', 'Unknown')}</code>\n"
    if info.get('bitrate'):
        txt += f"•  <b>{to_smallcaps('bitrate')}</b> : <code>{humanbytes(info['bitrate'])}/s</code>\n"

    v_streams = info.get("video_streams", [])
    if v_streams:
        txt += f"\n <b>{to_smallcaps('video streams')}</b> (<code>{len(v_streams)}</code>):\n"
        for i, v in enumerate(v_streams, 1):
            txt += (
                f"  <code>#{i}</code> • <b>{v['codec']}</b> ({v['profile']}) | "
                f"<code>{v['width']}x{v['height']}</code> ({v['aspect_ratio']}) | "
                f"<code>{v['pix_fmt']}</code> | <code>{v['r_frame_rate']} fps</code>\n"
            )

    a_streams = info.get("audio_streams", [])
    if a_streams:
        txt += f"\n <b>{to_smallcaps('audio streams')}</b> (<code>{len(a_streams)}</code>):\n"
        for i, a in enumerate(a_streams, 1):
            lang_label = a.get('language') or a.get('lang') or a.get('lang_code', 'UND')
            txt += (
                f"  <code>#{i}</code> • <b>{a['codec']}</b> | {a['channels']}ch ({a['channel_layout']}) | "
                f"<code>{a['sample_rate']}Hz</code> | Lang: <code>{str(lang_label).upper()}</code> | Title: <code>{a['title']}</code>\n"
            )

    s_streams = info.get("subtitle_streams", [])
    if s_streams:
        txt += f"\n <b>{to_smallcaps('subtitle streams')}</b> (<code>{len(s_streams)}</code>):\n"
        for i, s in enumerate(s_streams, 1):
            lang_label = s.get('language') or s.get('lang') or s.get('lang_code', 'UND')
            txt += f"  <code>#{i}</code> • <b>{s['codec']}</b> | Lang: <code>{str(lang_label).upper()}</code> | Title: <code>{s['title']}</code>\n"

    txt += format_watermark()

    btn = [
        [
            InlineKeyboardButton(f"🔙 {to_smallcaps('back to pro menu')}", callback_data=f"pro_menu_{msg_id}"),
            InlineKeyboardButton(f"🔹 {to_smallcaps('media studio')}", callback_data=f"back_to_media_{msg_id}"),
        ],
        [
            InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home"),
            InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data="close_data"),
        ]
    ]

    if len(txt) <= 4000:
        await safe_edit_text(status, txt, reply_markup=InlineKeyboardMarkup(btn))
    else:
        doc_path = os.path.join(Config.DOWNLOAD_DIR, f"Mediainfo_{clean_name}.txt")
        _clean_txt = txt.replace("**", "").replace("`", "")
        await asyncio.to_thread(lambda: open(doc_path, "w", encoding="utf-8").write(_clean_txt))
        await query.message.reply_document(
            document=doc_path,
            caption=f" <b>{to_smallcaps('full mediainfo report')}</b> : <code>{clean_name}</code>{format_watermark()}",
            reply_markup=InlineKeyboardMarkup(btn)
        )
        clean_temp_files(doc_path)
        await status.delete()

@Client.on_message(filters.private & filters.command(["extractaudio"], prefixes=COMMAND_PREFIXES))
async def extract_audio_cmd(client: Client, message: Message):
    from plugins.rename import resolve_target_media_message
    target = await resolve_target_media_message(client, message)
    if not target or not (target.video or target.document):
        return await message.reply_text(
            f" <b>{to_smallcaps('please reply to a video to extract audio!')}</b>\n\n"
            f"• <b>{to_smallcaps('usage')}</b> : {to_smallcaps('reply with')} <code>/extractaudio</code>"
            f"{format_watermark()}"
        )
    await run_extract_all_audio(client, target, message)

@Client.on_callback_query(filters.regex(r"^pro_extaudio_(\d+)"))
async def pro_extaudio_callback(client: Client, query: CallbackQuery):
    msg_id = int(query.matches[0].group(1))
    original = await client.get_messages(query.message.chat.id, msg_id)
    if not original or not original.media:
        return await query.answer(to_smallcaps("media not found!"), show_alert=True)
    await query.answer(" ᴇxᴛʀᴀᴄᴛɪɴɢ ᴀᴜᴅɪᴏ ᴛʀᴀᴄᴋꜱ...")
    await run_extract_all_audio(client, original, query.message, is_callback=True)

async def run_extract_all_audio(client: Client, media_msg: Message, target_msg: Message, is_callback: bool = False):
    status = await (safe_edit_text if is_callback else safe_reply_text)(
        target_msg, f"⏳ <b>{to_smallcaps('initializing audio extraction...')}</b>"
    )

    media = media_msg.video or media_msg.document
    raw_name = getattr(media, "file_name", None) or f"video_{media_msg.id}.mp4"
    clean_name = sanitize_filename(raw_name)

    unique_token = secrets.token_hex(4)
    uid = media_msg.from_user.id if media_msg.from_user else target_msg.chat.id
    download_dir = os.path.join(Config.DOWNLOAD_DIR, f"{uid}_extaud_{unique_token}")
    os.makedirs(download_dir, exist_ok=True)
    video_path = os.path.join(download_dir, clean_name)

    start_dl = time.time()
    try:
        await download_media_with_auth_recovery(
            client, media_msg, file_name=video_path,
            progress=progress_for_pyrogram,
            progress_args=(" downloading video", status, start_dl)
        )
    except Exception as e:
        clean_temp_files(video_path, download_dir)
        return await safe_edit_text(status, f" <b>{to_smallcaps('download failed')}</b> : <code>{e}</code>")

    await safe_edit_text(status, f" <b>{to_smallcaps('extracting all audio tracks...')}</b>")
    tracks = await extract_all_audio_tracks(video_path, download_dir)

    if not tracks:
        clean_temp_files(video_path, download_dir)
        return await safe_edit_text(status,
            f" <b>{to_smallcaps('no audio streams found in this video!')}</b>"
            f"{format_watermark()}",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton(f"🔙 {to_smallcaps('back')}", callback_data=f"pro_menu_{media_msg.id}"),
                InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home")
            ]])
        )

    await safe_edit_text(status, f" <b>{to_smallcaps('uploading')}</b> <code>{len(tracks)}</code> <b>{to_smallcaps('audio track(s)...')}</b>")

    for t in tracks:
        track_path = t["path"]
        caption = (
            f" <b>{to_smallcaps('audio track')}</b> <code>#{t['index']}</code>\n\n"
            f"•  <b>{to_smallcaps('language')}</b> : <code>{t['language'].upper()}</code>\n"
            f"•  <b>{to_smallcaps('title')}</b> : <code>{t['title']}</code>\n"
            f"•  <b>{to_smallcaps('codec')}</b> : <code>{t['codec']}</code>\n"
            f"•  <b>{to_smallcaps('size')}</b> : <code>{humanbytes(os.path.getsize(track_path))}</code>"
            f"{format_watermark()}"
        )
        for _att in range(3):
            try:
                await client.send_audio(
                    chat_id=target_msg.chat.id,
                    audio=track_path,
                    caption=caption[:1020] + "..." if len(caption) > 1024 else caption,
                    duration=t["duration"],
                    title=f"{t['title']} ({t['language'].upper()})",
                    performer=Config.WATERMARK
                )
                await asyncio.sleep(0.8)
                break
            except FloodWait as fw:
                await pro_floodwait_sleep(int(getattr(fw, "value", getattr(fw, "x", 5)) or 5) + 1, "file_pro_send_audio", chat_id=target_msg.chat.id)
            except Exception:
                break

    clean_temp_files(video_path, download_dir)
    btn = [[
        InlineKeyboardButton(f"🔙 {to_smallcaps('back to menu')}", callback_data=f"pro_menu_{media_msg.id}"),
        InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home")
    ]]
    await safe_edit_text(status,
        f" <b>{to_smallcaps('successfully extracted')}</b> <code>{len(tracks)}</code> <b>{to_smallcaps('audio track(s)!')}</b>"
        f"{format_watermark()}",
        reply_markup=InlineKeyboardMarkup(btn)
    )

@Client.on_message(filters.private & filters.command(["extractsub"], prefixes=COMMAND_PREFIXES))
async def extract_sub_cmd(client: Client, message: Message):
    from plugins.rename import resolve_target_media_message
    target = await resolve_target_media_message(client, message)
    if not target or not (target.video or target.document):
        return await message.reply_text(
            f" <b>{to_smallcaps('please reply to a video to extract subtitles!')}</b>\n\n"
            f"• <b>{to_smallcaps('usage')}</b> : {to_smallcaps('reply with')} <code>/extractsub</code>"
            f"{format_watermark()}"
        )
    await run_extract_all_sub(client, target, message)

@Client.on_callback_query(filters.regex(r"^pro_extsub_(\d+)"))
async def pro_extsub_callback(client: Client, query: CallbackQuery):
    msg_id = int(query.matches[0].group(1))
    original = await client.get_messages(query.message.chat.id, msg_id)
    if not original or not original.media:
        return await query.answer(to_smallcaps("media not found!"), show_alert=True)
    await run_extract_all_sub(client, original, query.message, is_callback=True)

async def run_extract_all_sub(client: Client, media_msg: Message, target_msg: Message, is_callback: bool = False):
    status = await (safe_edit_text if is_callback else safe_reply_text)(
        target_msg, f"⏳ <b>{to_smallcaps('initializing subtitle extraction...')}</b>"
    )

    media = media_msg.video or media_msg.document
    raw_name = getattr(media, "file_name", None) or f"video_{media_msg.id}.mp4"
    clean_name = sanitize_filename(raw_name)

    unique_token = secrets.token_hex(4)
    uid = media_msg.from_user.id if media_msg.from_user else target_msg.chat.id
    download_dir = os.path.join(Config.DOWNLOAD_DIR, f"{uid}_extsub_{unique_token}")
    os.makedirs(download_dir, exist_ok=True)
    video_path = os.path.join(download_dir, clean_name)

    start_dl = time.time()
    try:
        await download_media_with_auth_recovery(
            client, media_msg, file_name=video_path,
            progress=progress_for_pyrogram,
            progress_args=(" downloading video", status, start_dl)
        )
    except Exception as e:
        clean_temp_files(video_path, download_dir)
        return await safe_edit_text(status, f" <b>{to_smallcaps('download failed')}</b> : <code>{e}</code>")

    await safe_edit_text(status, f" <b>{to_smallcaps('extracting all subtitle tracks...')}</b>")
    tracks = await extract_all_subtitle_tracks(video_path, download_dir)

    if not tracks:
        clean_temp_files(video_path, download_dir)
        return await safe_edit_text(status,
            f" <b>{to_smallcaps('no subtitle streams found in this video!')}</b>"
            f"{format_watermark()}",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton(f"🔙 {to_smallcaps('back')}", callback_data=f"pro_menu_{media_msg.id}"),
                InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home")
            ]])
        )

    await safe_edit_text(status, f" <b>{to_smallcaps('uploading')}</b> <code>{len(tracks)}</code> <b>{to_smallcaps('subtitle track(s)...')}</b>")

    for t in tracks:
        sub_path = t["path"]
        caption = (
            f" <b>{to_smallcaps('subtitle track')}</b> <code>#{t['index']}</code>\n\n"
            f"•  <b>{to_smallcaps('language')}</b> : <code>{t['language'].upper()}</code>\n"
            f"•  <b>{to_smallcaps('title')}</b> : <code>{t['title']}</code>\n"
            f"•  <b>{to_smallcaps('format')}</b> : <code>{t['codec']}</code>"
            f"{format_watermark()}"
        )
        try:
            await safe_send_document(client,
                chat_id=target_msg.chat.id,
                document=sub_path,
                caption=caption[:1020] + "..." if len(caption) > 1024 else caption,
                file_name=os.path.basename(sub_path)
            )
        except Exception as e:
            pass

    clean_temp_files(video_path, download_dir)
    btn = [[
        InlineKeyboardButton(f"🔙 {to_smallcaps('back to menu')}", callback_data=f"pro_menu_{media_msg.id}"),
        InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home")
    ]]
    await safe_edit_text(status,
        f" <b>{to_smallcaps('successfully extracted')}</b> <code>{len(tracks)}</code> <b>{to_smallcaps('subtitle track(s)!')}</b>"
        f"{format_watermark()}",
        reply_markup=InlineKeyboardMarkup(btn)
    )

@Client.on_message(filters.private & filters.command("addaudio", prefixes=COMMAND_PREFIXES))
async def add_audio_cmd(client: Client, message: Message):
    from plugins.rename import resolve_target_media_message
    target = await resolve_target_media_message(client, message)
    if not target or not (target.video or target.document):
        return await message.reply_text(
            f" <b>{to_smallcaps('please reply to a video to add audio!')}</b>\n\n"
            f"• <b>{to_smallcaps('usage')}</b> : {to_smallcaps('reply with')} <code>/addaudio</code>"
            f"{format_watermark()}"
        )
    await prompt_add_audio(client, message.chat.id, target.id)

@Client.on_callback_query(filters.regex(r"^pro_addaudio_ask_(\d+)"))
async def pro_addaudio_callback(client: Client, query: CallbackQuery):
    msg_id = int(query.matches[0].group(1))
    await query.answer(" ꜱᴇɴᴅ ᴀᴜᴅɪᴏ ꜰɪʟᴇ ᴛᴏ ᴍᴜx")
    try:
        await query.message.delete()
    except Exception:
        pass
    uid = query.from_user.id if query.from_user else query.message.chat.id
    await prompt_add_audio(client, query.message.chat.id, msg_id, user_id=uid)

async def prompt_add_audio(client: Client, chat_id: int, video_msg_id: int, user_id: int = 0):
    await client.send_message(
        chat_id=chat_id,
        text=(
            f" <b>{to_smallcaps('add audio to video')}</b> \n\n"
            f" {to_smallcaps('please reply to this message with the audio file (.mp3, .m4a, .aac, .wav) you want to add.')}\n\n"
            f" {to_smallcaps('send')} <code>/cancel</code> {to_smallcaps('to abort.')}"
            f"{format_watermark()}"
        ),
        reply_markup=ForceReply(placeholder=to_smallcaps("send or reply with audio file..."))
    )
    await cache.set(f"waiting_addaudio_{chat_id}", video_msg_id, ttl=300)
    if user_id and user_id != chat_id:
        await cache.set(f"waiting_addaudio_{user_id}", video_msg_id, ttl=300)

@Client.on_callback_query(filters.regex(r"^pro_addaud_mode_(\d+)_(\d+)_(add|replace)"))
async def execute_add_audio(client: Client, query: CallbackQuery):
    video_id = int(query.matches[0].group(1))
    audio_id = int(query.matches[0].group(2))
    mode = query.matches[0].group(3)
    replace = (mode == "replace")
    user_id = query.from_user.id
    await query.answer(" ᴍᴜxɪɴɢ ᴀᴜᴅɪᴏ ɪɴᴛᴏ ᴠɪᴅᴇᴏ...")
    status = await safe_edit_text(query.message, f"⏳ <b>{to_smallcaps('initializing audio muxing...')}</b>")

    video_msg = await client.get_messages(query.message.chat.id, video_id)
    audio_msg = await client.get_messages(query.message.chat.id, audio_id)

    if not video_msg or not audio_msg:
        return await safe_edit_text(status, f" <b>{to_smallcaps('media no longer exists!')}</b>")

    unique_token = secrets.token_hex(4)
    download_dir = os.path.join(Config.DOWNLOAD_DIR, f"{user_id}_addaud_{unique_token}")
    os.makedirs(download_dir, exist_ok=True)

    v_media = video_msg.video or video_msg.document
    a_media = audio_msg.audio or audio_msg.voice or audio_msg.document

    v_name = sanitize_filename(getattr(v_media, "file_name", "video.mp4"))
    a_name = sanitize_filename(getattr(a_media, "file_name", "audio.mp3"))

    v_path = os.path.join(download_dir, v_name)
    a_path = os.path.join(download_dir, a_name)
    out_name = f"muxed_{os.path.splitext(v_name)[0]}.mkv"
    out_path = os.path.join(download_dir, out_name)

    try:
        await download_media_with_auth_recovery(
            client, video_msg, file_name=v_path,
            progress=progress_for_pyrogram,
            progress_args=(" downloading video", status, time.time())
        )
        await download_media_with_auth_recovery(
            client, audio_msg, file_name=a_path,
            progress=progress_for_pyrogram,
            progress_args=(" downloading audio", status, time.time())
        )
    except Exception as e:
        clean_temp_files(v_path, a_path, download_dir)
        return await safe_edit_text(status, f" <b>{to_smallcaps('download failed')}</b> : <code>{e}</code>")

    await safe_edit_text(status, f" <b>{to_smallcaps('muxing audio track into video...')}</b>")
    success = await add_audio_to_video(v_path, a_path, out_path, replace_existing=replace)

    if not success or not os.path.exists(out_path):
        clean_temp_files(v_path, a_path, out_path, download_dir)
        return await safe_edit_text(status, f" <b>{to_smallcaps('audio muxing failed!')}</b>{format_watermark()}")

    out_size = os.path.getsize(out_path)
    attrs = await get_media_attributes(out_path)
    dur = int(attrs["duration"])
    thumb_path = await resolve_thumbnail(client, user_id, download_dir, out_path, dur)
    if not isinstance(thumb_path, str) or not os.path.exists(thumb_path):
        thumb_path = None

    caption = (
        f" <b>{to_smallcaps('audio muxed successfully!')}</b>\n\n"
        f"•  <b>{to_smallcaps('file name')}</b> : <code>{out_name}</code>\n"
        f"•  <b>{to_smallcaps('file size')}</b> : <code>{humanbytes(out_size)}</code>\n"
        f"• ⏱ <b>{to_smallcaps('duration')}</b> : <code>{time_formatter(seconds=dur)}</code>\n"
        f"•  <b>{to_smallcaps('mode')}</b> : <code>{'REPLACE EXISTING' if replace else 'ADD NEW TRACK'}</code>"
        f"{format_watermark()}"
    )

    upload_start = time.monotonic()
    await safe_edit_text(status, f" <b>{to_smallcaps('uploading video with new audio...')}</b>")

    try:
        await client.send_video(
            chat_id=query.message.chat.id,
            video=out_path,
            caption=caption[:1020] + "..." if len(caption) > 1024 else caption,
            duration=dur,
            width=int(attrs.get("width", 1280)) or 1280,
            height=int(attrs.get("height", 720)) or 720,
            thumb=thumb_path,
            supports_streaming=True,
            progress=progress_for_pyrogram,
            progress_args=(" uploading video", status, upload_start)
        )
    except Exception as e:
        clean_temp_files(download_dir)
        return await safe_edit_text(status, f" <b>{to_smallcaps('upload failed')}</b> : <code>{e}</code>")

    clean_temp_files(download_dir)
    try:
        await status.delete()
    except Exception:
        pass

@Client.on_message(filters.private & filters.command("addsub", prefixes=COMMAND_PREFIXES))
async def add_sub_cmd(client: Client, message: Message):
    from plugins.rename import resolve_target_media_message
    target = await resolve_target_media_message(client, message)
    if not target or not (target.video or target.document):
        return await message.reply_text(
            f" <b>{to_smallcaps('please reply to a video to add subtitles!')}</b>\n\n"
            f"• <b>{to_smallcaps('usage')}</b> : {to_smallcaps('reply with')} <code>/addsub</code>"
            f"{format_watermark()}"
        )
    await prompt_add_sub(client, message.chat.id, target.id)

@Client.on_callback_query(filters.regex(r"^pro_addsub_ask_(\d+)"))
async def pro_addsub_callback(client: Client, query: CallbackQuery):
    msg_id = int(query.matches[0].group(1))
    await query.answer(" ꜱᴇɴᴅ ꜱᴜʙᴛɪᴛʟᴇ ꜰɪʟᴇ (.ꜱʀᴛ/.ᴀꜱs/.ᴠᴛᴛ)")
    try:
        await query.message.delete()
    except Exception:
        pass
    uid = query.from_user.id if query.from_user else query.message.chat.id
    await prompt_add_sub(client, query.message.chat.id, msg_id, user_id=uid)

async def prompt_add_sub(client: Client, chat_id: int, video_msg_id: int, user_id: int = 0):
    await client.send_message(
        chat_id=chat_id,
        text=(
            f" <b>{to_smallcaps('add subtitle to video')}</b> \n\n"
            f" {to_smallcaps('please reply to this message with your subtitle file (.srt, .ass, .vtt).')}\n\n"
            f" {to_smallcaps('send')} <code>/cancel</code> {to_smallcaps('to abort.')}"
            f"{format_watermark()}"
        ),
        reply_markup=ForceReply(placeholder=to_smallcaps("send or reply with subtitle file..."))
    )
    await cache.set(f"waiting_addsub_{chat_id}", video_msg_id, ttl=300)
    if user_id and user_id != chat_id:
        await cache.set(f"waiting_addsub_{user_id}", video_msg_id, ttl=300)

async def execute_add_subtitle(client: Client, reply_msg: Message, video_id: int, sub_msg: Message):
    status = await reply_msg.reply_text(f"⏳ <b>{to_smallcaps('initializing subtitle muxing...')}</b>")
    user_id = reply_msg.from_user.id

    video_msg = await client.get_messages(reply_msg.chat.id, video_id)
    if not video_msg or not video_msg.media:
        return await safe_edit_text(status, f" <b>{to_smallcaps('video message no longer exists!')}</b>")

    unique_token = secrets.token_hex(4)
    download_dir = os.path.join(Config.DOWNLOAD_DIR, f"{user_id}_addsub_{unique_token}")
    os.makedirs(download_dir, exist_ok=True)

    v_media = video_msg.video or video_msg.document
    s_media = sub_msg.document

    v_name = sanitize_filename(getattr(v_media, "file_name", "video.mp4"))
    s_name = sanitize_filename(getattr(s_media, "file_name", "sub.srt"))

    v_path = os.path.join(download_dir, v_name)
    s_path = os.path.join(download_dir, s_name)
    out_name = f"subbed_{os.path.splitext(v_name)[0]}.mkv"
    out_path = os.path.join(download_dir, out_name)

    try:
        await download_media_with_auth_recovery(
            client, video_msg, file_name=v_path,
            progress=progress_for_pyrogram,
            progress_args=(" downloading video", status, time.time())
        )
        await download_media_with_auth_recovery(
            client, sub_msg, file_name=s_path,
            progress=progress_for_pyrogram,
            progress_args=(" downloading subtitle", status, time.time())
        )
    except Exception as e:
        clean_temp_files(download_dir)
        return await safe_edit_text(status, f" <b>{to_smallcaps('download failed')}</b> : <code>{e}</code>")

    await safe_edit_text(status, f" <b>{to_smallcaps('soft-muxing subtitle into video...')}</b>")
    success = await add_subtitle_to_video(v_path, s_path, out_path)

    if not success or not os.path.exists(out_path):
        clean_temp_files(download_dir)
        return await safe_edit_text(status, f" <b>{to_smallcaps('subtitle muxing failed!')}</b>")

    out_size = os.path.getsize(out_path)
    attrs = await get_media_attributes(out_path)
    dur = int(attrs["duration"])
    thumb_path = await resolve_thumbnail(client, user_id, download_dir, out_path, dur)
    if not isinstance(thumb_path, str) or not os.path.exists(thumb_path):
        thumb_path = None

    caption = (
        f" <b>{to_smallcaps('subtitle muxed successfully!')}</b>\n\n"
        f"•  <b>{to_smallcaps('file name')}</b> : <code>{out_name}</code>\n"
        f"•  <b>{to_smallcaps('file size')}</b> : <code>{humanbytes(out_size)}</code>\n"
        f"• ⏱ <b>{to_smallcaps('duration')}</b> : <code>{time_formatter(seconds=dur)}</code>\n"
        f"•  <b>{to_smallcaps('subtitle file')}</b> : <code>{s_name}</code>"
        f"{format_watermark()}"
    )

    upload_start = time.monotonic()
    await safe_edit_text(status, f" <b>{to_smallcaps('uploading video with subtitle...')}</b>")

    try:
        await client.send_video(
            chat_id=reply_msg.chat.id,
            video=out_path,
            caption=caption[:1020] + "..." if len(caption) > 1024 else caption,
            duration=dur,
            width=int(attrs.get("width", 1280)) or 1280,
            height=int(attrs.get("height", 720)) or 720,
            thumb=thumb_path,
            supports_streaming=True,
            progress=progress_for_pyrogram,
            progress_args=(" uploading video", status, upload_start)
        )
    except Exception as e:
        clean_temp_files(download_dir)
        return await safe_edit_text(status, f" <b>{to_smallcaps('upload failed')}</b> : <code>{e}</code>")

    clean_temp_files(download_dir)
    try:
        await status.delete()
    except Exception:
        pass

@Client.on_message(filters.private & filters.command("trim", prefixes=COMMAND_PREFIXES))
async def trim_video_cmd(client: Client, message: Message):
    from plugins.rename import resolve_target_media_message
    target = await resolve_target_media_message(client, message)
    if not target or not (target.video or target.document):
        return await message.reply_text(
            f" <b>{to_smallcaps('please reply to a video to trim!')}</b>\n\n"
            f"• <b>{to_smallcaps('usage')}</b> : {to_smallcaps('reply with')} <code>/trim</code>"
            f"{format_watermark()}"
        )
    await prompt_trim(client, message.chat.id, target.id)

@Client.on_callback_query(filters.regex(r"^pro_trim_ask_(\d+)"))
async def pro_trim_callback(client: Client, query: CallbackQuery):
    msg_id = int(query.matches[0].group(1))
    await query.answer(" ᴇɴᴛᴇʀ ꜱᴛᴀʀᴛ & ᴇɴᴅ ᴛɪᴍᴇ")
    try:
        await query.message.delete()
    except Exception:
        pass
    uid = query.from_user.id if query.from_user else query.message.chat.id
    await prompt_trim(client, query.message.chat.id, msg_id, user_id=uid)

async def prompt_trim(client: Client, chat_id: int, video_msg_id: int, user_id: int = 0):
    await client.send_message(
        chat_id=chat_id,
        text=(
            f" <b>{to_smallcaps('trim video segment')}</b> \n\n"
            f" {to_smallcaps('please reply to this message with start and end time.')}\n\n"
            f"• <b>{to_smallcaps('format')}</b> : <code>HH:MM:SS HH:MM:SS</code>\n"
            f"• <b>{to_smallcaps('example')} 1</b> : <code>00:01:30 00:05:00</code>\n"
            f"• <b>{to_smallcaps('example')} 2</b> : <code>01:30 to 05:00</code>\n"
            f"• <b>{to_smallcaps('example')} 3</b> : <code>90 300</code>\n\n"
            f" {to_smallcaps('send')} <code>/cancel</code> {to_smallcaps('to abort.')}"
            f"{format_watermark()}"
        ),
        reply_markup=ForceReply(placeholder=to_smallcaps("e.g. 00:01:30 00:05:00"))
    )
    await cache.set(f"waiting_trim_{chat_id}", video_msg_id, ttl=300)
    if user_id and user_id != chat_id:
        await cache.set(f"waiting_trim_{user_id}", video_msg_id, ttl=300)

async def execute_trim_video(client: Client, reply_msg: Message, video_id: int, time_text: str):
    start_sec, end_sec = parse_time_range(time_text)
    if start_sec is None or end_sec is None or end_sec <= start_sec:
        return await reply_msg.reply_text(
            f" <b>{to_smallcaps('invalid time range!')}</b>\n\n"
            f"• <b>{to_smallcaps('format')}</b> : <code>HH:MM:SS HH:MM:SS</code>\n"
            f"• <b>{to_smallcaps('example')}</b> : <code>00:01:30 00:05:00</code>"
            f"{format_watermark()}"
        )

    status = await reply_msg.reply_text(f"⏳ <b>{to_smallcaps('initializing video trim...')}</b>")
    user_id = reply_msg.from_user.id

    video_msg = await client.get_messages(reply_msg.chat.id, video_id)
    if not video_msg or not video_msg.media:
        return await safe_edit_text(status, f" <b>{to_smallcaps('video message no longer exists!')}</b>")

    unique_token = secrets.token_hex(4)
    download_dir = os.path.join(Config.DOWNLOAD_DIR, f"{user_id}_trim_{unique_token}")
    os.makedirs(download_dir, exist_ok=True)

    v_media = video_msg.video or video_msg.document
    raw_name = sanitize_filename(getattr(v_media, "file_name", "video.mp4"))
    base_name, ext = os.path.splitext(raw_name)

    v_path = os.path.join(download_dir, raw_name)
    out_name = f"trimmed_{base_name}_{int(start_sec)}s_{int(end_sec)}s{ext or '.mp4'}"
    out_path = os.path.join(download_dir, out_name)

    try:
        await download_media_with_auth_recovery(
            client, video_msg, file_name=v_path,
            progress=progress_for_pyrogram,
            progress_args=(" downloading video", status, time.time())
        )
    except Exception as e:
        clean_temp_files(download_dir)
        return await safe_edit_text(status, f" <b>{to_smallcaps('download failed')}</b> : <code>{e}</code>")

    await safe_edit_text(status, f" <b>{to_smallcaps('trimming video segment (stream copy)...')}</b>")
    success = await trim_video(v_path, out_path, start_sec, end_sec)

    if not success or not os.path.exists(out_path):
        clean_temp_files(download_dir)
        return await safe_edit_text(status, f" <b>{to_smallcaps('video trim failed!')}</b>")

    out_size = os.path.getsize(out_path)
    attrs = await get_media_attributes(out_path)
    dur = int(attrs["duration"])
    thumb_path = await resolve_thumbnail(client, user_id, download_dir, out_path, dur)
    if not isinstance(thumb_path, str) or not os.path.exists(thumb_path):
        thumb_path = None

    caption = (
        f" <b>{to_smallcaps('video trimmed successfully!')}</b>\n\n"
        f"•  <b>{to_smallcaps('file name')}</b> : <code>{out_name}</code>\n"
        f"•  <b>{to_smallcaps('file size')}</b> : <code>{humanbytes(out_size)}</code>\n"
        f"• ⏱ <b>{to_smallcaps('segment')}</b> : <code>{time_formatter(seconds=int(start_sec))}</code>  <code>{time_formatter(seconds=int(end_sec))}</code>\n"
        f"• ⏱ <b>{to_smallcaps('total length')}</b> : <code>{time_formatter(seconds=dur)}</code>"
        f"{format_watermark()}"
    )

    upload_start = time.monotonic()
    await safe_edit_text(status, f" <b>{to_smallcaps('uploading trimmed video...')}</b>")

    try:
        await client.send_video(
            chat_id=reply_msg.chat.id,
            video=out_path,
            caption=caption[:1020] + "..." if len(caption) > 1024 else caption,
            duration=dur,
            width=int(attrs.get("width", 1280)) or 1280,
            height=int(attrs.get("height", 720)) or 720,
            thumb=thumb_path,
            supports_streaming=True,
            progress=progress_for_pyrogram,
            progress_args=(" uploading video", status, upload_start)
        )
    except Exception as e:
        clean_temp_files(download_dir)
        return await safe_edit_text(status, f" <b>{to_smallcaps('upload failed')}</b> : <code>{e}</code>")

    clean_temp_files(download_dir)
    try:
        await status.delete()
    except Exception:
        pass

@Client.on_message(filters.private & (filters.audio | filters.voice | filters.document), group=-1)
async def file_pro_force_reply_media_listener(client: Client, message: Message):
    from plugins.core_utils import is_torrent_message as _is_tor_msg
    if _is_tor_msg(message):
        raise ContinuePropagation
    if not message.from_user:
        return
    user_id = message.from_user.id

    aud_video_id = await cache.get(f"waiting_addaudio_{user_id}")
    if aud_video_id:
        await cache.delete(f"waiting_addaudio_{user_id}")
        if not (message.audio or message.voice or (message.document and message.document.mime_type and "audio" in message.document.mime_type)):
            return await message.reply_text(
                f" <b>{to_smallcaps('no valid audio file received!')}</b>\n\n"
                f"{to_smallcaps('please send a valid audio file (.mp3, .m4a, .aac, .wav).')}"
                f"{format_watermark()}"
            )
        btn = [
            [
                InlineKeyboardButton(f"➕ {to_smallcaps('add as new track')}", callback_data=f"pro_addaud_mode_{aud_video_id}_{message.id}_add"),
                InlineKeyboardButton(f"🎵 {to_smallcaps('replace audio')}", callback_data=f"pro_addaud_mode_{aud_video_id}_{message.id}_replace")
            ],
            [
                InlineKeyboardButton(f"🔙 {to_smallcaps('back')}", callback_data=f"pro_menu_{aud_video_id}"),
                InlineKeyboardButton(f"❌ {to_smallcaps('cancel')}", callback_data="cancel_op")
            ]
        ]
        return await message.reply_text(
            f" <b>{to_smallcaps('select audio mode')}</b> \n\n"
            f"•  <b>{to_smallcaps('audio')}</b> : <code>{getattr(message.audio or message.document, 'file_name', 'audio.mp3')}</code>\n\n"
            f" <b>{to_smallcaps('choose how to mux this audio into your video:')}</b>"
            f"{format_watermark()}",
            reply_markup=InlineKeyboardMarkup(btn)
        )

    sub_video_id = await cache.get(f"waiting_addsub_{user_id}")
    if sub_video_id:
        await cache.delete(f"waiting_addsub_{user_id}")
        if not (message.document and (message.document.file_name or "").lower().endswith((".srt", ".ass", ".vtt", ".sub"))):
            return await message.reply_text(
                f" <b>{to_smallcaps('no valid subtitle file received!')}</b>\n\n"
                f"{to_smallcaps('please send a valid .srt, .ass, or .vtt subtitle file.')}"
                f"{format_watermark()}"
            )
        return await execute_add_subtitle(client, message, sub_video_id, message)

    message.continue_propagation()

@Client.on_message(filters.private & filters.command(["screenshots"], prefixes=COMMAND_PREFIXES))
async def screenshots_cmd_handler(client: Client, message: Message):
    from plugins.rename import resolve_target_media_message
    target = await resolve_target_media_message(client, message)
    if not target or not (target.video or target.document):
        return await safe_reply_text(
            message,
            f" <b>{to_smallcaps('please reply to a video with')}</b> <code>/screenshots</code>{format_watermark()}",
        )
    await _run_screenshots_job(client, target, message, is_callback=False)

@Client.on_callback_query(filters.regex(r"^pro_ss_(\d+)$"))
async def pro_ss_callback(client: Client, query: CallbackQuery):
    msg_id = int(query.matches[0].group(1))
    original = await client.get_messages(query.message.chat.id, msg_id)
    if not original or not original.media:
        return await query.answer(to_smallcaps("media not found!"), show_alert=True)
    await query.answer(" ɢᴇɴᴇʀᴀᴛɪɴɢ ꜱᴄʀᴇᴇɴꜱʜᴏᴛꜱ...")
    await _run_screenshots_job(client, original, query.message, is_callback=True)

async def _run_screenshots_job(client: Client, media_msg: Message, target_msg: Message, is_callback: bool = False):
    status = await (safe_edit_text if is_callback else safe_reply_text)(
        target_msg, f" <b>{to_smallcaps('downloading video for multi-frame screenshots...')}</b>"
    )
    media = media_msg.video or media_msg.document
    clean_name = sanitize_filename(getattr(media, "file_name", None) or f"video_{media_msg.id}.mp4")
    work_dir = os.path.join(Config.DOWNLOAD_DIR, f"ss_{media_msg.id}_{secrets.token_hex(3)}")
    os.makedirs(work_dir, exist_ok=True)
    in_path = os.path.join(work_dir, clean_name)
    try:
        await download_media_with_auth_recovery(
            client, media_msg, file_name=in_path,
            progress=progress_for_pyrogram,
            progress_args=(" downloading video for screenshots", status, time.time()),
        )
        await safe_edit_text(status, f" <b>{to_smallcaps('capturing 4 high-res frames with ffmpeg...')}</b>")
        shots = await generate_video_screenshots(in_path, work_dir, count=4)
        if not shots:
            clean_temp_files(work_dir)
            return await safe_edit_text(status, f" <b>{to_smallcaps('failed to capture screenshots from this media.')}</b>")
        for idx, spath in enumerate(shots, 1):
            await execute_with_floodwait(
                client.send_photo,
                chat_id=target_msg.chat.id,
                photo=spath,
                caption=f" <b>{to_smallcaps(f'frame #{idx}')}</b> — <code>{clean_name}</code>{format_watermark()}",
            )
        clean_temp_files(work_dir)
        if status:
            try:
                await status.delete()
            except Exception:
                pass
    except Exception as e:
        clean_temp_files(work_dir)
        await safe_edit_text(status, f" <b>{to_smallcaps('screenshot error')}</b> : <code>{e}</code>")

@Client.on_message(filters.private & filters.command(["sample"], prefixes=COMMAND_PREFIXES))
async def sample_clip_cmd_handler(client: Client, message: Message):
    from plugins.rename import resolve_target_media_message
    target = await resolve_target_media_message(client, message)
    if not target or not (target.video or target.document):
        return await safe_reply_text(
            message,
            f" <b>{to_smallcaps('please reply to a video with')}</b> <code>/sample</code>{format_watermark()}",
        )
    await _run_sample_or_mute_or_remux(client, target, message, mode="sample", is_callback=False)

@Client.on_message(filters.private & filters.command(["mutevideo"], prefixes=COMMAND_PREFIXES))
async def mute_video_cmd_handler(client: Client, message: Message):
    from plugins.rename import resolve_target_media_message
    target = await resolve_target_media_message(client, message)
    if not target or not (target.video or target.document):
        return await safe_reply_text(
            message,
            f" <b>{to_smallcaps('please reply to a video with')}</b> <code>/mutevideo</code>{format_watermark()}",
        )
    await _run_sample_or_mute_or_remux(client, target, message, mode="mute", is_callback=False)

@Client.on_message(filters.private & filters.command(["remux"], prefixes=COMMAND_PREFIXES))
async def remux_video_cmd_handler(client: Client, message: Message):
    from plugins.rename import resolve_target_media_message
    target = await resolve_target_media_message(client, message)
    if not target or not (target.video or target.document):
        return await safe_reply_text(
            message,
            f" <b>{to_smallcaps('please reply to a video with')}</b> <code>/remux</code>{format_watermark()}",
        )
    await _run_sample_or_mute_or_remux(client, target, message, mode="remux", is_callback=False)

@Client.on_callback_query(filters.regex(r"^pro_(sample|mute|remux)_(\d+)$"))
async def pro_extra_ops_callback(client: Client, query: CallbackQuery):
    mode = query.matches[0].group(1)
    msg_id = int(query.matches[0].group(2))
    original = await client.get_messages(query.message.chat.id, msg_id)
    if not original or not original.media:
        return await query.answer(to_smallcaps("media not found!"), show_alert=True)
    await query.answer(f" ꜱᴛᴀʀᴛɪɴɢ {mode.upper()}...")
    await _run_sample_or_mute_or_remux(client, original, query.message, mode=mode, is_callback=True)

async def _run_sample_or_mute_or_remux(client: Client, media_msg: Message, target_msg: Message, mode: str, is_callback: bool = False):
    status = await (safe_edit_text if is_callback else safe_reply_text)(
        target_msg, f"⏳ <b>{to_smallcaps(f'starting {mode} workflow...')}</b>"
    )
    media = media_msg.video or media_msg.document
    clean_name = sanitize_filename(getattr(media, "file_name", None) or f"video_{media_msg.id}.mp4")
    base_n, ext = os.path.splitext(clean_name)
    work_dir = os.path.join(Config.DOWNLOAD_DIR, f"pro_{mode}_{media_msg.id}_{secrets.token_hex(3)}")
    os.makedirs(work_dir, exist_ok=True)
    in_path = os.path.join(work_dir, clean_name)

    try:
        await download_media_with_auth_recovery(
            client, media_msg, file_name=in_path,
            progress=progress_for_pyrogram,
            progress_args=(f" downloading for {mode}", status, time.time()),
        )
        if mode == "sample":
            out_name = sanitize_filename(f"sample_15s_{base_n}.mp4")
            out_path = os.path.join(work_dir, out_name)
            await safe_edit_text(status, f" <b>{to_smallcaps('generating 15-second video sample with ffmpeg...')}</b>")
            ok = await generate_video_sample(in_path, out_path, sample_seconds=15)
            label = "15s sample clip"
        elif mode == "mute":
            out_name = sanitize_filename(f"muted_{base_n}.mp4")
            out_path = os.path.join(work_dir, out_name)
            await safe_edit_text(status, f" <b>{to_smallcaps('stripping audio stream with ffmpeg (-c:v copy -an)...')}</b>")
            ok = await strip_video_audio(in_path, out_path)
            label = "muted video (no audio)"
        else:
            target_ext = ".mkv" if ext.lower() == ".mp4" else ".mp4"
            out_name = sanitize_filename(f"remuxed_{base_n}{target_ext}")
            out_path = os.path.join(work_dir, out_name)
            await safe_edit_text(status, f" <b>{to_smallcaps(f'fast remuxing container to {target_ext}...') }</b>")
            ok = await remux_container(in_path, out_path)
            label = f"remuxed ({target_ext})"

        if not ok or not os.path.exists(out_path):
            clean_temp_files(work_dir)
            return await safe_edit_text(status, f" <b>{to_smallcaps(f'{mode} processing failed!')}</b>")

        attrs = await get_media_attributes(out_path)
        await safe_edit_text(status, f" <b>{to_smallcaps(f'uploading {label}...')}</b>")
        await execute_with_floodwait(
            client.send_video,
            chat_id=target_msg.chat.id,
            video=out_path,
            caption=(
                f" <b>{to_smallcaps(label)}</b>\n"
                f"•  <code>{out_name}</code> (<code>{humanbytes(os.path.getsize(out_path))}</code>)"
                f"{format_watermark()}"
            ),
            duration=int(attrs.get("duration", 0) or 0),
            width=int(attrs.get("width", 1280) or 1280),
            height=int(attrs.get("height", 720) or 720),
            supports_streaming=True,
            progress=progress_for_pyrogram,
            progress_args=(f" uploading {mode}", status, time.time()),
        )
        clean_temp_files(work_dir)
        if status:
            try:
                await status.delete()
            except Exception:
                pass
    except Exception as e:
        clean_temp_files(work_dir)
        await safe_edit_text(status, f" <b>{to_smallcaps('processing failed')}</b> : <code>{e}</code>")

@Client.on_message(filters.private & filters.command(["codepro", "minify", "checkcode"], prefixes=COMMAND_PREFIXES))
async def code_pro_command_entry(client: Client, message: Message):
    from plugins.rename import resolve_target_media_message
    target = await resolve_target_media_message(client, message)
    if not target or not target.document:
        return await safe_reply_text(
            message,
            f" <b>{to_smallcaps('please reply to a .py, .html, .js, .ts, .json, .sql, or .sh code file!')}</b>\n\n"
            f"• <b>{to_smallcaps('usage')}</b> : {to_smallcaps('reply to any code file with')} <code>/codepro</code>, <code>/minify</code>, {to_smallcaps('or')} <code>/checkcode</code>"
            f"{format_watermark()}"
        )
    cmd = (message.command[0] if message.command else "codepro").lower()
    if cmd == "minify":
        return await _execute_code_pro_action(client, target, message, action="opt", is_callback=False)
    if cmd in ("checkcode", "pycheck"):
        return await _execute_code_pro_action(client, target, message, action="check", is_callback=False)
    await show_code_pro_menu(target, message, is_callback=False)

@Client.on_callback_query(filters.regex(r"^codepro_(menu|opt|zip|check)_(\d+)$"))
async def code_pro_callback_router(client: Client, query: CallbackQuery):
    action = query.matches[0].group(1)
    msg_id = int(query.matches[0].group(2))
    original = await client.get_messages(query.message.chat.id, msg_id)
    if not original or not original.document:
        return await query.answer(to_smallcaps("code file not found!"), show_alert=True)
    if action == "menu":
        await query.answer(" ᴄᴏᴅᴇ ᴘʀᴏ ꜱᴛᴜᴅɪᴏ")
        return await show_code_pro_menu(original, query.message, is_callback=True)
    await query.answer(f" ʀᴜɴɴɪɴɢ ᴄᴏᴅᴇ {action.upper()}...")
    await _execute_code_pro_action(client, original, query.message, action=action, is_callback=True)

async def show_code_pro_menu(media_msg: Message, target_msg: Message, is_callback: bool = False):
    msg_id = media_msg.id
    doc = media_msg.document
    raw_name = getattr(doc, "file_name", None) or f"script_{msg_id}.py"
    clean_name = raw_name.replace("`", "'")
    fsize = humanbytes(getattr(doc, "file_size", 0))
    lang = detect_code_language(raw_name, getattr(doc, "mime_type", "")).upper()

    text = (
        f" <b>{to_smallcaps('code pro studio (py • html • js • json)')}</b>  \n\n"
        f"•  <b>{to_smallcaps('file name')}</b> : <code>{clean_name}</code>\n"
        f"•  <b>{to_smallcaps('file size')}</b> : <code>{fsize}</code>\n"
        f"•  <b>{to_smallcaps('language')}</b> : <code>{lang}</code>\n\n"
        f" <b>{to_smallcaps('select a fast code operation below:')}</b>"
        f"{format_watermark()}"
    )
    buttons = [
        [
            InlineKeyboardButton(f"✅ {to_smallcaps('syntax & ast check')}", callback_data=f"codepro_check_{msg_id}"),
            InlineKeyboardButton(f"🔹 {to_smallcaps('minify & optimize')}", callback_data=f"codepro_opt_{msg_id}"),
        ],
        [
            InlineKeyboardButton(f"🗜️ {to_smallcaps('compress to .zip')}", callback_data=f"codepro_zip_{msg_id}"),
            InlineKeyboardButton(f"✏️ {to_smallcaps('fast rename')}", callback_data=f"rename_{msg_id}"),
        ],
        [
            InlineKeyboardButton(f"🎬 {to_smallcaps('web stream / preview')}", callback_data=f"stream_{msg_id}"),
            InlineKeyboardButton(f"🔙 {to_smallcaps('back to studio')}", callback_data=f"back_to_media_{msg_id}"),
        ],
        [
            InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home"),
            InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data="close_data"),
        ],
    ]
    if is_callback:
        await safe_edit_text(target_msg, text, reply_markup=InlineKeyboardMarkup(buttons))
    else:
        await safe_reply_text(target_msg, text, reply_markup=InlineKeyboardMarkup(buttons))

async def _execute_code_pro_action(client: Client, media_msg: Message, target_msg: Message, action: str, is_callback: bool = True):
    msg_id = media_msg.id
    doc = media_msg.document
    raw_name = sanitize_filename(getattr(doc, "file_name", None) or f"code_{msg_id}.py")
    base_n, ext = os.path.splitext(raw_name)
    work_dir = os.path.join(Config.DOWNLOAD_DIR, f"codepro_{msg_id}_{secrets.token_hex(3)}")
    os.makedirs(work_dir, exist_ok=True)
    in_path = os.path.join(work_dir, raw_name)

    status = await (safe_edit_text if is_callback else safe_reply_text)(
        target_msg, f" <b>{to_smallcaps(f'processing {raw_name} in code pro engine...')}</b>"
    )
    try:
        await download_media_with_auth_recovery(client, media_msg, file_name=in_path)
        cinfo = await analyze_code_file(in_path, raw_name)
        orig_sz = os.path.getsize(in_path) if os.path.exists(in_path) else 0

        if action == "check":
            clean_temp_files(work_dir)
            badge = " ᴠᴀʟɪᴅ ꜱʏɴᴛᴀx & ꜱᴛʀᴜᴄᴛᴜʀᴇ" if cinfo.get("syntax_ok") else " ꜱʏɴᴛᴀx / ꜱᴛʀᴜᴄᴛᴜʀᴇ ᴇʀʀᴏʀ"
            txt = (
                f" <b>{to_smallcaps('code syntax & structure report')}</b>  \n\n"
                f"•  <b>{to_smallcaps('file')}</b> : <code>{raw_name}</code> (<code>{humanbytes(orig_sz)}</code>)\n"
                f"•  <b>{to_smallcaps('language')}</b> : <code>{cinfo.get('language', 'code').upper()}</code>\n"
                f"•  <b>{to_smallcaps('total lines')}</b> : <code>{cinfo.get('lines', 0)}</code> (<code>{cinfo.get('active_lines', 0)}</code> active)\n"
                f"•  <b>{to_smallcaps('functions / scripts')}</b> : <code>{cinfo.get('functions', 0)}</code>\n"
                f"•  <b>{to_smallcaps('classes / rules')}</b> : <code>{cinfo.get('classes', 0)}</code>\n"
                f"•  <b>{to_smallcaps('imports / links')}</b> : <code>{cinfo.get('imports', 0)}</code>\n"
                f"•  <b>{to_smallcaps('status')}</b> : <code>{badge}</code>\n"
                f"•  <b>{to_smallcaps('diagnostic')}</b> : <code>{cinfo.get('syntax_detail', 'OK')}</code>"
                f"{format_watermark()}"
            )
            btn = [
                [
                    InlineKeyboardButton(f"🔹 {to_smallcaps('minify / optimize')}", callback_data=f"codepro_opt_{msg_id}"),
                    InlineKeyboardButton(f"🗜️ {to_smallcaps('compress .zip')}", callback_data=f"codepro_zip_{msg_id}"),
                ],
                [
                    InlineKeyboardButton(f"🔙 {to_smallcaps('back to code studio')}", callback_data=f"codepro_menu_{msg_id}"),
                    InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home"),
                ],
            ]
            return await safe_edit_text(status, txt, reply_markup=InlineKeyboardMarkup(btn))

        if action == "opt":
            out_name = sanitize_filename(f"fast_{base_n}{ext}")
            out_path = os.path.join(work_dir, out_name)
            ok = await optimize_code_file(in_path, out_path, raw_name)
            label = f"{cinfo.get('language', 'code').upper()} Optimized & Minified"
        else:
            out_name = sanitize_filename(f"{raw_name}.zip")
            out_path = os.path.join(work_dir, out_name)
            ok = await compress_file_to_zip(in_path, out_path, raw_name)
            label = "High-Speed Deflate .ZIP Archive"

        if not ok or not os.path.exists(out_path):
            clean_temp_files(work_dir)
            return await safe_edit_text(status, f" <b>{to_smallcaps('code processing failed!')}</b>")

        new_sz = os.path.getsize(out_path)
        saved_pct = round(max(0.0, (1.0 - (new_sz / max(1, orig_sz))) * 100.0), 1)
        cap = (
            f" <b>{to_smallcaps(label)}</b> \n\n"
            f"•  <b>{to_smallcaps('file')}</b> : <code>{out_name}</code>\n"
            f"•  <b>{to_smallcaps('size')}</b> : <code>{humanbytes(orig_sz)}</code>  <code>{humanbytes(new_sz)}</code> (<code>-{saved_pct}%</code>)\n"
            f"•  <b>{to_smallcaps('validation')}</b> : <code>{cinfo.get('syntax_detail', 'Verified')}</code>"
            f"{format_watermark()}"
        )
        sent = await safe_send_document(
                            client,
            chat_id=target_msg.chat.id,
            document=out_path,
            file_name=out_name,
            caption=cap,
            force_document=True,
        )
        if sent:
            try:
                await sent.edit_reply_markup(
                    reply_markup=InlineKeyboardMarkup([
                        [
                            InlineKeyboardButton(f"🎬 {to_smallcaps('stream / preview')}", callback_data=f"stream_{sent.id}"),
                            InlineKeyboardButton(f"✏️ {to_smallcaps('rename')}", callback_data=f"rename_{sent.id}"),
                        ]
                    ])
                )
            except Exception:
                pass
        clean_temp_files(work_dir)
        if status:
            try:
                await status.delete()
            except Exception:
                pass
    except Exception as e:
        clean_temp_files(work_dir)
        await safe_edit_text(status, f" <b>{to_smallcaps('code pro error')}</b> : <code>{e}</code>")
    finally:
        cache.auto_clear_after_response_sync(preserve_workflows=True)
