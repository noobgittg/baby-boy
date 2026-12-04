import html
import logging
from typing import Tuple

from pyrogram import Client, enums, filters
from pyrogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from config import Config
from database.users_chats_db import db
from info import COMMAND_PREFIXES
from plugins.core_db import user_repo, chat_repo
from plugins.core_utils import to_smallcaps
from utils import format_watermark_html, is_chat_or_global_admin, safe_edit_message

logger = logging.getLogger("MMWAutoSet")

AS_SEP = "|"


async def build_autoset_view(
    client: Client,
    user_id: int,
    chat_id: int,
    chat_type: enums.ChatType,
    chat_title: str = "",
) -> Tuple[str, InlineKeyboardMarkup]:
    if chat_type in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP):
        cfg = await db.get_helpdesk_config(chat_id)
        af = " 𝐨𝐧" if cfg.get("antiflood_enabled") else " 𝐨𝐟𝐟"
        asp = " 𝐨𝐧" if cfg.get("antispam_enabled") else " 𝐨𝐟𝐟"
        wel = " 𝐨𝐧" if cfg.get("welcome_enabled") else " 𝐨𝐟𝐟"
        cls = " 𝐨𝐧" if cfg.get("clean_service") else " 𝐨𝐟𝐟"
        nm = " 𝐨𝐧" if cfg.get("nightmode_enabled") else " 𝐨𝐟𝐟"
        text = (
            f" <b>{to_smallcaps('one-click group auto-set wizard')}</b>  \n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"•  <b>{to_smallcaps('group')}:</b> {html.escape(chat_title or str(chat_id))} (<code>{chat_id}</code>)\n"
            f"•  <b>{to_smallcaps('anti-flood')}:</b> <code>{af}</code>\n"
            f"•  <b>{to_smallcaps('anti-spam')}:</b> <code>{asp}</code>\n"
            f"•  <b>{to_smallcaps('welcome msg')}:</b> <code>{wel}</code>\n"
            f"•  <b>{to_smallcaps('clean service')}:</b> <code>{cls}</code>\n"
            f"•  <b>{to_smallcaps('night mode')}:</b> <code>{nm}</code>\n\n"
            f" <b>{to_smallcaps('apply a 1-click group preset below')}:</b>"
            f"{format_watermark_html()}"
        )
        buttons = [
            [
                InlineKeyboardButton(f"⚡ {to_smallcaps('apply pro security shield')}", callback_data=f"autoset{AS_SEP}grp_shield{AS_SEP}{chat_id}"),
            ],
            [
                InlineKeyboardButton(f"🧹 {to_smallcaps('apply clean & welcome preset')}", callback_data=f"autoset{AS_SEP}grp_clean{AS_SEP}{chat_id}"),
                InlineKeyboardButton(f"🔀 {to_smallcaps('toggle night mode')}", callback_data=f"autoset{AS_SEP}grp_night{AS_SEP}{chat_id}"),
            ],
            [
                InlineKeyboardButton(f"❓ {to_smallcaps('open group helpdesk')}", callback_data="hdesk|settings"),
                InlineKeyboardButton(f"🔄 {to_smallcaps('reset defaults')}", callback_data=f"autoset{AS_SEP}grp_reset{AS_SEP}{chat_id}"),
            ],
            [
                InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home"),
                InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data="close_data"),
            ],
        ]
        return text, InlineKeyboardMarkup(buttons)

    conn_cid = await db.get_user_connected_channel(user_id)
    u = await user_repo.get_or_create(user_id, "User")
    auto_cap = " 𝐨𝐧" if u.get("auto_caption", True) else " 𝐨𝐟𝐟"
    auto_ren = " 𝐨𝐧" if u.get("auto_rename", False) else " 𝐨𝐟𝐟"
    auto_str = " 𝐨𝐧" if u.get("auto_stream", False) else " 𝐨𝐟𝐟"
    auto_cmp = " 𝐨𝐧" if u.get("auto_compress", False) else " 𝐨𝐟𝐟"

    chnl_line = f"<code>{conn_cid}</code>" if conn_cid else f"<i>{to_smallcaps('none')} (<code>/connect &lt;id&gt;</code>)</i>"
    text = (
        f" <b>{to_smallcaps('all-in-one auto-set master wizard')}</b>  \n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f" <b>{to_smallcaps('user auto profile')}:</b>\n"
        f"•  <b>{to_smallcaps('auto caption')}:</b> <code>{auto_cap}</code>\n"
        f"•  <b>{to_smallcaps('auto rename')}:</b> <code>{auto_ren}</code>\n"
        f"•  <b>{to_smallcaps('auto stream & 4 players')}:</b> <code>{auto_str}</code>\n"
        f"•  <b>{to_smallcaps('auto compress')}:</b> <code>{auto_cmp}</code>\n"
        f"•  <b>{to_smallcaps('connected channel')}:</b> {chnl_line}\n\n"
        f" <b>{to_smallcaps('tap any 1-click preset or toggle below')}:</b>"
        f"{format_watermark_html()}"
    )

    buttons = [
        [
            InlineKeyboardButton(f"⚡ {to_smallcaps('1-click enable all auto features')}", callback_data=f"autoset{AS_SEP}user_all_on"),
        ],
        [
            InlineKeyboardButton(f"📝 {to_smallcaps('auto caption')}: {auto_cap}", callback_data=f"autoset{AS_SEP}t_cap"),
            InlineKeyboardButton(f"✏️ {to_smallcaps('auto rename')}: {auto_ren}", callback_data=f"autoset{AS_SEP}t_ren"),
        ],
        [
            InlineKeyboardButton(f"🎬 {to_smallcaps('auto stream')}: {auto_str}", callback_data=f"autoset{AS_SEP}t_str"),
            InlineKeyboardButton(f"🗜️ {to_smallcaps('auto compress')}: {auto_cmp}", callback_data=f"autoset{AS_SEP}t_cmp"),
        ],
    ]
    if conn_cid:
        buttons.append([
            InlineKeyboardButton(f"⚡ {to_smallcaps('auto-set connected channel')}", callback_data=f"autoset{AS_SEP}chnl_pro{AS_SEP}{conn_cid}"),
        ])
    buttons.extend([
        [
            InlineKeyboardButton(f"🔁 {to_smallcaps('auto-forward center')}", callback_data="autofwd|home"),
            InlineKeyboardButton(f"❓ {to_smallcaps('channel helper')}", callback_data="chdesk|home"),
        ],
        [
            InlineKeyboardButton(f"⚙️ {to_smallcaps('user settings')}", callback_data="nav_settings"),
            InlineKeyboardButton(f"🔄 {to_smallcaps('reset defaults')}", callback_data=f"autoset{AS_SEP}user_reset"),
        ],
        [
            InlineKeyboardButton(f"🔙 {to_smallcaps('back to home')}", callback_data="nav_home"),
            InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data="close_data"),
        ],
    ])
    return text, InlineKeyboardMarkup(buttons)


@Client.on_message(filters.command(["autoset", "autosetup", "autopro"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def autoset_command_handler(client: Client, message: Message):
    """Launch the One-Click Auto-Set Wizard for User, Group, or Channel."""
    uid = message.from_user.id if message.from_user else 0
    sender_cid = message.sender_chat.id if message.sender_chat else 0

    if message.chat.type in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP, enums.ChatType.CHANNEL):
        authorized = await is_chat_or_global_admin(client, message.chat.id, user_id=uid, sender_chat_id=sender_cid)
        if not authorized:
            return await message.reply_text(
                f" <b>{to_smallcaps('only chat admins/owner or bot admins can run /autoset here!')}</b>",
                parse_mode=enums.ParseMode.HTML,
            )

    logger.info(" /autoset 𝐢𝐧𝐯𝐨𝐤𝐞𝐝 › 𝐮s𝐞𝐫=%s 𝐜𝐡𝐚𝐭=%s 𝐭𝐲𝐩𝐞=%s", uid, message.chat.id, message.chat.type)
    text, markup = await build_autoset_view(client, uid, message.chat.id, message.chat.type, message.chat.title or "")
    await message.reply_text(text, reply_markup=markup, parse_mode=enums.ParseMode.HTML, disable_web_page_preview=True)


@Client.on_callback_query(filters.regex(r"^autoset\|"))
async def autoset_callback_router(client: Client, query: CallbackQuery):
    uid = query.from_user.id if query.from_user else 0
    parts = query.data.split(AS_SEP)
    action = parts[1] if len(parts) > 1 else "home"

    if action == "home":
        await query.answer(" 𝐚𝐮𝐭𝐨-s𝐞𝐭 𝐰𝐢𝐳𝐚𝐫𝐝")
        text, markup = await build_autoset_view(client, uid, query.message.chat.id, query.message.chat.type, query.message.chat.title or "")
        await safe_edit_message(query.message, text, reply_markup=markup, parse_mode=enums.ParseMode.HTML)
        return

    if action.startswith("grp_") and len(parts) > 2:
        cid = int(parts[2])
        if not await is_chat_or_global_admin(client, cid, user_id=uid):
            return await query.answer(" 𝐨𝐧𝐥𝐲 𝐠𝐫𝐨𝐮𝐩 𝐚𝐝𝐦𝐢𝐧s 𝐨𝐫 𝐛𝐨𝐭 𝐚𝐝𝐦𝐢𝐧s!", show_alert=True)

        cfg = await db.get_helpdesk_config(cid)
        if action == "grp_shield":
            await db.update_helpdesk_config(
                cid,
                {
                    "antiflood_enabled": True,
                    "flood_limit": 5,
                    "flood_window": 5,
                    "flood_action": "mute",
                    "antispam_enabled": True,
                    "antidup_enabled": True,
                    "warn_limit": 3,
                    "warn_action": "ban",
                },
            )
            await query.answer(" 𝐩𝐫𝐨 s𝐞𝐜𝐮𝐫𝐢𝐭𝐲 s𝐡𝐢𝐞𝐥𝐝 𝐚𝐩𝐩𝐥𝐢𝐞𝐝!", show_alert=True)
        elif action == "grp_clean":
            await db.update_helpdesk_config(
                cid,
                {
                    "welcome_enabled": True,
                    "clean_service": True,
                    "clean_commands": True,
                },
            )
            await query.answer(" 𝐜𝐥𝐞𝐚𝐧 & 𝐰𝐞𝐥𝐜𝐨𝐦𝐞 𝐩𝐫𝐞s𝐞𝐭 𝐚𝐩𝐩𝐥𝐢𝐞𝐝!", show_alert=True)
        elif action == "grp_night":
            nm = not bool(cfg.get("nightmode_enabled", False))
            await db.update_helpdesk_config(
                cid,
                {
                    "nightmode_enabled": nm,
                    "locks": {"media": nm, "stickers": nm, "gifs": nm, "links": nm},
                },
            )
            await query.answer(f" 𝐧𝐢𝐠𝐡𝐭 𝐦𝐨𝐝𝐞: {'𝐨𝐧' if nm else '𝐨𝐟𝐟'}", show_alert=True)
        elif action == "grp_reset":
            await db.update_helpdesk_config(cid, db.default_helpdesk_group_config(cid))
            await query.answer(" 𝐠𝐫𝐨𝐮𝐩 𝐝𝐞𝐟𝐚𝐮𝐥𝐭s 𝐫𝐞s𝐭𝐨𝐫𝐞𝐝!", show_alert=True)

        text, markup = await build_autoset_view(client, uid, cid, enums.ChatType.SUPERGROUP, query.message.chat.title or "")
        await safe_edit_message(query.message, text, reply_markup=markup, parse_mode=enums.ParseMode.HTML)
        return

    if action == "chnl_pro" and len(parts) > 2:
        cid = int(parts[2])
        if not await is_chat_or_global_admin(client, cid, user_id=uid):
            return await query.answer(" 𝐨𝐧𝐥𝐲 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐚𝐝𝐦𝐢𝐧/𝐨𝐰𝐧𝐞𝐫 𝐨𝐫 𝐛𝐨𝐭 𝐚𝐝𝐦𝐢𝐧s!", show_alert=True)
        await db.update_channel_config(
            cid,
            {
                "auto_tag_enabled": True,
                "auto_caption_enabled": True,
                "auto_stream_enabled": True,
                "footer_text": f" <b>{Config.WATERMARK}</b>",
                "button_text": f" {Config.WATERMARK}",
                "button_url": Config.WATERMARK_URL,
            },
        )
        await chat_repo.update_chat(cid, {"auto_caption": True, "auto_approve_joins": True})
        await query.answer(" 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐚𝐮𝐭𝐨-𝐜𝐚𝐩𝐭𝐢𝐨𝐧 + 𝐚𝐮𝐭𝐨-s𝐭𝐫𝐞𝐚𝐦 + 𝐛𝐫𝐚𝐧𝐝𝐢𝐧𝐠 𝐚𝐜𝐭𝐢𝐯𝐚𝐭𝐞𝐝!", show_alert=True)
        text, markup = await build_autoset_view(client, uid, query.message.chat.id, query.message.chat.type)
        await safe_edit_message(query.message, text, reply_markup=markup, parse_mode=enums.ParseMode.HTML)
        return

    u = await user_repo.get_or_create(uid, query.from_user.first_name if query.from_user else "User")
    if action == "user_all_on":
        prefix = u.get("prefix") or f"[{Config.WATERMARK}]"
        caption = u.get("custom_caption") or " <b>{filename}</b>\n <b>s𝐢𝐳𝐞:</b> <code>{filesize}</code>\n⏱ <b>𝐝𝐮𝐫𝐚𝐭𝐢𝐨𝐧:</b> <code>{duration}</code>"
        await user_repo.update_user(
            uid,
            {
                "auto_caption": True,
                "auto_rename": True,
                "auto_stream": True,
                "prefix": prefix,
                "custom_caption": caption,
            },
        )
        await query.answer(" 𝐚𝐥𝐥 𝐚𝐮𝐭𝐨 𝐟𝐞𝐚𝐭𝐮𝐫𝐞s (𝐜𝐚𝐩𝐭𝐢𝐨𝐧 + 𝐫𝐞𝐧𝐚𝐦𝐞 + s𝐭𝐫𝐞𝐚𝐦) 𝐞𝐧𝐚𝐛𝐥𝐞𝐝!", show_alert=True)
    elif action == "t_cap":
        await user_repo.update_user(uid, {"auto_caption": not bool(u.get("auto_caption", True))})
        await query.answer(" 𝐚𝐮𝐭𝐨 𝐜𝐚𝐩𝐭𝐢𝐨𝐧 𝐭𝐨𝐠𝐠𝐥𝐞𝐝!")
    elif action == "t_ren":
        new_ren = not bool(u.get("auto_rename", False))
        updates = {"auto_rename": new_ren}
        if new_ren and not (u.get("prefix") or u.get("suffix")):
            updates["prefix"] = f"[{Config.WATERMARK}]"
        await user_repo.update_user(uid, updates)
        await query.answer(" 𝐚𝐮𝐭𝐨 𝐫𝐞𝐧𝐚𝐦𝐞 𝐭𝐨𝐠𝐠𝐥𝐞𝐝!")
    elif action == "t_str":
        await user_repo.update_user(uid, {"auto_stream": not bool(u.get("auto_stream", False))})
        await query.answer(" 𝐚𝐮𝐭𝐨 s𝐭𝐫𝐞𝐚𝐦 𝐭𝐨𝐠𝐠𝐥𝐞𝐝!")
    elif action == "t_cmp":
        await user_repo.update_user(uid, {"auto_compress": not bool(u.get("auto_compress", False))})
        await query.answer(" 𝐚𝐮𝐭𝐨 𝐜𝐨𝐦𝐩𝐫𝐞ss 𝐭𝐨𝐠𝐠𝐥𝐞𝐝!")
    elif action == "user_reset":
        await user_repo.update_user(
            uid,
            {
                "auto_caption": True,
                "auto_rename": False,
                "auto_stream": False,
                "auto_compress": False,
                "prefix": "",
                "suffix": "",
                "custom_caption": None,
            },
        )
        await query.answer(" 𝐚𝐮𝐭𝐨 s𝐞𝐭𝐭𝐢𝐧𝐠s 𝐫𝐞s𝐞𝐭 𝐭𝐨 𝐝𝐞𝐟𝐚𝐮𝐥𝐭!", show_alert=True)

    text, markup = await build_autoset_view(client, uid, query.message.chat.id, query.message.chat.type)
    await safe_edit_message(query.message, text, reply_markup=markup, parse_mode=enums.ParseMode.HTML)
