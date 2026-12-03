import logging
from pyrogram import Client, filters, enums
from pyrogram.types import Message, InlineKeyboardButton, InlineKeyboardMarkup
from database.users_chats_db import db
from info import SUPPORT_CHAT
from utils import temp, is_admin_sync

logger = logging.getLogger("GokuBanned")


async def banned_users(_, client, message: Message):
    return bool(
        message.from_user is not None
        and message.from_user.id in temp.BANNED_USERS
        and not is_admin_sync(message.from_user.id)
    )


banned_user = filters.create(banned_users)


async def disabled_chat(_, client, message: Message):
    return bool(
        message.chat is not None
        and message.chat.id in temp.BANNED_CHATS
    )


disabled_group = filters.create(disabled_chat)


async def maintenance_mode_filter(_, client, message: Message):
    if not temp.MAINTENANCE_MODE:
        return False
    uid = message.from_user.id if message.from_user else 0
    return not is_admin_sync(uid)


maintenance_guard = filters.create(maintenance_mode_filter)


@Client.on_message(filters.private & banned_user & filters.incoming, group=-2)
async def ban_reply(bot: Client, message: Message):
    if not message.from_user:
        return
    ban = await db.get_ban_status(message.from_user.id)
    reason = ban.get("ban_reason", "𝐧𝐨 𝐫𝐞𝐚s𝐨𝐧")
    logger.warning(" 𝐛𝐥𝐨𝐜𝐤𝐞𝐝 𝐛𝐚𝐧𝐧𝐞𝐝 𝐮s𝐞𝐫 › 𝐮s𝐞𝐫=%s 𝐫𝐞𝐚s𝐨𝐧=%s", message.from_user.id, reason)
    await message.reply(
        f" <b>s𝐨𝐫𝐫𝐲, 𝐲𝐨𝐮 𝐚𝐫𝐞 𝐛𝐚𝐧𝐧𝐞𝐝 𝐟𝐫𝐨𝐦 𝐮s𝐢𝐧𝐠 𝐦𝐞!</b>\n"
        f" <b>𝐫𝐞𝐚s𝐨𝐧:</b> <code>{reason}</code>\n"
        f"🆘 <b>s𝐮𝐩𝐩𝐨𝐫𝐭:</b> @{SUPPORT_CHAT}",
        parse_mode=enums.ParseMode.HTML,
    )
    message.stop_propagation()


@Client.on_message(filters.private & maintenance_guard & filters.incoming, group=-2)
async def maintenance_reply(bot: Client, message: Message):
    if not message.from_user:
        return
    logger.info(" 𝐦𝐚𝐢𝐧𝐭𝐞𝐧𝐚𝐧𝐜𝐞 𝐦𝐨𝐝𝐞 𝐛𝐥𝐨𝐜𝐤𝐞𝐝 𝐩𝐦 › 𝐮s𝐞𝐫=%s", message.from_user.id)
    await message.reply(
        " <b>𝐛𝐨𝐭 𝐢s 𝐜𝐮𝐫𝐫𝐞𝐧𝐭𝐥𝐲 𝐮𝐧𝐝𝐞𝐫 𝐦𝐚𝐢𝐧𝐭𝐞𝐧𝐚𝐧𝐜𝐞!</b> \n\n"
        "<i>𝐨𝐮𝐫 𝐚𝐝𝐦𝐢𝐧s 𝐚𝐫𝐞 𝐩𝐞𝐫𝐟𝐨𝐫𝐦𝐢𝐧𝐠 s𝐲s𝐭𝐞𝐦 𝐮𝐩𝐠𝐫𝐚𝐝𝐞s. 𝐩𝐥𝐞𝐚s𝐞 𝐭𝐫𝐲 𝐚𝐠𝐚𝐢𝐧 s𝐡𝐨𝐫𝐭𝐥𝐲.</i>",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("🆘 s𝐮𝐩𝐩𝐨𝐫𝐭 𝐜𝐡𝐚𝐭", url=f"https://t.me/{SUPPORT_CHAT}")]
        ]),
        parse_mode=enums.ParseMode.HTML,
    )
    message.stop_propagation()


@Client.on_message(filters.group & disabled_group & filters.incoming, group=-2)
async def grp_bd(bot: Client, message: Message):
    buttons = [[InlineKeyboardButton("🆘 s𝐮𝐩𝐩𝐨𝐫𝐭", url=f"https://t.me/{SUPPORT_CHAT}")]]
    reply_markup = InlineKeyboardMarkup(buttons)
    vazha = await db.get_chat(message.chat.id)
    reason = vazha.get("reason", "𝐧𝐨 𝐫𝐞𝐚s𝐨𝐧") if isinstance(vazha, dict) else "𝐧𝐨 𝐫𝐞𝐚s𝐨𝐧"
    logger.warning(" 𝐝𝐢s𝐚𝐛𝐥𝐞𝐝 𝐠𝐫𝐨𝐮𝐩 𝐭𝐫𝐢𝐠𝐠𝐞𝐫𝐞𝐝 › 𝐜𝐡𝐚𝐭=%s 𝐫𝐞𝐚s𝐨𝐧=%s", message.chat.id, reason)
    k = await message.reply(
        text=(
            f" <b>𝐜𝐡𝐚𝐭 𝐧𝐨𝐭 𝐚𝐥𝐥𝐨𝐰𝐞𝐝</b> \n\n"
            f"𝐦𝐲 𝐚𝐝𝐦𝐢𝐧s 𝐡𝐚𝐯𝐞 𝐫𝐞s𝐭𝐫𝐢𝐜𝐭𝐞𝐝 𝐦𝐞 𝐟𝐫𝐨𝐦 𝐰𝐨𝐫𝐤𝐢𝐧𝐠 𝐡𝐞𝐫𝐞! "
            f"𝐜𝐨𝐧𝐭𝐚𝐜𝐭 s𝐮𝐩𝐩𝐨𝐫𝐭 𝐟𝐨𝐫 𝐦𝐨𝐫𝐞 𝐝𝐞𝐭𝐚𝐢𝐥s.\n"
            f" <b>𝐫𝐞𝐚s𝐨𝐧:</b> <code>{reason}</code>"
        ),
        reply_markup=reply_markup,
        parse_mode=enums.ParseMode.HTML,
    )
    try:
        await k.pin()
    except Exception:
        pass
    try:
        await bot.leave_chat(message.chat.id)
    except Exception:
        pass
    message.stop_propagation()
