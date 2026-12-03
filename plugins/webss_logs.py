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
    get_recent_logs_preview,
    get_expanded_logs,
    get_log_analytics,
    safe_edit_message,
)
from plugins.core_utils import safe_reply_text, execute_with_floodwait, MEMORY_LOGS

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
        host = (parsed.hostname or "").lower()
        if host in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or host.startswith(("10.", "192.168.", "169.254.")):
            return False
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
        async with aiohttp.ClientSession(headers=HEADERS) as session:
            async with session.post(url, json=payload, timeout=10) as resp:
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
        return await message.reply_text(
            " <b>𝐮s𝐚𝐠𝐞:</b>\n"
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
        return await message.reply_text(" <b>𝐢𝐧𝐯𝐚𝐥𝐢𝐝 𝐨𝐫 𝐫𝐞s𝐭𝐫𝐢𝐜𝐭𝐞𝐝 𝐮𝐫𝐥.</b> 𝐮s𝐞 𝐚 𝐯𝐚𝐥𝐢𝐝 <code>https://</code> 𝐮𝐫𝐥.", parse_mode=enums.ParseMode.HTML)

    logger.info(" /web 𝐢𝐧𝐯𝐨𝐤𝐞𝐝 › 𝐮s𝐞𝐫=%s 𝐦𝐨𝐝𝐞=%s 𝐮𝐫𝐥=%s", message.from_user.id if message.from_user else 0, subcmd, url)
    status_msg = await message.reply_text(" <b>𝐟𝐞𝐭𝐜𝐡𝐢𝐧𝐠 𝐮𝐫𝐥...</b>", parse_mode=enums.ParseMode.HTML)

    try:
        resp = await asyncio.to_thread(requests.get, url, timeout=10)
        resp.raise_for_status()
        raw_text = resp if isinstance(resp, str) else (await resp.text() if callable(getattr(resp, 'text', None)) else str(getattr(resp, 'text', '') or ''))

        if len(raw_text) > 5 * 1024 * 1024:
            await safe_edit_message(status_msg, " <b>𝐭𝐞x𝐭 𝐭𝐨𝐨 𝐥𝐚𝐫𝐠𝐞</b> (&gt;5𝐦𝐛). 𝐜𝐚𝐧'𝐭 𝐟𝐞𝐭𝐜𝐡.", parse_mode=enums.ParseMode.HTML)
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
                caption=f" <b>𝐟𝐞𝐭𝐜𝐡𝐞𝐝 𝐮𝐫𝐥:</b> <code>{html.escape(url)}</code>",
                parse_mode=enums.ParseMode.HTML,
            )

        elif subcmd == "pl":
            if text_len <= MAX_MSG_LEN:
                await safe_edit_message(status_msg, 
                    f" <b>𝐟𝐞𝐭𝐜𝐡𝐞𝐝 𝐮𝐫𝐥:</b>\n<code>{html.escape(url)}</code>\n\n"
                    f" <b>𝐩𝐫𝐞𝐯𝐢𝐞𝐰:</b>\n<pre>{html.escape(escaped_text)}</pre>",
                    parse_mode=enums.ParseMode.HTML,
                    disable_web_page_preview=True,
                )
            else:
                success, paste_url, raw_url = await paste_to_pasty(escaped_text, "html")
                if success:
                    await safe_edit_message(status_msg, 
                        f" <b>𝐟𝐞𝐭𝐜𝐡𝐞𝐝 𝐮𝐫𝐥:</b>\n<code>{html.escape(url)}</code>\n\n"
                        f" <b>𝐜𝐨𝐧𝐭𝐞𝐧𝐭 𝐭𝐨𝐨 𝐥𝐨𝐧𝐠</b> — 𝐮𝐩𝐥𝐨𝐚𝐝𝐞𝐝 𝐭𝐨 𝐩𝐚s𝐭𝐲:\n\n"
                        f" <b>𝐥𝐢𝐧𝐤:</b> <a href='{paste_url}'>𝐨𝐩𝐞𝐧 𝐡𝐞𝐫𝐞</a>\n"
                        f" <b>𝐫𝐚𝐰:</b> <a href='{raw_url}'>𝐨𝐩𝐞𝐧 𝐡𝐞𝐫𝐞</a>",
                        parse_mode=enums.ParseMode.HTML,
                        disable_web_page_preview=True,
                    )
                else:
                    file_stream = io.BytesIO(escaped_text.encode("utf-8"))
                    file_stream.name = "web_content.txt"
                    await status_msg.delete()
                    await message.reply_document(
                        document=file_stream,
                        caption=f" <b>𝐮𝐫𝐥:</b> <code>{html.escape(url)}</code>",
                        parse_mode=enums.ParseMode.HTML,
                    )
        else:
            if text_len <= MAX_MSG_LEN:
                await safe_edit_message(status_msg, 
                    f" <b>𝐟𝐞𝐭𝐜𝐡𝐞𝐝 𝐮𝐫𝐥:</b>\n<code>{html.escape(url)}</code>\n\n"
                    f" <b>𝐩𝐫𝐞𝐯𝐢𝐞𝐰:</b>\n<pre>{html.escape(escaped_text)}</pre>",
                    parse_mode=enums.ParseMode.HTML,
                    disable_web_page_preview=True,
                )
            else:
                file_stream = io.BytesIO(escaped_text.encode("utf-8"))
                file_stream.name = "web_content.txt"
                await status_msg.delete()
                await message.reply_document(
                    document=file_stream,
                    caption=f" <b>𝐮𝐫𝐥:</b> <code>{html.escape(url)}</code>",
                    parse_mode=enums.ParseMode.HTML,
                )

    except requests.exceptions.Timeout:
        await safe_edit_message(status_msg, " <b>𝐟𝐚𝐢𝐥𝐞𝐝:</b> 𝐫𝐞𝐪𝐮𝐞s𝐭 𝐭𝐢𝐦𝐞𝐝 𝐨𝐮𝐭.", parse_mode=enums.ParseMode.HTML)
    except requests.exceptions.RequestException as e:
        await safe_edit_message(status_msg, f" <b>𝐟𝐚𝐢𝐥𝐞𝐝:</b> 𝐧𝐞𝐭𝐰𝐨𝐫𝐤 𝐞𝐫𝐫𝐨𝐫 — <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)
    except Exception as e:
        await safe_edit_message(status_msg, f" <b>𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("webi", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def web_cmdi(client: Client, message: Message):
    args = message.command
    if len(args) < 2:
        return await message.reply_text(" <b>𝐮s𝐚𝐠𝐞:</b> <code>/webi &lt;url&gt;</code>", parse_mode=enums.ParseMode.HTML)

    url = args[1]
    if not _is_safe_public_url(url):
        return await message.reply_text(" <b>𝐢𝐧𝐯𝐚𝐥𝐢𝐝 𝐨𝐫 𝐫𝐞s𝐭𝐫𝐢𝐜𝐭𝐞𝐝 𝐮𝐫𝐥.</b>", parse_mode=enums.ParseMode.HTML)

    logger.info(" /webi 𝐢𝐧𝐯𝐨𝐤𝐞𝐝 › 𝐮s𝐞𝐫=%s 𝐮𝐫𝐥=%s", message.from_user.id if message.from_user else 0, url)
    status_msg = await message.reply_text(" <b>𝐟𝐞𝐭𝐜𝐡𝐢𝐧𝐠 𝐮𝐫𝐥...</b>", parse_mode=enums.ParseMode.HTML)

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=10) as resp:
                if resp.status != 200:
                    await safe_edit_message(status_msg, 
                        f" <b>𝐟𝐚𝐢𝐥𝐞𝐝:</b> 𝐡𝐭𝐭𝐩 {resp.status} — {resp.reason}",
                        parse_mode=enums.ParseMode.HTML,
                    )
                    return
                raw_text = resp if isinstance(resp, str) else (await resp.text() if callable(getattr(resp, 'text', None)) else str(getattr(resp, 'text', '') or ''))
                if len(raw_text) > 5 * 1024 * 1024:
                    await safe_edit_message(status_msg, " <b>𝐭𝐞x𝐭 𝐭𝐨𝐨 𝐥𝐚𝐫𝐠𝐞</b> (&gt;5𝐦𝐛). 𝐜𝐚𝐧'𝐭 𝐟𝐞𝐭𝐜𝐡.", parse_mode=enums.ParseMode.HTML)
                    return

        escaped_text = html.escape(raw_text)
        text_len = len(escaped_text)
        MAX_MSG_LEN = 3800

        if text_len <= MAX_MSG_LEN:
            await safe_edit_message(status_msg, 
                f" <b>𝐟𝐞𝐭𝐜𝐡𝐞𝐝 𝐮𝐫𝐥:</b>\n<code>{html.escape(url)}</code>\n\n"
                f" <b>𝐩𝐫𝐞𝐯𝐢𝐞𝐰:</b>\n<pre>{escaped_text}</pre>",
                parse_mode=enums.ParseMode.HTML,
                disable_web_page_preview=True,
            )
        else:
            success, paste_url, raw_url = await paste_to_pasty(raw_text, "html")
            if success:
                await safe_edit_message(status_msg, 
                    f" <b>𝐟𝐞𝐭𝐜𝐡𝐞𝐝 𝐮𝐫𝐥:</b>\n<code>{html.escape(url)}</code>\n\n"
                    " <b>𝐜𝐨𝐧𝐭𝐞𝐧𝐭 𝐭𝐨𝐨 𝐥𝐨𝐧𝐠</b> — 𝐮𝐩𝐥𝐨𝐚𝐝𝐞𝐝 𝐭𝐨 𝐩𝐚s𝐭𝐲:\n\n"
                    f" <b>𝐥𝐢𝐧𝐤:</b> <a href='{paste_url}'>𝐨𝐩𝐞𝐧 𝐡𝐞𝐫𝐞</a>\n"
                    f" <b>𝐫𝐚𝐰:</b> <a href='{raw_url}'>𝐨𝐩𝐞𝐧 𝐡𝐞𝐫𝐞</a>",
                    parse_mode=enums.ParseMode.HTML,
                    disable_web_page_preview=True,
                )
            else:
                file_stream = io.BytesIO(raw_text.encode("utf-8"))
                file_stream.name = "web_content.txt"
                await status_msg.delete()
                await message.reply_document(
                    document=file_stream,
                    caption=f" <b>𝐮𝐫𝐥:</b> <code>{html.escape(url)}</code>",
                    parse_mode=enums.ParseMode.HTML,
                )

    except asyncio.TimeoutError:
        await safe_edit_message(status_msg, " <b>𝐟𝐚𝐢𝐥𝐞𝐝:</b> 𝐫𝐞𝐪𝐮𝐞s𝐭 𝐭𝐢𝐦𝐞𝐝 𝐨𝐮𝐭.", parse_mode=enums.ParseMode.HTML)
    except Exception as e:
        await safe_edit_message(status_msg, f" <b>𝐟𝐚𝐢𝐥𝐞𝐝:</b> 𝐧𝐞𝐭𝐰𝐨𝐫𝐤 𝐞𝐫𝐫𝐨𝐫 — <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)
    except Exception as e:
        await safe_edit_message(status_msg, f" <b>𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command(["webss", "fwebss"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def webss_cmd(client: Client, message: Message):
    cmd = message.command[0].lower()
    if len(message.command) < 2:
        return await message.reply_text(f" <b>𝐮s𝐚𝐠𝐞:</b> <code>/{cmd} &lt;url&gt;</code>", parse_mode=enums.ParseMode.HTML)

    url = message.command[1]
    if not _is_safe_public_url(url):
        return await message.reply_text(" <b>𝐢𝐧𝐯𝐚𝐥𝐢𝐝 𝐨𝐫 𝐫𝐞s𝐭𝐫𝐢𝐜𝐭𝐞𝐝 𝐮𝐫𝐥.</b>", parse_mode=enums.ParseMode.HTML)

    logger.info(" /%s 𝐢𝐧𝐯𝐨𝐤𝐞𝐝 › 𝐮s𝐞𝐫=%s 𝐮𝐫𝐥=%s", cmd, message.from_user.id if message.from_user else 0, url)
    progress_msg = await message.reply_text("⏳ <b>𝐠𝐞𝐧𝐞𝐫𝐚𝐭𝐢𝐧𝐠 𝐰𝐞𝐛 s𝐜𝐫𝐞𝐞𝐧s𝐡𝐨𝐭...</b>", parse_mode=enums.ParseMode.HTML)

    try:
        if cmd == "fwebss":
            screenshot_url = f"https://image.thum.io/get/width/1280/crop/768/noanimate/{url}"
        else:
            screenshot_url = f"https://image.thum.io/get/fullpage/{url}"
        response = await asyncio.to_thread(requests.get, screenshot_url, timeout=20)

        if response.status_code != 200:
            return await safe_edit_message(progress_msg, " <b>𝐟𝐚𝐢𝐥𝐞𝐝:</b> 𝐜𝐨𝐮𝐥𝐝𝐧'𝐭 𝐟𝐞𝐭𝐜𝐡 s𝐜𝐫𝐞𝐞𝐧s𝐡𝐨𝐭.", parse_mode=enums.ParseMode.HTML)

        img = BytesIO(response.content)
        img.name = "screenshot.jpg"

        await message.reply_photo(
            photo=img,
            caption=(
                f" <b>𝐟𝐞𝐭𝐜𝐡𝐞𝐝 𝐮𝐫𝐥:</b> <code>{html.escape(url)}</code>\n"
                " <b>s𝐜𝐫𝐞𝐞𝐧s𝐡𝐨𝐭 𝐫𝐞𝐚𝐝𝐲!</b> "
            ),
            parse_mode=enums.ParseMode.HTML,
        )
        await progress_msg.delete()

    except Exception as e:
        await safe_edit_message(progress_msg, f" <b>𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)


def build_logs_markup(active_mode: str = "all", lines_count: int = 50) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                f"{' ' if lines_count == 35 else ''} 35 𝐥𝐢𝐧𝐞s",
                callback_data=f"logs_act#view_{active_mode}_35",
            ),
            InlineKeyboardButton(
                f"{' ' if lines_count == 65 else ''} 65 𝐥𝐢𝐧𝐞s",
                callback_data=f"logs_act#view_{active_mode}_65",
            ),
            InlineKeyboardButton(
                f"{' ' if lines_count >= 120 else ''} 120 𝐦𝐚x",
                callback_data=f"logs_act#view_{active_mode}_120",
            ),
        ],
        [
            InlineKeyboardButton(
                f"{' ' if active_mode == 'all' else ''} 𝐚𝐥𝐥",
                callback_data=f"logs_act#view_all_{lines_count}",
            ),
            InlineKeyboardButton(
                f"{' ' if active_mode == 'err' else ''} 𝐞𝐫𝐫𝐨𝐫s",
                callback_data=f"logs_act#view_err_{lines_count}",
            ),
            InlineKeyboardButton(
                f"{' ' if active_mode == 'flood' else ''} 𝐟𝐥𝐨𝐨𝐝",
                callback_data=f"logs_act#view_flood_{lines_count}",
            ),
            InlineKeyboardButton(
                f"{' ' if active_mode == 'media' else ''} 𝐦𝐞𝐝𝐢𝐚",
                callback_data=f"logs_act#view_media_{lines_count}",
            ),
            InlineKeyboardButton(
                f"{' ' if active_mode == 'tasks' else ''} 𝐭𝐚s𝐤s",
                callback_data=f"logs_act#view_tasks_{lines_count}",
            ),
        ],
        [
            InlineKeyboardButton(" 𝐥𝐨𝐠 & 𝐟𝐥𝐨𝐨𝐝 s𝐭𝐚𝐭s", callback_data="logs_act#stats"),
            InlineKeyboardButton(" 𝐭𝐚s𝐤 𝐫𝐞𝐜𝐨𝐯𝐞𝐫𝐲", callback_data="task_rec#report"),
            InlineKeyboardButton(" 𝐰𝐞𝐛 𝐩𝐚s𝐭𝐞", callback_data="logs_act#paste"),
        ],
        [
            InlineKeyboardButton(" 𝐝𝐨𝐰𝐧𝐥𝐨𝐚𝐝 𝐟𝐮𝐥𝐥 𝐥𝐨𝐠s", callback_data="logs_act#download"),
            InlineKeyboardButton(" 𝐜𝐥𝐞𝐚𝐫 𝐥𝐨𝐠s", callback_data="logs_act#confirm_clear"),
        ],
        [
            InlineKeyboardButton(" 𝐫𝐞𝐟𝐫𝐞s𝐡", callback_data=f"logs_act#refresh_{active_mode}_{lines_count}"),
            InlineKeyboardButton(" 𝐚𝐝𝐦𝐢𝐧 𝐩𝐚𝐧𝐞𝐥", callback_data="adm_panel#home"),
            InlineKeyboardButton(" 𝐜𝐥𝐨s𝐞", callback_data="logs_act#close"),
        ],
    ])


def _render_logs_header(mode: str, lines_count: int) -> str:
    stats = get_log_analytics()
    fw = stats.get("floodwait_solver", {})
    tr = stats.get("task_recovery", {})
    mode_labels = {
        "all": "𝐚𝐥𝐥 𝐥𝐨𝐠s",
        "err": "𝐞𝐫𝐫𝐨𝐫s & 𝐰𝐚𝐫𝐧𝐢𝐧𝐠s",
        "flood": "𝐟𝐥𝐨𝐨𝐝𝐰𝐚𝐢𝐭 s𝐨𝐥𝐯𝐞𝐫",
        "media": "𝐦𝐞𝐝𝐢𝐚 / 𝐟𝐟𝐦𝐩𝐞𝐠 / s𝐭𝐫𝐞𝐚𝐦",
        "tasks": "𝐭𝐚s𝐤 𝐫𝐞𝐜𝐨𝐯𝐞𝐫𝐲 & 𝐪𝐮𝐞𝐮𝐞",
    }
    label = mode_labels.get(mode, mode.upper())
    return (
        f" <b>𝐞x𝐩𝐚𝐧𝐝𝐞𝐝 𝐩𝐫𝐨 𝐥𝐨𝐠 𝐜𝐨𝐧s𝐨𝐥𝐞 ({label} • 𝐥𝐚s𝐭 {lines_count})</b> \n"
        f"•  <b>𝐭𝐨𝐭𝐚𝐥:</b> <code>{stats['total_lines']}</code> │ "
        f" <b>𝐰𝐚𝐫𝐧:</b> <code>{stats['warning_count']}</code> │ "
        f" <b>𝐞𝐫𝐫:</b> <code>{stats['error_count']}</code> │ "
        f" <b>𝐟𝐥𝐨𝐨𝐝s:</b> <code>{fw.get('total_events', 0)}</code> │ "
        f" <b>𝐭𝐚s𝐤s:</b> <code>{tr.get('completed_tasks', 0)}/{tr.get('total_tasks_detected', tr.get('total_detected', 0))}</code>\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n"
    )


@Client.on_message(
    filters.command(
        ["logs", "log", "errorlogs", "floodlogs", "medialogs", "logstats"],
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
    logger.info(" /%s 𝐢𝐧𝐯𝐨𝐤𝐞𝐝 › 𝐚𝐝𝐦𝐢𝐧=%s 𝐚𝐫𝐠s=%s", cmd, user_id, message.command[1:])

    has_file = os.path.isfile(LOG_FILE_PATH) and os.path.getsize(LOG_FILE_PATH) > 0
    if not has_file and not MEMORY_LOGS:
        await safe_reply_text(
            message,
            "ℹ <b>𝐥𝐨𝐠 𝐟𝐢𝐥𝐞 𝐢s 𝐜𝐮𝐫𝐫𝐞𝐧𝐭𝐥𝐲 𝐞𝐦𝐩𝐭𝐲 𝐨𝐫 𝐧𝐨𝐭 𝐟𝐨𝐮𝐧𝐝.</b>",
            parse_mode=enums.ParseMode.HTML,
        )
        message.stop_propagation()
        return

    if cmd == "log":
        status_msg = await safe_reply_text(message, "⏳ <b>𝐩𝐫𝐞𝐩𝐚𝐫𝐢𝐧𝐠 𝐟𝐮𝐥𝐥 𝐞x𝐩𝐚𝐧𝐝𝐞𝐝 𝐥𝐨𝐠 𝐟𝐢𝐥𝐞...</b>", parse_mode=enums.ParseMode.HTML)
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
                " <b>𝐦𝐦𝐰 𝐩𝐫𝐨 𝐞x𝐩𝐚𝐧𝐝𝐞𝐝 𝐚𝐩𝐩𝐥𝐢𝐜𝐚𝐭𝐢𝐨𝐧 𝐥𝐨𝐠s</b> \n\n"
                f"•  <b>𝐭𝐨𝐭𝐚𝐥 𝐥𝐢𝐧𝐞s:</b> <code>{stats['total_lines']}</code>\n"
                f"•  <b>s𝐢𝐳𝐞:</b> <code>{len(redacted_full) / 1024:.2f} 𝐤𝐛</code>\n"
                f"•  <b>𝐰𝐚𝐫𝐧𝐢𝐧𝐠s / 𝐞𝐫𝐫𝐨𝐫s:</b> <code>{stats['warning_count']} / {stats['error_count']}</code>\n"
                f"•  <b>𝐟𝐥𝐨𝐨𝐝𝐰𝐚𝐢𝐭 s𝐨𝐥𝐯𝐞𝐝:</b> <code>{fw.get('total_events', 0)} ({fw.get('total_slept_seconds', 0)}s slept)</code>\n"
                "•  <b>s𝐞𝐜𝐮𝐫𝐢𝐭𝐲:</b> <code>s𝐞𝐜𝐫𝐞𝐭s 𝐫𝐞𝐝𝐚𝐜𝐭𝐞𝐝</code>"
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
                await safe_edit_message(status_msg, f" <b>𝐞𝐫𝐫𝐨𝐫:</b> <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)

        message.stop_propagation()
        return

    if cmd == "logstats":
        stats = get_log_analytics()
        fw = stats["floodwait_solver"]
        text = (
            " <b>𝐞x𝐩𝐚𝐧𝐝𝐞𝐝 𝐥𝐨𝐠s &amp; 𝐟𝐥𝐨𝐨𝐝𝐰𝐚𝐢𝐭 s𝐨𝐥𝐯𝐞𝐫 𝐚𝐧𝐚𝐥𝐲𝐭𝐢𝐜s</b> \n\n"
            f"•  <b>𝐭𝐨𝐭𝐚𝐥 𝐥𝐨𝐠 𝐥𝐢𝐧𝐞s:</b> <code>{stats['total_lines']}</code>\n"
            f"• ℹ <b>𝐢𝐧𝐟𝐨 𝐞𝐯𝐞𝐧𝐭s:</b> <code>{stats['info_count']}</code>\n"
            f"•  <b>𝐰𝐚𝐫𝐧𝐢𝐧𝐠 𝐞𝐯𝐞𝐧𝐭s:</b> <code>{stats['warning_count']}</code>\n"
            f"•  <b>𝐞𝐫𝐫𝐨𝐫 𝐞𝐯𝐞𝐧𝐭s:</b> <code>{stats['error_count']}</code>\n"
            f"•  <b>𝐦𝐞𝐝𝐢𝐚/𝐟𝐟𝐦𝐩𝐞𝐠 𝐞𝐯𝐞𝐧𝐭s:</b> <code>{stats['media_log_lines']}</code>\n"
            f"•  <b>𝐥𝐨𝐠 𝐟𝐢𝐥𝐞 s𝐢𝐳𝐞:</b> <code>{stats['file_size_kb']} KB</code> (𝐫𝐚𝐦: <code>{stats['memory_buffer_count']}/2000</code>)\n"
            f"•  <b>𝐚𝐜𝐭𝐢𝐯𝐞 𝐦𝐞𝐝𝐢𝐚 𝐭𝐚s𝐤s:</b> <code>{stats['active_media_tasks']}</code>\n\n"
            " <b>𝐩𝐫𝐨 𝐟𝐥𝐨𝐨𝐝𝐰𝐚𝐢𝐭 s𝐨𝐥𝐯𝐞𝐫 (asyncio.sleep):</b>\n"
            f"•  <b>𝐡𝐚𝐧𝐝𝐥𝐞𝐝 𝐟𝐥𝐨𝐨𝐝𝐰𝐚𝐢𝐭s:</b> <code>{fw.get('total_events', 0)}</code>\n"
            f"• ⏱ <b>𝐭𝐨𝐭𝐚𝐥 𝐚𝐮𝐭𝐨-s𝐥𝐞𝐩𝐭:</b> <code>{fw.get('total_slept_seconds', 0)}s</code>\n"
            f"•  <b>𝐥𝐚s𝐭 𝐦𝐞𝐭𝐡𝐨𝐝:</b> <code>{html.escape(str(fw.get('last_method', 'None')))}</code> (<code>{fw.get('last_wait_seconds', 0)}s</code>)\n"
            f"•  <b>𝐝𝐞𝐝𝐮𝐩𝐥𝐢𝐜𝐚𝐭𝐞𝐝 / 𝐜𝐨𝐚𝐥𝐞s𝐜𝐞𝐝 𝐞𝐝𝐢𝐭s:</b> <code>{fw.get('deduplicated_edits', 0)} / {fw.get('coalesced_progress_edits', 0)}</code>\n"
            f"•  <b>𝐭𝐚s𝐤 𝐫𝐞𝐜𝐨𝐯𝐞𝐫𝐲 (𝐝𝐞𝐭𝐞𝐜𝐭𝐞𝐝/𝐝𝐨𝐧𝐞/𝐫𝐞𝐜𝐨𝐯𝐞𝐫𝐞𝐝):</b> <code>{stats.get('task_recovery', {}).get('total_detected', 0)} / {stats.get('task_recovery', {}).get('completed_tasks', 0)} / {stats.get('task_recovery', {}).get('recovered_tasks', 0)}</code>"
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
    if cmd == "errorlogs":
        mode = "err"
    elif cmd == "floodlogs":
        mode = "flood"
    elif cmd == "medialogs":
        mode = "media"

    if len(message.command) > 1:
        arg1 = message.command[1].strip()
        if arg1.isdigit():
            lines_count = max(10, min(200, int(arg1)))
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
            f" <b>𝐞𝐫𝐫𝐨𝐫 𝐫𝐞𝐚𝐝𝐢𝐧𝐠 𝐥𝐨𝐠s:</b> <code>{html.escape(str(e))}</code>",
            parse_mode=enums.ParseMode.HTML,
        )

    message.stop_propagation()


@Client.on_callback_query(filters.regex(r"^logs_act#"))
async def logs_action_cb(client: Client, query: CallbackQuery):
    if not query.from_user or not is_admin_sync(query.from_user.id):
        return await query.answer(" 𝐚𝐝𝐦𝐢𝐧s 𝐨𝐧𝐥𝐲!", show_alert=True)

    act = query.data.split("#", 1)[1]
    logger.info(" 𝐥𝐨𝐠s_𝐚𝐜𝐭 › 𝐚𝐝𝐦𝐢𝐧=%s 𝐚𝐜𝐭𝐢𝐨𝐧=%s", query.from_user.id, act)

    if act == "download":
        has_file = os.path.isfile(LOG_FILE_PATH) and os.path.getsize(LOG_FILE_PATH) > 0
        if not has_file and not MEMORY_LOGS:
            return await query.answer("ℹ 𝐥𝐨𝐠 𝐟𝐢𝐥𝐞 𝐢s 𝐞𝐦𝐩𝐭𝐲!", show_alert=True)

        await query.answer(" s𝐞𝐧𝐝𝐢𝐧𝐠 𝐟𝐮𝐥𝐥 𝐥𝐨𝐠 𝐟𝐢𝐥𝐞...")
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
                " <b>𝐛𝐨𝐭 𝐞x𝐩𝐚𝐧𝐝𝐞𝐝 𝐚𝐩𝐩𝐥𝐢𝐜𝐚𝐭𝐢𝐨𝐧 𝐥𝐨𝐠s (s𝐞𝐜𝐫𝐞𝐭s 𝐫𝐞𝐝𝐚𝐜𝐭𝐞𝐝)</b> \n"
                f"•  <b>𝐥𝐢𝐧𝐞s:</b> <code>{stats['total_lines']}</code> │  <b>s𝐢𝐳𝐞:</b> <code>{len(redacted_full)/1024:.2f} KB</code>"
            ),
            parse_mode=enums.ParseMode.HTML,
        )

    elif act == "paste":
        await query.answer(" 𝐮𝐩𝐥𝐨𝐚𝐝𝐢𝐧𝐠 𝐟𝐮𝐥𝐥 𝐥𝐨𝐠s 𝐭𝐨 𝐩𝐚s𝐭𝐲...")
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
                " <b>𝐟𝐮𝐥𝐥 𝐞x𝐩𝐚𝐧𝐝𝐞𝐝 𝐥𝐨𝐠s 𝐮𝐩𝐥𝐨𝐚𝐝𝐞𝐝!</b> \n\n"
                f"•  <b>𝐰𝐞𝐛 𝐯𝐢𝐞𝐰:</b> <a href='{paste_url}'>{paste_url}</a>\n"
                f"•  <b>𝐫𝐚𝐰 𝐭𝐞x𝐭:</b> <a href='{raw_url}'>{raw_url}</a>",
                reply_markup=build_logs_markup("all", 65),
                parse_mode=enums.ParseMode.HTML,
            )
        else:
            await query.answer(" 𝐩𝐚s𝐭𝐞 s𝐞𝐫𝐯𝐢𝐜𝐞 𝐮𝐧𝐚𝐯𝐚𝐢𝐥𝐚𝐛𝐥𝐞; 𝐮s𝐞 𝐝𝐨𝐰𝐧𝐥𝐨𝐚𝐝 𝐛𝐮𝐭𝐭𝐨𝐧.", show_alert=True)

    elif act == "stats":
        await query.answer(" 𝐥𝐨𝐠 & 𝐟𝐥𝐨𝐨𝐝𝐰𝐚𝐢𝐭 s𝐭𝐚𝐭s")
        stats = get_log_analytics()
        fw = stats["floodwait_solver"]
        text = (
            " <b>𝐞x𝐩𝐚𝐧𝐝𝐞𝐝 𝐥𝐨𝐠s &amp; 𝐟𝐥𝐨𝐨𝐝𝐰𝐚𝐢𝐭 s𝐨𝐥𝐯𝐞𝐫 𝐚𝐧𝐚𝐥𝐲𝐭𝐢𝐜s</b> \n\n"
            f"•  <b>𝐭𝐨𝐭𝐚𝐥 𝐥𝐨𝐠 𝐥𝐢𝐧𝐞s:</b> <code>{stats['total_lines']}</code>\n"
            f"• ℹ <b>𝐢𝐧𝐟𝐨 𝐞𝐯𝐞𝐧𝐭s:</b> <code>{stats['info_count']}</code>\n"
            f"•  <b>𝐰𝐚𝐫𝐧𝐢𝐧𝐠 𝐞𝐯𝐞𝐧𝐭s:</b> <code>{stats['warning_count']}</code>\n"
            f"•  <b>𝐞𝐫𝐫𝐨𝐫 𝐞𝐯𝐞𝐧𝐭s:</b> <code>{stats['error_count']}</code>\n"
            f"•  <b>𝐦𝐞𝐝𝐢𝐚/𝐟𝐟𝐦𝐩𝐞𝐠 𝐞𝐯𝐞𝐧𝐭s:</b> <code>{stats['media_log_lines']}</code>\n"
            f"•  <b>𝐥𝐨𝐠 𝐟𝐢𝐥𝐞 s𝐢𝐳𝐞:</b> <code>{stats['file_size_kb']} KB</code> (𝐫𝐚𝐦: <code>{stats['memory_buffer_count']}/2000</code>)\n"
            f"•  <b>𝐚𝐜𝐭𝐢𝐯𝐞 𝐦𝐞𝐝𝐢𝐚 𝐭𝐚s𝐤s:</b> <code>{stats['active_media_tasks']}</code>\n\n"
            " <b>𝐩𝐫𝐨 𝐟𝐥𝐨𝐨𝐝𝐰𝐚𝐢𝐭 s𝐨𝐥𝐯𝐞𝐫 (asyncio.sleep):</b>\n"
            f"•  <b>𝐡𝐚𝐧𝐝𝐥𝐞𝐝 𝐟𝐥𝐨𝐨𝐝𝐰𝐚𝐢𝐭s:</b> <code>{fw.get('total_events', 0)}</code>\n"
            f"• ⏱ <b>𝐭𝐨𝐭𝐚𝐥 𝐚𝐮𝐭𝐨-s𝐥𝐞𝐩𝐭:</b> <code>{fw.get('total_slept_seconds', 0)}s</code>\n"
            f"•  <b>𝐥𝐚s𝐭 𝐦𝐞𝐭𝐡𝐨𝐝:</b> <code>{html.escape(str(fw.get('last_method', 'None')))}</code> (<code>{fw.get('last_wait_seconds', 0)}s</code>)\n"
            f"•  <b>𝐝𝐞𝐝𝐮𝐩𝐥𝐢𝐜𝐚𝐭𝐞𝐝 / 𝐜𝐨𝐚𝐥𝐞s𝐜𝐞𝐝 𝐞𝐝𝐢𝐭s:</b> <code>{fw.get('deduplicated_edits', 0)} / {fw.get('coalesced_progress_edits', 0)}</code>\n"
            f"•  <b>𝐭𝐚s𝐤 𝐫𝐞𝐜𝐨𝐯𝐞𝐫𝐲 (𝐝𝐞𝐭𝐞𝐜𝐭𝐞𝐝/𝐝𝐨𝐧𝐞/𝐫𝐞𝐜𝐨𝐯𝐞𝐫𝐞𝐝):</b> <code>{stats.get('task_recovery', {}).get('total_detected', 0)} / {stats.get('task_recovery', {}).get('completed_tasks', 0)} / {stats.get('task_recovery', {}).get('recovered_tasks', 0)}</code>"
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
        await query.answer(f" 𝐥𝐨𝐠s ({mode.upper()} • {lines_count})" if ok else " 𝐚𝐥𝐫𝐞𝐚𝐝𝐲 𝐮𝐩 𝐭𝐨 𝐝𝐚𝐭𝐞!")

    elif act == "confirm_clear":
        await query.answer()
        await safe_edit_message(
            query.message,
            " <b>𝐜𝐨𝐧𝐟𝐢𝐫𝐦 𝐜𝐥𝐞𝐚𝐫 𝐥𝐨𝐠s?</b> \n\n"
            "𝐭𝐡𝐢s 𝐰𝐢𝐥𝐥 𝐭𝐫𝐮𝐧𝐜𝐚𝐭𝐞 <code>TelegramBot.txt</code> 𝐚𝐧𝐝 𝐫𝐞s𝐞𝐭 𝐭𝐡𝐞 𝐢𝐧-𝐦𝐞𝐦𝐨𝐫𝐲 𝐥𝐨𝐠 𝐛𝐮𝐟𝐟𝐞𝐫.",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(" 𝐜𝐨𝐧𝐟𝐢𝐫𝐦", callback_data="logs_act#do_clear"),
                    InlineKeyboardButton(" 𝐜𝐚𝐧𝐜𝐞𝐥", callback_data="logs_act#refresh"),
                ]
            ]),
            parse_mode=enums.ParseMode.HTML,
        )

    elif act == "do_clear":
        try:
            with open(LOG_FILE_PATH, "w", encoding="utf-8") as f:
                f.write("")
            MEMORY_LOGS.clear()
            logger.info(" 𝐥𝐨𝐠s 𝐜𝐥𝐞𝐚𝐫𝐞𝐝 𝐛𝐲 𝐚𝐝𝐦𝐢𝐧 › %s", query.from_user.id)
            await query.answer(" 𝐥𝐨𝐠s 𝐜𝐥𝐞𝐚𝐫𝐞𝐝!", show_alert=True)
            await safe_edit_message(
                query.message,
                " <b>𝐥𝐨𝐠s 𝐜𝐥𝐞𝐚𝐫𝐞𝐝 s𝐮𝐜𝐜𝐞ss𝐟𝐮𝐥𝐥𝐲!</b> ",
                reply_markup=InlineKeyboardMarkup([
                    [
                        InlineKeyboardButton(" 𝐯𝐢𝐞𝐰 𝐥𝐨𝐠s", callback_data="logs_act#refresh"),
                        InlineKeyboardButton(" 𝐚𝐝𝐦𝐢𝐧 𝐩𝐚𝐧𝐞𝐥", callback_data="adm_panel#home"),
                    ]
                ]),
                parse_mode=enums.ParseMode.HTML,
            )
        except Exception as e:
            await query.answer(f" 𝐞𝐫𝐫𝐨𝐫: {e}", show_alert=True)

    elif act == "close":
        await query.answer(" 𝐜𝐥𝐨s𝐞𝐝")
        try:
            await query.message.delete()
        except Exception:
            pass
    else:
        await query.answer(" 𝐮𝐧𝐤𝐧𝐨𝐰𝐧 𝐥𝐨𝐠 𝐚𝐜𝐭𝐢𝐨𝐧", show_alert=True)
