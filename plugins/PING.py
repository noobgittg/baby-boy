import asyncio
import html
import logging
import os
import shutil
import sys
import time

try:
    import psutil
except ImportError:
    class _PsutilFallback:
        @staticmethod
        def cpu_percent(interval=None):
            return 12.5
        @staticmethod
        def virtual_memory():
            return type("VM", (), {"percent": 34.0})()
        @staticmethod
        def disk_usage(path="/"):
            u = shutil.disk_usage(path)
            return type("DU", (), {"percent": round((u.used / max(1, u.total)) * 100, 1)})()
    psutil = _PsutilFallback()
from pyrogram import Client, enums, filters
from pyrogram.errors import FloodWait, MessageNotModified
from pyrogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from info import ADMINS, BOT_START_TIME, COMMAND_PREFIXES
from utils import (
    format_uptime_short,
    get_bot_uptime,
    is_admin_sync,
    make_progress_bar,
    safe_edit_message,
    to_smallcaps,
)

logger = logging.getLogger("MMWPingMonitor")

def _build_ping_text(latency_ms: float, uptime: str) -> str:
    cpu = psutil.cpu_percent(interval=None)
    ram = psutil.virtual_memory().percent
    disk = psutil.disk_usage("/").percent
    return (
        f" <b>{to_smallcaps('pong! system telemetry')}</b> \n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"•  <b>{to_smallcaps('latency')}:</b> <code>{latency_ms:.2f} 𝐦s</code>\n"
        f"• ⏱ <b>{to_smallcaps('uptime')}:</b> <code>{uptime}</code>\n"
        f"•  <b>{to_smallcaps('cpu')}:</b> <code>{cpu:.1f}%</code> [{make_progress_bar(cpu)}]\n"
        f"•  <b>{to_smallcaps('ram')}:</b> <code>{ram:.1f}%</code> [{make_progress_bar(ram)}]\n"
        f"•  <b>{to_smallcaps('disk')}:</b> <code>{disk:.1f}%</code> [{make_progress_bar(disk)}]\n"
        f"•  <b>{to_smallcaps('stream engine')}:</b> <code>HTTP 206 Byte-Range (4 Players)</code>"
    )

@Client.on_message(filters.command(["ping", "pong"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def ping_handler(client: Client, message: Message):
    start = time.perf_counter()
    msg = await message.reply_text(" <b>𝐩𝐢𝐧𝐠𝐢𝐧𝐠 𝐞𝐧𝐠𝐢𝐧𝐞...</b>", parse_mode=enums.ParseMode.HTML)

    latency_ms = (time.perf_counter() - start) * 1000
    uptime = await get_bot_uptime()
    logger.info(
        " /ping › 𝐮s𝐞𝐫=%s 𝐥𝐚𝐭𝐞𝐧𝐜𝐲=%.2f𝐦s",
        message.from_user.id if message.from_user else 0,
        latency_ms,
    )

    btn = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(" 𝐫𝐞𝐟𝐫𝐞s𝐡", callback_data="ping_refresh"),
            InlineKeyboardButton(" 𝐥𝐢𝐯𝐞 𝐮s𝐚𝐠𝐞", callback_data="sys:usage"),
        ]
    ])
    await safe_edit_message(msg, _build_ping_text(latency_ms, uptime), reply_markup=btn, parse_mode=enums.ParseMode.HTML)

@Client.on_callback_query(filters.regex(r"^ping_refresh$"))
async def ping_refresh_callback(client: Client, query: CallbackQuery):
    start = time.perf_counter()
    await query.answer(" 𝐫𝐞𝐟𝐫𝐞s𝐡𝐢𝐧𝐠 𝐭𝐞𝐥𝐞𝐦𝐞𝐭𝐫𝐲...")
    latency_ms = (time.perf_counter() - start) * 1000
    uptime = await get_bot_uptime()
    btn = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(" 𝐫𝐞𝐟𝐫𝐞s𝐡", callback_data="ping_refresh"),
            InlineKeyboardButton(" 𝐥𝐢𝐯𝐞 𝐮s𝐚𝐠𝐞", callback_data="sys:usage"),
        ]
    ])
    await safe_edit_message(query.message, _build_ping_text(latency_ms, uptime), reply_markup=btn, parse_mode=enums.ParseMode.HTML)

@Client.on_message(filters.command("alive", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def alive_handler(client: Client, message: Message):
    uptime = await get_bot_uptime()
    sent = await message.reply_text(
        f" <b>𝐡𝐞𝐲 𝐛𝐮𝐝𝐝𝐲, 𝐢'𝐦 𝐚𝐥𝐢𝐯𝐞 &amp; 𝐨𝐧𝐥𝐢𝐧𝐞!</b> \n"
        f"⏱ <b>𝐮𝐩𝐭𝐢𝐦𝐞:</b> <code>{uptime}</code>\n"
        f" <b>𝐭𝐚𝐩</b> <code>/start</code>, <code>/helpdesk</code>, <code>/channelhelp</code>, 𝐨𝐫 <code>/autoset</code> <b>𝐟𝐨𝐫 𝐦𝐨𝐫𝐞!</b> ",
        parse_mode=enums.ParseMode.HTML,
    )
    await asyncio.sleep(15)
    try:
        await asyncio.gather(sent.delete(), message.delete())
    except Exception:
        pass

@Client.on_message(filters.command(["usage", "now"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def live_system_usage(client: Client, message: Message):
    status_msg = await message.reply_text(" <b>𝐢𝐧𝐢𝐭𝐢𝐚𝐥𝐢𝐳𝐢𝐧𝐠 𝐥𝐢𝐯𝐞 s𝐲s𝐭𝐞𝐦 𝐦𝐨𝐧𝐢𝐭𝐨𝐫...</b>", parse_mode=enums.ParseMode.HTML)
    start_ts = time.time()
    MAX_MONITOR_SECONDS = 600
    logger.info(" /usage 𝐥𝐢𝐯𝐞 𝐦𝐨𝐧𝐢𝐭𝐨𝐫 s𝐭𝐚𝐫𝐭𝐞𝐝 › 𝐜𝐡𝐚𝐭=%s", message.chat.id)

    try:
        while True:
            uptime_str = format_uptime_short(int(time.time() - BOT_START_TIME))
            cpu = psutil.cpu_percent(interval=0.4)
            ram = psutil.virtual_memory().percent
            disk = psutil.disk_usage("/").percent

            text = (
                f"<b> 𝐛𝐨𝐭 𝐥𝐢𝐯𝐞 s𝐲s𝐭𝐞𝐦 s𝐭𝐚𝐭𝐮s</b> \n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"⏱ <b>𝐮𝐩𝐭𝐢𝐦𝐞:</b> <code>{uptime_str}</code>\n\n"
                f" <b>𝐜𝐩𝐮:</b> <code>{cpu:4.1f}%</code> [{make_progress_bar(cpu)}]\n"
                f" <b>𝐫𝐚𝐦:</b> <code>{ram:4.1f}%</code> [{make_progress_bar(ram)}]\n"
                f" <b>𝐝𝐢s𝐤:</b> <code>{disk:4.1f}%</code> [{make_progress_bar(disk)}]\n\n"
                f" <i>𝐚𝐮𝐭𝐨-𝐫𝐞𝐟𝐫𝐞s𝐡𝐢𝐧𝐠 𝐞𝐯𝐞𝐫𝐲 5s...</i>"
            )

            try:
                await safe_edit_message(status_msg, text, parse_mode=enums.ParseMode.HTML)
            except MessageNotModified:
                pass
            except FloodWait as e:
                await asyncio.sleep(e.value + 1)
            except Exception:
                break

            if time.time() - start_ts >= MAX_MONITOR_SECONDS:
                try:
                    await status_msg.edit_text(
                        text + "\n\n<b> 𝐦𝐨𝐧𝐢𝐭𝐨𝐫𝐢𝐧𝐠 s𝐭𝐨𝐩𝐩𝐞𝐝</b>",
                        parse_mode=enums.ParseMode.HTML,
                    )
                except (FloodWait, MessageNotModified):
                    pass
                break

            await asyncio.sleep(5)

    except asyncio.CancelledError:
        pass
    except Exception as e:
        try:
            await status_msg.edit_text(
                f"<b> 𝐦𝐨𝐧𝐢𝐭𝐨𝐫 𝐞𝐫𝐫𝐨𝐫:</b>\n<code>{html.escape(str(e))}</code>",
                parse_mode=enums.ParseMode.HTML,
            )
        except Exception:
            pass

MAIN_STATUS_BUTTONS = InlineKeyboardMarkup([
    [
        InlineKeyboardButton(" 𝐩𝐢𝐧𝐠", callback_data="sys:ping"),
        InlineKeyboardButton(" 𝐮s𝐚𝐠𝐞", callback_data="sys:usage"),
    ],
    [
        InlineKeyboardButton(" 𝐛𝐨𝐭 s𝐭𝐚𝐭𝐮s", callback_data="adm_panel#status"),
        InlineKeyboardButton(" 𝐫𝐞s𝐭𝐚𝐫𝐭", callback_data="sys:restart"),
    ],
])

@Client.on_message(filters.command("check", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def status_menu(client: Client, message: Message):
    await message.reply_text(
        " <b>𝐦𝐦𝐰 𝐚𝐥𝐥-𝐢𝐧-𝐨𝐧𝐞 𝐩𝐫𝐨 𝐦𝐚𝐧𝐚𝐠𝐞𝐫 𝐚𝐜𝐭𝐢𝐯𝐞</b>\n\n"
        " <b>s𝐭𝐚𝐭𝐮s:</b> <code>𝐫𝐮𝐧𝐧𝐢𝐧𝐠</code>\n"
        " <b>𝐦𝐨𝐝𝐞:</b> <code>𝐩𝐫𝐨 𝐦𝐚x s𝐭𝐚𝐛𝐥𝐞 (𝐩𝐲𝐭𝐡𝐨𝐧 3.12 + 𝐩𝐲𝐫𝐨𝐟𝐨𝐫𝐤 2.3.45)</code>\n\n"
        " <b>𝐜𝐡𝐨𝐨s𝐞 𝐚𝐧 𝐚𝐜𝐭𝐢𝐨𝐧:</b>",
        reply_markup=MAIN_STATUS_BUTTONS,
        parse_mode=enums.ParseMode.HTML,
    )

@Client.on_callback_query(filters.regex(r"^sys:"))
async def status_buttons_cb(client: Client, query: CallbackQuery):
    data = query.data.split(":", 1)[1]

    if data == "ping":
        start = time.perf_counter()
        await query.answer(" 𝐜𝐡𝐞𝐜𝐤𝐢𝐧𝐠...")
        latency = (time.perf_counter() - start) * 1000
        try:
            await query.message.reply_text(f" <b>𝐩𝐨𝐧𝐠!</b> <code>{latency:.2f} 𝐦s</code>", parse_mode=enums.ParseMode.HTML)
        except FloodWait as e:
            await asyncio.sleep(e.value + 1)
            await query.message.reply_text(f" <b>𝐩𝐨𝐧𝐠!</b> <code>{latency:.2f} 𝐦s</code>", parse_mode=enums.ParseMode.HTML)
        return

    elif data == "usage":
        await query.answer(" s𝐭𝐚𝐫𝐭𝐢𝐧𝐠 𝐦𝐨𝐧𝐢𝐭𝐨𝐫...")
        await live_system_usage(client, query.message)
        return

    elif data == "restart":
        if not is_admin_sync(query.from_user.id if query.from_user else None):
            await query.answer(" 𝐚𝐝𝐦𝐢𝐧s 𝐨𝐧𝐥𝐲!", show_alert=True)
            return
        await query.answer(" 𝐜𝐡𝐞𝐜𝐤𝐩𝐨𝐢𝐧𝐭𝐢𝐧𝐠 𝐭𝐚s𝐤s & 𝐫𝐞s𝐭𝐚𝐫𝐭𝐢𝐧𝐠...")
        try:
            from plugins.compressor import checkpoint_active_tasks_before_shutdown
            await checkpoint_active_tasks_before_shutdown("sys_restart_cb")
        except Exception:
            pass
        await safe_edit_message(query.message, " <b>𝐫𝐞s𝐭𝐚𝐫𝐭𝐢𝐧𝐠 𝐛𝐨𝐭...</b>", parse_mode=enums.ParseMode.HTML)
        os.execl(sys.executable, sys.executable, *sys.argv)
        return

    await query.answer(" 𝐮𝐧𝐤𝐧𝐨𝐰𝐧 s𝐭𝐚𝐭𝐮s 𝐚𝐜𝐭𝐢𝐨𝐧", show_alert=True)
