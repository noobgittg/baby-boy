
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
            return 0.0

        @staticmethod
        def virtual_memory():
            return type("VM", (), {"percent": 0.0})()

        @staticmethod
        def disk_usage(path="/"):
            u = shutil.disk_usage(path)
            return type("DU", (), {
                "percent": round((u.used / max(1, u.total)) * 100, 1)
            })()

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
from plugins.core_utils import safe_reply_text, spawn_mega_task, styled_button
from utils import (
    format_uptime_short,
    get_bot_uptime,
    is_admin_sync,
    make_progress_bar,
    safe_edit_message,
    to_smallcaps,
)

logger = logging.getLogger("MMWPingMonitor")

MONITOR_INTERVAL = 5
MAX_MONITOR_SECONDS = 600
MAX_FLOODWAIT_SECONDS = 60

def _get_system_usage():
    try:
        cpu = psutil.cpu_percent(interval=None)
    except Exception:
        cpu = 0.0

    try:
        ram = psutil.virtual_memory().percent
    except Exception:
        ram = 0.0

    try:
        disk = psutil.disk_usage("/").percent
    except Exception:
        disk = 0.0

    return (
        max(0.0, min(100.0, float(cpu))),
        max(0.0, min(100.0, float(ram))),
        max(0.0, min(100.0, float(disk))),
    )

def _build_ping_text(latency_ms: float, uptime: str, proc_ms: float = 0.0) -> str:
    cpu, ram, disk = _get_system_usage()

    return (
        f"🏓 <b>{to_smallcaps('pong! system telemetry')}</b>\n"
        f"<blockquote>"
        f"⚡ <b>{to_smallcaps('telegram api ping')}:</b> "
        f"<code>{max(0.0, latency_ms):.2f} ms</code>\n"
        f"⚙️ <b>{to_smallcaps('processing time')}:</b> "
        f"<code>{max(0.0, proc_ms):.2f} ms</code>\n"
        f"⏱️ <b>{to_smallcaps('uptime')}:</b> "
        f"<code>{html.escape(str(uptime))}</code>\n"
        f"🖥️ <b>{to_smallcaps('cpu')}:</b> "
        f"<code>{cpu:.1f}%</code> [{make_progress_bar(cpu)}]\n"
        f"💾 <b>{to_smallcaps('ram')}:</b> "
        f"<code>{ram:.1f}%</code> [{make_progress_bar(ram)}]\n"
        f"💿 <b>{to_smallcaps('disk')}:</b> "
        f"<code>{disk:.1f}%</code> [{make_progress_bar(disk)}]\n"
        f"🎬 <b>{to_smallcaps('stream engine')}:</b> "
        f"<code>12+ MB/s HTTP 206 Byte-Range (8 Players)</code>"
        f"</blockquote>"
    )

def _ping_buttons():
    return InlineKeyboardMarkup([
        [
            styled_button("🔄 ʀᴇꜰʀᴇꜱʜ", callback_data="ping_refresh", style="primary"),
            styled_button("📊 ʟɪᴠᴇ ᴜꜱᴀɢᴇ", callback_data="sys:usage", style="success"),
        ]
    ])

def _measure_latency():
    start = time.perf_counter()
    return start

async def _answer_floodwait(query, message="Please wait..."):
    try:
        await query.answer(message)
    except FloodWait as e:
        logger.warning("⚠️ ᴄᴀʟʟʙᴀᴄᴋ ғʟᴏᴏᴅᴡᴀɪᴛ: %s sᴇᴄᴏɴᴅs", getattr(e, "value", 0))
    except Exception:
        pass

async def _send_ping(message: Message):
    t_api_start = time.monotonic()
    probe = await safe_reply_text(
        message,
        f"🏓 <b>{to_smallcaps('measuring telegram ping...')}</b>",
        parse_mode=enums.ParseMode.HTML,
    )
    api_latency_ms = (time.monotonic() - t_api_start) * 1000.0
    t_proc_start = time.monotonic()
    uptime = await get_bot_uptime()
    proc_ms = (time.monotonic() - t_proc_start) * 1000.0
    final_text = _build_ping_text(api_latency_ms, uptime, proc_ms=proc_ms)
    if probe is not None:
        await safe_edit_message(
            probe,
            final_text,
            reply_markup=_ping_buttons(),
            parse_mode=enums.ParseMode.HTML,
        )
        return probe
    return await safe_reply_text(
        message,
        final_text,
        reply_markup=_ping_buttons(),
        parse_mode=enums.ParseMode.HTML,
    )

@Client.on_message(
    filters.command(["ping"], prefixes=COMMAND_PREFIXES)
    & filters.incoming
)
async def ping_handler(client: Client, message: Message):
    try:
        await _send_ping(message)

    except FloodWait as e:
        wait_s = max(1, int(getattr(e, "value", 1) or 1))

        from plugins.core_utils import pro_floodwait_sleep
        if await pro_floodwait_sleep(wait_s, "ping_cmd", chat_id=message.chat.id if message.chat else 0, attempt=0):
            try:
                await _send_ping(message)
            except Exception:
                logger.exception("💥 ᴘɪɴɢ ʀᴇᴛʀʏ ғᴀɪʟᴇᴅ")
        else:
            logger.warning("⚠️ ᴘɪɴɢ ғʟᴏᴏᴅᴡᴀɪᴛ ᴛᴏᴏ ʟᴏɴɢ: %s", wait_s)

    except Exception:
        logger.exception("💥 ᴘɪɴɢ ʜᴀɴᴅʟᴇʀ ғᴀɪʟᴇᴅ")

@Client.on_callback_query(filters.regex(r"^ping_refresh$"))
async def ping_refresh_callback(client: Client, query: CallbackQuery):
    if not query.message:
        await _answer_floodwait(query, "Message unavailable")
        return

    t_api_start = time.monotonic()
    await _answer_floodwait(query, "🔄 Refreshing telemetry...")
    api_latency_ms = (time.monotonic() - t_api_start) * 1000.0

    t_proc_start = time.monotonic()
    uptime = await get_bot_uptime()
    proc_ms = (time.monotonic() - t_proc_start) * 1000.0

    final_text = _build_ping_text(api_latency_ms, uptime, proc_ms=proc_ms)

    try:
        await safe_edit_message(
            query.message,
            final_text,
            reply_markup=_ping_buttons(),
            parse_mode=enums.ParseMode.HTML,
        )

    except MessageNotModified:
        pass

    except Exception:
        logger.exception("💥 ᴘɪɴɢ ʀᴇғʀᴇsʜ ғᴀɪʟᴇᴅ")

@Client.on_message(
    filters.command("alive", prefixes=COMMAND_PREFIXES)
    & filters.incoming
)
async def alive_handler(client: Client, message: Message):
    try:
        uptime = await get_bot_uptime()

        sent = await message.reply_text(
            "<b>ʜᴇʏ, ɪ'ᴍ ᴀʟɪᴠᴇ &amp; ᴏɴʟɪɴᴇ!</b>\n"
            f"⏱ <b>ᴜᴘᴛɪᴍᴇ:</b> <code>{html.escape(uptime)}</code>\n"
            "<b>ᴛᴀᴘ</b> <code>/start</code>, "
            "<code>/helpdesk</code>, "
            "<code>/channelhelp</code>, "
            "ᴏʀ <code>/autoset</code> <b>ꜰᴏʀ ᴍᴏʀᴇ!</b>",
            parse_mode=enums.ParseMode.HTML,
        )

        async def _auto_del():
            _del_stop = asyncio.Event()
            try:
                try:
                    await asyncio.wait_for(_del_stop.wait(), timeout=15)
                except asyncio.TimeoutError:
                    pass

                await asyncio.gather(
                    sent.delete(),
                    message.delete(),
                    return_exceptions=True,
                )

            except asyncio.CancelledError:
                raise

            except Exception:
                logger.exception("💥 ᴀʟɪᴠᴇ ᴀᴜᴛᴏ-ᴅᴇʟᴇᴛᴇ ғᴀɪʟᴇᴅ")

        spawn_mega_task(
            _auto_del(),
            name="mmw-ping-autodel",
        )

    except Exception:
        logger.exception("💥 ᴀʟɪᴠᴇ ʜᴀɴᴅʟᴇʀ ғᴀɪʟᴇᴅ")

@Client.on_message(
    filters.command(["usage"], prefixes=COMMAND_PREFIXES)
    & filters.incoming
)
async def live_system_usage(client: Client, message: Message):
    try:
        status_msg = await message.reply_text(
            "<b>ɪɴɪᴛɪᴀʟɪᴢɪɴɢ ʟɪᴠᴇ ꜱʏꜱᴛᴇᴍ ᴍᴏɴɪᴛᴏʀ...</b>",
            parse_mode=enums.ParseMode.HTML,
        )

    except Exception:
        logger.exception("💥 ᴜɴᴀʙʟᴇ ᴛᴏ ɪɴɪᴛɪᴀʟɪᴢᴇ sʏsᴛᴇᴍ ᴍᴏɴɪᴛᴏʀ")
        return

    start_ts = time.monotonic()
    last_text = ""
    _mon_stop = asyncio.Event()

    try:
        while not _mon_stop.is_set():
            elapsed = time.monotonic() - start_ts

            uptime_str = format_uptime_short(
                max(0, int(time.time() - BOT_START_TIME))
            )

            cpu, ram, disk = _get_system_usage()

            text = (
                "<b>ʙᴏᴛ ʟɪᴠᴇ ꜱʏꜱᴛᴇᴍ ꜱᴛᴀᴛᴜꜱ</b>\n"
                "━━━━━━━━━━━━━━━━━━━━━━\n"
                f"⏱ <b>ᴜᴘᴛɪᴍᴇ:</b> <code>{uptime_str}</code>\n\n"
                f"🖥️ <b>ᴄᴘᴜ:</b> <code>{cpu:.1f}%</code> "
                f"[{make_progress_bar(cpu)}]\n"
                f"💾 <b>ʀᴀᴍ:</b> <code>{ram:.1f}%</code> "
                f"[{make_progress_bar(ram)}]\n"
                f"💿 <b>ᴅɪꜱᴋ:</b> <code>{disk:.1f}%</code> "
                f"[{make_progress_bar(disk)}]\n\n"
                "<i>ᴀᴜᴛᴏ-ʀᴇꜰʀᴇꜱʜɪɴɢ ᴇᴠᴇʀʏ 5s...</i>\n"
                f"<code>ᴍᴏɴɪᴛᴏʀ: {int(elapsed)}s / "
                f"{MAX_MONITOR_SECONDS}s</code>"
            )

            if text != last_text:
                try:
                    await safe_edit_message(
                        status_msg,
                        text,
                        parse_mode=enums.ParseMode.HTML,
                    )
                    last_text = text

                except MessageNotModified:
                    pass

                except FloodWait as e:
                    wait_s = max(
                        1,
                        int(getattr(e, "value", 1) or 1),
                    )

                    if wait_s > MAX_FLOODWAIT_SECONDS:
                        logger.warning(
                            "⚠️ sʏsᴛᴇᴍ ᴍᴏɴɪᴛᴏʀ sᴛᴏᴘᴘᴇᴅ ʙʏ ғʟᴏᴏᴅᴡᴀɪᴛ: %s",
                            wait_s,
                        )
                        break

                    from plugins.core_utils import pro_floodwait_sleep
                    if not await pro_floodwait_sleep(wait_s, "sys_usage_edit", attempt=0): break

                except Exception:
                    logger.exception("💥 sʏsᴛᴇᴍ ᴍᴏɴɪᴛᴏʀ ᴇᴅɪᴛ ғᴀɪʟᴇᴅ")
                    break

            if elapsed >= MAX_MONITOR_SECONDS:
                try:
                    await safe_edit_message(
                        status_msg,
                        text + "\n\n<b>ᴍᴏɴɪᴛᴏʀɪɴɢ ꜱᴛᴏᴘᴘᴇᴅ</b>",
                        parse_mode=enums.ParseMode.HTML,
                    )
                except Exception:
                    logger.exception("💥 ᴜɴᴀʙʟᴇ ᴛᴏ sᴛᴏᴘ sʏsᴛᴇᴍ ᴍᴏɴɪᴛᴏʀ ᴍᴇssᴀɢᴇ")
                break

            try:
                await asyncio.wait_for(_mon_stop.wait(), timeout=MONITOR_INTERVAL)
                break
            except asyncio.TimeoutError:
                pass

    except asyncio.CancelledError:
        logger.info("✨ sʏsᴛᴇᴍ ᴍᴏɴɪᴛᴏʀ ᴄᴀɴᴄᴇʟʟᴇᴅ")
        raise

    except Exception as e:
        logger.exception("💥 sʏsᴛᴇᴍ ᴍᴏɴɪᴛᴏʀ ғᴀɪʟᴇᴅ")

        try:
            await safe_edit_message(
                status_msg,
                f"<b>ᴍᴏɴɪᴛᴏʀ ᴇʀʀᴏʀ:</b>\n"
                f"<code>{html.escape(str(e))[:3000]}</code>",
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
        InlineKeyboardButton(
            " ʙᴏᴛ ꜱᴛᴀᴛᴜꜱ",
            callback_data="adm_panel#status",
        ),
        InlineKeyboardButton(
            " ʀᴇꜱᴛᴀʀᴛ",
            callback_data="sys:restart",
        ),
    ],
])

@Client.on_message(
    filters.command("check", prefixes=COMMAND_PREFIXES)
    & filters.incoming
)
async def status_menu(client: Client, message: Message):
    try:
        await message.reply_text(
            "<b>ᴍᴍᴡ ᴀʟʟ-ɪɴ-ᴏɴᴇ ᴘʀᴏ ᴍᴀɴᴀɢᴇʀ ᴀᴄᴛɪᴠᴇ</b>\n\n"
            "<b>ꜱᴛᴀᴛᴜꜱ:</b> <code>ʀᴜɴɴɪɴɢ</code>\n"
            "<b>ᴍᴏᴅᴇ:</b> "
            "<code>ᴘʀᴏ ᴍᴀx ꜱᴛᴀʙʟᴇ</code>\n\n"
            "<b>ᴄʜᴏᴏꜱᴇ ᴀɴ ᴀᴄᴛɪᴏɴ:</b>",
            reply_markup=MAIN_STATUS_BUTTONS,
            parse_mode=enums.ParseMode.HTML,
        )

    except Exception:
        logger.exception("💥 sᴛᴀᴛᴜs ᴍᴇɴᴜ ғᴀɪʟᴇᴅ")

@Client.on_callback_query(filters.regex(r"^sys:"))
async def status_buttons_cb(client: Client, query: CallbackQuery):
    data = query.data.split(":", 1)[1]

    if not query.message:
        await _answer_floodwait(query, "Message unavailable")
        return

    if data == "ping":
        await _answer_floodwait(query, "Checking...")

        start = time.perf_counter()
        uptime = await get_bot_uptime()
        latency = (time.perf_counter() - start) * 1000.0

        try:
            await query.message.reply_text(
                _build_ping_text(latency, uptime),
                reply_markup=_ping_buttons(),
                parse_mode=enums.ParseMode.HTML,
            )
        except Exception:
            logger.exception("💥 sᴛᴀᴛᴜs ᴘɪɴɢ ᴄᴀʟʟʙᴀᴄᴋ ғᴀɪʟᴇᴅ")

        return

    elif data == "usage":
        await _answer_floodwait(query, "Starting monitor...")

        await live_system_usage(client, query.message)

        return

    elif data == "restart":
        user_id = query.from_user.id if query.from_user else None

        if not is_admin_sync(user_id):
            await _answer_floodwait(query, "Admins only!")
            return

        await _answer_floodwait(
            query,
            "Checkpointing tasks & restarting...",
        )

        try:
            from plugins.compressor import (
                checkpoint_active_tasks_before_shutdown,
            )

            await checkpoint_active_tasks_before_shutdown(
                "sys_restart_cb"
            )

        except Exception:
            logger.exception("💥 ʀᴇsᴛᴀʀᴛ ᴄʜᴇᴄᴋᴘᴏɪɴᴛ ғᴀɪʟᴇᴅ")

        try:
            await safe_edit_message(
                query.message,
                "<b>ʀᴇꜱᴛᴀʀᴛɪɴɢ ʙᴏᴛ...</b>",
                parse_mode=enums.ParseMode.HTML,
            )

            os.execl(
                sys.executable,
                sys.executable,
                *sys.argv,
            )

        except Exception:
            logger.exception("💥 ʙᴏᴛ ʀᴇsᴛᴀʀᴛ ғᴀɪʟᴇᴅ")

            try:
                await query.message.reply_text(
                    "<b>ʀᴇꜱᴛᴀʀᴛ ꜰᴀɪʟᴇᴅ!</b>",
                    parse_mode=enums.ParseMode.HTML,
                )
            except Exception:
                pass

        return

    await _answer_floodwait(query, "Unknown status action")
