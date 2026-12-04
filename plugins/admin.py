import asyncio
import gc
import html
import io
import logging
import math
import os
import platform
import subprocess
import sys
import time

try:
    import psutil
except ImportError:
    psutil = None
from pyrogram import Client, enums, filters
from pyrogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from config import Config
from database.users_chats_db import db
from info import ADMINS, BOT_START_TIME, COMMAND_PREFIXES
from Script import script
from utils import (
    USER_CACHE,
    format_watermark_html,
    format_uptime_short,
    get_bot_uptime,
    get_recent_logs_preview,
    is_admin_sync,
    make_progress_bar,
    safe_edit_message,
    temp,
)
from plugins.core_db import user_repo, chat_repo, file_repo, mongo
from plugins.core_services import RESTART_MARKER_FILE
from plugins.core_utils import (
    MEMORY_LOGS,
    safe_reply_text,
    cache,
    check_admin,
    format_watermark,
    humanbytes,
    is_admin,
    is_devil_mode_active,
    set_devil_mode,
    time_formatter,
    to_smallcaps,
)

logger = logging.getLogger("MMWAdminPanel")
START_TIME = BOT_START_TIME


def build_admin_dashboard_buttons() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(" 𝐥𝐢𝐯𝐞 s𝐭𝐚𝐭s", callback_data="adm_panel#stats"),
            InlineKeyboardButton(" s𝐞𝐫𝐯𝐞𝐫 s𝐭𝐚𝐭𝐮s", callback_data="adm_panel#status"),
        ],
        [
            InlineKeyboardButton(" 𝐠𝐥𝐨𝐛𝐚𝐥 𝐭𝐨𝐠𝐠𝐥𝐞s", callback_data="adm_panel#global_cfg"),
            InlineKeyboardButton(" 𝐞𝐧𝐠𝐢𝐧𝐞 & 𝐯𝐚𝐫s 𝐭𝐮𝐧𝐞𝐫", callback_data="adm_panel#engine_hub"),
        ],
        [
            InlineKeyboardButton(" 𝐮s𝐞𝐫s 𝐛𝐫𝐨𝐰s𝐞𝐫", callback_data="admin_users_page_1"),
            InlineKeyboardButton(" 𝐠𝐫𝐨𝐮𝐩s 𝐢𝐧s𝐩𝐞𝐜𝐭𝐨𝐫", callback_data="adm_panel#groups_page#1"),
        ],
        [
            InlineKeyboardButton(" 𝐜𝐡𝐚𝐧𝐧𝐞𝐥s 𝐢𝐧s𝐩𝐞𝐜𝐭𝐨𝐫", callback_data="adm_panel#channels_page#1"),
            InlineKeyboardButton(" 𝐠𝐥𝐨𝐛𝐚𝐥 s𝐞𝐜𝐮𝐫𝐢𝐭𝐲 𝐡𝐮𝐛", callback_data="adm_panel#security_hub"),
        ],
        [
            InlineKeyboardButton(" 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭 𝐡𝐮𝐛", callback_data="adm_panel#broadcast_hub"),
            InlineKeyboardButton(" 𝐚𝐮𝐭𝐨-𝐟𝐨𝐫𝐰𝐚𝐫𝐝", callback_data="autofwd|home"),
        ],
        [
            InlineKeyboardButton(" 𝐠𝐫𝐨𝐮𝐩 𝐡𝐞𝐥𝐩𝐝𝐞s𝐤", callback_data="hdesk|home"),
            InlineKeyboardButton(" 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐡𝐞𝐥𝐩𝐞𝐫", callback_data="chdesk|home"),
        ],
        [
            InlineKeyboardButton(" 𝐩𝐨s𝐭 & 𝐟𝐞𝐚𝐭𝐮𝐫𝐞 s𝐭𝐮𝐝𝐢𝐨", callback_data="postedit|home"),
            InlineKeyboardButton(" 𝐚𝐮𝐭𝐨-s𝐞𝐭 𝐰𝐢𝐳𝐚𝐫𝐝", callback_data="autoset|home"),
        ],
        [
            InlineKeyboardButton(" 𝐚𝐜𝐭𝐢𝐯𝐞 𝐭𝐚s𝐤s 𝐡𝐮𝐛", callback_data="adm_panel#tasks_hub"),
            InlineKeyboardButton(" 𝐮𝐩𝐭𝐢𝐦𝐞 𝐚𝐝𝐦𝐢𝐧", callback_data="upad_home"),
        ],
        [
            InlineKeyboardButton(" 𝐝𝐚𝐭𝐚𝐛𝐚s𝐞 𝐡𝐮𝐛", callback_data="adm_panel#dbstatus"),
            InlineKeyboardButton(" 𝐜𝐚𝐜𝐡𝐞 𝐜𝐞𝐧𝐭𝐞𝐫", callback_data="adm_panel#cache"),
        ],
        [
            InlineKeyboardButton(" 𝐯𝐢𝐞𝐰 𝐥𝐨𝐠s", callback_data="adm_panel#logs"),
            InlineKeyboardButton(" 𝐞x𝐭𝐫𝐚𝐜𝐭 𝐜𝐦𝐝s", callback_data="adm_panel#extract_cmds"),
        ],
        [
            InlineKeyboardButton(" 𝐩𝐨𝐰𝐞𝐫 & 𝐠𝐢𝐭", callback_data="adm_panel#power"),
            InlineKeyboardButton(" 𝐫𝐞𝐟𝐫𝐞s𝐡", callback_data="adm_panel#home"),
        ],
        [
            InlineKeyboardButton(" 𝐡𝐨𝐦𝐞", callback_data="nav_home"),
            InlineKeyboardButton(" 𝐜𝐥𝐨s𝐞", callback_data="close_data"),
        ],
    ])


def build_admin_help_text() -> str:
    devil_state = " 𝐨𝐧" if (temp.DEVIL_MODE or is_devil_mode_active()) else " 𝐨𝐟𝐟"
    maint_state = " 𝐨𝐧" if temp.MAINTENANCE_MODE else " 𝐨𝐟𝐟"
    return (
        " <b>𝐦𝐦𝐰 𝐚𝐥𝐥-𝐢𝐧-𝐨𝐧𝐞 𝐩𝐫𝐨 𝐦𝐚s𝐭𝐞𝐫 𝐚𝐝𝐦𝐢𝐧 𝐜𝐨𝐧𝐭𝐫𝐨𝐥 𝐩𝐚𝐧𝐞𝐥</b> \n"
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        " <b>𝐚𝐮𝐭𝐨, s𝐭𝐫𝐞𝐚𝐦 &amp; 𝐦𝐞𝐝𝐢𝐚 𝐞𝐧𝐠𝐢𝐧𝐞s:</b>\n"
        "• <code>/autoset</code> — 1-𝐜𝐥𝐢𝐜𝐤 𝐚𝐮𝐭𝐨-s𝐞𝐭 𝐰𝐢𝐳𝐚𝐫𝐝 (𝐮s𝐞𝐫, 𝐠𝐫𝐨𝐮𝐩 &amp; 𝐜𝐡𝐚𝐧𝐧𝐞𝐥)\n"
        "• <code>/autoforward</code> │ <code>/addforward</code> │ <code>/fbatch</code> — 𝐥𝐢𝐯𝐞 𝐚𝐮𝐭𝐨-𝐟𝐨𝐫𝐰𝐚𝐫𝐝 &amp; 𝐛𝐚𝐭𝐜𝐡 𝐜𝐥𝐨𝐧𝐞\n"
        "• <code>/autostream</code> │ <code>/autocaption</code> │ <code>/autorename</code> │ <code>/autocompress</code>\n\n"
        " <b>𝐠𝐫𝐨𝐮𝐩 &amp; 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐦𝐚𝐧𝐚𝐠𝐞𝐦𝐞𝐧𝐭:</b>\n"
        "• <code>/helpdesk</code> — 70+ 𝐠𝐫𝐨𝐮𝐩 𝐚𝐝𝐦𝐢𝐧, 16 𝐥𝐨𝐜𝐤s, 𝐰𝐚𝐫𝐧s &amp; s𝐞𝐜𝐮𝐫𝐢𝐭𝐲\n"
        "• <code>/channelhelp</code> │ <code>/cpanel</code> — 35+ 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐦𝐚𝐧𝐚𝐠𝐞𝐫, s𝐜𝐡𝐞𝐝𝐮𝐥𝐞 &amp; 𝐚𝐮𝐭𝐨-s𝐭𝐫𝐞𝐚𝐦\n"
        "• <code>/connect &lt;channel_id&gt;</code> — 𝐜𝐨𝐧𝐧𝐞𝐜𝐭 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐭𝐨 𝐩𝐦/𝐠𝐫𝐨𝐮𝐩\n\n"
        " <b>𝐮s𝐞𝐫s, 𝐠𝐫𝐨𝐮𝐩s, 𝐜𝐡𝐚𝐧𝐧𝐞𝐥s &amp; 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭:</b>\n"
        "• <code>/broadcast</code> │ <code>/pin_broadcast</code> — 𝐮s𝐞𝐫 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭\n"
        "• <code>/grp_broadcast</code> │ <code>/chnl_broadcast</code> — 𝐠𝐫𝐨𝐮𝐩/𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭\n"
        "• <code>/users</code> │ <code>/userinfo &lt;id&gt;</code> │ <code>/chats</code> │ <code>/channels</code> │ <code>/send &lt;id&gt;</code>\n"
        "• <code>/botban &lt;id&gt;</code> │ <code>/botunban &lt;id&gt;</code> │ <code>/disable</code> │ <code>/enable</code> │ <code>/leave</code>\n\n"
        " <b>s𝐲s𝐭𝐞𝐦, 𝐮𝐩𝐭𝐢𝐦𝐞, 𝐝𝐛 &amp; 𝐝𝐢𝐚𝐠𝐧𝐨s𝐭𝐢𝐜s:</b>\n"
        "• <code>/stats</code> │ <code>/dbstatus</code> │ <code>/cache</code> │ <code>/dev</code> — 𝐭𝐞𝐥𝐞𝐦𝐞𝐭𝐫𝐲 &amp; 𝐝𝐛 𝐡𝐞𝐚𝐥𝐭𝐡\n"
        "• <code>/upad</code> — 24/7 𝐮𝐩𝐭𝐢𝐦𝐞 𝐦𝐨𝐧𝐢𝐭𝐨𝐫 𝐚𝐝𝐦𝐢𝐧 𝐜𝐨𝐧s𝐨𝐥𝐞\n"
        "• <code>/logs</code> — 𝐯𝐢𝐞𝐰 / 𝐝𝐨𝐰𝐧𝐥𝐨𝐚𝐝 𝐫𝐞𝐝𝐚𝐜𝐭𝐞𝐝 𝐛𝐨𝐭 𝐥𝐨𝐠s\n"
        "• <code>/excommands</code> — 𝐫𝐞𝐚𝐥-𝐭𝐢𝐦𝐞 𝐜𝐨𝐦𝐦𝐚𝐧𝐝 𝐚𝐮𝐝𝐢𝐭 &amp; 𝐞x𝐭𝐫𝐚𝐜𝐭𝐨𝐫\n"
        f"• <b>𝐝𝐞𝐯𝐢𝐥𝐦𝐨𝐝:</b> <code>{devil_state}</code> │ <b>𝐦𝐚𝐢𝐧𝐭𝐞𝐧𝐚𝐧𝐜𝐞:</b> <code>{maint_state}</code>\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        " <b>s𝐞𝐥𝐞𝐜𝐭 𝐚 𝐦𝐨𝐝𝐮𝐥𝐞 𝐛𝐞𝐥𝐨𝐰 𝐭𝐨 𝐦𝐚𝐧𝐚𝐠𝐞 𝐭𝐡𝐞 𝐛𝐨𝐭:</b>"
    )


async def build_dbstatus_text() -> str:
    used_mb, free_mb, ping_ms = await db.get_db_storage_stats()
    users_cnt, chats_cnt, chnls_cnt, notes_cnt, filters_cnt, warns_cnt, modlogs_cnt, files_cnt = await asyncio.gather(
        db.total_users_count(),
        db.total_chat_count(),
        db.total_channels_count(),
        db.total_notes_count(),
        db.total_filters_count(),
        db.total_warnings_count(),
        db.total_mod_logs_count(),
        file_repo.get_total_files(),
    )
    fwd_cnt = len(await db.get_all_autoforward_rules())
    return (
        " <b>𝐦𝐨𝐧𝐠𝐨𝐝𝐛 &amp; 𝐜𝐨𝐥𝐥𝐞𝐜𝐭𝐢𝐨𝐧s 𝐡𝐞𝐚𝐥𝐭𝐡 s𝐭𝐚𝐭𝐮s</b> \n"
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        f" <b>𝐩𝐫𝐢𝐦𝐚𝐫𝐲 𝐝𝐚𝐭𝐚𝐛𝐚s𝐞 𝐥𝐚𝐭𝐞𝐧𝐜𝐲:</b> <code>{ping_ms:.1f} 𝐦s</code>\n"
        f"   ├  <b>𝐮s𝐞𝐫s:</b> <code>{users_cnt:,}</code> │  <b>𝐠𝐫𝐨𝐮𝐩s:</b> <code>{chats_cnt:,}</code>\n"
        f"   ├  <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥s:</b> <code>{chnls_cnt:,}</code> │  <b>s𝐭𝐫𝐞𝐚𝐦 𝐟𝐢𝐥𝐞s:</b> <code>{files_cnt:,}</code>\n"
        f"   ├  <b>𝐚𝐮𝐭𝐨-𝐟𝐨𝐫𝐰𝐚𝐫𝐝 𝐫𝐨𝐮𝐭𝐞s:</b> <code>{fwd_cnt:,}</code>\n"
        f"   ├  <b>s𝐚𝐯𝐞𝐝 𝐧𝐨𝐭𝐞s:</b> <code>{notes_cnt:,}</code> │  <b>𝐟𝐢𝐥𝐭𝐞𝐫s:</b> <code>{filters_cnt:,}</code>\n"
        f"   ├  <b>𝐚𝐜𝐭𝐢𝐯𝐞 𝐰𝐚𝐫𝐧s:</b> <code>{warns_cnt:,}</code> │  <b>𝐦𝐨𝐝 𝐥𝐨𝐠s:</b> <code>{modlogs_cnt:,}</code>\n"
        f"   └  <b>𝐮s𝐞𝐝:</b> <code>{used_mb:.2f} 𝐦𝐛</code> │ <b>𝐟𝐫𝐞𝐞:</b> <code>{free_mb:.2f} 𝐦𝐛</code>"
    )


async def build_bot_status_text() -> str:
    uptime = await get_bot_uptime()
    cpu = psutil.cpu_percent(interval=None)
    ram_info = psutil.virtual_memory()
    disk_info = psutil.disk_usage("/")
    u_stats = USER_CACHE.stats()
    c_stats = await cache.get_stats()
    active_tasks_cnt = len(temp.ACTIVE_TASKS)
    users_cnt, chats_cnt, chnls_cnt, files_cnt = await asyncio.gather(
        db.total_users_count(),
        db.total_chat_count(),
        db.total_channels_count(),
        file_repo.get_total_files(),
    )
    return (
        " <b>𝐦𝐦𝐰 𝐚𝐥𝐥-𝐢𝐧-𝐨𝐧𝐞 𝐩𝐫𝐨 𝐫𝐮𝐧𝐭𝐢𝐦𝐞 &amp; s𝐞𝐫𝐯𝐞𝐫 s𝐭𝐚𝐭𝐮s</b> \n"
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        f"⏱ <b>𝐮𝐩𝐭𝐢𝐦𝐞:</b> <code>{uptime}</code>\n"
        f" <b>𝐩𝐲𝐭𝐡𝐨𝐧:</b> <code>{platform.python_version()}</code> │ <b>𝐩𝐲𝐫𝐨𝐟𝐨𝐫𝐤:</b> <code>2.3.45</code>\n"
        f" <b>𝐜𝐩𝐮:</b> <code>{cpu:.1f}%</code> [{make_progress_bar(cpu)}]\n"
        f" <b>𝐫𝐚𝐦:</b> <code>{ram_info.percent:.1f}%</code> [{make_progress_bar(ram_info.percent)}] (<code>{humanbytes(ram_info.used)}/{humanbytes(ram_info.total)}</code>)\n"
        f" <b>𝐝𝐢s𝐤:</b> <code>{disk_info.percent:.1f}%</code> [{make_progress_bar(disk_info.percent)}] (<code>{humanbytes(disk_info.used)}/{humanbytes(disk_info.total)}</code>)\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        f" <b>𝐮s𝐞𝐫s:</b> <code>{users_cnt:,}</code> │  <b>𝐠𝐫𝐨𝐮𝐩s:</b> <code>{chats_cnt:,}</code> │  <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥s:</b> <code>{chnls_cnt:,}</code>\n"
        f" <b>s𝐭𝐫𝐞𝐚𝐦 𝐟𝐢𝐥𝐞s:</b> <code>{files_cnt:,}</code> │  <b>𝐭𝐚s𝐤s:</b> <code>{active_tasks_cnt}</code>\n"
        f" <b>𝐥1/𝐥2 𝐜𝐚𝐜𝐡𝐞:</b> <code>{u_stats['entries'] + c_stats['cached_keys']}</code> 𝐤𝐞𝐲s (𝐡𝐢𝐭: <code>{c_stats['hit_ratio_percent']}%</code>)\n"
        f" <b>𝐝𝐞𝐯𝐢𝐥 𝐦𝐨𝐝𝐞:</b> <code>{'𝐞𝐧𝐚𝐛𝐥𝐞𝐝 ' if (temp.DEVIL_MODE or is_devil_mode_active()) else 's𝐭𝐚𝐧𝐝𝐚𝐫𝐝 '}</code>\n"
        f" <b>𝐦𝐚𝐢𝐧𝐭𝐞𝐧𝐚𝐧𝐜𝐞:</b> <code>{'𝐚𝐜𝐭𝐢𝐯𝐞 ' if temp.MAINTENANCE_MODE else '𝐨𝐟𝐟 '}</code>"
    )


async def build_stats_formatted_text() -> str:
    (
        total_users,
        totl_chats,
        totl_chnls,
        notes_cnt,
        filters_cnt,
        warns_cnt,
        modlogs_cnt,
        (used_mb, free_mb, _),
    ) = await asyncio.gather(
        db.total_users_count(),
        db.total_chat_count(),
        db.total_channels_count(),
        db.total_notes_count(),
        db.total_filters_count(),
        db.total_warnings_count(),
        db.total_mod_logs_count(),
        db.get_db_storage_stats(),
    )
    return script.STATUS_TXT.format(
        total_users,
        totl_chats,
        totl_chnls,
        notes_cnt,
        filters_cnt,
        warns_cnt,
        modlogs_cnt,
        len(temp.ACTIVE_TASKS),
        used_mb,
        free_mb,
    )


async def build_global_config_view() -> tuple[str, InlineKeyboardMarkup]:
    cfg = await db.get_bot_config()
    temp.BOT_CONFIG = cfg
    temp.MAINTENANCE_MODE = bool(cfg.get("maintenance_mode", False))

    def _b(val: bool) -> str:
        return " 𝐨𝐧" if val else " 𝐨𝐟𝐟"

    devil_on = bool(temp.DEVIL_MODE or is_devil_mode_active())
    text = (
        " <b>𝐠𝐥𝐨𝐛𝐚𝐥 𝐛𝐨𝐭 𝐜𝐨𝐧𝐟𝐢𝐠𝐮𝐫𝐚𝐭𝐢𝐨𝐧 &amp; 𝐥𝐢𝐯𝐞 𝐟𝐞𝐚𝐭𝐮𝐫𝐞 𝐭𝐨𝐠𝐠𝐥𝐞s</b> \n"
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        f"•  <b>𝐦𝐚𝐢𝐧𝐭𝐞𝐧𝐚𝐧𝐜𝐞 𝐦𝐨𝐝𝐞:</b> <code>{_b(cfg.get('maintenance_mode', False))}</code>\n"
        f"•  <b>𝐠𝐥𝐨𝐛𝐚𝐥 𝐚𝐮𝐭𝐨-s𝐭𝐫𝐞𝐚𝐦:</b> <code>{_b(cfg.get('auto_stream_global', True))}</code>\n"
        f"•  <b>𝐠𝐥𝐨𝐛𝐚𝐥 𝐚𝐮𝐭𝐨-𝐜𝐚𝐩𝐭𝐢𝐨𝐧:</b> <code>{_b(cfg.get('auto_caption_global', True))}</code>\n"
        f"•  <b>𝐠𝐥𝐨𝐛𝐚𝐥 𝐚𝐮𝐭𝐨-𝐟𝐨𝐫𝐰𝐚𝐫𝐝:</b> <code>{_b(cfg.get('auto_forward_global', True))}</code>\n"
        f"•  <b>𝐚𝐮𝐭𝐨-𝐜𝐥𝐞𝐚𝐧 s𝐞𝐫𝐯𝐢𝐜𝐞 𝐦s𝐠s:</b> <code>{_b(cfg.get('auto_clean_service', False))}</code>\n"
        f"•  <b>𝐩𝐫𝐨𝐭𝐞𝐜𝐭 𝐜𝐨𝐧𝐭𝐞𝐧𝐭:</b> <code>{_b(cfg.get('protect_content', False))}</code>\n"
        f"•  <b>𝐰𝐞𝐥𝐜𝐨𝐦𝐞 𝐧𝐞𝐰 𝐦𝐞𝐦𝐛𝐞𝐫s:</b> <code>{_b(cfg.get('welcome_new_users', True))}</code>\n"
        f"•  <b>𝐥𝐨𝐠 𝐧𝐞𝐰 𝐮s𝐞𝐫s:</b> <code>{_b(cfg.get('log_new_users', True))}</code>\n"
        f"•  <b>𝐥𝐨𝐠 𝐧𝐞𝐰 𝐠𝐫𝐨𝐮𝐩s:</b> <code>{_b(cfg.get('log_new_groups', True))}</code>\n"
        f"•  <b>𝐟𝐚s𝐭 𝐥1+𝐥2 𝐜𝐚𝐜𝐡𝐞:</b> <code>{_b(cfg.get('fast_cache', True))}</code>\n"
        f"•  <b>𝐝𝐞𝐯𝐢𝐥𝐦𝐨𝐝 𝐦𝐚x 𝐦𝐨𝐝𝐞:</b> <code>{_b(devil_on)}</code>\n\n"
        " <i>𝐭𝐚𝐩 𝐚𝐧𝐲 𝐛𝐮𝐭𝐭𝐨𝐧 𝐛𝐞𝐥𝐨𝐰 𝐭𝐨 𝐭𝐨𝐠𝐠𝐥𝐞 𝐥𝐢𝐯𝐞 𝐢𝐧 𝐦𝐨𝐧𝐠𝐨𝐝𝐛:</i>"
    )
    buttons = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                f" 𝐦𝐚𝐢𝐧𝐭𝐞𝐧𝐚𝐧𝐜𝐞: {_b(cfg.get('maintenance_mode', False))}",
                callback_data="adm_panel#toggle_cfg#maintenance_mode",
            ),
        ],
        [
            InlineKeyboardButton(
                f" 𝐚𝐮𝐭𝐨-s𝐭𝐫𝐞𝐚𝐦: {_b(cfg.get('auto_stream_global', True))}",
                callback_data="adm_panel#toggle_cfg#auto_stream_global",
            ),
            InlineKeyboardButton(
                f" 𝐚𝐮𝐭𝐨-𝐜𝐚𝐩: {_b(cfg.get('auto_caption_global', True))}",
                callback_data="adm_panel#toggle_cfg#auto_caption_global",
            ),
        ],
        [
            InlineKeyboardButton(
                f" 𝐚𝐮𝐭𝐨-𝐟𝐨𝐫𝐰𝐚𝐫𝐝: {_b(cfg.get('auto_forward_global', True))}",
                callback_data="adm_panel#toggle_cfg#auto_forward_global",
            ),
            InlineKeyboardButton(
                f" 𝐜𝐥𝐞𝐚𝐧 s𝐯𝐜: {_b(cfg.get('auto_clean_service', False))}",
                callback_data="adm_panel#toggle_cfg#auto_clean_service",
            ),
        ],
        [
            InlineKeyboardButton(
                f" 𝐩𝐫𝐨𝐭𝐞𝐜𝐭: {_b(cfg.get('protect_content', False))}",
                callback_data="adm_panel#toggle_cfg#protect_content",
            ),
            InlineKeyboardButton(
                f" 𝐰𝐞𝐥𝐜𝐨𝐦𝐞: {_b(cfg.get('welcome_new_users', True))}",
                callback_data="adm_panel#toggle_cfg#welcome_new_users",
            ),
        ],
        [
            InlineKeyboardButton(
                f" 𝐥𝐨𝐠 𝐮s𝐞𝐫s: {_b(cfg.get('log_new_users', True))}",
                callback_data="adm_panel#toggle_cfg#log_new_users",
            ),
            InlineKeyboardButton(
                f" 𝐥𝐨𝐠 𝐠𝐫𝐨𝐮𝐩s: {_b(cfg.get('log_new_groups', True))}",
                callback_data="adm_panel#toggle_cfg#log_new_groups",
            ),
        ],
        [
            InlineKeyboardButton(
                f" 𝐟𝐚s𝐭 𝐜𝐚𝐜𝐡𝐞: {_b(cfg.get('fast_cache', True))}",
                callback_data="adm_panel#toggle_cfg#fast_cache",
            ),
            InlineKeyboardButton(
                f" 𝐝𝐞𝐯𝐢𝐥𝐦𝐨𝐝: {_b(devil_on)}",
                callback_data="adm_panel#toggle_devil",
            ),
        ],
        [
            InlineKeyboardButton(" 𝐛𝐚𝐜𝐤 𝐭𝐨 𝐚𝐝𝐦𝐢𝐧 𝐩𝐚𝐧𝐞𝐥", callback_data="adm_panel#home"),
            InlineKeyboardButton(" 𝐡𝐨𝐦𝐞", callback_data="nav_home"),
        ],
    ])
    return text, buttons


@Client.on_message(
    filters.command(["adminhelp", "admin", "adminpanel", "panel", "stats"], prefixes=COMMAND_PREFIXES)
    & filters.incoming
)
async def admin_help_cmd(client: Client, message: Message):
    uid = message.from_user.id if message.from_user else 0
    if not is_admin_sync(uid):
        return await message.reply_text(" <b>𝐚𝐝𝐦𝐢𝐧s 𝐨𝐧𝐥𝐲!</b>", parse_mode=enums.ParseMode.HTML)

    cmd = message.command[0].lower()
    logger.info(" /%s 𝐢𝐧𝐯𝐨𝐤𝐞𝐝 › 𝐚𝐝𝐦𝐢𝐧=%s 𝐜𝐡𝐚𝐭=%s", cmd, uid, message.chat.id)

    if cmd == "stats":
        text = await build_stats_formatted_text()
        buttons = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(" 𝐫𝐞𝐟𝐫𝐞s𝐡", callback_data="adm_panel#stats"),
                InlineKeyboardButton(" 𝐝𝐛 s𝐭𝐚𝐭𝐮s", callback_data="adm_panel#dbstatus"),
            ],
            [
                InlineKeyboardButton(" 𝐠𝐫𝐨𝐮𝐩 𝐡𝐞𝐥𝐩𝐝𝐞s𝐤", callback_data="hdesk|home"),
                InlineKeyboardButton(" 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐡𝐞𝐥𝐩𝐞𝐫", callback_data="chdesk|home"),
            ],
            [
                InlineKeyboardButton(" 𝐚𝐝𝐦𝐢𝐧 𝐩𝐚𝐧𝐞𝐥", callback_data="adm_panel#home"),
            ],
        ])
        return await message.reply_text(
            text,
            reply_markup=buttons,
            parse_mode=enums.ParseMode.HTML,
            quote=True,
        )

    await message.reply_text(
        build_admin_help_text(),
        reply_markup=build_admin_dashboard_buttons(),
        parse_mode=enums.ParseMode.HTML,
        quote=True,
    )


@Client.on_message(filters.command(["dbstatus", "database", "dbstats"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def dbstatus_cmd(client: Client, message: Message):
    if not message.from_user or not is_admin_sync(message.from_user.id):
        return await message.reply_text(" <b>𝐚𝐝𝐦𝐢𝐧s 𝐨𝐧𝐥𝐲!</b>", parse_mode=enums.ParseMode.HTML)
    wait_msg = await message.reply_text(" <b>𝐜𝐡𝐞𝐜𝐤𝐢𝐧𝐠 𝐦𝐨𝐧𝐠𝐨𝐝𝐛 &amp; 𝐜𝐨𝐥𝐥𝐞𝐜𝐭𝐢𝐨𝐧s...</b> ⏳", parse_mode=enums.ParseMode.HTML)
    text = await build_dbstatus_text()
    buttons = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(" 𝐞𝐧s𝐮𝐫𝐞 𝐢𝐧𝐝𝐞x𝐞s", callback_data="adm_panel#reindex"),
            InlineKeyboardButton(" 𝐫𝐞𝐟𝐫𝐞s𝐡", callback_data="adm_panel#dbstatus"),
        ],
        [
            InlineKeyboardButton(" 𝐛𝐚𝐜𝐤 𝐭𝐨 𝐚𝐝𝐦𝐢𝐧 𝐩𝐚𝐧𝐞𝐥", callback_data="adm_panel#home"),
            InlineKeyboardButton(" 𝐡𝐨𝐦𝐞", callback_data="nav_home"),
        ],
    ])
    await safe_edit_message(wait_msg, text, reply_markup=buttons, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("cache", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def admin_cache_command(client: Client, message: Message):
    if not message.from_user or not is_admin_sync(message.from_user.id):
        return await message.reply_text(" <b>𝐚𝐝𝐦𝐢𝐧s 𝐨𝐧𝐥𝐲!</b>", parse_mode=enums.ParseMode.HTML)
    await render_cache_card(message, is_edit=False)


async def render_cache_card(target_msg: Message, is_edit: bool = False):
    stats = await cache.get_stats()
    u_stats = USER_CACHE.stats()
    text = (
        f" <b>{to_smallcaps('in-memory o(1) l1+l2 cache monitor')}</b> \n\n"
        f"•  <b>{to_smallcaps('cache engine')}:</b> <code>FastMemoryCache + UserDynamicCache</code>\n"
        f"•  <b>{to_smallcaps('active keys')}:</b> <code>{stats['cached_keys'] + u_stats['entries']}</code> / <code>{stats['max_entries']}</code>\n"
        f"•  <b>{to_smallcaps('cache hits')}:</b> <code>{stats['hits'] + u_stats['hits']}</code>\n"
        f"•  <b>{to_smallcaps('cache misses')}:</b> <code>{stats['misses'] + u_stats['misses']}</code>\n"
        f"•  <b>{to_smallcaps('hit ratio')}:</b> <code>{stats['hit_ratio_percent']}%</code>\n"
        f"•  <b>{to_smallcaps('auto-cleared responses')}:</b> <code>{stats.get('auto_clears', 0)} (scopes: {stats.get('response_scopes_cleared', 0)})</code>\n"
        f"• ⏱ <b>{to_smallcaps('default ttl')}:</b> <code>{Config.CACHE_TTL}s</code>"
        f"{format_watermark_html()}"
    )
    buttons = [
        [
            InlineKeyboardButton(f"🧹 {to_smallcaps('clear all cache')}", callback_data="adm_panel#clearcache"),
            InlineKeyboardButton(f"🔄 {to_smallcaps('refresh')}", callback_data="admin_cache_info"),
        ],
        [
            InlineKeyboardButton(f"🔙 {to_smallcaps('back to panel')}", callback_data="adm_panel#home"),
            InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home"),
        ],
    ]
    if is_edit:
        await safe_edit_message(target_msg, text, reply_markup=InlineKeyboardMarkup(buttons), parse_mode=enums.ParseMode.HTML)
    else:
        await target_msg.reply_text(text, reply_markup=InlineKeyboardMarkup(buttons), parse_mode=enums.ParseMode.HTML, disable_web_page_preview=True)


@Client.on_message(filters.command(["user", "inspectuser", "udb"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def admin_userinfo_command(client: Client, message: Message):
    if not message.from_user or not is_admin_sync(message.from_user.id):
        return await message.reply_text(" <b>𝐚𝐝𝐦𝐢𝐧s 𝐨𝐧𝐥𝐲!</b>", parse_mode=enums.ParseMode.HTML)
    if len(message.command) < 2 or not message.command[1].lstrip("-").isdigit():
        return await message.reply_text(
            f" <b>{to_smallcaps('usage')}:</b> <code>/userinfo &lt;user_id&gt;</code>\n"
            f"• {to_smallcaps('example')}: <code>/userinfo {Config.OWNER_ID}</code>",
            parse_mode=enums.ParseMode.HTML,
        )
    target_id = int(message.command[1])
    await render_userinfo_card(message, target_id, is_edit=False)


async def render_users_page(target_msg: Message, page: int = 1, is_edit: bool = False):
    total_users = await user_repo.get_total_users()
    limit = 10
    total_pages = max(1, math.ceil(total_users / limit))
    page = max(1, min(page, total_pages))
    skip = (page - 1) * limit

    users = await user_repo.get_users_paginated(skip=skip, limit=limit)

    text = f" <b>{to_smallcaps('registered user directory')}</b> \n\n"
    text += f"• <b>{to_smallcaps('page')}:</b> <code>{page}/{total_pages}</code> │ <b>{to_smallcaps('total')}:</b> <code>{total_users}</code>\n\n"

    if not users:
        text += f"<i>{to_smallcaps('no users found.')}</i>\n"
    else:
        for idx, u in enumerate(users, start=skip + 1):
            uid = u.get("user_id", 0)
            name = html.escape(str(u.get("first_name", "User")))
            uname = f"@{html.escape(str(u['username']))}" if u.get("username") else "𝐧𝐨 𝐮s𝐞𝐫𝐧𝐚𝐦𝐞"
            status = " 𝐛𝐚𝐧𝐧𝐞𝐝" if u.get("is_banned") else " 𝐚𝐜𝐭𝐢𝐯𝐞"
            text += f"<code>{idx}.</code> <b>{name}</b> (<code>{uid}</code>) — {uname} [{status}]\n"

    text += f"\n {to_smallcaps('to inspect a user, send')} <code>/userinfo &lt;user_id&gt;</code>"
    text += format_watermark_html()

    nav_btns = []
    if page > 1:
        nav_btns.append(InlineKeyboardButton("◀ 𝐩𝐫𝐞𝐯", callback_data=f"admin_users_page_{page - 1}"))
    nav_btns.append(InlineKeyboardButton(f" {page}/{total_pages}", callback_data=f"admin_users_page_{page}"))
    if page < total_pages:
        nav_btns.append(InlineKeyboardButton("𝐧𝐞x𝐭 ▶", callback_data=f"admin_users_page_{page + 1}"))

    buttons = [
        nav_btns,
        [
            InlineKeyboardButton(" 𝐞x𝐩𝐨𝐫𝐭 𝐮s𝐞𝐫s", callback_data="adm_panel#export_users"),
            InlineKeyboardButton(" 𝐮s𝐞𝐫s 𝐡𝐮𝐛", callback_data="adm_panel#users_hub"),
        ],
        [
            InlineKeyboardButton(f"🔙 {to_smallcaps('back to panel')}", callback_data="adm_panel#home"),
            InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home"),
        ],
    ]

    if is_edit:
        await safe_edit_message(target_msg, text, reply_markup=InlineKeyboardMarkup(buttons), parse_mode=enums.ParseMode.HTML)
    else:
        await target_msg.reply_text(text, reply_markup=InlineKeyboardMarkup(buttons), parse_mode=enums.ParseMode.HTML, disable_web_page_preview=True)


async def render_userinfo_card(target_msg: Message, target_id: int, is_edit: bool = False):
    u = await user_repo.get_user(target_id)
    if not u:
        msg = f" <b>{to_smallcaps('user not found in database!')}</b> (<code>{target_id}</code>)"
        if is_edit:
            return await safe_edit_message(target_msg, msg, parse_mode=enums.ParseMode.HTML)
        return await target_msg.reply_text(msg, parse_mode=enums.ParseMode.HTML)

    is_banned = u.get("is_banned", False)
    ban_label = " 𝐛𝐚𝐧𝐧𝐞𝐝" if is_banned else " 𝐚𝐜𝐭𝐢𝐯𝐞"
    has_thumb = " 𝐜𝐮s𝐭𝐨𝐦" if u.get("thumb_id") else (" 𝐭𝐡𝐚𝐦_𝐮𝐫𝐥" if u.get("tham_url") else " 𝐧𝐨𝐧𝐞")
    custom_cap = " s𝐞𝐭" if u.get("custom_caption") else " 𝐝𝐞𝐟𝐚𝐮𝐥𝐭"
    caps_count = len(u.get("captions_list", []))
    auto_del = time_formatter(seconds=u.get("auto_delete_time", 0)) if u.get("auto_delete_time", 0) > 0 else "Disabled"
    created = time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(u.get("created_at", time.time())))
    uname_disp = f"@{html.escape(str(u['username']))}" if u.get("username") else to_smallcaps("none")

    text = (
        f" <b>{to_smallcaps('user inspection card')}</b> \n\n"
        f"• 🆔 <b>{to_smallcaps('user id')}:</b> <code>{target_id}</code>\n"
        f"•  <b>{to_smallcaps('first name')}:</b> {html.escape(str(u.get('first_name', 'N/A')))}\n"
        f"•  <b>{to_smallcaps('username')}:</b> {uname_disp}\n"
        f"•  <b>{to_smallcaps('account status')}:</b> <code>{ban_label}</code>\n"
        f"•  <b>{to_smallcaps('thumbnail')}:</b> <code>{has_thumb}</code>\n"
        f"•  <b>{to_smallcaps('custom caption')}:</b> <code>{custom_cap}</code> (<code>{caps_count}</code> in list)\n"
        f"•  <b>{to_smallcaps('prefix / suffix')}:</b> <code>{html.escape(str(u.get('prefix', '') or 'None'))}</code> / <code>{html.escape(str(u.get('suffix', '') or 'None'))}</code>\n"
        f"• ⏱ <b>{to_smallcaps('auto-delete')}:</b> <code>{auto_del}</code>\n"
        f"•  <b>{to_smallcaps('joined')}:</b> <code>{created} UTC</code>"
        f"{format_watermark_html()}"
    )

    ban_btn_text = f" {to_smallcaps('unban user')}" if is_banned else f" {to_smallcaps('ban user')}"
    buttons = [
        [
            InlineKeyboardButton(ban_btn_text, callback_data=f"admin_toggle_ban_{target_id}"),
            InlineKeyboardButton(f"🔹 {to_smallcaps('user list')}", callback_data="admin_users_page_1"),
        ],
        [
            InlineKeyboardButton(f"🔙 {to_smallcaps('back to panel')}", callback_data="adm_panel#home"),
            InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home"),
        ],
    ]

    if is_edit:
        await safe_edit_message(target_msg, text, reply_markup=InlineKeyboardMarkup(buttons), parse_mode=enums.ParseMode.HTML)
    else:
        await target_msg.reply_text(text, reply_markup=InlineKeyboardMarkup(buttons), parse_mode=enums.ParseMode.HTML, disable_web_page_preview=True)


@Client.on_message(filters.command(["dev", "developer", "devilmod", "devmode"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def dev_mode_cmd(client: Client, message: Message):
    if not message.from_user or not is_admin_sync(message.from_user.id):
        return await message.reply_text(" <b>𝐚𝐜𝐜𝐞ss 𝐝𝐞𝐧𝐢𝐞𝐝:</b> 𝐝𝐞𝐯𝐞𝐥𝐨𝐩𝐞𝐫 / 𝐚𝐝𝐦𝐢𝐧 𝐨𝐧𝐥𝐲 ", parse_mode=enums.ParseMode.HTML)

    cmd_arg = message.command[1].lower().strip() if len(message.command) > 1 else ""
    if cmd_arg in ("on", "enable", "1", "true"):
        temp.DEVIL_MODE = True
        set_devil_mode(True)
    elif cmd_arg in ("off", "disable", "0", "false"):
        temp.DEVIL_MODE = False
        set_devil_mode(False)

    await render_dev_console(message, is_edit=False)


async def render_dev_console(target_msg: Message, is_edit: bool = False):
    users_count = await db.total_users_count()
    chats_count = await db.total_chat_count()
    files_count = await file_repo.get_total_files()
    cache_stats = await cache.get_stats()
    uptime_sec = round(float(time.time()) - START_TIME)
    active_tasks = len(asyncio.all_tasks())
    gc_objects = len(gc.get_objects())
    devil_on = bool(temp.DEVIL_MODE or is_devil_mode_active())
    devil_status = " 𝐚𝐜𝐭𝐢𝐯𝐞 (𝐨𝐧)" if devil_on else " 𝐢𝐧𝐚𝐜𝐭𝐢𝐯𝐞 (𝐨𝐟𝐟)"

    dev_text = (
        f" <b>{to_smallcaps('mmw pro engine dev console & diagnostics')}</b> \n\n"
        f"•  <b>{to_smallcaps('devil mode')}:</b> <code>{devil_status}</code>\n"
        f"•  <b>{to_smallcaps('python version')}:</b> <code>{sys.version.split()[0]}</code>\n"
        f"•  <b>{to_smallcaps('stream engine')}:</b> <code>adaptive ByteStreamer + 4 Players</code>\n"
        f"•  <b>{to_smallcaps('database')}:</b> <code>Single Unified DB + O(1) Cache</code>\n"
        f"  - {to_smallcaps('active cache keys')} : <code>{cache_stats['cached_keys']}</code> / <code>{cache_stats['max_entries']}</code>\n"
        f"  - {to_smallcaps('cache hit ratio')} : <code>{cache_stats['hit_ratio_percent']}%</code>\n"
        f"•  <b>{to_smallcaps('active asyncio tasks')}:</b> <code>{active_tasks}</code>\n"
        f"•  <b>{to_smallcaps('tracked gc objects')}:</b> <code>{gc_objects}</code>\n"
        f"• ⏱ <b>{to_smallcaps('system uptime')}:</b> <code>{time_formatter(seconds=uptime_sec)}</code>\n"
        f"•  <b>{to_smallcaps('users / chats / files')}:</b> <code>{users_count}</code> / <code>{chats_count}</code> / <code>{files_count}</code>"
        f"{format_watermark_html()}"
    )

    toggle_btn_text = f" {to_smallcaps('disable devilmod')}" if devil_on else f" {to_smallcaps('enable devilmod')}"
    buttons = [
        [
            InlineKeyboardButton(toggle_btn_text, callback_data="dev_toggle"),
            InlineKeyboardButton(f"🔹 {to_smallcaps('force gc')}", callback_data="dev_gc"),
        ],
        [
            InlineKeyboardButton(f"📊 {to_smallcaps('admin stats')}", callback_data="adm_panel#stats"),
            InlineKeyboardButton(f"🔀 {to_smallcaps('global toggles')}", callback_data="adm_panel#global_cfg"),
        ],
        [
            InlineKeyboardButton(f"🧹 {to_smallcaps('clear cache')}", callback_data="adm_panel#clearcache"),
            InlineKeyboardButton(f"👑 {to_smallcaps('admin panel')}", callback_data="adm_panel#home"),
        ],
        [
            InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home"),
            InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data="close_data"),
        ],
    ]

    if is_edit:
        await safe_edit_message(target_msg, dev_text, reply_markup=InlineKeyboardMarkup(buttons), parse_mode=enums.ParseMode.HTML)
    else:
        await target_msg.reply_text(dev_text, reply_markup=InlineKeyboardMarkup(buttons), parse_mode=enums.ParseMode.HTML, disable_web_page_preview=True)


@Client.on_message(
    filters.command(["recheck", "resystem", "restart"], prefixes=COMMAND_PREFIXES) & filters.user(ADMINS)
)
async def soft_restart(client: Client, message: Message):
    logger.warning(" s𝐨𝐟𝐭 𝐫𝐞s𝐭𝐚𝐫𝐭 𝐭𝐫𝐢𝐠𝐠𝐞𝐫𝐞𝐝 𝐛𝐲 𝐚𝐝𝐦𝐢𝐧 › %s", message.from_user.id if message.from_user else 0)
    msg = await message.reply_text(" <b>𝐜𝐡𝐞𝐜𝐤𝐩𝐨𝐢𝐧𝐭𝐢𝐧𝐠 𝐭𝐚s𝐤s &amp; 𝐫𝐞s𝐭𝐚𝐫𝐭𝐢𝐧𝐠 𝐛𝐨𝐭...</b>", parse_mode=enums.ParseMode.HTML)
    try:
        from plugins.compressor import checkpoint_active_tasks_before_shutdown
        await checkpoint_active_tasks_before_shutdown("admin_soft_restart")
    except Exception:
        pass
    try:
        with open(RESTART_MARKER_FILE, "w") as f:
            f.write(f"{float(time.time())}")
    except Exception:
        pass
    await asyncio.sleep(1.0)
    await safe_edit_message(msg, " <b>𝐫𝐞s𝐭𝐚𝐫𝐭 𝐢𝐧𝐢𝐭𝐢𝐚𝐭𝐞𝐝!</b> ", parse_mode=enums.ParseMode.HTML)
    os.execl(sys.executable, sys.executable, *sys.argv)


@Client.on_message(
    filters.command(["update", "reupdate"], prefixes=COMMAND_PREFIXES) & filters.user(ADMINS)
)
async def git_update_and_restart(client: Client, message: Message):
    logger.info("⬇ /update 𝐭𝐫𝐢𝐠𝐠𝐞𝐫𝐞𝐝 𝐛𝐲 𝐚𝐝𝐦𝐢𝐧 › %s", message.from_user.id if message.from_user else 0)
    msg = await message.reply_text("⬇ <b>𝐩𝐮𝐥𝐥𝐢𝐧𝐠 𝐥𝐚𝐭𝐞s𝐭 𝐮𝐩𝐝𝐚𝐭𝐞...</b>", parse_mode=enums.ParseMode.HTML)
    try:
        proc = await asyncio.create_subprocess_exec(
            "git", "pull", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=25)
        stdout_s = stdout_b.decode("utf-8", errors="ignore").strip()
        stderr_s = stderr_b.decode("utf-8", errors="ignore").strip()
        if proc.returncode != 0:
            await msg.edit_text(
                f" <b>𝐠𝐢𝐭 𝐩𝐮𝐥𝐥 𝐟𝐚𝐢𝐥𝐞𝐝</b>\n<code>{html.escape(stderr_s)}</code>",
                parse_mode=enums.ParseMode.HTML,
            )
            return
        output = stdout_s or stderr_s
        if "Already up to date" in output:
            await msg.edit_text(" <b>𝐛𝐨𝐭 𝐢s 𝐚𝐥𝐫𝐞𝐚𝐝𝐲 𝐮𝐩 𝐭𝐨 𝐝𝐚𝐭𝐞.</b>", parse_mode=enums.ParseMode.HTML)
            return
        try:
            from plugins.compressor import checkpoint_active_tasks_before_shutdown
            await checkpoint_active_tasks_before_shutdown("admin_git_update")
        except Exception:
            pass
        await safe_edit_message(msg, " <b>𝐮𝐩𝐝𝐚𝐭𝐞 𝐝𝐨𝐧𝐞 • 𝐫𝐞s𝐭𝐚𝐫𝐭𝐢𝐧𝐠...</b>", parse_mode=enums.ParseMode.HTML)
        await asyncio.sleep(1.5)
        os.execl(sys.executable, sys.executable, *sys.argv)
    except (asyncio.TimeoutError, subprocess.TimeoutExpired):
        await msg.edit_text("⌛ <b>𝐮𝐩𝐝𝐚𝐭𝐞 𝐭𝐢𝐦𝐞𝐝 𝐨𝐮𝐭.</b>", parse_mode=enums.ParseMode.HTML)
    except Exception as e:
        await msg.edit_text(f" <b>𝐮𝐩𝐝𝐚𝐭𝐞 𝐞𝐫𝐫𝐨𝐫:</b>\n<code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("reboot", prefixes=COMMAND_PREFIXES) & filters.user(ADMINS))
async def full_reboot_command(client: Client, message: Message):
    logger.warning(" /reboot 𝐭𝐫𝐢𝐠𝐠𝐞𝐫𝐞𝐝 𝐛𝐲 𝐚𝐝𝐦𝐢𝐧 › %s", message.from_user.id if message.from_user else 0)
    msg = await message.reply_text("<b> 𝐫𝐞𝐛𝐨𝐨𝐭𝐢𝐧𝐠 𝐛𝐨𝐭...</b>", parse_mode=enums.ParseMode.HTML)
    try:
        from plugins.compressor import checkpoint_active_tasks_before_shutdown
        await checkpoint_active_tasks_before_shutdown("admin_reboot")
    except Exception:
        pass
    await asyncio.sleep(1.5)
    await safe_edit_message(msg, "<b> 𝐫𝐞𝐛𝐨𝐨𝐭 s𝐞𝐪𝐮𝐞𝐧𝐜𝐞 s𝐭𝐚𝐫𝐭𝐞𝐝</b>", parse_mode=enums.ParseMode.HTML)
    os.execl(sys.executable, sys.executable, *sys.argv)


@Client.on_message(filters.command(["gbanlist", "setvar", "getvar", "delvar", "tunestream", "admintasks", "killtask"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def extra_advanced_admin_cmds(client: Client, message: Message):
    if not message.from_user or not is_admin_sync(message.from_user.id):
        return await message.reply_text(" <b>𝐚𝐝𝐦𝐢𝐧s 𝐨𝐧𝐥𝐲!</b>", parse_mode=enums.ParseMode.HTML)

    cmd = message.command[0].lower()
    arg = message.text.split(None, 1)[1].strip() if message.text and len(message.text.split(None, 1)) > 1 else ""

    if cmd == "gbanlist":
        b_u, b_c = await db.get_banned()
        temp.BANNED_USERS, temp.BANNED_CHATS = b_u, b_c
        u_str = ", ".join(f"<code>{x}</code>" for x in b_u[:50]) or "<code>𝐧𝐨𝐧𝐞</code>"
        c_str = ", ".join(f"<code>{x}</code>" for x in b_c[:50]) or "<code>𝐧𝐨𝐧𝐞</code>"
        return await message.reply_text(
            f" <b>{to_smallcaps('global federation ban & disabled chat list')}</b> \n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"•  <b>{to_smallcaps('banned users')} ({len(b_u)}):</b>\n{u_str}\n\n"
            f"•  <b>{to_smallcaps('disabled chats')} ({len(b_c)}):</b>\n{c_str}",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton(" s𝐞𝐜𝐮𝐫𝐢𝐭𝐲 𝐡𝐮𝐛", callback_data="adm_panel#security_hub"),
                InlineKeyboardButton(" 𝐚𝐝𝐦𝐢𝐧 𝐩𝐚𝐧𝐞𝐥", callback_data="adm_panel#home"),
            ]]),
            parse_mode=enums.ParseMode.HTML,
        )

    if cmd in ("setvar", "getvar", "delvar"):
        runtime_vars = temp.BOT_CONFIG.setdefault("runtime_vars", {})
        if cmd == "getvar":
            if not arg:
                items = [f"• <code>{html.escape(str(k))}</code> = <code>{html.escape(str(v))}</code>" for k, v in runtime_vars.items()]
                return await message.reply_text(
                    f" <b>{to_smallcaps('runtime variables')} ({len(runtime_vars)}):</b>\n"
                    + ("\n".join(items) if items else "<i>(𝐧𝐨 𝐜𝐮s𝐭𝐨𝐦 𝐫𝐮𝐧𝐭𝐢𝐦𝐞 𝐨𝐯𝐞𝐫𝐫𝐢𝐝𝐞s)</i>")
                    + "\n\n <b>𝐮s𝐚𝐠𝐞:</b> <code>/setvar KEY VALUE</code> │ <code>/getvar KEY</code> │ <code>/delvar KEY</code>",
                    parse_mode=enums.ParseMode.HTML,
                )
            val = runtime_vars.get(arg, getattr(Config, arg, os.environ.get(arg, "𝐧𝐨𝐭 s𝐞𝐭")))
            return await message.reply_text(
                f" <b>{to_smallcaps('variable')} <code>{html.escape(arg)}</code>:</b> <code>{html.escape(str(val))}</code>",
                parse_mode=enums.ParseMode.HTML,
            )
        if cmd == "delvar":
            if not arg:
                return await message.reply_text(" <b>𝐮s𝐚𝐠𝐞:</b> <code>/delvar KEY</code>", parse_mode=enums.ParseMode.HTML)
            runtime_vars.pop(arg, None)
            await db.update_bot_config({"runtime_vars": runtime_vars})
            return await message.reply_text(f" <b>{to_smallcaps('deleted runtime variable')}:</b> <code>{html.escape(arg)}</code>", parse_mode=enums.ParseMode.HTML)

        parts = arg.split(None, 1)
        if len(parts) < 2:
            return await message.reply_text(" <b>𝐮s𝐚𝐠𝐞:</b> <code>/setvar KEY VALUE</code>", parse_mode=enums.ParseMode.HTML)
        k, v = parts[0].strip(), parts[1].strip()
        runtime_vars[k] = v
        await db.update_bot_config({"runtime_vars": runtime_vars})
        if hasattr(Config, k):
            orig = getattr(Config, k)
            if isinstance(orig, int) and v.lstrip("-").isdigit():
                setattr(Config, k, int(v))
            elif isinstance(orig, str):
                setattr(Config, k, v)
        return await message.reply_text(
            f" <b>{to_smallcaps('runtime variable updated')}:</b> <code>{html.escape(k)}</code> = <code>{html.escape(v)}</code>",
            parse_mode=enums.ParseMode.HTML,
        )

    if cmd == "tunestream":
        from plugins.core_utils import task_manager
        return await message.reply_text(
            f" <b>{to_smallcaps('adaptive stream & media engine tuner')}</b> \n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"•  <b>{to_smallcaps('chunk size')}:</b> <code>1 MiB (1,048,576 B)</code>\n"
            f"•  <b>{to_smallcaps('read-ahead prefetch')}:</b> <code>4 Chunks (4 MiB Queue)</code>\n"
            f"•  <b>{to_smallcaps('max transmissions')}:</b> <code>{getattr(Config, 'MAX_CONCURRENT_TRANSMISSIONS', 16)}</code>\n"
            f"• ⏱ <b>{to_smallcaps('cache ttl')}:</b> <code>{Config.CACHE_TTL}s</code>\n"
            f"•  <b>{to_smallcaps('external players')}:</b> <code>PLAYit • MX Player • VLC • S Player</code>",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton(" 𝐨𝐩𝐞𝐧 𝐞𝐧𝐠𝐢𝐧𝐞 𝐭𝐮𝐧𝐞𝐫", callback_data="adm_panel#engine_hub"),
                InlineKeyboardButton(" 𝐚𝐝𝐦𝐢𝐧 𝐩𝐚𝐧𝐞𝐥", callback_data="adm_panel#home"),
            ]]),
            parse_mode=enums.ParseMode.HTML,
        )

    if cmd == "admintasks":
        all_t = list(asyncio.all_tasks())
        return await message.reply_text(
            f" <b>{to_smallcaps('active runtime tasks & workers')}</b> \n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"•  <b>{to_smallcaps('asyncio tasks')}:</b> <code>{len(all_t)}</code>\n"
            f"•  <b>{to_smallcaps('tracked bot tasks')}:</b> <code>{len(temp.ACTIVE_TASKS)}</code>",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton(" 𝐨𝐩𝐞𝐧 𝐭𝐚s𝐤s 𝐡𝐮𝐛", callback_data="adm_panel#tasks_hub"),
                InlineKeyboardButton(" 𝐚𝐝𝐦𝐢𝐧 𝐩𝐚𝐧𝐞𝐥", callback_data="adm_panel#home"),
            ]]),
            parse_mode=enums.ParseMode.HTML,
        )

    if cmd == "killtask":
        from plugins.core_utils import task_manager
        if arg and arg.isdigit():
            cnt = await task_manager.cancel_user_tasks(int(arg))
            return await message.reply_text(f" <b>{to_smallcaps(f'cancelled {cnt} tasks for user')} <code>{arg}</code>!</b>", parse_mode=enums.ParseMode.HTML)
        cancelled = 0
        for tid in list(task_manager._tasks.keys()):
            if await task_manager.cancel_task(tid):
                cancelled += 1
        return await message.reply_text(f" <b>{to_smallcaps(f'stopped {cancelled} active media tasks!')}</b>", parse_mode=enums.ParseMode.HTML)


@Client.on_callback_query(filters.regex(r"^adm_panel#"))
async def admin_panel_callback(client: Client, query: CallbackQuery):
    if not query.from_user or not is_admin_sync(query.from_user.id):
        return await query.answer(" 𝐚𝐝𝐦𝐢𝐧s 𝐨𝐧𝐥𝐲!", show_alert=True)

    raw_action = query.data.split("#", 1)[1]
    parts = raw_action.split("#")
    action = parts[0]
    logger.info(" 𝐚𝐝𝐦_𝐩𝐚𝐧𝐞𝐥_𝐜𝐛 › 𝐚𝐝𝐦𝐢𝐧=%s 𝐚𝐜𝐭𝐢𝐨𝐧=%s", query.from_user.id, raw_action)

    if action == "home":
        await query.answer(" 𝐚𝐝𝐦𝐢𝐧 𝐩𝐚𝐧𝐞𝐥")
        await safe_edit_message(
            query.message,
            build_admin_help_text(),
            reply_markup=build_admin_dashboard_buttons(),
            parse_mode=enums.ParseMode.HTML,
        )

    elif action == "status":
        await query.answer(" 𝐥𝐨𝐚𝐝𝐢𝐧𝐠 s𝐭𝐚𝐭𝐮s...")
        text = await build_bot_status_text()
        buttons = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(" 𝐫𝐞𝐟𝐫𝐞s𝐡", callback_data="adm_panel#status"),
                InlineKeyboardButton(" 𝐛𝐚𝐜𝐤", callback_data="adm_panel#home"),
            ]
        ])
        await safe_edit_message(query.message, text, reply_markup=buttons, parse_mode=enums.ParseMode.HTML)

    elif action == "dbstatus":
        await query.answer(" 𝐜𝐡𝐞𝐜𝐤𝐢𝐧𝐠 𝐝𝐛...")
        text = await build_dbstatus_text()
        buttons = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(" 𝐞𝐧s𝐮𝐫𝐞 𝐢𝐧𝐝𝐞x𝐞s", callback_data="adm_panel#reindex"),
                InlineKeyboardButton(" 𝐫𝐞𝐟𝐫𝐞s𝐡", callback_data="adm_panel#dbstatus"),
            ],
            [
                InlineKeyboardButton(" 𝐛𝐚𝐜𝐤", callback_data="adm_panel#home"),
            ],
        ])
        await safe_edit_message(query.message, text, reply_markup=buttons, parse_mode=enums.ParseMode.HTML)

    elif action == "stats":
        await query.answer(" 𝐥𝐨𝐚𝐝𝐢𝐧𝐠 s𝐭𝐚𝐭s...")
        formatted = await build_stats_formatted_text()
        buttons = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(" 𝐫𝐞𝐟𝐫𝐞s𝐡", callback_data="adm_panel#stats"),
                InlineKeyboardButton(" 𝐝𝐛 s𝐭𝐚𝐭𝐮s", callback_data="adm_panel#dbstatus"),
            ],
            [
                InlineKeyboardButton(" 𝐛𝐚𝐜𝐤", callback_data="adm_panel#home"),
            ],
        ])
        await safe_edit_message(query.message, formatted, reply_markup=buttons, parse_mode=enums.ParseMode.HTML)

    elif action == "global_cfg":
        await query.answer(" 𝐠𝐥𝐨𝐛𝐚𝐥 𝐜𝐨𝐧𝐟𝐢𝐠")
        text, buttons = await build_global_config_view()
        await safe_edit_message(query.message, text, reply_markup=buttons, parse_mode=enums.ParseMode.HTML)

    elif action == "toggle_cfg" and len(parts) > 1:
        key = parts[1]
        cfg = await db.get_bot_config()
        new_val = not bool(cfg.get(key, False))
        await db.update_bot_config({key: new_val})
        temp.BOT_CONFIG[key] = new_val
        if key == "maintenance_mode":
            temp.MAINTENANCE_MODE = new_val
        await query.answer(f" {key}: {'𝐨𝐧' if new_val else '𝐨𝐟𝐟'}")
        text, buttons = await build_global_config_view()
        await safe_edit_message(query.message, text, reply_markup=buttons, parse_mode=enums.ParseMode.HTML)

    elif action == "users_hub":
        await query.answer(" 𝐮s𝐞𝐫s & 𝐜𝐡𝐚𝐭s 𝐡𝐮𝐛")
        users_cnt, chats_cnt, chnls_cnt = await asyncio.gather(
            db.total_users_count(),
            db.total_chat_count(),
            db.total_channels_count(),
        )
        b_u, b_c = await db.get_banned()
        temp.BANNED_USERS, temp.BANNED_CHATS = b_u, b_c
        text = (
            " <b>𝐮s𝐞𝐫s, 𝐠𝐫𝐨𝐮𝐩s &amp; 𝐜𝐡𝐚𝐧𝐧𝐞𝐥s 𝐦𝐚𝐧𝐚𝐠𝐞𝐦𝐞𝐧𝐭 𝐡𝐮𝐛</b> \n"
            "━━━━━━━━━━━━━━━━━━━━━━\n"
            f"•  <b>𝐭𝐨𝐭𝐚𝐥 𝐮s𝐞𝐫s:</b> <code>{users_cnt:,}</code> ( 𝐛𝐚𝐧𝐧𝐞𝐝: <code>{len(b_u)}</code>)\n"
            f"•  <b>𝐭𝐨𝐭𝐚𝐥 𝐠𝐫𝐨𝐮𝐩s:</b> <code>{chats_cnt:,}</code> ( 𝐝𝐢s𝐚𝐛𝐥𝐞𝐝: <code>{len(b_c)}</code>)\n"
            f"•  <b>𝐜𝐨𝐧𝐧𝐞𝐜𝐭𝐞𝐝 𝐜𝐡𝐚𝐧𝐧𝐞𝐥s:</b> <code>{chnls_cnt:,}</code>\n"
            "━━━━━━━━━━━━━━━━━━━━━━\n"
            " <b>𝐪𝐮𝐢𝐜𝐤 𝐜𝐨𝐦𝐦𝐚𝐧𝐝s:</b>\n"
            "• <code>/botban &lt;id&gt; [reason]</code> │ <code>/botunban &lt;id&gt;</code>\n"
            "• <code>/userinfo &lt;id&gt;</code> — 𝐢𝐧s𝐩𝐞𝐜𝐭 &amp; 𝐭𝐨𝐠𝐠𝐥𝐞 𝐮s𝐞𝐫 𝐛𝐚𝐧\n"
            "• <code>/disable &lt;chat_id&gt;</code> │ <code>/enable &lt;chat_id&gt;</code>\n"
            "• <code>/leave &lt;chat_id&gt;</code> │ <code>/invite &lt;chat_id&gt;</code>"
        )
        buttons = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(" 𝐛𝐫𝐨𝐰s𝐞 𝐮s𝐞𝐫s", callback_data="admin_users_page_1"),
                InlineKeyboardButton(" 𝐯𝐢𝐞𝐰 𝐛𝐚𝐧 𝐥𝐢s𝐭", callback_data="adm_panel#banned_list"),
            ],
            [
                InlineKeyboardButton(" 𝐞x𝐩𝐨𝐫𝐭 𝐮s𝐞𝐫s", callback_data="adm_panel#export_users"),
                InlineKeyboardButton(" 𝐞x𝐩𝐨𝐫𝐭 𝐜𝐡𝐚𝐭s", callback_data="adm_panel#export_chats"),
            ],
            [
                InlineKeyboardButton(" 𝐛𝐚𝐜𝐤 𝐭𝐨 𝐚𝐝𝐦𝐢𝐧 𝐩𝐚𝐧𝐞𝐥", callback_data="adm_panel#home"),
                InlineKeyboardButton(" 𝐡𝐨𝐦𝐞", callback_data="nav_home"),
            ],
        ])
        await safe_edit_message(query.message, text, reply_markup=buttons, parse_mode=enums.ParseMode.HTML)

    elif action == "export_users":
        await query.answer(" 𝐞x𝐩𝐨𝐫𝐭𝐢𝐧𝐠 𝐮s𝐞𝐫s...")
        users = await db.get_all_users()
        lines = [f"Total Users: {len(users)}\n" + "=" * 50]
        for u in users:
            st = " [BANNED]" if u.get("ban_status", {}).get("is_banned") else ""
            lines.append(f"{u.get('id')} | {u.get('name', 'User')}{st}")
        bio = io.BytesIO("\n".join(lines).encode("utf-8"))
        bio.name = "registered_users.txt"
        await query.message.reply_document(
            bio,
            caption=f" <b>𝐫𝐞𝐠𝐢s𝐭𝐞𝐫𝐞𝐝 𝐮s𝐞𝐫s 𝐞x𝐩𝐨𝐫𝐭 (<code>{len(users)}</code>)</b>",
            parse_mode=enums.ParseMode.HTML,
        )

    elif action == "export_chats":
        await query.answer(" 𝐞x𝐩𝐨𝐫𝐭𝐢𝐧𝐠 𝐜𝐡𝐚𝐭s & 𝐜𝐡𝐚𝐧𝐧𝐞𝐥s...")
        chats = await db.get_all_chats()
        chnls = await db.get_all_channels()
        lines = [f"Groups ({len(chats)}) & Channels ({len(chnls)})\n" + "=" * 50, "\n[GROUPS]"]
        for c in chats:
            st = " [DISABLED]" if c.get("chat_status", {}).get("is_disabled") else ""
            lines.append(f"{c.get('id')} | {c.get('title', 'Group')}{st}")
        lines.append("\n[CHANNELS]")
        for ch in chnls:
            lines.append(f"{ch.get('chat_id')} | {ch.get('title', 'Channel')}")
        bio = io.BytesIO("\n".join(lines).encode("utf-8"))
        bio.name = "groups_and_channels.txt"
        await query.message.reply_document(
            bio,
            caption=f" <b>𝐠𝐫𝐨𝐮𝐩s (<code>{len(chats)}</code>) &amp;  𝐜𝐡𝐚𝐧𝐧𝐞𝐥s (<code>{len(chnls)}</code>)</b>",
            parse_mode=enums.ParseMode.HTML,
        )

    elif action == "banned_list":
        await query.answer(" 𝐛𝐚𝐧𝐧𝐞𝐝 𝐥𝐢s𝐭")
        b_u, b_c = await db.get_banned()
        temp.BANNED_USERS, temp.BANNED_CHATS = b_u, b_c
        u_str = ", ".join(f"<code>{x}</code>" for x in b_u[:40]) or "<code>𝐧𝐨𝐧𝐞</code>"
        c_str = ", ".join(f"<code>{x}</code>" for x in b_c[:40]) or "<code>𝐧𝐨𝐧𝐞</code>"
        text = (
            " <b>𝐛𝐚𝐧𝐧𝐞𝐝 𝐮s𝐞𝐫s &amp; 𝐝𝐢s𝐚𝐛𝐥𝐞𝐝 𝐜𝐡𝐚𝐭s</b> \n"
            "━━━━━━━━━━━━━━━━━━━━━━\n"
            f" <b>𝐛𝐚𝐧𝐧𝐞𝐝 𝐮s𝐞𝐫s ({len(b_u)}):</b>\n{u_str}\n\n"
            f" <b>𝐝𝐢s𝐚𝐛𝐥𝐞𝐝 𝐜𝐡𝐚𝐭s ({len(b_c)}):</b>\n{c_str}"
        )
        buttons = InlineKeyboardMarkup([
            [InlineKeyboardButton(" 𝐛𝐚𝐜𝐤", callback_data="adm_panel#users_hub")]
        ])
        await safe_edit_message(query.message, text, reply_markup=buttons, parse_mode=enums.ParseMode.HTML)

    elif action == "broadcast_hub":
        await query.answer(" 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭 𝐡𝐮𝐛")
        users_cnt, chats_cnt, chnls_cnt, cfg = await asyncio.gather(
            db.total_users_count(),
            db.total_chat_count(),
            db.total_channels_count(),
            db.get_bot_config(),
        )
        b_cnt = int(cfg.get("total_broadcasts", 0))
        text = (
            " <b>𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭 &amp; 𝐝𝐢𝐫𝐞𝐜𝐭 𝐦𝐞ss𝐚𝐠𝐢𝐧𝐠 𝐜𝐞𝐧𝐭𝐞𝐫</b> \n"
            "━━━━━━━━━━━━━━━━━━━━━━\n"
            f"•  <b>𝐮s𝐞𝐫 𝐫𝐞𝐚𝐜𝐡:</b> <code>{users_cnt:,}</code>\n"
            f"•  <b>𝐠𝐫𝐨𝐮𝐩 𝐫𝐞𝐚𝐜𝐡:</b> <code>{chats_cnt:,}</code>\n"
            f"•  <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐫𝐞𝐚𝐜𝐡:</b> <code>{chnls_cnt:,}</code>\n"
            f"•  <b>𝐭𝐨𝐭𝐚𝐥 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭s s𝐞𝐧𝐭:</b> <code>{b_cnt:,}</code>\n"
            "━━━━━━━━━━━━━━━━━━━━━━\n"
            " <b>𝐡𝐨𝐰 𝐭𝐨 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭 (𝐫𝐞𝐩𝐥𝐲 𝐭𝐨 𝐚𝐧𝐲 𝐦𝐞ss𝐚𝐠𝐞):</b>\n"
            "• <code>/broadcast</code> — s𝐞𝐧𝐝 𝐭𝐨 𝐚𝐥𝐥 𝐮s𝐞𝐫s\n"
            "• <code>/pin_broadcast</code> — s𝐞𝐧𝐝 &amp; 𝐩𝐢𝐧 𝐢𝐧 𝐮s𝐞𝐫 𝐩𝐦s\n"
            "• <code>/grp_broadcast</code> — s𝐞𝐧𝐝 𝐭𝐨 𝐚𝐥𝐥 𝐠𝐫𝐨𝐮𝐩s\n"
            "• <code>/chnl_broadcast</code> — s𝐞𝐧𝐝 𝐭𝐨 𝐚𝐥𝐥 𝐜𝐡𝐚𝐧𝐧𝐞𝐥s\n"
            "• <code>/send &lt;user_or_chat_id&gt;</code> — s𝐞𝐧𝐝 𝐭𝐨 𝐚 s𝐢𝐧𝐠𝐥𝐞 𝐭𝐚𝐫𝐠𝐞𝐭"
        )
        buttons = InlineKeyboardMarkup([
            [InlineKeyboardButton(" 𝐛𝐚𝐜𝐤 𝐭𝐨 𝐚𝐝𝐦𝐢𝐧 𝐩𝐚𝐧𝐞𝐥", callback_data="adm_panel#home"), InlineKeyboardButton(" 𝐡𝐨𝐦𝐞", callback_data="nav_home")]
        ])
        await safe_edit_message(query.message, text, reply_markup=buttons, parse_mode=enums.ParseMode.HTML)

    elif action == "cache":
        await query.answer(" 𝐜𝐚𝐜𝐡𝐞 s𝐭𝐚𝐭s")
        u = USER_CACHE.stats()
        c_stats = await cache.get_stats()
        text = (
            " <b>𝐝𝐲𝐧𝐚𝐦𝐢𝐜 𝐥1 + 𝐥2 𝐜𝐚𝐜𝐡𝐞 s𝐭𝐚𝐭𝐮s</b> \n"
            "━━━━━━━━━━━━━━━━━━━━━━\n"
            f"• <b>𝐟𝐚s𝐭 𝐜𝐚𝐜𝐡𝐞 𝐤𝐞𝐲s:</b> <code>{c_stats['cached_keys']} / {c_stats['max_entries']}</code>\n"
            f"• <b>𝐮s𝐞𝐫 𝐜𝐚𝐜𝐡𝐞 𝐞𝐧𝐭𝐫𝐢𝐞s:</b> <code>{u['entries']} / {u['max_entries']}</code>\n"
            f"• <b>𝐜𝐚𝐜𝐡𝐞 𝐡𝐢𝐭 𝐫𝐚𝐭𝐞:</b> <code>{c_stats['hit_ratio_percent']}%</code> (𝐡𝐢𝐭s: <code>{c_stats['hits'] + u['hits']}</code> │ 𝐦𝐢ss𝐞s: <code>{c_stats['misses'] + u['misses']}</code>)\n"
            f"• <b>𝐡𝐞𝐥𝐩𝐝𝐞s𝐤 𝐠𝐫𝐨𝐮𝐩 𝐜𝐚𝐜𝐡𝐞:</b> <code>{len(db._mem_hd_grp)}</code>\n"
            f"• <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐜𝐨𝐧𝐟𝐢𝐠 𝐜𝐚𝐜𝐡𝐞:</b> <code>{len(db._mem_chnl_cfg)}</code>"
        )
        buttons = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(" 𝐜𝐥𝐞𝐚𝐫 𝐚𝐥𝐥 𝐜𝐚𝐜𝐡𝐞", callback_data="adm_panel#clearcache"),
                InlineKeyboardButton(" 𝐫𝐞𝐟𝐫𝐞s𝐡", callback_data="adm_panel#cache"),
            ],
            [InlineKeyboardButton(" 𝐛𝐚𝐜𝐤", callback_data="adm_panel#home")],
        ])
        await safe_edit_message(query.message, text, reply_markup=buttons, parse_mode=enums.ParseMode.HTML)

    elif action == "clearcache":
        await cache.clear()
        u_rem = USER_CACHE.clear()
        g_rem = len(db._mem_hd_grp)
        c_rem = len(db._mem_chnl_cfg)
        db._mem_hd_grp.clear()
        db._mem_chnl_cfg.clear()
        await query.answer(f" 𝐜𝐥𝐞𝐚𝐫𝐞𝐝 {u_rem + g_rem + c_rem} 𝐜𝐚𝐜𝐡𝐞 𝐞𝐧𝐭𝐫𝐢𝐞s!", show_alert=True)
        await safe_edit_message(
            query.message,
            f" <b>𝐢𝐧-𝐦𝐞𝐦𝐨𝐫𝐲 𝐜𝐚𝐜𝐡𝐞 𝐜𝐥𝐞𝐚𝐫𝐞𝐝!</b> \n\n"
            f"• <b>𝐮s𝐞𝐫 𝐜𝐚𝐜𝐡𝐞 𝐫𝐞𝐦𝐨𝐯𝐞𝐝:</b> <code>{u_rem}</code>\n"
            f"• <b>𝐠𝐫𝐨𝐮𝐩 𝐜𝐨𝐧𝐟𝐢𝐠 𝐜𝐚𝐜𝐡𝐞 𝐫𝐞𝐦𝐨𝐯𝐞𝐝:</b> <code>{g_rem}</code>\n"
            f"• <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐜𝐨𝐧𝐟𝐢𝐠 𝐜𝐚𝐜𝐡𝐞 𝐫𝐞𝐦𝐨𝐯𝐞𝐝:</b> <code>{c_rem}</code>",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(" 𝐜𝐚𝐜𝐡𝐞 s𝐭𝐚𝐭s", callback_data="adm_panel#cache"),
                    InlineKeyboardButton(" 𝐛𝐚𝐜𝐤", callback_data="adm_panel#home"),
                ]
            ]),
            parse_mode=enums.ParseMode.HTML,
        )

    elif action == "logs":
        await query.answer(" 𝐥𝐨𝐚𝐝𝐢𝐧𝐠 𝐥𝐨𝐠s...")
        preview = html.escape(get_recent_logs_preview(lines_count=28, max_chars=3200))
        buttons = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(" 𝐝𝐨𝐰𝐧𝐥𝐨𝐚𝐝 𝐥𝐨𝐠 𝐟𝐢𝐥𝐞", callback_data="logs_act#download"),
                InlineKeyboardButton(" 𝐜𝐥𝐞𝐚𝐫 𝐥𝐨𝐠s", callback_data="logs_act#confirm_clear"),
            ],
            [
                InlineKeyboardButton(" 𝐫𝐞𝐟𝐫𝐞s𝐡", callback_data="adm_panel#logs"),
                InlineKeyboardButton(" 𝐛𝐚𝐜𝐤", callback_data="adm_panel#home"),
            ],
        ])
        await safe_edit_message(
            query.message,
            f" <b>𝐫𝐞𝐜𝐞𝐧𝐭 𝐚𝐩𝐩𝐥𝐢𝐜𝐚𝐭𝐢𝐨𝐧 𝐥𝐨𝐠s (𝐫𝐞𝐝𝐚𝐜𝐭𝐞𝐝)</b> \n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"<pre>{preview}</pre>",
            reply_markup=buttons,
            parse_mode=enums.ParseMode.HTML,
        )

    elif action == "extract_cmds":
        await query.answer(" s𝐜𝐚𝐧𝐧𝐢𝐧𝐠 𝐚𝐥𝐥 𝐜𝐨𝐦𝐦𝐚𝐧𝐝s...")
        from plugins.allcommand import CommandExtractorEngine, generate_record_file
        admin_cmds, user_cmds = CommandExtractorEngine.get_all_commands(root_dir=".")
        me = await client.get_me()
        rec_file = generate_record_file(
            admin_cmds=admin_cmds,
            user_cmds=user_cmds,
            bot_name=me.first_name,
            admin_user=f"{query.from_user.first_name} ({query.from_user.id})",
        )
        await query.message.reply_document(
            document=rec_file,
            caption=(
                f" <b>𝐛𝐨𝐭 𝐜𝐨𝐦𝐦𝐚𝐧𝐝s 𝐚𝐮𝐝𝐢𝐭 𝐫𝐞𝐩𝐨𝐫𝐭</b> \n"
                f"• <b>𝐭𝐨𝐭𝐚𝐥 𝐜𝐨𝐦𝐦𝐚𝐧𝐝s:</b> <code>{len(admin_cmds) + len(user_cmds)}</code>\n"
                f"• <b>𝐚𝐝𝐦𝐢𝐧 𝐜𝐨𝐦𝐦𝐚𝐧𝐝s:</b> <code>{len(admin_cmds)}</code> │ <b>𝐮s𝐞𝐫 𝐜𝐨𝐦𝐦𝐚𝐧𝐝s:</b> <code>{len(user_cmds)}</code>"
            ),
            parse_mode=enums.ParseMode.HTML,
        )

    elif action == "power":
        await query.answer(" 𝐩𝐨𝐰𝐞𝐫 𝐜𝐨𝐧𝐭𝐫𝐨𝐥s")
        text = (
            " <b>s𝐞𝐫𝐯𝐞𝐫 𝐩𝐨𝐰𝐞𝐫, 𝐠𝐢𝐭 &amp; 𝐥𝐢𝐟𝐞𝐜𝐲𝐜𝐥𝐞 𝐜𝐨𝐧𝐭𝐫𝐨𝐥s</b> \n"
            "━━━━━━━━━━━━━━━━━━━━━━\n"
            "•  <b>s𝐨𝐟𝐭 𝐫𝐞s𝐭𝐚𝐫𝐭:</b> 𝐫𝐞s𝐭𝐚𝐫𝐭s 𝐭𝐡𝐞 𝐩𝐲𝐭𝐡𝐨𝐧 𝐩𝐫𝐨𝐜𝐞ss 𝐢𝐧s𝐭𝐚𝐧𝐭𝐥𝐲\n"
            "• ⬇ <b>𝐠𝐢𝐭 𝐩𝐮𝐥𝐥 𝐜𝐡𝐞𝐜𝐤:</b> 𝐟𝐞𝐭𝐜𝐡𝐞s 𝐥𝐚𝐭𝐞s𝐭 𝐜𝐨𝐦𝐦𝐢𝐭s 𝐟𝐫𝐨𝐦 𝐫𝐞𝐩𝐨s𝐢𝐭𝐨𝐫𝐲\n"
            "•  <b>𝐫𝐞-𝐢𝐧𝐝𝐞x 𝐦𝐨𝐧𝐠𝐨𝐝𝐛:</b> 𝐯𝐞𝐫𝐢𝐟𝐢𝐞s 𝐚𝐥𝐥 11 𝐜𝐨𝐥𝐥𝐞𝐜𝐭𝐢𝐨𝐧 𝐢𝐧𝐝𝐞x𝐞s"
        )
        buttons = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(" s𝐨𝐟𝐭 𝐫𝐞s𝐭𝐚𝐫𝐭", callback_data="sys:restart"),
                InlineKeyboardButton("⬇ 𝐠𝐢𝐭 𝐩𝐮𝐥𝐥", callback_data="adm_panel#git_pull"),
            ],
            [
                InlineKeyboardButton(" 𝐞𝐧s𝐮𝐫𝐞 𝐝𝐛 𝐢𝐧𝐝𝐞x𝐞s", callback_data="adm_panel#reindex"),
                InlineKeyboardButton(" 𝐛𝐚𝐜𝐤", callback_data="adm_panel#home"),
            ],
        ])
        await safe_edit_message(query.message, text, reply_markup=buttons, parse_mode=enums.ParseMode.HTML)

    elif action == "git_pull":
        await query.answer("⬇ 𝐫𝐮𝐧𝐧𝐢𝐧𝐠 𝐠𝐢𝐭 𝐩𝐮𝐥𝐥...")
        try:
            proc = await asyncio.create_subprocess_exec(
                "git", "pull", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            so, se = await asyncio.wait_for(proc.communicate(), timeout=20)
            out = (so.decode("utf-8", errors="ignore") or se.decode("utf-8", errors="ignore") or "𝐧𝐨 𝐨𝐮𝐭𝐩𝐮𝐭").strip()
        except Exception as e:
            out = f"𝐞𝐫𝐫𝐨𝐫: {e}"
        await safe_edit_message(
            query.message,
            f"⬇ <b>𝐠𝐢𝐭 𝐩𝐮𝐥𝐥 𝐨𝐮𝐭𝐩𝐮𝐭:</b>\n<pre>{html.escape(out[:3000])}</pre>",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(" 𝐛𝐚𝐜𝐤", callback_data="adm_panel#power")]]),
            parse_mode=enums.ParseMode.HTML,
        )

    elif action == "toggle_devil":
        new_devil = not bool(temp.DEVIL_MODE or is_devil_mode_active())
        temp.DEVIL_MODE = new_devil
        set_devil_mode(new_devil)
        await query.answer(
            f" 𝐝𝐞𝐯𝐢𝐥𝐦𝐨𝐝: {'𝐞𝐧𝐚𝐛𝐥𝐞𝐝' if new_devil else '𝐝𝐢s𝐚𝐛𝐥𝐞𝐝'}",
            show_alert=True,
        )
        text, buttons = await build_global_config_view()
        await safe_edit_message(query.message, text, reply_markup=buttons, parse_mode=enums.ParseMode.HTML)

    elif action == "groups_page":
        page = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 1
        await query.answer(" 𝐥𝐨𝐚𝐝𝐢𝐧𝐠 𝐠𝐫𝐨𝐮𝐩s...")
        chats = await db.get_all_chats()
        total_g = len(chats)
        per_page = 8
        total_pages = max(1, math.ceil(total_g / per_page))
        page = max(1, min(page, total_pages))
        slice_g = chats[(page - 1) * per_page : page * per_page]

        lines = [
            f" <b>{to_smallcaps('remote groups browser & inspector')}</b> ",
            "━━━━━━━━━━━━━━━━━━━━━━",
            f"•  <b>{to_smallcaps('total groups')}:</b> <code>{total_g}</code> │  <b>{to_smallcaps('page')}:</b> <code>{page}/{total_pages}</code>\n",
        ]
        kb_rows = []
        if not slice_g:
            lines.append(f"<i>{to_smallcaps('no groups registered in database yet.')}</i>")
        else:
            for idx, g in enumerate(slice_g, start=(page - 1) * per_page + 1):
                cid = g.get("id")
                title = html.escape(str(g.get("title", "Group"))[:24])
                dis = g.get("chat_status", {}).get("is_disabled", False)
                badge = "" if dis else ""
                lines.append(f"<code>{idx}.</code> {badge} <b>{title}</b> (<code>{cid}</code>)")
                kb_rows.append([
                    InlineKeyboardButton(f"{badge} {g.get('title', 'Group')[:20]} ({cid})", callback_data=f"adm_panel#gview#{cid}")
                ])

        nav = []
        if page > 1:
            nav.append(InlineKeyboardButton("◀ 𝐩𝐫𝐞𝐯", callback_data=f"adm_panel#groups_page#{page - 1}"))
        nav.append(InlineKeyboardButton(f" {page}/{total_pages}", callback_data=f"adm_panel#groups_page#{page}"))
        if page < total_pages:
            nav.append(InlineKeyboardButton("𝐧𝐞x𝐭 ▶", callback_data=f"adm_panel#groups_page#{page + 1}"))
        kb_rows.append(nav)
        kb_rows.append([
            InlineKeyboardButton(" 𝐞x𝐩𝐨𝐫𝐭 𝐜𝐡𝐚𝐭s", callback_data="adm_panel#export_chats"),
            InlineKeyboardButton(" 𝐜𝐡𝐚𝐧𝐧𝐞𝐥s 𝐢𝐧s𝐩𝐞𝐜𝐭𝐨𝐫", callback_data="adm_panel#channels_page#1"),
        ])
        kb_rows.append([
            InlineKeyboardButton(" 𝐛𝐚𝐜𝐤 𝐭𝐨 𝐚𝐝𝐦𝐢𝐧 𝐩𝐚𝐧𝐞𝐥", callback_data="adm_panel#home"),
            InlineKeyboardButton(" 𝐡𝐨𝐦𝐞", callback_data="nav_home"),
        ])
        await safe_edit_message(query.message, "\n".join(lines), reply_markup=InlineKeyboardMarkup(kb_rows), parse_mode=enums.ParseMode.HTML)

    elif action == "gview" and len(parts) > 1:
        cid = int(parts[1])
        await query.answer(f" 𝐢𝐧s𝐩𝐞𝐜𝐭𝐢𝐧𝐠 {cid}")
        cfg = await db.get_helpdesk_config(cid)
        st_doc = await db.get_chat(cid)
        is_dis = bool(st_doc and st_doc.get("is_disabled"))
        locks = [k for k, v in (cfg.get("locks") or {}).items() if v]
        title = str(cid)
        members_cnt = 0
        try:
            cobj = await client.get_chat(cid)
            title = cobj.title or str(cid)
            members_cnt = await client.get_chat_members_count(cid)
        except Exception:
            pass
        text = (
            f" <b>{to_smallcaps('remote group inspector')}</b> \n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"•  <b>{to_smallcaps('title')}:</b> <b>{html.escape(title)}</b>\n"
            f"• 🆔 <b>{to_smallcaps('chat id')}:</b> <code>{cid}</code> │  <b>{to_smallcaps('members')}:</b> <code>{members_cnt}</code>\n"
            f"•  <b>{to_smallcaps('bot status')}:</b> <code>{' 𝐝𝐢s𝐚𝐛𝐥𝐞𝐝' if is_dis else ' 𝐚𝐜𝐭𝐢𝐯𝐞'}</code>\n"
            f"•  <b>{to_smallcaps('anti-flood')}:</b> <code>{' 𝐨𝐧' if cfg.get('antiflood_enabled') else ' 𝐨𝐟𝐟'}</code> │  <b>{to_smallcaps('raid')}:</b> <code>{' 𝐨𝐧' if cfg.get('raid_mode') else ' 𝐨𝐟𝐟'}</code>\n"
            f"•  <b>{to_smallcaps('active locks')}:</b> <code>{', '.join(locks) if locks else '𝐧𝐨𝐧𝐞'}</code>"
        )
        kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(" 𝐞𝐝𝐢𝐭 𝐠𝐫𝐨𝐮𝐩 𝐟𝐞𝐚𝐭𝐮𝐫𝐞s", callback_data=f"gfeat|home|{cid}"),
                InlineKeyboardButton(" 𝐚𝐩𝐩𝐥𝐲 𝐩𝐫𝐨 s𝐡𝐢𝐞𝐥𝐝", callback_data=f"autoset|grp_shield|{cid}"),
            ],
            [
                InlineKeyboardButton(" 𝐞𝐧𝐚𝐛𝐥𝐞 𝐠𝐫𝐨𝐮𝐩" if is_dis else " 𝐝𝐢s𝐚𝐛𝐥𝐞 𝐠𝐫𝐨𝐮𝐩", callback_data=f"adm_panel#gtoggle#{cid}"),
                InlineKeyboardButton(" 𝐠𝐞𝐭 𝐢𝐧𝐯𝐢𝐭𝐞 𝐥𝐢𝐧𝐤", callback_data=f"adm_panel#ginvite#{cid}"),
            ],
            [
                InlineKeyboardButton(" 𝐥𝐞𝐚𝐯𝐞 𝐠𝐫𝐨𝐮𝐩", callback_data=f"adm_panel#gleave#{cid}"),
            ],
            [
                InlineKeyboardButton(" 𝐛𝐚𝐜𝐤 𝐭𝐨 𝐠𝐫𝐨𝐮𝐩s", callback_data="adm_panel#groups_page#1"),
                InlineKeyboardButton(" 𝐚𝐝𝐦𝐢𝐧 𝐩𝐚𝐧𝐞𝐥", callback_data="adm_panel#home"),
                InlineKeyboardButton(" 𝐡𝐨𝐦𝐞", callback_data="nav_home"),
            ],
        ])
        await safe_edit_message(query.message, text, reply_markup=kb, parse_mode=enums.ParseMode.HTML)

    elif action == "gtoggle" and len(parts) > 1:
        cid = int(parts[1])
        st_doc = await db.get_chat(cid)
        is_dis = bool(st_doc and st_doc.get("is_disabled"))
        if is_dis:
            await db.re_enable_chat(cid)
            if cid in temp.BANNED_CHATS:
                temp.BANNED_CHATS.remove(cid)
            await query.answer(" 𝐠𝐫𝐨𝐮𝐩 𝐞𝐧𝐚𝐛𝐥𝐞𝐝!", show_alert=True)
        else:
            await db.disable_chat(cid, "Disabled via Admin Panel")
            if cid not in temp.BANNED_CHATS:
                temp.BANNED_CHATS.append(cid)
            await query.answer(" 𝐠𝐫𝐨𝐮𝐩 𝐝𝐢s𝐚𝐛𝐥𝐞𝐝!", show_alert=True)
        query.data = f"adm_panel#gview#{cid}"
        return await admin_panel_callback(client, query)

    elif action == "ginvite" and len(parts) > 1:
        cid = int(parts[1])
        try:
            lnk = await client.export_chat_invite_link(cid)
            await query.answer(" 𝐢𝐧𝐯𝐢𝐭𝐞 𝐥𝐢𝐧𝐤 𝐠𝐞𝐧𝐞𝐫𝐚𝐭𝐞𝐝!")
            await query.message.reply_text(f" <b>{to_smallcaps('invite link for')} <code>{cid}</code>:</b>\n<code>{lnk}</code>", parse_mode=enums.ParseMode.HTML)
        except Exception as e:
            await query.answer(f" {e}", show_alert=True)

    elif action == "gleave" and len(parts) > 1:
        cid = int(parts[1])
        try:
            await client.leave_chat(cid)
            await query.answer(" 𝐥𝐞𝐟𝐭 𝐠𝐫𝐨𝐮𝐩!", show_alert=True)
        except Exception as e:
            await query.answer(f" {e}", show_alert=True)
        query.data = "adm_panel#groups_page#1"
        return await admin_panel_callback(client, query)

    elif action == "channels_page":
        page = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 1
        await query.answer(" 𝐥𝐨𝐚𝐝𝐢𝐧𝐠 𝐜𝐡𝐚𝐧𝐧𝐞𝐥s...")
        chnls = await db.get_all_channels()
        total_c = len(chnls)
        per_page = 8
        total_pages = max(1, math.ceil(total_c / per_page))
        page = max(1, min(page, total_pages))
        slice_c = chnls[(page - 1) * per_page : page * per_page]

        lines = [
            f" <b>{to_smallcaps('remote channels browser & inspector')}</b> ",
            "━━━━━━━━━━━━━━━━━━━━━━",
            f"•  <b>{to_smallcaps('total channels')}:</b> <code>{total_c}</code> │  <b>{to_smallcaps('page')}:</b> <code>{page}/{total_pages}</code>\n",
        ]
        kb_rows = []
        if not slice_c:
            lines.append(f"<i>{to_smallcaps('no channels connected yet. use /connect <channel_id>.')}</i>")
        else:
            for idx, ch in enumerate(slice_c, start=(page - 1) * per_page + 1):
                cid = ch.get("chat_id")
                title = html.escape(str(ch.get("title", "Channel"))[:24])
                st = "" if ch.get("auto_stream_enabled") else ""
                lines.append(f"<code>{idx}.</code> {st} <b>{title}</b> (<code>{cid}</code>)")
                kb_rows.append([
                    InlineKeyboardButton(f"{st} {ch.get('title', 'Channel')[:20]} ({cid})", callback_data=f"adm_panel#cview#{cid}")
                ])

        nav = []
        if page > 1:
            nav.append(InlineKeyboardButton("◀ 𝐩𝐫𝐞𝐯", callback_data=f"adm_panel#channels_page#{page - 1}"))
        nav.append(InlineKeyboardButton(f" {page}/{total_pages}", callback_data=f"adm_panel#channels_page#{page}"))
        if page < total_pages:
            nav.append(InlineKeyboardButton("𝐧𝐞x𝐭 ▶", callback_data=f"adm_panel#channels_page#{page + 1}"))
        kb_rows.append(nav)
        kb_rows.append([
            InlineKeyboardButton(" 𝐠𝐫𝐨𝐮𝐩s 𝐢𝐧s𝐩𝐞𝐜𝐭𝐨𝐫", callback_data="adm_panel#groups_page#1"),
            InlineKeyboardButton(" 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐡𝐞𝐥𝐩𝐞𝐫", callback_data="chdesk|home"),
        ])
        kb_rows.append([
            InlineKeyboardButton(" 𝐛𝐚𝐜𝐤 𝐭𝐨 𝐚𝐝𝐦𝐢𝐧 𝐩𝐚𝐧𝐞𝐥", callback_data="adm_panel#home"),
            InlineKeyboardButton(" 𝐡𝐨𝐦𝐞", callback_data="nav_home"),
        ])
        await safe_edit_message(query.message, "\n".join(lines), reply_markup=InlineKeyboardMarkup(kb_rows), parse_mode=enums.ParseMode.HTML)

    elif action == "cview" and len(parts) > 1:
        cid = int(parts[1])
        await query.answer(f" 𝐢𝐧s𝐩𝐞𝐜𝐭𝐢𝐧𝐠 {cid}")
        cfg = await db.get_channel_config(cid)
        title = cfg.get("title") or str(cid)
        text = (
            f" <b>{to_smallcaps('remote channel inspector')}</b> \n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"•  <b>{to_smallcaps('title')}:</b> <b>{html.escape(str(title))}</b>\n"
            f"• 🆔 <b>{to_smallcaps('channel id')}:</b> <code>{cid}</code>\n"
            f"•  <b>{to_smallcaps('auto-tag')}:</b> <code>{' 𝐨𝐧' if cfg.get('auto_tag_enabled') else ' 𝐨𝐟𝐟'}</code>\n"
            f"•  <b>{to_smallcaps('auto-caption')}:</b> <code>{' 𝐨𝐧' if cfg.get('auto_caption_enabled', True) else ' 𝐨𝐟𝐟'}</code>\n"
            f"•  <b>{to_smallcaps('auto-stream (4 players)')}:</b> <code>{' 𝐨𝐧' if cfg.get('auto_stream_enabled') else ' 𝐨𝐟𝐟'}</code>"
        )
        kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(" 𝐞𝐝𝐢𝐭 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐟𝐞𝐚𝐭𝐮𝐫𝐞s", callback_data=f"cfeat|home|{cid}"),
                InlineKeyboardButton(" 𝐚𝐩𝐩𝐥𝐲 𝐩𝐫𝐨 𝐩𝐫𝐞s𝐞𝐭", callback_data=f"cfeat|apply_wm|{cid}"),
            ],
            [
                InlineKeyboardButton(" s𝐞𝐭 𝐚s 𝐦𝐲 𝐚𝐜𝐭𝐢𝐯𝐞 𝐜𝐡𝐚𝐧𝐧𝐞𝐥", callback_data=f"adm_panel#cconnect#{cid}"),
            ],
            [
                InlineKeyboardButton(" 𝐛𝐚𝐜𝐤 𝐭𝐨 𝐜𝐡𝐚𝐧𝐧𝐞𝐥s", callback_data="adm_panel#channels_page#1"),
                InlineKeyboardButton(" 𝐚𝐝𝐦𝐢𝐧 𝐩𝐚𝐧𝐞𝐥", callback_data="adm_panel#home"),
                InlineKeyboardButton(" 𝐡𝐨𝐦𝐞", callback_data="nav_home"),
            ],
        ])
        await safe_edit_message(query.message, text, reply_markup=kb, parse_mode=enums.ParseMode.HTML)

    elif action == "cconnect" and len(parts) > 1:
        cid = int(parts[1])
        cfg = await db.get_channel_config(cid)
        await db.connect_user_channel(query.from_user.id, cid, title=cfg.get("title", "Channel"))
        await query.answer(f" 𝐜𝐨𝐧𝐧𝐞𝐜𝐭𝐞𝐝 𝐭𝐨 {cid}!", show_alert=True)

    elif action == "security_hub":
        await query.answer(" 𝐠𝐥𝐨𝐛𝐚𝐥 s𝐞𝐜𝐮𝐫𝐢𝐭𝐲 𝐡𝐮𝐛")
        b_u, b_c = await db.get_banned()
        temp.BANNED_USERS, temp.BANNED_CHATS = b_u, b_c
        raid_groups = sum(1 for c in db._mem_hd_grp.values() if c.get("raid_mode"))
        flood_groups = sum(1 for c in db._mem_hd_grp.values() if c.get("antiflood_enabled"))
        text = (
            f" <b>{to_smallcaps('global security & federation ban center')}</b> \n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"•  <b>{to_smallcaps('globally banned users')}:</b> <code>{len(b_u)}</code>\n"
            f"•  <b>{to_smallcaps('disabled chats')}:</b> <code>{len(b_c)}</code>\n"
            f"•  <b>{to_smallcaps('groups with anti-flood')}:</b> <code>{flood_groups}</code>\n"
            f"•  <b>{to_smallcaps('groups in raid mode')}:</b> <code>{raid_groups}</code>\n\n"
            f" <b>{to_smallcaps('federation commands')}:</b>\n"
            f"• <code>/gban &lt;user_id&gt; [reason]</code> │ <code>/ungban &lt;user_id&gt;</code>\n"
            f"• <code>/gbanlist</code> — {to_smallcaps('view all banned users & chats')}\n"
            f"• <code>/disable &lt;chat_id&gt;</code> │ <code>/enable &lt;chat_id&gt;</code>"
        )
        kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(" 𝐯𝐢𝐞𝐰 𝐛𝐚𝐧 𝐥𝐢s𝐭", callback_data="adm_panel#banned_list"),
                InlineKeyboardButton(" 𝐮𝐧𝐛𝐚𝐧 𝐚𝐥𝐥 𝐮s𝐞𝐫s", callback_data="adm_panel#unban_all"),
            ],
            [
                InlineKeyboardButton(" 𝐠𝐫𝐨𝐮𝐩s 𝐢𝐧s𝐩𝐞𝐜𝐭𝐨𝐫", callback_data="adm_panel#groups_page#1"),
                InlineKeyboardButton(" 𝐮s𝐞𝐫s 𝐡𝐮𝐛", callback_data="adm_panel#users_hub"),
            ],
            [
                InlineKeyboardButton(" 𝐛𝐚𝐜𝐤 𝐭𝐨 𝐚𝐝𝐦𝐢𝐧 𝐩𝐚𝐧𝐞𝐥", callback_data="adm_panel#home"),
                InlineKeyboardButton(" 𝐡𝐨𝐦𝐞", callback_data="nav_home"),
            ],
        ])
        await safe_edit_message(query.message, text, reply_markup=kb, parse_mode=enums.ParseMode.HTML)

    elif action == "unban_all":
        b_u, _ = await db.get_banned()
        for uid_b in b_u:
            await db.remove_ban(uid_b)
        temp.BANNED_USERS = []
        await query.answer(f" 𝐮𝐧𝐛𝐚𝐧𝐧𝐞𝐝 {len(b_u)} 𝐮s𝐞𝐫s!", show_alert=True)
        query.data = "adm_panel#security_hub"
        return await admin_panel_callback(client, query)

    elif action == "engine_hub":
        await query.answer(" 𝐞𝐧𝐠𝐢𝐧𝐞 & 𝐯𝐚𝐫s 𝐭𝐮𝐧𝐞𝐫")
        max_tx = getattr(Config, "MAX_CONCURRENT_TRANSMISSIONS", 16)
        cttl = getattr(Config, "CACHE_TTL", 300)
        rvars = temp.BOT_CONFIG.get("runtime_vars", {})
        text = (
            f" <b>{to_smallcaps('live runtime, stream & media engine tuner')}</b> \n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"•  <b>{to_smallcaps('http byte-range chunk')}:</b> <code>1 MiB (4-Chunk Prefetch)</code>\n"
            f"•  <b>{to_smallcaps('max concurrent transmissions')}:</b> <code>{max_tx}</code>\n"
            f"• ⏱ <b>{to_smallcaps('l1+l2 cache ttl')}:</b> <code>{cttl}s</code>\n"
            f"•  <b>{to_smallcaps('global watermark')}:</b> <code>{html.escape(str(Config.WATERMARK))}</code>\n"
            f"•  <b>{to_smallcaps('runtime overrides')}:</b> <code>{len(rvars)}</code>\n\n"
            f" <b>{to_smallcaps('live var commands')}:</b>\n"
            f"• <code>/setvar KEY VALUE</code> │ <code>/getvar KEY</code> │ <code>/delvar KEY</code>"
        )
        kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(f" 𝐦𝐚x 𝐭x: {max_tx} (𝐜𝐲𝐜𝐥𝐞)", callback_data="adm_panel#cycle_tx"),
                InlineKeyboardButton(f"⏱ 𝐜𝐚𝐜𝐡𝐞 𝐭𝐭𝐥: {cttl}s (𝐜𝐲𝐜𝐥𝐞)", callback_data="adm_panel#cycle_ttl"),
            ],
            [
                InlineKeyboardButton(" 𝐠𝐥𝐨𝐛𝐚𝐥 𝐭𝐨𝐠𝐠𝐥𝐞s", callback_data="adm_panel#global_cfg"),
                InlineKeyboardButton(" 𝐝𝐞𝐯 𝐜𝐨𝐧s𝐨𝐥𝐞", callback_data="adm_panel#dev_open"),
            ],
            [
                InlineKeyboardButton(" 𝐛𝐚𝐜𝐤 𝐭𝐨 𝐚𝐝𝐦𝐢𝐧 𝐩𝐚𝐧𝐞𝐥", callback_data="adm_panel#home"),
                InlineKeyboardButton(" 𝐡𝐨𝐦𝐞", callback_data="nav_home"),
            ],
        ])
        await safe_edit_message(query.message, text, reply_markup=kb, parse_mode=enums.ParseMode.HTML)

    elif action == "cycle_tx":
        seq = [8, 16, 24, 32]
        curr = getattr(Config, "MAX_CONCURRENT_TRANSMISSIONS", 16)
        nxt = seq[(seq.index(curr) + 1) % len(seq)] if curr in seq else 16
        Config.MAX_CONCURRENT_TRANSMISSIONS = nxt
        await query.answer(f" 𝐦𝐚x 𝐭𝐫𝐚𝐧s𝐦𝐢ss𝐢𝐨𝐧s: {nxt}")
        query.data = "adm_panel#engine_hub"
        return await admin_panel_callback(client, query)

    elif action == "cycle_ttl":
        seq = [60, 180, 300, 600, 1800]
        curr = getattr(Config, "CACHE_TTL", 300)
        nxt = seq[(seq.index(curr) + 1) % len(seq)] if curr in seq else 300
        Config.CACHE_TTL = nxt
        await query.answer(f"⏱ 𝐜𝐚𝐜𝐡𝐞 𝐭𝐭𝐥: {nxt}s")
        query.data = "adm_panel#engine_hub"
        return await admin_panel_callback(client, query)

    elif action == "dev_open":
        await query.answer(" 𝐝𝐞𝐯 𝐜𝐨𝐧s𝐨𝐥𝐞")
        return await render_dev_console(query.message, is_edit=True)

    elif action == "tasks_hub":
        await query.answer(" 𝐚𝐜𝐭𝐢𝐯𝐞 𝐭𝐚s𝐤s 𝐡𝐮𝐛")
        from plugins.core_utils import task_manager
        all_t = list(asyncio.all_tasks())
        media_cnt = len(task_manager._tasks)
        media_users = len({t.user_id for t in task_manager._tasks.values()})
        text = (
            f" <b>{to_smallcaps('active tasks, workers & queue manager')}</b> \n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"•  <b>{to_smallcaps('total asyncio tasks')}:</b> <code>{len(all_t)}</code>\n"
            f"•  <b>{to_smallcaps('active media jobs')}:</b> <code>{media_cnt}</code> ({media_users} 𝐮s𝐞𝐫s)\n"
            f"•  <b>{to_smallcaps('tracked background workers')}:</b> <code>{len(temp.ACTIVE_TASKS)}</code>\n"
            f"•  <b>{to_smallcaps('gc tracked objects')}:</b> <code>{len(gc.get_objects()):,}</code>"
        )
        kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(" s𝐭𝐨𝐩 𝐚𝐥𝐥 𝐦𝐞𝐝𝐢𝐚 𝐣𝐨𝐛s", callback_data="adm_panel#stop_media_tasks"),
                InlineKeyboardButton(" 𝐟𝐨𝐫𝐜𝐞 𝐠𝐜 𝐜𝐥𝐞𝐚𝐧𝐮𝐩", callback_data="adm_panel#force_gc"),
            ],
            [
                InlineKeyboardButton(" 𝐫𝐞𝐟𝐫𝐞s𝐡", callback_data="adm_panel#tasks_hub"),
                InlineKeyboardButton(" 𝐮𝐩𝐭𝐢𝐦𝐞 𝐚𝐝𝐦𝐢𝐧", callback_data="upad_home"),
            ],
            [
                InlineKeyboardButton(" 𝐛𝐚𝐜𝐤 𝐭𝐨 𝐚𝐝𝐦𝐢𝐧 𝐩𝐚𝐧𝐞𝐥", callback_data="adm_panel#home"),
                InlineKeyboardButton(" 𝐡𝐨𝐦𝐞", callback_data="nav_home"),
            ],
        ])
        await safe_edit_message(query.message, text, reply_markup=kb, parse_mode=enums.ParseMode.HTML)

    elif action == "stop_media_tasks":
        from plugins.core_utils import task_manager
        stopped = 0
        for tid in list(task_manager._tasks.keys()):
            if await task_manager.cancel_task(tid):
                stopped += 1
        await query.answer(f" s𝐭𝐨𝐩𝐩𝐞𝐝 {stopped} 𝐦𝐞𝐝𝐢𝐚 𝐣𝐨𝐛s!", show_alert=True)
        query.data = "adm_panel#tasks_hub"
        return await admin_panel_callback(client, query)

    elif action == "force_gc":
        freed = gc.collect()
        await query.answer(f" 𝐠𝐜 𝐟𝐫𝐞𝐞𝐝 {freed} 𝐨𝐛𝐣𝐞𝐜𝐭s!", show_alert=True)
        query.data = "adm_panel#tasks_hub"
        return await admin_panel_callback(client, query)

    elif action == "reindex":
        await query.answer(" 𝐞𝐧s𝐮𝐫𝐢𝐧𝐠 𝐢𝐧𝐝𝐞x𝐞s...")
        await db.ensure_indexes()
        await safe_edit_message(
            query.message,
            " <b>𝐦𝐨𝐧𝐠𝐨𝐝𝐛 𝐢𝐧𝐝𝐞x 𝐯𝐞𝐫𝐢𝐟𝐢𝐜𝐚𝐭𝐢𝐨𝐧</b>\n\n"
            " <code>users, groups, channels, autoforwards, helpdesk_groups, helpdesk_warnings, helpdesk_modlogs, group_notes, group_filters, group_blacklist, user_afk</code> 𝐢𝐧𝐝𝐞x𝐞s 𝐞𝐧s𝐮𝐫𝐞𝐝!",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton(" 𝐛𝐚𝐜𝐤 𝐭𝐨 𝐚𝐝𝐦𝐢𝐧 𝐩𝐚𝐧𝐞𝐥", callback_data="adm_panel#home"), InlineKeyboardButton(" 𝐡𝐨𝐦𝐞", callback_data="nav_home")]
            ]),
            parse_mode=enums.ParseMode.HTML,
        )


@Client.on_callback_query(
    filters.regex(r"^admin_(panel_back|stats|clear_cache|clean|restart|close|settings|dbstats|cache_info|logs|broadcast_info)$")
)
async def legacy_admin_callbacks(client: Client, query: CallbackQuery):
    if not query.from_user or not is_admin_sync(query.from_user.id):
        return await query.answer(to_smallcaps("access denied!"), show_alert=True)

    action = query.matches[0].group(1)
    if action == "panel_back":
        await query.answer(" 𝐚𝐝𝐦𝐢𝐧 𝐩𝐚𝐧𝐞𝐥")
        await safe_edit_message(query.message, build_admin_help_text(), reply_markup=build_admin_dashboard_buttons(), parse_mode=enums.ParseMode.HTML)
    elif action == "stats":
        await query.answer(" 𝐫𝐞𝐟𝐫𝐞s𝐡𝐢𝐧𝐠 s𝐭𝐚𝐭s...")
        await safe_edit_message(query.message, await build_stats_formatted_text(), reply_markup=build_admin_dashboard_buttons(), parse_mode=enums.ParseMode.HTML)
    elif action in ("clear_cache", "clean"):
        await cache.clear()
        USER_CACHE.clear()
        await query.answer(to_smallcaps("in-memory cache cleared!"), show_alert=True)
        await safe_edit_message(query.message, build_admin_help_text(), reply_markup=build_admin_dashboard_buttons(), parse_mode=enums.ParseMode.HTML)
    elif action == "cache_info":
        await query.answer(" 𝐜𝐚𝐜𝐡𝐞 𝐭𝐞𝐥𝐞𝐦𝐞𝐭𝐫𝐲")
        await render_cache_card(query.message, is_edit=True)
    elif action == "dbstats":
        await query.answer(" 𝐝𝐛 s𝐭𝐚𝐭𝐮s")
        await safe_edit_message(query.message, await build_dbstatus_text(), reply_markup=build_admin_dashboard_buttons(), parse_mode=enums.ParseMode.HTML)
    elif action == "logs":
        await query.answer(" 𝐥𝐨𝐠s 𝐩𝐫𝐞𝐯𝐢𝐞𝐰")
        preview = html.escape(get_recent_logs_preview(lines_count=28, max_chars=3200))
        await safe_edit_message(query.message, f" <b>𝐫𝐞𝐜𝐞𝐧𝐭 𝐥𝐨𝐠s:</b>\n<pre>{preview}</pre>", reply_markup=build_admin_dashboard_buttons(), parse_mode=enums.ParseMode.HTML)
    elif action in ("settings", "broadcast_info"):
        await query.answer(" 𝐠𝐥𝐨𝐛𝐚𝐥 s𝐞𝐭𝐭𝐢𝐧𝐠s")
        text, buttons = await build_global_config_view()
        await safe_edit_message(query.message, text, reply_markup=buttons, parse_mode=enums.ParseMode.HTML)
    elif action == "close":
        await query.answer(" 𝐜𝐥𝐨s𝐞𝐝")
        try:
            await query.message.delete()
        except Exception:
            pass
    elif action == "restart":
        await query.answer(to_smallcaps("checkpointing tasks & initiating bot restart..."), show_alert=True)
        try:
            from plugins.compressor import checkpoint_active_tasks_before_shutdown
            await checkpoint_active_tasks_before_shutdown("admin_callback_restart")
        except Exception:
            pass
        os.execl(sys.executable, sys.executable, *sys.argv)


@Client.on_callback_query(filters.regex(r"^admin_users_page_(\d+)$"))
async def admin_users_pagination_callback(client: Client, query: CallbackQuery):
    if not query.from_user or not is_admin_sync(query.from_user.id):
        return await query.answer(to_smallcaps("access denied!"), show_alert=True)
    page = int(query.matches[0].group(1))
    await query.answer(f" 𝐮s𝐞𝐫s 𝐩𝐚𝐠𝐞 {page}")
    await render_users_page(query.message, page=page, is_edit=True)


@Client.on_callback_query(filters.regex(r"^admin_toggle_ban_(\d+)$"))
async def admin_toggle_ban_callback(client: Client, query: CallbackQuery):
    if not query.from_user or not is_admin_sync(query.from_user.id):
        return await query.answer(to_smallcaps("access denied!"), show_alert=True)
    target_id = int(query.matches[0].group(1))
    u = await user_repo.get_user(target_id)
    if u and u.get("is_banned"):
        await db.remove_ban(target_id)
        if target_id in temp.BANNED_USERS:
            temp.BANNED_USERS.remove(target_id)
        await query.answer(to_smallcaps("user unbanned!"), show_alert=True)
    else:
        await db.ban_user(target_id, "Banned via Admin Panel")
        if target_id not in temp.BANNED_USERS:
            temp.BANNED_USERS.append(target_id)
        await query.answer(to_smallcaps("user banned!"), show_alert=True)
    await render_userinfo_card(query.message, target_id, is_edit=True)


@Client.on_callback_query(filters.regex(r"^dev_(toggle|close|gc)$"))
async def dev_callbacks(client: Client, query: CallbackQuery):
    if not query.from_user or not is_admin_sync(query.from_user.id):
        return await query.answer(to_smallcaps("access denied!"), show_alert=True)

    action = query.matches[0].group(1)
    if action == "toggle":
        new_devil = not bool(temp.DEVIL_MODE or is_devil_mode_active())
        temp.DEVIL_MODE = new_devil
        set_devil_mode(new_devil)
        await query.answer(to_smallcaps(f"devil mode {'enabled' if new_devil else 'disabled'}!"))
        await render_dev_console(query.message, is_edit=True)
    elif action == "gc":
        collected = gc.collect()
        await query.answer(to_smallcaps(f"gc complete: {collected} objects freed!"), show_alert=True)
        await render_dev_console(query.message, is_edit=True)
    elif action == "close":
        await query.answer(" 𝐜𝐥𝐨s𝐞𝐝")
        try:
            await query.message.delete()
        except Exception:
            pass


async def _render_upannel_home(target_uid: int) -> tuple:
    from plugins.start import build_home_text
    u = await user_repo.get_or_create(target_uid, f"User {target_uid}", None)
    fname = html.escape(str(u.get("first_name") or f"User {target_uid}"))
    mention = f"<a href='tg://user?id={target_uid}'>{fname}</a>"
    header = (
        f" <b>{to_smallcaps('user interface panel')}</b> • <code>{target_uid}</code>\n"
        f"{build_home_text(mention)}"
    )
    rows = [
        [
            InlineKeyboardButton(f"⚙️ {to_smallcaps('settings & auto')}", callback_data=f"upannel#{target_uid}#settings"),
            InlineKeyboardButton(f"🔹 {to_smallcaps('files vault')}", callback_data=f"upannel#{target_uid}#vault"),
        ],
        [
            InlineKeyboardButton(f"📋 {to_smallcaps('user tasks')}", callback_data=f"upannel#{target_uid}#tasks"),
            InlineKeyboardButton(f"❓ {to_smallcaps('help & media tools')}", callback_data=f"upannel#{target_uid}#help"),
        ],
        [
            InlineKeyboardButton(f"🔄 {to_smallcaps('refresh view')}", callback_data=f"upannel#{target_uid}#home"),
            InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data=f"upannel#{target_uid}#close"),
        ],
    ]
    return header, InlineKeyboardMarkup(rows)


async def _render_upannel_settings(target_uid: int) -> tuple:
    u = await user_repo.get_or_create(target_uid, f"User {target_uid}", None)
    fname = html.escape(str(u.get("first_name") or f"User {target_uid}"))
    has_thumb = "" if u.get("thumb_id") else " 𝐭𝐡𝐚𝐦_𝐮𝐫𝐥"
    has_caption = "" if (u.get("custom_caption") or u.get("captions_list")) else " 𝐚𝐮𝐭𝐨"
    timer = u.get("auto_delete_time", 0)
    timer_str = f"{timer}s" if timer > 0 else to_smallcaps("disabled")
    prefix_str = html.escape(str(u.get("prefix") or to_smallcaps("none")))
    suffix_str = html.escape(str(u.get("suffix") or to_smallcaps("none")))
    auto_ren = " 𝐨𝐧" if u.get("auto_rename") else " 𝐨𝐟𝐟"
    auto_comp = " 𝐨𝐧" if u.get("auto_compress") else " 𝐨𝐟𝐟"
    auto_str = " 𝐨𝐧" if u.get("auto_stream", False) else " 𝐨𝐟𝐟"
    auto_cap = " 𝐨𝐧" if u.get("auto_caption", True) else " 𝐨𝐟𝐟"
    up_mode = " 𝐯𝐢𝐝𝐞𝐨" if u.get("upload_mode", "video") == "video" else " 𝐝𝐨𝐜"

    text = (
        f" <b>{to_smallcaps('user settings & auto dashboard')}</b>  \n\n"
        f" <b>{to_smallcaps('user')}</b> : {fname} (<code>{target_uid}</code>)\n\n"
        f"•  <b>{to_smallcaps('auto caption')}</b> : <code>{auto_cap}</code>\n"
        f"•  <b>{to_smallcaps('auto rename')}</b> : <code>{auto_ren}</code>\n"
        f"•  <b>{to_smallcaps('auto stream')}</b> : <code>{auto_str}</code>\n"
        f"•  <b>{to_smallcaps('auto compress')}</b> : <code>{auto_comp}</code>\n"
        f"•  <b>{to_smallcaps('upload mode')}</b> : <code>{up_mode}</code>\n"
        f"•  <b>{to_smallcaps('custom thumbnail')}</b> : <code>{has_thumb}</code>\n"
        f"•  <b>{to_smallcaps('caption template')}</b> : <code>{has_caption}</code>\n"
        f"•  <b>{to_smallcaps('prefix / suffix')}</b> : <code>{prefix_str}</code> / <code>{suffix_str}</code>\n"
        f"• ⏱ <b>{to_smallcaps('auto-delete timer')}</b> : <code>{timer_str}</code>"
        f"{format_watermark_html()}"
    )
    rows = [
        [
            InlineKeyboardButton(f"📝 {to_smallcaps('auto caption')}: {auto_cap}", callback_data=f"upannel#{target_uid}#toggle_autocap"),
            InlineKeyboardButton(f"✏️ {to_smallcaps('auto rename')}: {auto_ren}", callback_data=f"upannel#{target_uid}#toggle_autoren"),
        ],
        [
            InlineKeyboardButton(f"🎬 {to_smallcaps('auto stream')}: {auto_str}", callback_data=f"upannel#{target_uid}#toggle_autostream"),
            InlineKeyboardButton(f"🗜️ {to_smallcaps('auto compress')}: {auto_comp}", callback_data=f"upannel#{target_uid}#toggle_autocomp"),
        ],
        [
            InlineKeyboardButton(f"🎛️ {to_smallcaps('mode')}: {up_mode}", callback_data=f"upannel#{target_uid}#toggle_upmode"),
            InlineKeyboardButton(f"🔄 {to_smallcaps('reset user')}", callback_data=f"upannel#{target_uid}#reset_user"),
        ],
        [
            InlineKeyboardButton(f"🏠 {to_smallcaps('user home')}", callback_data=f"upannel#{target_uid}#home"),
            InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data=f"upannel#{target_uid}#close"),
        ],
    ]
    return text, InlineKeyboardMarkup(rows)


@Client.on_message(filters.command(["upannel", "upanel"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def upannel_command(client: Client, message: Message):
    uid = message.from_user.id if message.from_user else 0
    if not is_admin_sync(uid):
        return await safe_reply_text(
            message,
            f" <b>{to_smallcaps('this command is restricted to bot admins only.')}</b>",
            parse_mode=enums.ParseMode.HTML,
        )
    target_uid = 0
    if len(message.command) >= 2:
        raw_arg = message.command[1].strip()
        if raw_arg.lstrip("-").isdigit():
            target_uid = int(raw_arg)
    elif message.reply_to_message and message.reply_to_message.from_user:
        target_uid = message.reply_to_message.from_user.id

    if target_uid <= 0:
        return await safe_reply_text(
            message,
            f"ℹ <b>{to_smallcaps('usage')}</b> : <code>/upannel &lt;user_id&gt;</code> {to_smallcaps('or reply to a user message.')}",
            parse_mode=enums.ParseMode.HTML,
        )

    from plugins.core_utils import log_action
    log_action("upannel_open", user_id=uid, chat_id=message.chat.id if message.chat else 0, detail=f"target_uid={target_uid}")
    text, markup = await _render_upannel_home(target_uid)
    await safe_reply_text(
        message,
        text,
        reply_markup=markup,
        parse_mode=enums.ParseMode.HTML,
        disable_web_page_preview=True,
    )


@Client.on_callback_query(filters.regex(r"^upannel#(\d+)#([a-z0-9_]+)$"))
async def upannel_callback_handler(client: Client, query: CallbackQuery):
    uid = query.from_user.id if query.from_user else 0
    if not is_admin_sync(uid):
        return await query.answer(" 𝐛𝐨𝐭 𝐚𝐝𝐦𝐢𝐧s 𝐨𝐧𝐥𝐲", show_alert=True)

    target_uid = int(query.matches[0].group(1))
    act = query.matches[0].group(2)
    from plugins.core_utils import log_action
    log_action("upannel_callback", user_id=uid, detail=f"target_uid={target_uid} act={act}")

    if act == "close":
        await query.answer(" 𝐜𝐥𝐨s𝐞𝐝")
        try:
            await query.message.delete()
        except Exception:
            pass
        return

    if act == "home":
        await query.answer(" 𝐮s𝐞𝐫 𝐡𝐨𝐦𝐞")
        text, markup = await _render_upannel_home(target_uid)
        return await safe_edit_message(query.message, text, reply_markup=markup, parse_mode=enums.ParseMode.HTML)

    if act == "settings":
        await query.answer(" 𝐮s𝐞𝐫 s𝐞𝐭𝐭𝐢𝐧𝐠s")
        text, markup = await _render_upannel_settings(target_uid)
        return await safe_edit_message(query.message, text, reply_markup=markup, parse_mode=enums.ParseMode.HTML)

    if act.startswith("toggle_"):
        u = await user_repo.get_or_create(target_uid, f"User {target_uid}", None)
        field_map = {
            "toggle_autocap": ("auto_caption", not bool(u.get("auto_caption", True))),
            "toggle_autoren": ("auto_rename", not bool(u.get("auto_rename", False))),
            "toggle_autostream": ("auto_stream", not bool(u.get("auto_stream", False))),
            "toggle_autocomp": ("auto_compress", not bool(u.get("auto_compress", False))),
            "toggle_upmode": ("upload_mode", "document" if u.get("upload_mode", "video") == "video" else "video"),
        }
        if act in field_map:
            k, v = field_map[act]
            await user_repo.update_user(target_uid, {k: v})
            await query.answer(f" {to_smallcaps(k)} 𝐮𝐩𝐝𝐚𝐭𝐞𝐝")
        text, markup = await _render_upannel_settings(target_uid)
        return await safe_edit_message(query.message, text, reply_markup=markup, parse_mode=enums.ParseMode.HTML)

    if act == "reset_user":
        await user_repo.update_user(target_uid, {
            "auto_caption": True,
            "auto_rename": False,
            "auto_stream": False,
            "auto_compress": False,
            "upload_mode": "video",
            "prefix": "",
            "suffix": "",
            "auto_delete_time": 0,
        })
        await query.answer(" 𝐮s𝐞𝐫 s𝐞𝐭𝐭𝐢𝐧𝐠s 𝐫𝐞s𝐞𝐭")
        text, markup = await _render_upannel_settings(target_uid)
        return await safe_edit_message(query.message, text, reply_markup=markup, parse_mode=enums.ParseMode.HTML)

    if act == "vault":
        await query.answer(" 𝐮s𝐞𝐫 𝐟𝐢𝐥𝐞s")
        files = await file_repo.get_user_files(target_uid, limit=12)
        lines = [f" <b>{to_smallcaps('user files vault')}</b> • <code>{target_uid}</code>\n"]
        if not files:
            lines.append(f"• <i>{to_smallcaps('no saved files yet.')}</i>")
        else:
            for idx, fdoc in enumerate(files, 1):
                fn = html.escape(str(fdoc.get("file_name") or "file"))[:45]
                fid = html.escape(str(fdoc.get("file_id") or ""))
                lines.append(f"{idx}. <code>{fn}</code> (<code>{fid}</code>)")
        markup = InlineKeyboardMarkup([[
            InlineKeyboardButton(f"🏠 {to_smallcaps('user home')}", callback_data=f"upannel#{target_uid}#home"),
            InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data=f"upannel#{target_uid}#close"),
        ]])
        return await safe_edit_message(query.message, "\n".join(lines), reply_markup=markup, parse_mode=enums.ParseMode.HTML)

    if act == "tasks":
        await query.answer(" 𝐮s𝐞𝐫 𝐭𝐚s𝐤s")
        from plugins.core_db import task_repo
        all_t = await task_repo.get_all_tasks(limit=200)
        utasks = [t for t in all_t if int(t.get("user_id", 0) or 0) == target_uid][:12]
        lines = [f" <b>{to_smallcaps('user media tasks')}</b> • <code>{target_uid}</code>\n"]
        if not utasks:
            lines.append(f"• <i>{to_smallcaps('no active or recorded tasks.')}</i>")
        else:
            for idx, td in enumerate(utasks, 1):
                fn = html.escape(str(td.get("file_name") or "task"))[:36]
                st = html.escape(str(td.get("status") or "unknown"))
                stg = html.escape(str(td.get("stage") or "unknown"))
                lines.append(f"{idx}. <code>{fn}</code> — <b>{st}</b> ({stg})")
        markup = InlineKeyboardMarkup([[
            InlineKeyboardButton(f"🏠 {to_smallcaps('user home')}", callback_data=f"upannel#{target_uid}#home"),
            InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data=f"upannel#{target_uid}#close"),
        ]])
        return await safe_edit_message(query.message, "\n".join(lines), reply_markup=markup, parse_mode=enums.ParseMode.HTML)

    if act == "help":
        await query.answer(" 𝐮s𝐞𝐫 𝐡𝐞𝐥𝐩")
        help_text = (
            f" <b>{to_smallcaps('user help center')}</b>  • <code>{target_uid}</code>\n\n"
            f"•  <code>/rename</code> — {to_smallcaps('fast media renamer')}\n"
            f"•  <code>/compress</code> — {to_smallcaps('ultra-fast video/audio/zip compressor')}\n"
            f"•  <code>/stream</code> — {to_smallcaps('http 206 player & direct download')}\n"
            f"•  <code>/taskreport</code> — {to_smallcaps('stage-aware task recovery')}\n"
            f"•  <code>/settings</code> — {to_smallcaps('auto-caption, auto-rename & upload mode')}"
            f"{format_watermark_html()}"
        )
        markup = InlineKeyboardMarkup([[
            InlineKeyboardButton(f"🏠 {to_smallcaps('user home')}", callback_data=f"upannel#{target_uid}#home"),
            InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data=f"upannel#{target_uid}#close"),
        ]])
        return await safe_edit_message(query.message, help_text, reply_markup=markup, parse_mode=enums.ParseMode.HTML)
