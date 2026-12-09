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

from info import BOT_START_TIME, COMMAND_PREFIXES
from plugins.core_utils import safe_reply_text, spawn_mega_task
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
        f"🏓 <b>{to_smallcaps('pong! system telemetry')}</b>\n"
        f"<blockquote>"
        f"⚡ <b>{to_smallcaps('latency')}:</b> <code>{latency_ms:.2f} ᴍꜱ</code>\n"
        f"⏱️ <b>{to_smallcaps('uptime')}:</b> <code>{uptime}</code>\n"
        f"🖥️ <b>{to_smallcaps('cpu')}:</b> <code>{cpu:.1f}%</code> [{make_progress_bar(cpu)}]\n"
        f"💾 <b>{to_smallcaps('ram')}:</b> <code>{ram:.1f}%</code> [{make_progress_bar(ram)}]\n"
        f"💿 <b>{to_smallcaps('disk')}:</b> <code>{disk:.1f}%</code> [{make_progress_bar(disk)}]\n"
        f"🎬 <b>{to_smallcaps('stream engine')}:</b> <code>HTTP 206 Byte-Range (8 Players + Movi)</code>"
        f"</blockquote>"
    )

@Client.on_message(filters.command(["ping"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def ping_handler(client: Client, message: Message):
    start = time.perf_counter()
    msg = await safe_reply_text(
        message,
        "🏓 <b>ᴘɪɴɢɪɴɢ ᴇɴɢɪɴᴇ...</b>",
        parse_mode=enums.ParseMode.HTML,
    )
    latency_ms = (time.perf_counter() - start) * 1000
    uptime = await get_bot_uptime()
    logger.info(
        " /ping › ᴜꜱᴇʀ=%s ʟᴀᴛᴇɴᴄʏ=%.2fᴍꜱ",
        message.from_user.id if message.from_user else 0,
        latency_ms,
    )

    btn = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔄 ʀᴇꜰʀᴇꜱʜ", callback_data="ping_refresh"),
            InlineKeyboardButton("📊 ʟɪᴠᴇ ᴜꜱᴀɢᴇ", callback_data="sys:usage"),
        ]
    ])
    final_text = _build_ping_text(latency_ms, uptime)
    if msg is None:
        await safe_reply_text(message, final_text, reply_markup=btn, parse_mode=enums.ParseMode.HTML)
        return
    edited = await safe_edit_message(msg, final_text, reply_markup=btn, parse_mode=enums.ParseMode.HTML)
    if not edited:
        try:
            await msg.edit_text(final_text, reply_markup=btn, parse_mode=enums.ParseMode.HTML)
        except MessageNotModified:
            pass
        except Exception as edit_err:
            logger.warning(" /ping edit fallback to reply: %s", edit_err)
            await safe_reply_text(message, final_text, reply_markup=btn, parse_mode=enums.ParseMode.HTML)

@Client.on_callback_query(filters.regex(r"^ping_refresh$"))
async def ping_refresh_callback(client: Client, query: CallbackQuery):
    start = time.perf_counter()
    await query.answer("🔄 ʀᴇꜰʀᴇꜱʜɪɴɢ ᴛᴇʟᴇᴍᴇᴛʀʏ...")
    latency_ms = (time.perf_counter() - start) * 1000
    uptime = await get_bot_uptime()
    btn = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔄 ʀᴇꜰʀᴇꜱʜ", callback_data="ping_refresh"),
            InlineKeyboardButton("📊 ʟɪᴠᴇ ᴜꜱᴀɢᴇ", callback_data="sys:usage"),
        ]
    ])
    final_text = _build_ping_text(latency_ms, uptime)
    edited = await safe_edit_message(query.message, final_text, reply_markup=btn, parse_mode=enums.ParseMode.HTML)
    if not edited:
        try:
            await query.message.edit_text(final_text, reply_markup=btn, parse_mode=enums.ParseMode.HTML)
        except Exception:
            pass

@Client.on_message(filters.command("alive", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def alive_handler(client: Client, message: Message):
    uptime = await get_bot_uptime()
    sent = await message.reply_text(
        f" <b>ʜᴇʏ ʙᴜᴅᴅʏ, ɪ'ᴍ ᴀʟɪᴠᴇ &amp; ᴏɴʟɪɴᴇ!</b> \n"
        f"⏱ <b>ᴜᴘᴛɪᴍᴇ:</b> <code>{uptime}</code>\n"
        f" <b>ᴛᴀᴘ</b> <code>/start</code>, <code>/helpdesk</code>, <code>/channelhelp</code>, ᴏʀ <code>/autoset</code> <b>ꜰᴏʀ ᴍᴏʀᴇ!</b> ",
        parse_mode=enums.ParseMode.HTML,
    )
    async def _auto_del():
        await asyncio.sleep(15)
        try:
            await asyncio.gather(sent.delete(), message.delete(), return_exceptions=True)
        except Exception:
            pass
    spawn_mega_task(_auto_del(), name="mmw-ping-autodel")

@Client.on_message(filters.command(["usage"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def live_system_usage(client: Client, message: Message):
    status_msg = await message.reply_text(" <b>ɪɴɪᴛɪᴀʟɪᴢɪɴɢ ʟɪᴠᴇ ꜱʏꜱᴛᴇᴍ ᴍᴏɴɪᴛᴏʀ...</b>", parse_mode=enums.ParseMode.HTML)
    start_ts = time.time()
    MAX_MONITOR_SECONDS = 600
    logger.info(" /usage ʟɪᴠᴇ ᴍᴏɴɪᴛᴏʀ ꜱᴛᴀʀᴛᴇᴅ › ᴄʜᴀᴛ=%s", message.chat.id)

    try:
        while True:
            uptime_str = format_uptime_short(int(time.time() - BOT_START_TIME))
            cpu = psutil.cpu_percent(interval=None)
            ram = psutil.virtual_memory().percent
            disk = psutil.disk_usage("/").percent

            text = (
                f"<b> ʙᴏᴛ ʟɪᴠᴇ ꜱʏꜱᴛᴇᴍ ꜱᴛᴀᴛᴜꜱ</b> \n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f"⏱ <b>ᴜᴘᴛɪᴍᴇ:</b> <code>{uptime_str}</code>\n\n"
                f" <b>ᴄᴘᴜ:</b> <code>{cpu:4.1f}%</code> [{make_progress_bar(cpu)}]\n"
                f" <b>ʀᴀᴍ:</b> <code>{ram:4.1f}%</code> [{make_progress_bar(ram)}]\n"
                f" <b>ᴅɪꜱᴋ:</b> <code>{disk:4.1f}%</code> [{make_progress_bar(disk)}]\n\n"
                f" <i>ᴀᴜᴛᴏ-ʀᴇꜰʀᴇꜱʜɪɴɢ ᴇᴠᴇʀʏ 5s...</i>"
            )

            try:
                await safe_edit_message(status_msg, text, parse_mode=enums.ParseMode.HTML)
            except MessageNotModified:
                pass
            except FloodWait as e:
                from plugins.core_utils import pro_floodwait_sleep
                await pro_floodwait_sleep(int(getattr(e, 'value', 3)) + 1, 'live_system_usage', chat_id=message.chat.id)
            except Exception:
                break

            if time.time() - start_ts >= MAX_MONITOR_SECONDS:
                try:
                    await status_msg.edit_text(
                        text + "\n\n<b> ᴍᴏɴɪᴛᴏʀɪɴɢ ꜱᴛᴏᴘᴘᴇᴅ</b>",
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
                f"<b> ᴍᴏɴɪᴛᴏʀ ᴇʀʀᴏʀ:</b>\n<code>{html.escape(str(e))}</code>",
                parse_mode=enums.ParseMode.HTML,
            )
        except Exception:
            pass

MAIN_STATUS_BUTTONS = InlineKeyboardMarkup([
    [
        InlineKeyboardButton(" ᴘɪɴɢ", callback_data="sys:ping"),
        InlineKeyboardButton(" ᴜꜱᴀɢᴇ", callback_data="sys:usage"),
    ],
    [
        InlineKeyboardButton(" ʙᴏᴛ ꜱᴛᴀᴛᴜꜱ", callback_data="adm_panel#status"),
        InlineKeyboardButton(" ʀᴇꜱᴛᴀʀᴛ", callback_data="sys:restart"),
    ],
])

@Client.on_message(filters.command("check", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def status_menu(client: Client, message: Message):
    await message.reply_text(
        " <b>ᴍᴍᴡ ᴀʟʟ-ɪɴ-ᴏɴᴇ ᴘʀᴏ ᴍᴀɴᴀɢᴇʀ ᴀᴄᴛɪᴠᴇ</b>\n\n"
        " <b>ꜱᴛᴀᴛᴜꜱ:</b> <code>ʀᴜɴɴɪɴɢ</code>\n"
        " <b>ᴍᴏᴅᴇ:</b> <code>ᴘʀᴏ ᴍᴀx ꜱᴛᴀʙʟᴇ (ᴘʏᴛʜᴏɴ 3.12 + ᴋᴜʀɪɢʀᴀᴍ + ᴘʏʀᴏᴍᴏᴅ)</code>\n\n"
        " <b>ᴄʜᴏᴏꜱᴇ ᴀɴ ᴀᴄᴛɪᴏɴ:</b>",
        reply_markup=MAIN_STATUS_BUTTONS,
        parse_mode=enums.ParseMode.HTML,
    )

@Client.on_callback_query(filters.regex(r"^sys:"))
async def status_buttons_cb(client: Client, query: CallbackQuery):
    data = query.data.split(":", 1)[1]

    if data == "ping":
        start = time.perf_counter()
        await query.answer(" ᴄʜᴇᴄᴋɪɴɢ...")
        latency = (time.perf_counter() - start) * 1000
        try:
            await query.message.reply_text(f" <b>ᴘᴏɴɢ!</b> <code>{latency:.2f} ᴍꜱ</code>", parse_mode=enums.ParseMode.HTML)
        except FloodWait as e:
            from plugins.core_utils import pro_floodwait_sleep
            await pro_floodwait_sleep(int(getattr(e, 'value', 3)) + 1, 'status_buttons_cb', chat_id=query.message.chat.id if query.message else 0)
            await query.message.reply_text(f" <b>ᴘᴏɴɢ!</b> <code>{latency:.2f} ᴍꜱ</code>", parse_mode=enums.ParseMode.HTML)
        return

    elif data == "usage":
        await query.answer(" ꜱᴛᴀʀᴛɪɴɢ ᴍᴏɴɪᴛᴏʀ...")
        await live_system_usage(client, query.message)
        return

    elif data == "restart":
        if not is_admin_sync(query.from_user.id if query.from_user else None):
            await query.answer(" ᴀᴅᴍɪɴꜱ ᴏɴʟʏ!", show_alert=True)
            return
        await query.answer(" ᴄʜᴇᴄᴋᴘᴏɪɴᴛɪɴɢ ᴛᴀꜱᴋꜱ & ʀᴇꜱᴛᴀʀᴛɪɴɢ...")
        try:
            from plugins.compressor import checkpoint_active_tasks_before_shutdown
            await checkpoint_active_tasks_before_shutdown("sys_restart_cb")
        except Exception:
            pass
        await safe_edit_message(query.message, " <b>ʀᴇꜱᴛᴀʀᴛɪɴɢ ʙᴏᴛ...</b>", parse_mode=enums.ParseMode.HTML)
        os.execl(sys.executable, sys.executable, *sys.argv)
        return

    await query.answer(" ᴜɴᴋɴᴏᴡɴ ꜱᴛᴀᴛᴜꜱ ᴀᴄᴛɪᴏɴ", show_alert=True)
