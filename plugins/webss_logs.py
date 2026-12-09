from pyrogram import Client, filters, enums
from pyrogram.types import Message, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup
import asyncio
import requests
try:
    import aiohttp
except ImportError:
    aiohttp = None
import os
import io
import html
import ipaddress
import logging
from io import BytesIO
from typing import Optional, Tuple
from urllib.parse import urlparse
from info import *
from utils import (
    LOG_FILE_PATH,
    redact_secrets,
    is_admin_sync,
    setup_logging,
    get_expanded_logs,
    get_log_analytics,
    safe_edit_message,
)
from plugins.core_utils import safe_reply_text, execute_with_floodwait, MEMORY_LOGS, make_link_preview_options

setup_logging()
logger = logging.getLogger("GokuWebLogs")


HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Content-Type": "application/json",
}


def _is_safe_public_url(raw_url: str) -> bool:
    """Validate URL scheme and block localhost/private-network SSRF targets."""
    try:
        parsed = urlparse(raw_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return False
        host = (parsed.hostname or "").strip().lower().rstrip(".")
        if not host or host in ("localhost", "localhost.localdomain", "127.0.0.1", "0.0.0.0", "::1"):
            return False
        if host.endswith((".local", ".internal", ".localhost")):
            return False
        try:
            ip = ipaddress.ip_address(host)
            if (
                ip.is_private
                or ip.is_loopback
                or ip.is_link_local
                or ip.is_multicast
                or ip.is_reserved
                or ip.is_unspecified
            ):
                return False
        except ValueError:
            pass
        return True
    except Exception:
        return False


async def paste_to_pasty(content: str, extension: str = "txt") -> Tuple[bool, Optional[str], Optional[str]]:
    """Upload text to pasty.lus.pm. Returns (success, url, raw_url)."""
    url = "https://pasty.lus.pm/api/v1/pastes"
    payload = {"content": content}
    try:
        if aiohttp is None:
            def _sync_paste():
                r = requests.post(url, json=payload, headers=HEADERS, timeout=10)
                return r.status_code, (r.json() if r.status_code == 200 else {})
            st, data = await asyncio.to_thread(_sync_paste)
            if st != 200 or not data.get('id'):
                return False, None, None
            pid = data['id']
            return True, f'https://pasty.lus.pm/{pid}.{extension}', f'https://pasty.lus.pm/{pid}/raw'
        async with aiohttp.ClientSession(headers=HEADERS, timeout=aiohttp.ClientTimeout(total=10)) as session:
            async with session.post(url, json=payload) as resp:
                if resp.status != 200:
                    return False, None, None
                data = await resp.json()
                paste_id = data.get("id")
                if not paste_id:
                    return False, None, None
                paste_url = f"https://pasty.lus.pm/{paste_id}.{extension}"
                raw_url = f"https://pasty.lus.pm/{paste_id}/raw"
                return True, paste_url, raw_url
    except Exception:
        return False, None, None


@Client.on_message(filters.command("web", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def web_cmd(client: Client, message: Message):
    args = message.command
    if len(args) == 1:
        return await safe_reply_text(message, 
            " <b>ᴜꜱᴀɢᴇ:</b>\n"
            "• <code>/web &lt;url&gt;</code>\n"
            "• <code>/web d &lt;url&gt;</code>\n"
            "• <code>/web d2 &lt;url&gt;</code>\n"
            "• <code>/web pl &lt;url&gt;</code>",
            parse_mode=enums.ParseMode.HTML,
        )

    if len(args) == 2:
        subcmd = "normal"
        url = args[1]
    else:
        subcmd = args[1].lower()
        url = args[2]

    if not _is_safe_public_url(url):
        return await safe_reply_text(message, " <b>ɪɴᴠᴀʟɪᴅ ᴏʀ ʀᴇꜱᴛʀɪᴄᴛᴇᴅ ᴜʀʟ.</b> ᴜꜱᴇ ᴀ ᴠᴀʟɪᴅ <code>https://</code> ᴜʀʟ.", parse_mode=enums.ParseMode.HTML)

    logger.info(" /web ɪɴᴠᴏᴋᴇᴅ › ᴜꜱᴇʀ=%s ᴍᴏᴅᴇ=%s ᴜʀʟ=%s", message.from_user.id if message.from_user else 0, subcmd, url)
    status_msg = await safe_reply_text(message, " <b>ꜰᴇᴛᴄʜɪɴɢ ᴜʀʟ...</b>", parse_mode=enums.ParseMode.HTML)

    try:
        resp = await asyncio.to_thread(requests.get, url, timeout=10)
        resp.raise_for_status()
        raw_text = resp if isinstance(resp, str) else (await resp.text() if callable(getattr(resp, 'text', None)) else str(getattr(resp, 'text', '') or ''))

        if len(raw_text) > 5 * 1024 * 1024:
            await safe_edit_message(status_msg, " <b>ᴛᴇxᴛ ᴛᴏᴏ ʟᴀʀɢᴇ</b> (&gt;5ᴍʙ). ᴄᴀɴ'ᴛ ꜰᴇᴛᴄʜ.", parse_mode=enums.ParseMode.HTML)
            return

        escaped_text = raw_text
        text_len = len(escaped_text)
        MAX_MSG_LEN = 3800

        if subcmd in ("d", "d2"):
            file_stream = io.BytesIO(escaped_text.encode("utf-8"))
            file_stream.name = "response.txt" if subcmd == "d" else "web_preview.txt"
            await status_msg.delete()
            await message.reply_document(
                document=file_stream,
                caption=f" <b>ꜰᴇᴛᴄʜᴇᴅ ᴜʀʟ:</b> <code>{html.escape(url)}</code>",
                parse_mode=enums.ParseMode.HTML,
            )

        elif subcmd == "pl":
            if text_len <= MAX_MSG_LEN:
                await safe_edit_message(status_msg, 
                    f" <b>ꜰᴇᴛᴄʜᴇᴅ ᴜʀʟ:</b>\n<code>{html.escape(url)}</code>\n\n"
                    f" <b>ᴘʀᴇᴠɪᴇᴡ:</b>\n<pre>{html.escape(escaped_text)}</pre>",
                    parse_mode=enums.ParseMode.HTML,
                    link_preview_options=make_link_preview_options(),
                )
            else:
                success, paste_url, raw_url = await paste_to_pasty(escaped_text, "html")
                if success:
                    await safe_edit_message(status_msg, 
                        f" <b>ꜰᴇᴛᴄʜᴇᴅ ᴜʀʟ:</b>\n<code>{html.escape(url)}</code>\n\n"
                        f" <b>ᴄᴏɴᴛᴇɴᴛ ᴛᴏᴏ ʟᴏɴɢ</b> — ᴜᴘʟᴏᴀᴅᴇᴅ ᴛᴏ ᴘᴀꜱᴛʏ:\n\n"
                        f" <b>ʟɪɴᴋ:</b> <a href='{paste_url}'>ᴏᴘᴇɴ ʜᴇʀᴇ</a>\n"
                        f" <b>ʀᴀᴡ:</b> <a href='{raw_url}'>ᴏᴘᴇɴ ʜᴇʀᴇ</a>",
                        parse_mode=enums.ParseMode.HTML,
                        link_preview_options=make_link_preview_options(),
                    )
                else:
                    file_stream = io.BytesIO(escaped_text.encode("utf-8"))
                    file_stream.name = "web_content.txt"
                    await status_msg.delete()
                    await message.reply_document(
                        document=file_stream,
                        caption=f" <b>ᴜʀʟ:</b> <code>{html.escape(url)}</code>",
                        parse_mode=enums.ParseMode.HTML,
                    )
        else:
            if text_len <= MAX_MSG_LEN:
                await safe_edit_message(status_msg, 
                    f" <b>ꜰᴇᴛᴄʜᴇᴅ ᴜʀʟ:</b>\n<code>{html.escape(url)}</code>\n\n"
                    f" <b>ᴘʀᴇᴠɪᴇᴡ:</b>\n<pre>{html.escape(escaped_text)}</pre>",
                    parse_mode=enums.ParseMode.HTML,
                    link_preview_options=make_link_preview_options(),
                )
            else:
                file_stream = io.BytesIO(escaped_text.encode("utf-8"))
                file_stream.name = "web_content.txt"
                await status_msg.delete()
                await message.reply_document(
                    document=file_stream,
                    caption=f" <b>ᴜʀʟ:</b> <code>{html.escape(url)}</code>",
                    parse_mode=enums.ParseMode.HTML,
                )

    except requests.exceptions.Timeout:
        await safe_edit_message(status_msg, " <b>ꜰᴀɪʟᴇᴅ:</b> ʀᴇǫᴜᴇꜱᴛ ᴛɪᴍᴇᴅ ᴏᴜᴛ.", parse_mode=enums.ParseMode.HTML)
    except requests.exceptions.RequestException as e:
        await safe_edit_message(status_msg, f" <b>ꜰᴀɪʟᴇᴅ:</b> ɴᴇᴛᴡᴏʀᴋ ᴇʀʀᴏʀ — <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)
    except Exception as e:
        await safe_edit_message(status_msg, f" <b>ꜰᴀɪʟᴇᴅ:</b> <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("webi", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def web_cmdi(client: Client, message: Message):
    args = message.command
    if len(args) < 2:
        return await safe_reply_text(message, " <b>ᴜꜱᴀɢᴇ:</b> <code>/webi &lt;url&gt;</code>", parse_mode=enums.ParseMode.HTML)

    url = args[1]
    if not _is_safe_public_url(url):
        return await safe_reply_text(message, " <b>ɪɴᴠᴀʟɪᴅ ᴏʀ ʀᴇꜱᴛʀɪᴄᴛᴇᴅ ᴜʀʟ.</b>", parse_mode=enums.ParseMode.HTML)

    logger.info(" /webi ɪɴᴠᴏᴋᴇᴅ › ᴜꜱᴇʀ=%s ᴜʀʟ=%s", message.from_user.id if message.from_user else 0, url)
    status_msg = await safe_reply_text(message, " <b>ꜰᴇᴛᴄʜɪɴɢ ᴜʀʟ...</b>", parse_mode=enums.ParseMode.HTML)

    try:
        max_bytes = 5 * 1024 * 1024
        if aiohttp is not None:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
                async with session.get(url) as resp:
                    if resp.status != 200:
                        await safe_edit_message(status_msg,
                            f" <b>ꜰᴀɪʟᴇᴅ:</b> ʜᴛᴛᴘ {resp.status} — {resp.reason}",
                            parse_mode=enums.ParseMode.HTML,
                        )
                        return
                    raw_bytes = await resp.content.read(max_bytes + 1)
                    if len(raw_bytes) > max_bytes:
                        await safe_edit_message(status_msg, " <b>ᴛᴇxᴛ ᴛᴏᴏ ʟᴀʀɢᴇ</b> (&gt;5ᴍʙ). ᴄᴀɴ'ᴛ ꜰᴇᴛᴄʜ.", parse_mode=enums.ParseMode.HTML)
                        return
                    encoding = resp.charset or "utf-8"
                    raw_text = raw_bytes.decode(encoding, errors="replace")
        else:
            def _sync_fetch():
                with requests.get(url, timeout=10, stream=True) as r:
                    if r.status_code != 200:
                        return r.status_code, r.reason or "Error", None
                    chunks = []
                    total = 0
                    for chunk in r.iter_content(chunk_size=65536):
                        if not chunk:
                            continue
                        total += len(chunk)
                        if total > max_bytes:
                            return 200, "TOO_LARGE", None
                        chunks.append(chunk)
                    return 200, "OK", b"".join(chunks).decode(r.encoding or "utf-8", errors="replace")
            st_code, reason_txt, raw_text = await asyncio.to_thread(_sync_fetch)
            if st_code != 200:
                await safe_edit_message(status_msg,
                    f" <b>ꜰᴀɪʟᴇᴅ:</b> ʜᴛᴛᴘ {st_code} — {reason_txt}",
                    parse_mode=enums.ParseMode.HTML,
                )
                return
            if raw_text is None:
                await safe_edit_message(status_msg, " <b>ᴛᴇxᴛ ᴛᴏᴏ ʟᴀʀɢᴇ</b> (&gt;5ᴍʙ). ᴄᴀɴ'ᴛ ꜰᴇᴛᴄʜ.", parse_mode=enums.ParseMode.HTML)
                return

        escaped_text = html.escape(raw_text)
        text_len = len(escaped_text)
        MAX_MSG_LEN = 3800

        if text_len <= MAX_MSG_LEN:
            await safe_edit_message(status_msg, 
                f" <b>ꜰᴇᴛᴄʜᴇᴅ ᴜʀʟ:</b>\n<code>{html.escape(url)}</code>\n\n"
                f" <b>ᴘʀᴇᴠɪᴇᴡ:</b>\n<pre>{escaped_text}</pre>",
                parse_mode=enums.ParseMode.HTML,
                link_preview_options=make_link_preview_options(),
            )
        else:
            success, paste_url, raw_url = await paste_to_pasty(raw_text, "html")
            if success:
                await safe_edit_message(status_msg, 
                    f" <b>ꜰᴇᴛᴄʜᴇᴅ ᴜʀʟ:</b>\n<code>{html.escape(url)}</code>\n\n"
                    " <b>ᴄᴏɴᴛᴇɴᴛ ᴛᴏᴏ ʟᴏɴɢ</b> — ᴜᴘʟᴏᴀᴅᴇᴅ ᴛᴏ ᴘᴀꜱᴛʏ:\n\n"
                    f" <b>ʟɪɴᴋ:</b> <a href='{paste_url}'>ᴏᴘᴇɴ ʜᴇʀᴇ</a>\n"
                    f" <b>ʀᴀᴡ:</b> <a href='{raw_url}'>ᴏᴘᴇɴ ʜᴇʀᴇ</a>",
                    parse_mode=enums.ParseMode.HTML,
                    link_preview_options=make_link_preview_options(),
                )
            else:
                file_stream = io.BytesIO(raw_text.encode("utf-8"))
                file_stream.name = "web_content.txt"
                await status_msg.delete()
                await message.reply_document(
                    document=file_stream,
                    caption=f" <b>ᴜʀʟ:</b> <code>{html.escape(url)}</code>",
                    parse_mode=enums.ParseMode.HTML,
                )

    except asyncio.TimeoutError:
        await safe_edit_message(status_msg, " <b>ꜰᴀɪʟᴇᴅ:</b> ʀᴇǫᴜᴇꜱᴛ ᴛɪᴍᴇᴅ ᴏᴜᴛ.", parse_mode=enums.ParseMode.HTML)
    except Exception as e:
        await safe_edit_message(status_msg, f" <b>ꜰᴀɪʟᴇᴅ:</b> <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command(["webss", "fwebss"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def webss_cmd(client: Client, message: Message):
    cmd = message.command[0].lower()
    if len(message.command) < 2:
        return await safe_reply_text(message, f" <b>ᴜꜱᴀɢᴇ:</b> <code>/{cmd} &lt;url&gt;</code>", parse_mode=enums.ParseMode.HTML)

    url = message.command[1]
    if not _is_safe_public_url(url):
        return await safe_reply_text(message, " <b>ɪɴᴠᴀʟɪᴅ ᴏʀ ʀᴇꜱᴛʀɪᴄᴛᴇᴅ ᴜʀʟ.</b>", parse_mode=enums.ParseMode.HTML)

    logger.info(" /%s ɪɴᴠᴏᴋᴇᴅ › ᴜꜱᴇʀ=%s ᴜʀʟ=%s", cmd, message.from_user.id if message.from_user else 0, url)
    progress_msg = await safe_reply_text(message, "⏳ <b>ɢᴇɴᴇʀᴀᴛɪɴɢ ᴡᴇʙ ꜱᴄʀᴇᴇɴꜱʜᴏᴛ...</b>", parse_mode=enums.ParseMode.HTML)

    try:
        if cmd == "fwebss":
            screenshot_url = f"https://image.thum.io/get/width/1280/crop/768/noanimate/{url}"
        else:
            screenshot_url = f"https://image.thum.io/get/fullpage/{url}"
        response = await asyncio.to_thread(requests.get, screenshot_url, timeout=20)

        if response.status_code != 200:
            return await safe_edit_message(progress_msg, " <b>ꜰᴀɪʟᴇᴅ:</b> ᴄᴏᴜʟᴅɴ'ᴛ ꜰᴇᴛᴄʜ ꜱᴄʀᴇᴇɴꜱʜᴏᴛ.", parse_mode=enums.ParseMode.HTML)

        img = BytesIO(response.content)
        img.name = "screenshot.jpg"

        await message.reply_photo(
            photo=img,
            caption=(
                f" <b>ꜰᴇᴛᴄʜᴇᴅ ᴜʀʟ:</b> <code>{html.escape(url)}</code>\n"
                " <b>ꜱᴄʀᴇᴇɴꜱʜᴏᴛ ʀᴇᴀᴅʏ!</b> "
            ),
            parse_mode=enums.ParseMode.HTML,
        )
        await progress_msg.delete()

    except Exception as e:
        await safe_edit_message(progress_msg, f" <b>ꜰᴀɪʟᴇᴅ:</b> <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)


def build_logs_markup(active_mode: str = "all", lines_count: int = 50) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                f"{' ' if lines_count == 35 else ''} 35 ʟɪɴᴇꜱ",
                callback_data=f"logs_act#view_{active_mode}_35",
            ),
            InlineKeyboardButton(
                f"{' ' if lines_count == 65 else ''} 65 ʟɪɴᴇꜱ",
                callback_data=f"logs_act#view_{active_mode}_65",
            ),
            InlineKeyboardButton(
                f"{' ' if lines_count >= 120 else ''} 120 ᴍᴀx",
                callback_data=f"logs_act#view_{active_mode}_120",
            ),
        ],
        [
            InlineKeyboardButton(
                f"{' ' if active_mode == 'all' else ''} ᴀʟʟ",
                callback_data=f"logs_act#view_all_{lines_count}",
            ),
            InlineKeyboardButton(
                f"{'• ' if active_mode == 'err' else ''}ᴇʀʀᴏʀꜱ",
                callback_data=f"logs_act#view_err_{lines_count}",
            ),
            InlineKeyboardButton(
                f"{'• ' if active_mode == 'mega' else ''}ᴍᴇɢᴀ ʟᴏɢꜱ",
                callback_data=f"logs_act#view_mega_{lines_count}",
            ),
            InlineKeyboardButton(
                f"{' ' if active_mode == 'flood' else ''} ꜰʟᴏᴏᴅ",
                callback_data=f"logs_act#view_flood_{lines_count}",
            ),
            InlineKeyboardButton(
                f"{' ' if active_mode == 'media' else ''} ᴍᴇᴅɪᴀ",
                callback_data=f"logs_act#view_media_{lines_count}",
            ),
            InlineKeyboardButton(
                f"{' ' if active_mode == 'tasks' else ''} ᴛᴀꜱᴋꜱ",
                callback_data=f"logs_act#view_tasks_{lines_count}",
            ),
        ],
        [
            InlineKeyboardButton(" ʟᴏɢ & ꜰʟᴏᴏᴅ ꜱᴛᴀᴛꜱ", callback_data="logs_act#stats"),
            InlineKeyboardButton(" ᴛᴀꜱᴋ ʀᴇᴄᴏᴠᴇʀʏ", callback_data="task_rec#report"),
            InlineKeyboardButton(" ᴡᴇʙ ᴘᴀꜱᴛᴇ", callback_data="logs_act#paste"),
        ],
        [
            InlineKeyboardButton(" ᴅᴏᴡɴʟᴏᴀᴅ ꜰᴜʟʟ ʟᴏɢꜱ", callback_data="logs_act#download"),
            InlineKeyboardButton(" ᴄʟᴇᴀʀ ʟᴏɢꜱ", callback_data="logs_act#confirm_clear"),
        ],
        [
            InlineKeyboardButton(" ʀᴇꜰʀᴇꜱʜ", callback_data=f"logs_act#refresh_{active_mode}_{lines_count}"),
            InlineKeyboardButton(" ᴀᴅᴍɪɴ ᴘᴀɴᴇʟ", callback_data="adm_panel#home"),
            InlineKeyboardButton(" ᴄʟᴏꜱᴇ", callback_data="logs_act#close"),
        ],
    ])


def _render_logs_header(mode: str, lines_count: int) -> str:
    stats = get_log_analytics()
    fw = stats.get("floodwait_solver", {})
    tr = stats.get("task_recovery", {})
    mode_labels = {
        "all": "ᴀʟʟ ʟᴏɢꜱ",
        "err": "ᴇʀʀᴏʀꜱ & ᴡᴀʀɴɪɴɢꜱ",
        "mega": "ᴍᴇɢᴀ ᴇʀʀᴏʀ ʟᴏɢꜱ & ᴛʀᴀᴄᴇʙᴀᴄᴋꜱ",
        "flood": "ꜰʟᴏᴏᴅᴡᴀɪᴛ ꜱᴏʟᴠᴇʀ",
        "media": "ᴍᴇᴅɪᴀ / ꜰꜰᴍᴘᴇɢ / ꜱᴛʀᴇᴀᴍ",
        "tasks": "ᴛᴀꜱᴋ ʀᴇᴄᴏᴠᴇʀʏ & ǫᴜᴇᴜᴇ",
    }
    label = mode_labels.get(mode, mode.upper())
    return (
        f" <b>ᴇxᴘᴀɴᴅᴇᴅ ᴘʀᴏ ʟᴏɢ ᴄᴏɴꜱᴏʟᴇ ({label} • ʟᴀꜱᴛ {lines_count})</b> \n"
        f"•  <b>ᴛᴏᴛᴀʟ:</b> <code>{stats['total_lines']}</code> │ "
        f" <b>ᴡᴀʀɴ:</b> <code>{stats['warning_count']}</code> │ "
        f" <b>ᴇʀʀ:</b> <code>{stats['error_count']}</code> │ "
        f" <b>ꜰʟᴏᴏᴅꜱ:</b> <code>{fw.get('total_events', 0)}</code> │ "
        f" <b>ᴛᴀꜱᴋꜱ:</b> <code>{tr.get('completed_tasks', 0)}/{tr.get('total_tasks_detected', tr.get('total_detected', 0))}</code>\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n"
    )


@Client.on_message(
    filters.command(
        ["logs", "megalogs", "errorlogs", "floodlogs", "medialogs", "logstats"],
        prefixes=COMMAND_PREFIXES,
    )
    & filters.incoming,
    group=-1,
)
async def handle_logs_cmds(client: Client, message: Message):
    user_id = message.from_user.id if message.from_user else None
    if not user_id or not is_admin_sync(user_id):
        return

    cmd = message.command[0].lower()
    logger.info(" /%s ɪɴᴠᴏᴋᴇᴅ › ᴀᴅᴍɪɴ=%s ᴀʀɢꜱ=%s", cmd, user_id, message.command[1:])

    has_file = os.path.isfile(LOG_FILE_PATH) and os.path.getsize(LOG_FILE_PATH) > 0
    if not has_file and not MEMORY_LOGS:
        await safe_reply_text(
            message,
            "ℹ <b>ʟᴏɢ ꜰɪʟᴇ ɪꜱ ᴄᴜʀʀᴇɴᴛʟʏ ᴇᴍᴘᴛʏ ᴏʀ ɴᴏᴛ ꜰᴏᴜɴᴅ.</b>",
            parse_mode=enums.ParseMode.HTML,
        )
        message.stop_propagation()
        return

    if cmd == "log":
        status_msg = await safe_reply_text(message, "⏳ <b>ᴘʀᴇᴘᴀʀɪɴɢ ꜰᴜʟʟ ᴇxᴘᴀɴᴅᴇᴅ ʟᴏɢ ꜰɪʟᴇ...</b>", parse_mode=enums.ParseMode.HTML)
        try:
            if has_file:
                with open(LOG_FILE_PATH, "r", encoding="utf-8", errors="ignore") as f:
                    redacted_full = redact_secrets(f.read())
            else:
                redacted_full = redact_secrets("\n".join(MEMORY_LOGS))

            bio = io.BytesIO(redacted_full.encode("utf-8"))
            bio.name = "TelegramBot_Expanded_Logs.txt"
            stats = get_log_analytics()
            fw = stats["floodwait_solver"]

            caption = (
                " <b>ᴍᴍᴡ ᴘʀᴏ ᴇxᴘᴀɴᴅᴇᴅ ᴀᴘᴘʟɪᴄᴀᴛɪᴏɴ ʟᴏɢꜱ</b> \n\n"
                f"•  <b>ᴛᴏᴛᴀʟ ʟɪɴᴇꜱ:</b> <code>{stats['total_lines']}</code>\n"
                f"•  <b>ꜱɪᴢᴇ:</b> <code>{len(redacted_full) / 1024:.2f} ᴋʙ</code>\n"
                f"•  <b>ᴡᴀʀɴɪɴɢꜱ / ᴇʀʀᴏʀꜱ:</b> <code>{stats['warning_count']} / {stats['error_count']}</code>\n"
                f"•  <b>ꜰʟᴏᴏᴅᴡᴀɪᴛ ꜱᴏʟᴠᴇᴅ:</b> <code>{fw.get('total_events', 0)} ({fw.get('total_slept_seconds', 0)}s slept)</code>\n"
                "•  <b>ꜱᴇᴄᴜʀɪᴛʏ:</b> <code>ꜱᴇᴄʀᴇᴛꜱ ʀᴇᴅᴀᴄᴛᴇᴅ</code>"
            )

            await execute_with_floodwait(
                message.reply_document,
                document=bio,
                caption=caption,
                parse_mode=enums.ParseMode.HTML,
                quote=True,
                reply_markup=build_logs_markup("all", 65),
            )
            if status_msg:
                try:
                    await status_msg.delete()
                except Exception:
                    pass
        except Exception as e:
            if status_msg:
                await safe_edit_message(status_msg, f" <b>ᴇʀʀᴏʀ:</b> <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)

        message.stop_propagation()
        return

    if cmd == "logstats":
        stats = get_log_analytics()
        fw = stats["floodwait_solver"]
        text = (
            " <b>ᴇxᴘᴀɴᴅᴇᴅ ʟᴏɢꜱ &amp; ꜰʟᴏᴏᴅᴡᴀɪᴛ ꜱᴏʟᴠᴇʀ ᴀɴᴀʟʏᴛɪᴄꜱ</b> \n\n"
            f"•  <b>ᴛᴏᴛᴀʟ ʟᴏɢ ʟɪɴᴇꜱ:</b> <code>{stats['total_lines']}</code>\n"
            f"• ℹ <b>ɪɴꜰᴏ ᴇᴠᴇɴᴛꜱ:</b> <code>{stats['info_count']}</code>\n"
            f"•  <b>ᴡᴀʀɴɪɴɢ ᴇᴠᴇɴᴛꜱ:</b> <code>{stats['warning_count']}</code>\n"
            f"•  <b>ᴇʀʀᴏʀ ᴇᴠᴇɴᴛꜱ:</b> <code>{stats['error_count']}</code>\n"
            f"•  <b>ᴍᴇᴅɪᴀ/ꜰꜰᴍᴘᴇɢ ᴇᴠᴇɴᴛꜱ:</b> <code>{stats['media_log_lines']}</code>\n"
            f"•  <b>ʟᴏɢ ꜰɪʟᴇ ꜱɪᴢᴇ:</b> <code>{stats['file_size_kb']} KB</code> (ʀᴀᴍ: <code>{stats['memory_buffer_count']}/2000</code>)\n"
            f"•  <b>ᴀᴄᴛɪᴠᴇ ᴍᴇᴅɪᴀ ᴛᴀꜱᴋꜱ:</b> <code>{stats['active_media_tasks']}</code>\n\n"
            " <b>ᴘʀᴏ ꜰʟᴏᴏᴅᴡᴀɪᴛ ꜱᴏʟᴠᴇʀ (asyncio.sleep):</b>\n"
            f"•  <b>ʜᴀɴᴅʟᴇᴅ ꜰʟᴏᴏᴅᴡᴀɪᴛꜱ:</b> <code>{fw.get('total_events', 0)}</code>\n"
            f"• ⏱ <b>ᴛᴏᴛᴀʟ ᴀᴜᴛᴏ-ꜱʟᴇᴘᴛ:</b> <code>{fw.get('total_slept_seconds', 0)}s</code>\n"
            f"•  <b>ʟᴀꜱᴛ ᴍᴇᴛʜᴏᴅ:</b> <code>{html.escape(str(fw.get('last_method', 'None')))}</code> (<code>{fw.get('last_wait_seconds', 0)}s</code>)\n"
            f"•  <b>ᴅᴇᴅᴜᴘʟɪᴄᴀᴛᴇᴅ / ᴄᴏᴀʟᴇꜱᴄᴇᴅ ᴇᴅɪᴛꜱ:</b> <code>{fw.get('deduplicated_edits', 0)} / {fw.get('coalesced_progress_edits', 0)}</code>\n"
            f"•  <b>ᴛᴀꜱᴋ ʀᴇᴄᴏᴠᴇʀʏ (ᴅᴇᴛᴇᴄᴛᴇᴅ/ᴅᴏɴᴇ/ʀᴇᴄᴏᴠᴇʀᴇᴅ):</b> <code>{stats.get('task_recovery', {}).get('total_detected', 0)} / {stats.get('task_recovery', {}).get('completed_tasks', 0)} / {stats.get('task_recovery', {}).get('recovered_tasks', 0)}</code>"
        )
        await safe_reply_text(
            message,
            text=text,
            reply_markup=build_logs_markup("all", 65),
            parse_mode=enums.ParseMode.HTML,
            quote=True,
        )
        message.stop_propagation()
        return

    mode = "all"
    lines_count = 65
    search_q = ""
    if cmd == "megalogs":
        mode = "mega"
        lines_count = 120
    elif cmd == "errorlogs":
        mode = "err"
    elif cmd == "floodlogs":
        mode = "flood"
    elif cmd == "medialogs":
        mode = "media"

    if len(message.command) > 1:
        arg1 = message.command[1].strip()
        if arg1.isdigit():
            lines_count = max(10, min(200, int(arg1)))
        elif arg1.lower() in ("mega", "megalogs", "bugs"):
            mode = "mega"
        elif arg1.lower() in ("err", "error", "errors", "warn"):
            mode = "err"
        elif arg1.lower() in ("flood", "floodwait"):
            mode = "flood"
        elif arg1.lower() in ("recovery", "tasks", "task"):
            mode = "tasks"
        elif arg1.lower() in ("stream", "rename", "compress"):
            mode = "media"
            search_q = arg1.lower()
        elif arg1.lower() in ("media", "ffmpeg"):
            mode = "media"
        else:
            search_q = " ".join(message.command[1:]).strip()

    try:
        header = _render_logs_header(mode, lines_count)
        max_body = max(1500, 3850 - len(header))
        log_content = html.escape(
            get_expanded_logs(lines_count=lines_count, mode=mode, search_query=search_q, max_chars=max_body)
        )
        text = f"{header}<pre>{log_content}</pre>"
        await safe_reply_text(
            message,
            text=text,
            reply_markup=build_logs_markup(mode, lines_count),
            parse_mode=enums.ParseMode.HTML,
            quote=True,
        )
    except Exception as e:
        await safe_reply_text(
            message,
            f" <b>ᴇʀʀᴏʀ ʀᴇᴀᴅɪɴɢ ʟᴏɢꜱ:</b> <code>{html.escape(str(e))}</code>",
            parse_mode=enums.ParseMode.HTML,
        )

    message.stop_propagation()


@Client.on_callback_query(filters.regex(r"^logs_act#"))
async def logs_action_cb(client: Client, query: CallbackQuery):
    if not query.from_user or not is_admin_sync(query.from_user.id):
        return await query.answer(" ᴀᴅᴍɪɴꜱ ᴏɴʟʏ!", show_alert=True)

    act = query.data.split("#", 1)[1]
    logger.info(" ʟᴏɢꜱ_ᴀᴄᴛ › ᴀᴅᴍɪɴ=%s ᴀᴄᴛɪᴏɴ=%s", query.from_user.id, act)

    if act == "download":
        has_file = os.path.isfile(LOG_FILE_PATH) and os.path.getsize(LOG_FILE_PATH) > 0
        if not has_file and not MEMORY_LOGS:
            return await query.answer("ℹ ʟᴏɢ ꜰɪʟᴇ ɪꜱ ᴇᴍᴘᴛʏ!", show_alert=True)

        await query.answer(" ꜱᴇɴᴅɪɴɢ ꜰᴜʟʟ ʟᴏɢ ꜰɪʟᴇ...")
        if has_file:
            with open(LOG_FILE_PATH, "r", encoding="utf-8", errors="ignore") as f:
                redacted_full = redact_secrets(f.read())
        else:
            redacted_full = redact_secrets("\n".join(MEMORY_LOGS))

        bio = io.BytesIO(redacted_full.encode("utf-8"))
        bio.name = "TelegramBot_Expanded_Logs.txt"
        stats = get_log_analytics()

        await execute_with_floodwait(
            query.message.reply_document,
            document=bio,
            caption=(
                " <b>ʙᴏᴛ ᴇxᴘᴀɴᴅᴇᴅ ᴀᴘᴘʟɪᴄᴀᴛɪᴏɴ ʟᴏɢꜱ (ꜱᴇᴄʀᴇᴛꜱ ʀᴇᴅᴀᴄᴛᴇᴅ)</b> \n"
                f"•  <b>ʟɪɴᴇꜱ:</b> <code>{stats['total_lines']}</code> │  <b>ꜱɪᴢᴇ:</b> <code>{len(redacted_full)/1024:.2f} KB</code>"
            ),
            parse_mode=enums.ParseMode.HTML,
        )

    elif act == "paste":
        await query.answer(" ᴜᴘʟᴏᴀᴅɪɴɢ ꜰᴜʟʟ ʟᴏɢꜱ ᴛᴏ ᴘᴀꜱᴛʏ...")
        has_file = os.path.isfile(LOG_FILE_PATH) and os.path.getsize(LOG_FILE_PATH) > 0
        if has_file:
            with open(LOG_FILE_PATH, "r", encoding="utf-8", errors="ignore") as f:
                redacted_full = redact_secrets(f.read())
        else:
            redacted_full = redact_secrets("\n".join(MEMORY_LOGS))
        ok, paste_url, raw_url = await paste_to_pasty(redacted_full[-250000:] or "Empty logs", "txt")
        if ok:
            await safe_edit_message(
                query.message,
                " <b>ꜰᴜʟʟ ᴇxᴘᴀɴᴅᴇᴅ ʟᴏɢꜱ ᴜᴘʟᴏᴀᴅᴇᴅ!</b> \n\n"
                f"•  <b>ᴡᴇʙ ᴠɪᴇᴡ:</b> <a href='{paste_url}'>{paste_url}</a>\n"
                f"•  <b>ʀᴀᴡ ᴛᴇxᴛ:</b> <a href='{raw_url}'>{raw_url}</a>",
                reply_markup=build_logs_markup("all", 65),
                parse_mode=enums.ParseMode.HTML,
            )
        else:
            await query.answer(" ᴘᴀꜱᴛᴇ ꜱᴇʀᴠɪᴄᴇ ᴜɴᴀᴠᴀɪʟᴀʙʟᴇ; ᴜꜱᴇ ᴅᴏᴡɴʟᴏᴀᴅ ʙᴜᴛᴛᴏɴ.", show_alert=True)

    elif act == "stats":
        await query.answer(" ʟᴏɢ & ꜰʟᴏᴏᴅᴡᴀɪᴛ ꜱᴛᴀᴛꜱ")
        stats = get_log_analytics()
        fw = stats["floodwait_solver"]
        text = (
            " <b>ᴇxᴘᴀɴᴅᴇᴅ ʟᴏɢꜱ &amp; ꜰʟᴏᴏᴅᴡᴀɪᴛ ꜱᴏʟᴠᴇʀ ᴀɴᴀʟʏᴛɪᴄꜱ</b> \n\n"
            f"•  <b>ᴛᴏᴛᴀʟ ʟᴏɢ ʟɪɴᴇꜱ:</b> <code>{stats['total_lines']}</code>\n"
            f"• ℹ <b>ɪɴꜰᴏ ᴇᴠᴇɴᴛꜱ:</b> <code>{stats['info_count']}</code>\n"
            f"•  <b>ᴡᴀʀɴɪɴɢ ᴇᴠᴇɴᴛꜱ:</b> <code>{stats['warning_count']}</code>\n"
            f"•  <b>ᴇʀʀᴏʀ ᴇᴠᴇɴᴛꜱ:</b> <code>{stats['error_count']}</code>\n"
            f"•  <b>ᴍᴇᴅɪᴀ/ꜰꜰᴍᴘᴇɢ ᴇᴠᴇɴᴛꜱ:</b> <code>{stats['media_log_lines']}</code>\n"
            f"•  <b>ʟᴏɢ ꜰɪʟᴇ ꜱɪᴢᴇ:</b> <code>{stats['file_size_kb']} KB</code> (ʀᴀᴍ: <code>{stats['memory_buffer_count']}/2000</code>)\n"
            f"•  <b>ᴀᴄᴛɪᴠᴇ ᴍᴇᴅɪᴀ ᴛᴀꜱᴋꜱ:</b> <code>{stats['active_media_tasks']}</code>\n\n"
            " <b>ᴘʀᴏ ꜰʟᴏᴏᴅᴡᴀɪᴛ ꜱᴏʟᴠᴇʀ (asyncio.sleep):</b>\n"
            f"•  <b>ʜᴀɴᴅʟᴇᴅ ꜰʟᴏᴏᴅᴡᴀɪᴛꜱ:</b> <code>{fw.get('total_events', 0)}</code>\n"
            f"• ⏱ <b>ᴛᴏᴛᴀʟ ᴀᴜᴛᴏ-ꜱʟᴇᴘᴛ:</b> <code>{fw.get('total_slept_seconds', 0)}s</code>\n"
            f"•  <b>ʟᴀꜱᴛ ᴍᴇᴛʜᴏᴅ:</b> <code>{html.escape(str(fw.get('last_method', 'None')))}</code> (<code>{fw.get('last_wait_seconds', 0)}s</code>)\n"
            f"•  <b>ᴅᴇᴅᴜᴘʟɪᴄᴀᴛᴇᴅ / ᴄᴏᴀʟᴇꜱᴄᴇᴅ ᴇᴅɪᴛꜱ:</b> <code>{fw.get('deduplicated_edits', 0)} / {fw.get('coalesced_progress_edits', 0)}</code>\n"
            f"•  <b>ᴛᴀꜱᴋ ʀᴇᴄᴏᴠᴇʀʏ (ᴅᴇᴛᴇᴄᴛᴇᴅ/ᴅᴏɴᴇ/ʀᴇᴄᴏᴠᴇʀᴇᴅ):</b> <code>{stats.get('task_recovery', {}).get('total_detected', 0)} / {stats.get('task_recovery', {}).get('completed_tasks', 0)} / {stats.get('task_recovery', {}).get('recovered_tasks', 0)}</code>"
        )
        await safe_edit_message(
            query.message,
            text=text,
            reply_markup=build_logs_markup("all", 65),
            parse_mode=enums.ParseMode.HTML,
        )

    elif act == "refresh" or act.startswith(("view_", "refresh_")):
        mode = "all"
        lines_count = 65
        parts = act.split("_")
        if len(parts) >= 3:
            mode = parts[1]
            lines_count = int(parts[2]) if parts[2].isdigit() else 65
        header = _render_logs_header(mode, lines_count)
        max_body = max(1500, 3850 - len(header))
        log_content = html.escape(get_expanded_logs(lines_count=lines_count, mode=mode, max_chars=max_body))
        new_text = f"{header}<pre>{log_content}</pre>"
        ok = await safe_edit_message(
            query.message,
            text=new_text,
            reply_markup=build_logs_markup(mode, lines_count),
            parse_mode=enums.ParseMode.HTML,
        )
        await query.answer(f" ʟᴏɢꜱ ({mode.upper()} • {lines_count})" if ok else " ᴀʟʀᴇᴀᴅʏ ᴜᴘ ᴛᴏ ᴅᴀᴛᴇ!")

    elif act == "confirm_clear":
        await query.answer()
        await safe_edit_message(
            query.message,
            " <b>ᴄᴏɴꜰɪʀᴍ ᴄʟᴇᴀʀ ʟᴏɢꜱ?</b> \n\n"
            "ᴛʜɪꜱ ᴡɪʟʟ ᴛʀᴜɴᴄᴀᴛᴇ <code>TelegramBot.txt</code> ᴀɴᴅ ʀᴇꜱᴇᴛ ᴛʜᴇ ɪɴ-ᴍᴇᴍᴏʀʏ ʟᴏɢ ʙᴜꜰꜰᴇʀ.",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(" ᴄᴏɴꜰɪʀᴍ", callback_data="logs_act#do_clear"),
                    InlineKeyboardButton(" ᴄᴀɴᴄᴇʟ", callback_data="logs_act#refresh"),
                ]
            ]),
            parse_mode=enums.ParseMode.HTML,
        )

    elif act == "do_clear":
        try:
            with open(LOG_FILE_PATH, "w", encoding="utf-8") as f:
                f.write("")
            MEMORY_LOGS.clear()
            logger.info(" ʟᴏɢꜱ ᴄʟᴇᴀʀᴇᴅ ʙʏ ᴀᴅᴍɪɴ › %s", query.from_user.id)
            await query.answer(" ʟᴏɢꜱ ᴄʟᴇᴀʀᴇᴅ!", show_alert=True)
            await safe_edit_message(
                query.message,
                " <b>ʟᴏɢꜱ ᴄʟᴇᴀʀᴇᴅ ꜱᴜᴄᴄᴇꜱꜱꜰᴜʟʟʏ!</b> ",
                reply_markup=InlineKeyboardMarkup([
                    [
                        InlineKeyboardButton(" ᴠɪᴇᴡ ʟᴏɢꜱ", callback_data="logs_act#refresh"),
                        InlineKeyboardButton(" ᴀᴅᴍɪɴ ᴘᴀɴᴇʟ", callback_data="adm_panel#home"),
                    ]
                ]),
                parse_mode=enums.ParseMode.HTML,
            )
        except Exception as e:
            await query.answer(f" ᴇʀʀᴏʀ: {e}", show_alert=True)

    elif act == "close":
        await query.answer(" ᴄʟᴏꜱᴇᴅ")
        try:
            await query.message.delete()
        except Exception:
            pass
    else:
        await query.answer(" ᴜɴᴋɴᴏᴡɴ ʟᴏɢ ᴀᴄᴛɪᴏɴ", show_alert=True)
