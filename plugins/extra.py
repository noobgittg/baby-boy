import time
import os
import socket
import asyncio
from pyrogram import Client, filters
from pyrogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery
from config import Config
from info import COMMAND_PREFIXES
import io
from plugins.core_utils import (
    to_smallcaps,
    format_watermark,
    humanbytes,
    time_formatter,
    clean_temp_files,
    logger,
    safe_reply_text,
    safe_edit_text,
    execute_with_floodwait,
    task_manager,
    make_link_preview_options,
)
from plugins.core_db import user_repo, file_repo
from plugins.core_services import get_detailed_mediainfo, download_media_with_auth_recovery

@Client.on_message(filters.command("myid", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def myid_command_handler(client: Client, message: Message):
    user = message.from_user
    chat = message.chat
    reply = message.reply_to_message

    text = f" <b>{to_smallcaps('user & chat identifier')}</b> \n\n"
    if user:
        dc_id = getattr(user, "dc_id", "N/A") or "N/A"
        text += (
            f" <b>{to_smallcaps('your info')}</b> :\n"
            f"• 🆔 <b>{to_smallcaps('user id')}</b> : <code>{user.id}</code>\n"
            f"•  <b>{to_smallcaps('first name')}</b> : {user.first_name}\n"
            f"•  <b>{to_smallcaps('username')}</b> : @{user.username if user.username else to_smallcaps('none')}\n"
            f"•  <b>{to_smallcaps('datacenter')}</b> : <code>DC {dc_id}</code>\n\n"
        )
    if reply and reply.from_user:
        r_user = reply.from_user
        r_dc = getattr(r_user, "dc_id", "N/A") or "N/A"
        text += (
            f" <b>{to_smallcaps('replied user')}</b> :\n"
            f"• 🆔 <b>{to_smallcaps('user id')}</b> : <code>{r_user.id}</code>\n"
            f"•  <b>{to_smallcaps('first name')}</b> : {r_user.first_name}\n"
            f"•  <b>{to_smallcaps('username')}</b> : @{r_user.username if r_user.username else to_smallcaps('none')}\n"
            f"•  <b>{to_smallcaps('datacenter')}</b> : <code>DC {r_dc}</code>\n\n"
        )
    text += (
        f" <b>{to_smallcaps('chat details')}</b> :\n"
        f"• 🆔 <b>{to_smallcaps('chat id')}</b> : <code>{chat.id}</code>\n"
        f"•  <b>{to_smallcaps('chat type')}</b> : <code>{chat.type.name if hasattr(chat.type, 'name') else str(chat.type)}</code>\n"
        f"•  <b>{to_smallcaps('message id')}</b> : <code>{message.id}</code>"
        f"{format_watermark()}"
    )
    await safe_reply_text(message, text)

@Client.on_message(filters.command(["speedtest"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def speedtest_command_handler(client: Client, message: Message):
    status = await safe_reply_text(message, f" <b>{to_smallcaps('measuring real server network latency...')}</b>")
    loop = asyncio.get_running_loop()

    targets = [
        ("Cloudflare DNS", "1.1.1.1", 53),
        ("Google DNS", "8.8.8.8", 53),
        ("Telegram DC", "149.154.167.50", 443),
    ]

    async def _probe_async(label: str, host: str, port: int):
        t0 = time.perf_counter()
        try:
            _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=3.0)
            ms = round((time.perf_counter() - t0) * 1000.0, 2)
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
            return (label, ms)
        except Exception:
            return (label, -1)
    results = await asyncio.gather(*(_probe_async(lbl, h, pt) for lbl, h, pt in targets))

    text = f" <b>{to_smallcaps('server network latency report')}</b> \n\n"
    for label, ms in results:
        val = f"<code>{ms} ms</code>" if ms > 0 else "<code>Timeout / Blocked</code>"
        text += f"•  <b>{to_smallcaps(label)}</b> : {val}\n"
    text += (
        f"\n•  <b>{to_smallcaps('stream mode')}</b> : <code>adaptive HTTP byte-range ready</code>\n"
        f"• ⏱ <b>{to_smallcaps('server status')}</b> : <code>Operational & Ultra-Responsive</code>"
        f"{format_watermark()}"
    )
    await safe_edit_text(status, text)

@Client.on_message(filters.command(["mediainfo"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def mediainfo_command_handler(client: Client, message: Message):
    target = message.reply_to_message
    if not target or not target.media:
        return await safe_reply_text(message,
            f" <b>{to_smallcaps('please reply to a video, audio, or document.')}</b>\n\n"
            f"• <b>{to_smallcaps('usage')}</b> : {to_smallcaps('reply to media with')} <code>/mediainfo</code>"
            f"{format_watermark()}"
        )
    await generate_mediainfo_response(client, target, message)

@Client.on_callback_query(filters.regex(r"^mediainfo_(\d+)"))
async def mediainfo_callback_entry(client: Client, query: CallbackQuery):
    msg_id = int(query.matches[0].group(1))
    original = await client.get_messages(query.message.chat.id, msg_id)
    if not original or not original.media:
        return await query.answer(to_smallcaps("media not found!"), show_alert=True)
    await query.answer()
    await generate_mediainfo_response(client, original, query.message)

async def generate_mediainfo_response(client: Client, media_msg: Message, target_reply: Message):
    media = media_msg.video or media_msg.document or media_msg.audio
    raw_name = getattr(media, "file_name", None) or "sample_media"
    file_size_bytes = getattr(media, "file_size", 0)
    file_size_str = humanbytes(file_size_bytes)
    mime_type = getattr(media, "mime_type", "unknown")
    dur = getattr(media, "duration", 0)
    dur_str = time_formatter(seconds=dur) if dur > 0 else "N/A"
    width = getattr(media, "width", 0)
    height = getattr(media, "height", 0)

    if file_size_bytes > 25 * 1024 * 1024:
        res_str = f"{width}x{height}" if width and height else "N/A"
        text = (
            f" <b>{to_smallcaps('media information')}</b> \n\n"
            f"•  <b>{to_smallcaps('file name')}</b> : <code>{raw_name}</code>\n"
            f"•  <b>{to_smallcaps('file size')}</b> : <code>{file_size_str}</code>\n"
            f"•  <b>{to_smallcaps('mime type')}</b> : <code>{mime_type}</code>\n"
            f"• ⏱ <b>{to_smallcaps('duration')}</b> : <code>{dur_str}</code>\n"
            f"•  <b>{to_smallcaps('resolution')}</b> : <code>{res_str}</code>\n\n"
            f" {to_smallcaps('for external playback in playit, mx, vlc, or s player, use the stream button below:')}"
            f"{format_watermark()}"
        )
        buttons = [
            [InlineKeyboardButton(f"🎬 {to_smallcaps('adaptive stream link')}", callback_data=f"stream_{media_msg.id}")],
            [InlineKeyboardButton(f"🔙 {to_smallcaps('back')}", callback_data=f"back_to_media_{media_msg.id}"), InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home"), InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data="close_data")],
        ]
        return await safe_reply_text(target_reply, text, reply_markup=InlineKeyboardMarkup(buttons))

    status = await safe_reply_text(target_reply, f" <b>{to_smallcaps('extracting deep mediainfo with ffprobe...')}</b>")

    temp_dir = os.path.join(Config.DOWNLOAD_DIR, f"probe_{media_msg.id}_{int(time.time())}")
    os.makedirs(temp_dir, exist_ok=True)
    temp_path = os.path.join(temp_dir, raw_name)

    try:
        await download_media_with_auth_recovery(client, media_msg, file_name=temp_path)
    except Exception as e:
        clean_temp_files(temp_path, temp_dir)
        return await safe_edit_text(status, f" <b>{to_smallcaps('extraction failed')}</b> : <code>{e}</code>")

    info = await get_detailed_mediainfo(temp_path)
    clean_temp_files(temp_path, temp_dir)

    if not info:
        res_str = f"{width}x{height}" if width and height else "N/A"
        return await safe_edit_text(status,
            f" <b>{to_smallcaps('media information')}</b> \n\n"
            f"•  <b>{to_smallcaps('file name')}</b> : <code>{raw_name}</code>\n"
            f"•  <b>{to_smallcaps('file size')}</b> : <code>{file_size_str}</code>\n"
            f"•  <b>{to_smallcaps('mime type')}</b> : <code>{mime_type}</code>\n"
            f"• ⏱ <b>{to_smallcaps('duration')}</b> : <code>{dur_str}</code>\n"
            f"•  <b>{to_smallcaps('resolution')}</b> : <code>{res_str}</code>"
            f"{format_watermark()}"
        )

    container = info.get("container", "Unknown")
    dur_str = time_formatter(seconds=info.get("duration", 0))
    bitrate_str = f"{round(info.get('bitrate', 0) / 1000)} kbps" if info.get("bitrate") else "N/A"

    text = (
        f" <b>{to_smallcaps('ffprobe media information')}</b> \n\n"
        f" <b>{to_smallcaps('file')}</b> : <code>{raw_name}</code>\n"
        f" <b>{to_smallcaps('size')}</b> : <code>{file_size_str}</code>\n"
        f" <b>{to_smallcaps('container')}</b> : <code>{container}</code>\n"
        f"⏱ <b>{to_smallcaps('duration')}</b> : <code>{dur_str}</code>\n"
        f" <b>{to_smallcaps('overall bitrate')}</b> : <code>{bitrate_str}</code>\n\n"
    )

    if info.get("video_streams"):
        for i, v in enumerate(info["video_streams"], 1):
            text += (
                f" <b>{to_smallcaps(f'video stream #{i}')}</b> :\n"
                f"  •  <b>{to_smallcaps('codec')}</b> : <code>{v['codec']}</code> ({v['profile']})\n"
                f"  •  <b>{to_smallcaps('resolution')}</b> : <code>{v['width']}x{v['height']}</code> ({v['aspect_ratio']})\n"
                f"  •  <b>{to_smallcaps('pixel format')}</b> : <code>{v['pix_fmt']}</code>\n"
                f"  •  <b>{to_smallcaps('frame rate')}</b> : <code>{v['r_frame_rate']} fps</code>\n\n"
            )

    if info.get("audio_streams"):
        for i, a in enumerate(info["audio_streams"], 1):
            lang_val = a.get("language") or a.get("lang") or "Undetermined"
            text += (
                f" <b>{to_smallcaps(f'audio stream #{i}')}</b> :\n"
                f"  •  <b>{to_smallcaps('codec')}</b> : <code>{a['codec']}</code>\n"
                f"  •  <b>{to_smallcaps('channels')}</b> : <code>{a['channels']} ({a['channel_layout']})</code>\n"
                f"  •  <b>{to_smallcaps('sampling')}</b> : <code>{a['sample_rate']} Hz</code>\n"
                f"  •  <b>{to_smallcaps('language')}</b> : <code>{lang_val}</code>\n\n"
            )

    if info.get("subtitle_streams"):
        text += f" <b>{to_smallcaps('subtitles')}</b> :\n"
        for i, s in enumerate(info["subtitle_streams"], 1):
            lang_val = s.get("language") or s.get("lang") or "Undetermined"
            text += f"  • #{i} : <code>{s['codec']}</code> [{lang_val}] - {s['title']}\n"
        text += "\n"

    text += f" <b>{to_smallcaps('powered by')}</b> : [{Config.WATERMARK}]({Config.WATERMARK_URL})"
    btn = [[InlineKeyboardButton(f"🔙 {to_smallcaps('back')}", callback_data=f"back_to_media_{media_msg.id}"), InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home"), InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data="close_data")]]
    await safe_edit_text(status, text, reply_markup=InlineKeyboardMarkup(btn))

@Client.on_message(filters.command("search", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def search_command_handler(client: Client, message: Message):
    if len(message.command) < 2:
        return await safe_reply_text(message,
            f" <b>{to_smallcaps('usage')}</b> : <code>/search [keyword]</code>\n\n"
            f"• <b>{to_smallcaps('example')}</b> : <code>/search sample</code>\n\n"
            f" {to_smallcaps('searches your indexed stream files instantly.')}"
            f"{format_watermark()}"
        )

    query_str = message.text.split(None, 1)[1].strip()
    files = await file_repo.search_files(query_str, limit=10)

    if not files:
        return await safe_reply_text(message,
            f" <b>{to_smallcaps('no files found matching')}</b> : <code>{query_str}</code>\n\n"
            f" {to_smallcaps('try another search keyword.')}"
            f"{format_watermark()}"
        )

    text = f" <b>{to_smallcaps('search results for')}</b> : <code>{query_str}</code> \n\n"
    buttons = []
    for i, f in enumerate(files, 1):
        fname = f.get("file_name", "Media")
        fid = f.get("file_id")
        fsize = humanbytes(f.get("file_size", 0))
        text += f"{i}.  <b>{fname}</b> (<code>{fsize}</code>)\n"
        buttons.append([
            InlineKeyboardButton(f" {i}. {to_smallcaps('watch (4 players)')}", url=f"{Config.BASE_URL}/watch/{fid}"),
            InlineKeyboardButton(f"⬇ {to_smallcaps('download')}", url=f"{Config.BASE_URL}/dl/{fid}?raw=1"),
        ])

    text += format_watermark()
    await safe_reply_text(message, text, reply_markup=InlineKeyboardMarkup(buttons), link_preview_options=make_link_preview_options(True))

async def render_user_vault_view(client: Client, target_msg: Message, user_id: int, page: int = 0, is_edit: bool = True):
    per_page = 5
    page = max(0, int(page))
    skip = page * per_page
    files, total = await asyncio.gather(
        file_repo.get_user_files(user_id, skip=skip, limit=per_page),
        file_repo.get_user_files_count(user_id),
    )
    total_pages = max(1, (total + per_page - 1) // per_page)
    if page >= total_pages and total > 0:
        page = total_pages - 1
        skip = page * per_page
        files = await file_repo.get_user_files(user_id, skip=skip, limit=per_page)

    text = (
        f" <b>{to_smallcaps('private cloud file vault')}</b>  \n\n"
        f"•  <b>{to_smallcaps('user id')}</b> : <code>{user_id}</code>\n"
        f"•  <b>{to_smallcaps('indexed files')}</b> : <code>{total}</code> (Page <code>{page + 1}/{total_pages}</code>)\n\n"
    )
    buttons = []
    if not files:
        text += (
            f"ℹ _{to_smallcaps('your private vault is currently empty.')}_\n"
            f" {to_smallcaps('send or forward any video, audio, or document to index it with 4-player stream links!')}"
        )
    else:
        for idx, f in enumerate(files, start=skip + 1):
            fid = f.get("file_id", "")
            fname = (f.get("file_name") or "Media.mp4").replace("`", "'")
            fsize = humanbytes(f.get("file_size", 0))
            w_url = f"{Config.BASE_URL}/watch/{fid}"
            d_url = f"{Config.BASE_URL}/dl/{fid}?raw=1"
            text += f"<code>{idx}.</code>  <code>{fname[:42]}</code> (<code>{fsize}</code>)\n"
            buttons.append([
                InlineKeyboardButton(f" #{idx} {to_smallcaps('watch')}", url=w_url),
                InlineKeyboardButton(f"⬇ {to_smallcaps('dl')}", url=d_url),
                InlineKeyboardButton(" ᴛɢ", callback_data=f"pvt_vault#send_{fid}"),
                InlineKeyboardButton("", callback_data=f"pvt_vault#del_{fid}_{page}"),
            ])

    nav_row = []
    if page > 0:
        nav_row.append(InlineKeyboardButton(f"⬅ {to_smallcaps('prev')}", callback_data=f"pvt_vault#page_{page - 1}"))
    nav_row.append(InlineKeyboardButton(f"🔄 {to_smallcaps('refresh')}", callback_data=f"pvt_vault#page_{page}"))
    if skip + per_page < total:
        nav_row.append(InlineKeyboardButton(f"{to_smallcaps('next')} ", callback_data=f"pvt_vault#page_{page + 1}"))
    if nav_row:
        buttons.append(nav_row)

    if total > 0:
        buttons.append([
            InlineKeyboardButton(f" {to_smallcaps('export links (.txt)')}", callback_data="pvt_vault#export"),
            InlineKeyboardButton(f"🧹 {to_smallcaps('clear vault')}", callback_data="pvt_vault#clear_ask"),
        ])
    buttons.append([
        InlineKeyboardButton(f"📋 {to_smallcaps('presets & tasks')}", callback_data="pvt_dash#home"),
        InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home"),
        InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data="close_data"),
    ])
    text += format_watermark()
    if is_edit:
        await safe_edit_text(target_msg, text, reply_markup=InlineKeyboardMarkup(buttons), link_preview_options=make_link_preview_options(True))
    else:
        await safe_reply_text(target_msg, text, reply_markup=InlineKeyboardMarkup(buttons), link_preview_options=make_link_preview_options(True))

@Client.on_message(filters.command(["myfiles", "clearfiles"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def user_vault_cmd_handler(client: Client, message: Message):
    uid = message.from_user.id if message.from_user else 0
    cmd = message.command[0].lower()
    if cmd == "clearfiles":
        removed = await file_repo.clear_user_files(uid)
        return await safe_reply_text(
            message,
            f" <b>{to_smallcaps('cleared')} <code>{removed}</code> {to_smallcaps('files from your private vault!')}</b>{format_watermark()}",
        )
    await render_user_vault_view(client, message, uid, page=0, is_edit=False)

@Client.on_callback_query(filters.regex(r"^pvt_vault#(.+)$"))
async def user_vault_callback_handler(client: Client, query: CallbackQuery):
    uid = query.from_user.id if query.from_user else 0
    act = query.matches[0].group(1)

    if act.startswith("page_"):
        pg = int(act.split("_", 1)[1]) if act.split("_", 1)[1].isdigit() else 0
        await query.answer(f" ᴘᴀɢᴇ {pg + 1}")
        return await render_user_vault_view(client, query.message, uid, page=pg, is_edit=True)

    if act.startswith("send_"):
        fid = act.split("_", 1)[1]
        fdoc = await file_repo.get_file(fid)
        if not fdoc:
            return await query.answer(" ꜰɪʟᴇ ɴᴏᴛ ꜰᴏᴜɴᴅ ᴏʀ ʀᴇᴠᴏᴋᴇᴅ!", show_alert=True)
        await query.answer(" ꜱᴇɴᴅɪɴɢ ꜰɪʟᴇ ᴛᴏ ʏᴏᴜʀ ᴄʜᴀᴛ...")
        try:
            src_msg = await client.get_messages(int(fdoc["chat_id"]), int(fdoc["message_id"]))
            if src_msg and src_msg.media:
                await execute_with_floodwait(src_msg.copy, chat_id=query.message.chat.id)
                return
        except Exception as exc:
            pass
        return await query.answer(" ᴏʀɪɢɪɴᴀʟ ᴍᴇᴅɪᴀ ᴜɴᴀᴠᴀɪʟᴀʙʟᴇ ɪɴ ꜱᴛᴏʀᴀɢᴇ.", show_alert=True)

    if act.startswith("del_"):
        rem = act[4:]
        if "_" in rem:
            fid, pg_str = rem.rsplit("_", 1)
            pg = int(pg_str) if pg_str.isdigit() else 0
        else:
            fid, pg = rem, 0
        await file_repo.revoke_file(fid)
        await query.answer(" ꜰɪʟᴇ ʀᴇᴍᴏᴠᴇᴅ ꜰʀᴏᴍ ᴠᴀᴜʟᴛ!")
        return await render_user_vault_view(client, query.message, uid, page=pg, is_edit=True)

    if act == "export":
        files = await file_repo.get_user_files(uid, skip=0, limit=250)
        if not files:
            return await query.answer("ℹ ɴᴏ ꜰɪʟᴇꜱ ᴛᴏ ᴇxᴘᴏʀᴛ!", show_alert=True)
        await query.answer(" ᴇxᴘᴏʀᴛɪɴɢ ʟɪɴᴋꜱ...")
        lines = [f"# MMW BOTZ — Private Cloud Vault Export (User {uid})", ""]
        for i, f in enumerate(files, 1):
            fid = f.get("file_id")
            fname = f.get("file_name", "Media.mp4")
            fsize = humanbytes(f.get("file_size", 0))
            lines.append(
                f"{i}. {fname} ({fsize})\n"
                f"   Watch (4 Players): {Config.BASE_URL}/watch/{fid}\n"
                f"   Direct Download  : {Config.BASE_URL}/dl/{fid}?raw=1\n"
            )
        bio = io.BytesIO("\n".join(lines).encode("utf-8"))
        bio.name = f"MMW_Vault_Links_{uid}.txt"
        await execute_with_floodwait(
            query.message.reply_document,
            document=bio,
            caption=f" <b>{to_smallcaps('exported')} <code>{len(files)}</code> {to_smallcaps('stream & download links!')}</b>{format_watermark()}",
        )
        return

    if act == "clear_ask":
        await query.answer()
        return await safe_edit_text(
            query.message,
            f" <b>{to_smallcaps('confirm clear all vault files?')}</b> \n\n"
            f"{to_smallcaps('this will revoke all your saved stream links in the vault.')}{format_watermark()}",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(f"🧹 {to_smallcaps('yes, clear all')}", callback_data="pvt_vault#clear_do"),
                    InlineKeyboardButton(f"❌ {to_smallcaps('cancel')}", callback_data="pvt_vault#page_0"),
                ]
            ]),
        )

    if act == "clear_do":
        removed = await file_repo.clear_user_files(uid)
        await query.answer(f" ᴄʟᴇᴀʀᴇᴅ {removed} ꜰɪʟᴇꜱ!", show_alert=True)
        return await render_user_vault_view(client, query.message, uid, page=0, is_edit=True)

async def render_user_dashboard_view(target_msg: Message, user_id: int, first_name: str = "User", is_edit: bool = True):
    u, total_files = await asyncio.gather(
        user_repo.get_or_create(user_id, first_name),
        file_repo.get_user_files_count(user_id),
    )
    user_tasks = [t for t in task_manager.get_user_tasks(user_id) if not t.is_cancelled]
    comp_cnt = sum(1 for t in user_tasks if str(getattr(t, "task_type", "")).lower() == "compress")
    ren_cnt = sum(1 for t in user_tasks if str(getattr(t, "task_type", "")).lower() == "rename")
    other_cnt = max(0, len(user_tasks) - comp_cnt - ren_cnt)
    tor_cnt = 0
    try:
        from plugins.torrent import _ACTIVE_TORRENT_TASKS, _ADDER_SESSIONS
        tor_cnt = sum(1 for v in _ACTIVE_TORRENT_TASKS.values() if int(v.get("user_id") or 0) == int(user_id))
        tor_cnt += sum(1 for k in _ADDER_SESSIONS.keys() if int(k[1]) == int(user_id))
    except Exception:
        pass
    fwd_cnt = 0
    try:
        from plugins.forward import SHIFT_JOBS
        fwd_cnt = sum(1 for j in SHIFT_JOBS.values() if int(getattr(j, "owner_id", 0) or 0) == int(user_id) and j.phase in ("ready", "scanning", "running", "paused"))
    except Exception:
        pass
    fwdp_cnt = 0
    try:
        from plugins.forward_panel import _FWD_JOBS, _UNEQUIFY_JOBS
        fwdp_cnt = sum(1 for j in _FWD_JOBS.values() if int(getattr(j, "user_id", 0) or 0) == int(user_id) and j.status == "running")
        if user_id in _UNEQUIFY_JOBS:
            fwdp_cnt += 1
    except Exception:
        pass
    total_active = comp_cnt + ren_cnt + other_cnt + tor_cnt + fwd_cnt + fwdp_cnt
    preset = str(u.get("compression_preset") or "turbo").lower()
    res = str(u.get("resolution") or "720p").lower()
    tpl = u.get("rename_format") or "{prefix}{filename}{suffix}.{ext}"
    prefix = u.get("prefix") or "None"
    suffix = u.get("suffix") or "None"
    auto_ren = "🟢 ON" if u.get("auto_rename") else "🔴 OFF"
    auto_comp = "🟢 ON" if u.get("auto_compress") else "🔴 OFF"
    auto_str = "🟢 ON" if u.get("auto_stream", False) else "⚡ ON-DEMAND"

    text = (
        f"🎛 <b>{to_smallcaps('personal media, preset & task studio')}</b>\n\n"
        f"• 👤 <b>{to_smallcaps('user')}</b> : <code>{first_name}</code> (<code>{user_id}</code>)\n"
        f"• 📂 <b>{to_smallcaps('vault files')}</b> : <code>{total_files}</code> │ ⚡ <b>{to_smallcaps('active tasks')}</b> : <code>{total_active}</code>\n"
        f"• 📊 <b>{to_smallcaps('live tasks')}</b> : <code>🧲 {tor_cnt} • 🗜 {comp_cnt} • ✏️ {ren_cnt} • ⏩ {fwd_cnt} • 🚀 {fwdp_cnt}</code>\n"
        f"• ⚙️ <b>{to_smallcaps('default ffmpeg preset')}</b> : <code>{preset.upper()}</code> (<code>{res}</code>)\n"
        f"• ✏️ <b>{to_smallcaps('rename format')}</b> : <code>{tpl}</code>\n"
        f"• 🏷 <b>{to_smallcaps('prefix / suffix')}</b> : <code>{prefix}</code> / <code>{suffix}</code>\n"
        f"• 🤖 <b>{to_smallcaps('auto modes')}</b> : <code>Rename: {auto_ren} • Compress: {auto_comp} • Stream: {auto_str}</code>\n\n"
        f"💡 <b>{to_smallcaps('tap below to switch presets or stop all torrent, compress, rename & forward tasks:')}</b>"
        f"{format_watermark()}"
    )

    buttons = [
        [
            InlineKeyboardButton(f"{'✅ ' if preset == 'hyper' else ''}ʜʏᴘᴇʀ", callback_data="pvt_preset#hyper"),
            InlineKeyboardButton(f"{'✅ ' if preset == 'turbo' else ''}ᴛᴜʀʙᴏ", callback_data="pvt_preset#turbo"),
            InlineKeyboardButton(f"{'✅ ' if preset == 'superfast' else ''}ꜱᴜᴘᴇʀꜰᴀꜱᴛ", callback_data="pvt_preset#superfast"),
            InlineKeyboardButton(f"{'✅ ' if preset == 'hevc' else ''}ʜ.265", callback_data="pvt_preset#hevc"),
        ],
        [
            InlineKeyboardButton(f"{'✅ ' if res == '360p' else ''}360p", callback_data="pvt_res#360p"),
            InlineKeyboardButton(f"{'✅ ' if res == '480p' else ''}480p", callback_data="pvt_res#480p"),
            InlineKeyboardButton(f"{'✅ ' if res == '720p' else ''}720p", callback_data="pvt_res#720p"),
            InlineKeyboardButton(f"{'✅ ' if res == '1080p' else ''}1080p", callback_data="pvt_res#1080p"),
        ],
        [
            InlineKeyboardButton(f"📂 {to_smallcaps('open file vault')}", callback_data="pvt_vault#page_0"),
            InlineKeyboardButton(f"🛑 {to_smallcaps('stop my tasks')} ({total_active})", callback_data="pvt_dash#cancel_all"),
        ],
        [
            InlineKeyboardButton(f"⚙️ {to_smallcaps('all settings')}", callback_data="nav_settings"),
            InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home"),
            InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data="close_data"),
        ],
    ]
    if is_edit:
        await safe_edit_text(target_msg, text, reply_markup=InlineKeyboardMarkup(buttons))
    else:
        await safe_reply_text(target_msg, text, reply_markup=InlineKeyboardMarkup(buttons))

@Client.on_message(filters.command(["myprofile", "preset"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def user_dashboard_cmd_handler(client: Client, message: Message):
    user = message.from_user
    uid = user.id if user else 0
    fname = user.first_name if user else "User"
    cmd = message.command[0].lower()
    if cmd in ("preset", "setpreset") and len(message.command) > 1:
        arg = message.command[1].strip().lower()
        if arg in ("hyper", "turbo", "ultrafast", "superfast", "veryfast", "fast", "hevc"):
            await user_repo.update_user(uid, {"compression_preset": arg})
        elif arg in ("360p", "480p", "720p", "1080p"):
            await user_repo.update_user(uid, {"resolution": arg})
    await render_user_dashboard_view(message, uid, fname, is_edit=False)

@Client.on_callback_query(filters.regex(r"^pvt_(dash|preset|res)#(.+)$"))
async def user_dashboard_cb_handler(client: Client, query: CallbackQuery):
    user = query.from_user
    uid = user.id if user else 0
    fname = user.first_name if user else "User"
    kind = query.matches[0].group(1)
    val = query.matches[0].group(2)

    if kind == "preset":
        await user_repo.update_user(uid, {"compression_preset": val})
        await query.answer(f" ᴘʀᴇꜱᴇᴛ ꜱᴇᴛ ᴛᴏ {val.upper()}!")
    elif kind == "res":
        await user_repo.update_user(uid, {"resolution": val})
        await query.answer(f" ʀᴇꜱᴏʟᴜᴛɪᴏɴ ꜱᴇᴛ ᴛᴏ {val.upper()}!")
    elif kind == "dash" and val == "cancel_all":
        cancelled = await task_manager.cancel_user_tasks(uid)
        try:
            from plugins.torrent import stop_user_torrent_tasks
            cancelled += await stop_user_torrent_tasks(uid)
        except Exception:
            pass
        try:
            from plugins.forward import SHIFT_JOBS, USER_ACTIVE_SHIFT
            for jid, job in list(SHIFT_JOBS.items()):
                if int(getattr(job, "owner_id", 0) or 0) == int(uid):
                    job.stop_event.set()
                    job.pause_event.set()
                    job.phase = "stopped"
                    if job.worker_task and not job.worker_task.done():
                        job.worker_task.cancel()
                    SHIFT_JOBS.pop(jid, None)
                    cancelled += 1
            USER_ACTIVE_SHIFT.pop(uid, None)
        except Exception:
            pass
        try:
            from plugins.forward_panel import _FWD_JOBS, _ACTIVE_FWD_LOCKS, _TARGET_CHAT_LOCKS, _UNEQUIFY_JOBS, _USER_STATES
            for jid, job in list(_FWD_JOBS.items()):
                if int(getattr(job, "user_id", 0) or 0) == int(uid):
                    job.cancel_event.set()
                    job.status = "cancelled"
                    if job.worker_task and not job.worker_task.done():
                        job.worker_task.cancel()
                    _TARGET_CHAT_LOCKS.pop(getattr(job, "target_id", None), None)
                    _FWD_JOBS.pop(jid, None)
                    cancelled += 1
            _ACTIVE_FWD_LOCKS.pop(uid, None)
            uj = _UNEQUIFY_JOBS.pop(uid, None)
            if uj and uj.get("cancel"):
                uj["cancel"].set()
                cancelled += 1
            _USER_STATES.pop(uid, None)
        except Exception:
            pass
        try:
            from plugins.core_db import task_repo
            pend_st = [
                "queued", "running", "downloading", "downloaded", "encoding",
                "encoded", "uploading", "forwarding", "scanning", "interrupted", "retrying",
            ]
            cancelled += len(await task_repo.clear_tasks(user_id=uid, statuses=pend_st, mark_cancelled=True))
        except Exception:
            pass
        await query.answer(f"🛑 {to_smallcaps(f'stopped {cancelled} active & pending task(s)!')}", show_alert=True)
    else:
        await query.answer(" ᴘʀᴇꜱᴇᴛ & ᴛᴀꜱᴋ ꜱᴛᴜᴅɪᴏ")

    await render_user_dashboard_view(query.message, uid, fname, is_edit=True)
