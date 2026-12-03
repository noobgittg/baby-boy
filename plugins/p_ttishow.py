import os
import html
import logging
from pyrogram import Client, filters, enums
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message
from pyrogram.errors import ChatAdminRequired, PeerIdInvalid
from pyrogram.errors import MessageTooLong

from info import *
from Script import script
from utils import *
from database.users_chats_db import db

logger = logging.getLogger("MMWChatAdmin")


@Client.on_message(filters.new_chat_members & filters.group, group=1)
async def save_group(bot: Client, message: Message):
    r_j_check = [u.id for u in message.new_chat_members]

    if temp.ME in r_j_check:
        logger.info(" 𝐛𝐨𝐭 𝐚𝐝𝐝𝐞𝐝 𝐭𝐨 𝐠𝐫𝐨𝐮𝐩 › 𝐜𝐡𝐚𝐭=%s (%s)", message.chat.id, message.chat.title)
        if not await db.get_chat(message.chat.id):
            total = 0
            try:
                total = await bot.get_chat_members_count(message.chat.id)
            except Exception:
                pass
            if LOG_CHANNEL and temp.BOT_CONFIG.get("log_new_groups", True):
                try:
                    adder = message.from_user.mention if message.from_user else "𝐮𝐧𝐤𝐧𝐨𝐰𝐧"
                    await bot.send_message(
                        LOG_CHANNEL,
                        script.LOG_TEXT_G.format(message.chat.title, message.chat.id, total, adder),
                    )
                except Exception as e:
                    logger.debug(" 𝐥𝐨𝐠_𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐧𝐞𝐰 𝐠𝐫𝐨𝐮𝐩 𝐰𝐚𝐫𝐧 › %s", e)
            await db.add_chat(message.chat.id, message.chat.title or "Group")

        if message.chat.id in temp.BANNED_CHATS:
            buttons = [[InlineKeyboardButton("🆘 s𝐮𝐩𝐩𝐨𝐫𝐭", url=f"https://t.me/{SUPPORT_CHAT}")]]
            reply_markup = InlineKeyboardMarkup(buttons)

            k = await message.reply(
                text=(
                    "<b> 𝐜𝐡𝐚𝐭 𝐧𝐨𝐭 𝐚𝐥𝐥𝐨𝐰𝐞𝐝\n\n"
                    "𝐭𝐡𝐢s 𝐛𝐨𝐭 𝐢s 𝐫𝐞s𝐭𝐫𝐢𝐜𝐭𝐞𝐝 𝐟𝐫𝐨𝐦 𝐰𝐨𝐫𝐤𝐢𝐧𝐠 𝐡𝐞𝐫𝐞.\n"
                    "𝐜𝐨𝐧𝐭𝐚𝐜𝐭 s𝐮𝐩𝐩𝐨𝐫𝐭 𝐟𝐨𝐫 𝐝𝐞𝐭𝐚𝐢𝐥s.</b>"
                ),
                reply_markup=reply_markup,
                parse_mode=enums.ParseMode.HTML,
            )
            try:
                await k.pin()
            except Exception:
                pass
            await bot.leave_chat(message.chat.id)
            return

        buttons = [
            [
                InlineKeyboardButton(" 𝐠𝐫𝐨𝐮𝐩 𝐡𝐞𝐥𝐩𝐝𝐞s𝐤", callback_data="hdesk|home"),
                InlineKeyboardButton(" 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐡𝐞𝐥𝐩𝐞𝐫", callback_data="chdesk|home"),
            ],
            [
                InlineKeyboardButton(" 1-𝐜𝐥𝐢𝐜𝐤 𝐚𝐮𝐭𝐨-s𝐞𝐭", callback_data="autoset|home"),
                InlineKeyboardButton(" 𝐥𝐢𝐯𝐞 s𝐞𝐭𝐭𝐢𝐧𝐠s", callback_data="hdesk|settings"),
            ],
            [
                InlineKeyboardButton(" 𝐮𝐩𝐝𝐚𝐭𝐞s", url=CHNL_LNK),
            ],
        ]
        reply_markup = InlineKeyboardMarkup(buttons)

        await message.reply_text(
            text=(
                f"<b> 𝐭𝐡𝐚𝐧𝐤 𝐲𝐨𝐮 𝐟𝐨𝐫 𝐚𝐝𝐝𝐢𝐧𝐠 𝐦𝐞 𝐭𝐨 {html.escape(message.chat.title or '𝐭𝐡𝐢s 𝐠𝐫𝐨𝐮𝐩')}! \n\n"
                "•  𝐩𝐫𝐨𝐦𝐨𝐭𝐞 𝐦𝐞 𝐚s 𝐚𝐝𝐦𝐢𝐧 𝐚𝐧𝐝 𝐮s𝐞 <code>/helpdesk</code> 𝐨𝐫 <code>/autoset</code> 𝐟𝐨𝐫 70+ 𝐩𝐫𝐨 𝐠𝐫𝐨𝐮𝐩 𝐦𝐚𝐧𝐚𝐠𝐞𝐦𝐞𝐧𝐭, 16 𝐥𝐨𝐜𝐤s, 𝐧𝐨𝐭𝐞s &amp; 𝐟𝐢𝐥𝐭𝐞𝐫s.\n"
                "•  𝐮s𝐞 <code>/channelhelp</code>, <code>/connect</code>, 𝐨𝐫 <code>/autoforward</code> 𝐭𝐨 𝐦𝐚𝐧𝐚𝐠𝐞 𝐲𝐨𝐮𝐫 𝐜𝐡𝐚𝐧𝐧𝐞𝐥s!</b>"
            ),
            reply_markup=reply_markup,
            parse_mode=enums.ParseMode.HTML,
        )


@Client.on_message(filters.command("leave", prefixes=COMMAND_PREFIXES) & filters.user(ADMINS))
async def leave_a_chat(bot: Client, message: Message):
    if len(message.command) == 1:
        return await message.reply(" <b>𝐩𝐫𝐨𝐯𝐢𝐝𝐞 𝐚 𝐜𝐡𝐚𝐭 𝐢𝐝:</b> <code>/leave -100xxxx</code>", parse_mode=enums.ParseMode.HTML)

    chat = message.command[1]
    try:
        chat = int(chat)
    except ValueError:
        pass

    try:
        buttons = [[InlineKeyboardButton("🆘 s𝐮𝐩𝐩𝐨𝐫𝐭", url=f"https://t.me/{SUPPORT_CHAT}")]]
        reply_markup = InlineKeyboardMarkup(buttons)

        try:
            await bot.send_message(
                chat_id=chat,
                text=(
                    "<b> 𝐡𝐞𝐥𝐥𝐨 𝐟𝐫𝐢𝐞𝐧𝐝s!\n\n"
                    "𝐦𝐲 𝐚𝐝𝐦𝐢𝐧 𝐫𝐞𝐪𝐮𝐞s𝐭𝐞𝐝 𝐦𝐞 𝐭𝐨 𝐥𝐞𝐚𝐯𝐞 𝐭𝐡𝐢s 𝐜𝐡𝐚𝐭.\n"
                    "𝐜𝐨𝐧𝐭𝐚𝐜𝐭 s𝐮𝐩𝐩𝐨𝐫𝐭 𝐭𝐨 𝐚𝐝𝐝 𝐦𝐞 𝐚𝐠𝐚𝐢𝐧.</b>"
                ),
                reply_markup=reply_markup,
                parse_mode=enums.ParseMode.HTML,
            )
        except Exception:
            pass

        await bot.leave_chat(chat)
        logger.info(" 𝐛𝐨𝐭 𝐥𝐞𝐟𝐭 𝐜𝐡𝐚𝐭 › 𝐜𝐡𝐚𝐭=%s 𝐛𝐲_𝐚𝐝𝐦𝐢𝐧=%s", chat, message.from_user.id)
        await message.reply(f" <b>s𝐮𝐜𝐜𝐞ss𝐟𝐮𝐥𝐥𝐲 𝐥𝐞𝐟𝐭 𝐜𝐡𝐚𝐭:</b> <code>{chat}</code>", parse_mode=enums.ParseMode.HTML)

    except Exception as e:
        logger.error(" /leave 𝐟𝐚𝐢𝐥𝐞𝐝 › 𝐜𝐡𝐚𝐭=%s 𝐞𝐫𝐫=%s", chat, e)
        await message.reply(f" <b>𝐞𝐫𝐫𝐨𝐫:</b> <code>{e}</code>", parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("disable", prefixes=COMMAND_PREFIXES) & filters.user(ADMINS))
async def disable_chat(bot: Client, message: Message):
    if len(message.command) == 1:
        return await message.reply(" <b>𝐩𝐫𝐨𝐯𝐢𝐝𝐞 𝐚 𝐜𝐡𝐚𝐭 𝐢𝐝:</b> <code>/disable -100xxxx [reason]</code>", parse_mode=enums.ParseMode.HTML)

    r = message.text.split(None, 2)
    chat = r[1]
    reason = r[2] if len(r) > 2 else "𝐧𝐨 𝐫𝐞𝐚s𝐨𝐧 𝐩𝐫𝐨𝐯𝐢𝐝𝐞𝐝"

    try:
        chat_ = int(chat)
    except ValueError:
        return await message.reply(" <b>𝐢𝐧𝐯𝐚𝐥𝐢𝐝 𝐜𝐡𝐚𝐭 𝐢𝐝.</b>", parse_mode=enums.ParseMode.HTML)

    cha_t = await db.get_chat(chat_)
    if not cha_t:
        return await message.reply(" <b>𝐜𝐡𝐚𝐭 𝐧𝐨𝐭 𝐟𝐨𝐮𝐧𝐝 𝐢𝐧 𝐝𝐚𝐭𝐚𝐛𝐚s𝐞.</b>", parse_mode=enums.ParseMode.HTML)

    if cha_t.get("is_disabled"):
        return await message.reply(
            f" <b>𝐜𝐡𝐚𝐭 𝐚𝐥𝐫𝐞𝐚𝐝𝐲 𝐝𝐢s𝐚𝐛𝐥𝐞𝐝.</b>\n"
            f" <b>𝐫𝐞𝐚s𝐨𝐧:</b> <code>{reason}</code>",
            parse_mode=enums.ParseMode.HTML,
        )

    await db.disable_chat(chat_, reason)
    if chat_ not in temp.BANNED_CHATS:
        temp.BANNED_CHATS.append(chat_)

    logger.info(" 𝐜𝐡𝐚𝐭 𝐝𝐢s𝐚𝐛𝐥𝐞𝐝 › 𝐜𝐡𝐚𝐭=%s 𝐫𝐞𝐚s𝐨𝐧=%s", chat_, reason)
    await message.reply(f" <b>𝐜𝐡𝐚𝐭 <code>{chat_}</code> 𝐝𝐢s𝐚𝐛𝐥𝐞𝐝.</b>", parse_mode=enums.ParseMode.HTML)

    try:
        buttons = [[InlineKeyboardButton("🆘 s𝐮𝐩𝐩𝐨𝐫𝐭", url=f"https://t.me/{SUPPORT_CHAT}")]]
        await bot.send_message(
            chat_id=chat_,
            text=(
                "<b> 𝐭𝐡𝐢s 𝐛𝐨𝐭 𝐡𝐚s 𝐛𝐞𝐞𝐧 𝐝𝐢s𝐚𝐛𝐥𝐞𝐝 𝐢𝐧 𝐭𝐡𝐢s 𝐜𝐡𝐚𝐭.\n\n"
                f" 𝐫𝐞𝐚s𝐨𝐧: <code>{reason}</code></b>"
            ),
            reply_markup=InlineKeyboardMarkup(buttons),
            parse_mode=enums.ParseMode.HTML,
        )
        await bot.leave_chat(chat_)
    except Exception:
        pass


@Client.on_message(filters.command("enable", prefixes=COMMAND_PREFIXES) & filters.user(ADMINS))
async def re_enable_chat(bot: Client, message: Message):
    if len(message.command) == 1:
        return await message.reply(" <b>𝐩𝐫𝐨𝐯𝐢𝐝𝐞 𝐚 𝐜𝐡𝐚𝐭 𝐢𝐝:</b> <code>/enable -100xxxx</code>", parse_mode=enums.ParseMode.HTML)

    try:
        chat_ = int(message.command[1])
    except ValueError:
        return await message.reply(" <b>𝐢𝐧𝐯𝐚𝐥𝐢𝐝 𝐜𝐡𝐚𝐭 𝐢𝐝.</b>", parse_mode=enums.ParseMode.HTML)

    sts = await db.get_chat(chat_)
    if not sts:
        return await message.reply(" <b>𝐜𝐡𝐚𝐭 𝐧𝐨𝐭 𝐟𝐨𝐮𝐧𝐝 𝐢𝐧 𝐝𝐚𝐭𝐚𝐛𝐚s𝐞.</b>", parse_mode=enums.ParseMode.HTML)

    if not sts.get("is_disabled"):
        return await message.reply("ℹ <b>𝐜𝐡𝐚𝐭 𝐢s 𝐧𝐨𝐭 𝐝𝐢s𝐚𝐛𝐥𝐞𝐝.</b>", parse_mode=enums.ParseMode.HTML)

    await db.re_enable_chat(chat_)
    if chat_ in temp.BANNED_CHATS:
        temp.BANNED_CHATS.remove(chat_)

    logger.info(" 𝐜𝐡𝐚𝐭 𝐫𝐞-𝐞𝐧𝐚𝐛𝐥𝐞𝐝 › 𝐜𝐡𝐚𝐭=%s", chat_)
    await message.reply(f" <b>𝐜𝐡𝐚𝐭 <code>{chat_}</code> 𝐫𝐞-𝐞𝐧𝐚𝐛𝐥𝐞𝐝.</b>", parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("invite", prefixes=COMMAND_PREFIXES) & filters.user(ADMINS))
async def gen_invite(bot: Client, message: Message):
    if len(message.command) == 1:
        return await message.reply(" <b>𝐩𝐫𝐨𝐯𝐢𝐝𝐞 𝐚 𝐜𝐡𝐚𝐭 𝐢𝐝:</b> <code>/invite -100xxxx</code>", parse_mode=enums.ParseMode.HTML)

    try:
        chat = int(message.command[1])
    except ValueError:
        return await message.reply(" <b>𝐢𝐧𝐯𝐚𝐥𝐢𝐝 𝐜𝐡𝐚𝐭 𝐢𝐝.</b>", parse_mode=enums.ParseMode.HTML)

    try:
        link = await bot.create_chat_invite_link(chat)
    except ChatAdminRequired:
        return await message.reply(" <b>𝐢𝐧𝐯𝐢𝐭𝐞 𝐥𝐢𝐧𝐤 𝐟𝐚𝐢𝐥𝐞𝐝: 𝐢𝐧s𝐮𝐟𝐟𝐢𝐜𝐢𝐞𝐧𝐭 𝐚𝐝𝐦𝐢𝐧 𝐫𝐢𝐠𝐡𝐭s.</b>", parse_mode=enums.ParseMode.HTML)
    except Exception as e:
        return await message.reply(f" <b>𝐞𝐫𝐫𝐨𝐫:</b> <code>{e}</code>", parse_mode=enums.ParseMode.HTML)

    logger.info(" 𝐢𝐧𝐯𝐢𝐭𝐞 𝐥𝐢𝐧𝐤 𝐠𝐞𝐧𝐞𝐫𝐚𝐭𝐞𝐝 › 𝐜𝐡𝐚𝐭=%s", chat)
    await message.reply(f" <b>𝐢𝐧𝐯𝐢𝐭𝐞 𝐥𝐢𝐧𝐤:</b>\n{link.invite_link}", parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command(["botban", "gban"], prefixes=COMMAND_PREFIXES) & filters.user(ADMINS))
async def ban_a_user(bot: Client, message: Message):
    if len(message.command) == 1:
        return await message.reply(" <b>𝐩𝐫𝐨𝐯𝐢𝐝𝐞 𝐚 𝐮s𝐞𝐫 𝐢𝐝 𝐨𝐫 𝐮s𝐞𝐫𝐧𝐚𝐦𝐞:</b> <code>/botban @user [reason]</code>", parse_mode=enums.ParseMode.HTML)

    r = message.text.split(None, 2)
    chat = r[1]
    reason = r[2] if len(r) > 2 else "𝐧𝐨 𝐫𝐞𝐚s𝐨𝐧 𝐩𝐫𝐨𝐯𝐢𝐝𝐞𝐝"

    try:
        chat = int(chat)
    except ValueError:
        pass

    try:
        k = await bot.get_users(chat)
    except PeerIdInvalid:
        return await message.reply(" <b>𝐢𝐧𝐯𝐚𝐥𝐢𝐝 𝐮s𝐞𝐫.</b>", parse_mode=enums.ParseMode.HTML)
    except IndexError:
        return await message.reply(" <b>𝐩𝐥𝐞𝐚s𝐞 𝐩𝐫𝐨𝐯𝐢𝐝𝐞 𝐚 𝐮s𝐞𝐫, 𝐧𝐨𝐭 𝐚 𝐜𝐡𝐚𝐧𝐧𝐞𝐥.</b>", parse_mode=enums.ParseMode.HTML)
    except Exception as e:
        return await message.reply(f" <b>𝐞𝐫𝐫𝐨𝐫:</b> <code>{e}</code>", parse_mode=enums.ParseMode.HTML)

    jar = await db.get_ban_status(k.id)
    if jar.get("is_banned"):
        return await message.reply(
            f" {k.mention} <b>𝐢s 𝐚𝐥𝐫𝐞𝐚𝐝𝐲 𝐛𝐚𝐧𝐧𝐞𝐝 𝐟𝐫𝐨𝐦 𝐭𝐡𝐞 𝐛𝐨𝐭.</b>\n"
            f" <b>𝐫𝐞𝐚s𝐨𝐧:</b> <code>{jar.get('ban_reason')}</code>",
            parse_mode=enums.ParseMode.HTML,
        )

    await db.ban_user(k.id, reason)
    if k.id not in temp.BANNED_USERS:
        temp.BANNED_USERS.append(k.id)
    USER_CACHE.invalidate_user(k.id)

    await message.reply(f" {k.mention} (<code>{k.id}</code>) <b>𝐛𝐚𝐧𝐧𝐞𝐝 𝐟𝐫𝐨𝐦 𝐮s𝐢𝐧𝐠 𝐭𝐡𝐞 𝐛𝐨𝐭.</b>", parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command(["botunban", "ungban"], prefixes=COMMAND_PREFIXES) & filters.user(ADMINS))
async def unban_a_user(bot: Client, message: Message):
    if len(message.command) == 1:
        return await message.reply(" <b>𝐩𝐫𝐨𝐯𝐢𝐝𝐞 𝐚 𝐮s𝐞𝐫 𝐢𝐝 𝐨𝐫 𝐮s𝐞𝐫𝐧𝐚𝐦𝐞:</b> <code>/botunban @user</code>", parse_mode=enums.ParseMode.HTML)

    try:
        chat = int(message.command[1])
    except ValueError:
        chat = message.command[1]

    try:
        k = await bot.get_users(chat)
    except PeerIdInvalid:
        return await message.reply(" <b>𝐢𝐧𝐯𝐚𝐥𝐢𝐝 𝐮s𝐞𝐫.</b>", parse_mode=enums.ParseMode.HTML)
    except IndexError:
        return await message.reply(" <b>𝐩𝐥𝐞𝐚s𝐞 𝐩𝐫𝐨𝐯𝐢𝐝𝐞 𝐚 𝐮s𝐞𝐫, 𝐧𝐨𝐭 𝐚 𝐜𝐡𝐚𝐧𝐧𝐞𝐥.</b>", parse_mode=enums.ParseMode.HTML)
    except Exception as e:
        return await message.reply(f" <b>𝐞𝐫𝐫𝐨𝐫:</b> <code>{e}</code>", parse_mode=enums.ParseMode.HTML)

    jar = await db.get_ban_status(k.id)
    if not jar.get("is_banned"):
        return await message.reply(f"ℹ {k.mention} <b>𝐢s 𝐧𝐨𝐭 𝐛𝐚𝐧𝐧𝐞𝐝.</b>", parse_mode=enums.ParseMode.HTML)

    await db.remove_ban(k.id)
    if k.id in temp.BANNED_USERS:
        temp.BANNED_USERS.remove(k.id)
    USER_CACHE.invalidate_user(k.id)

    await message.reply(f" {k.mention} (<code>{k.id}</code>) <b>𝐮𝐧𝐛𝐚𝐧𝐧𝐞𝐝 𝐟𝐫𝐨𝐦 𝐭𝐡𝐞 𝐛𝐨𝐭.</b>", parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("users", prefixes=COMMAND_PREFIXES) & filters.user(ADMINS))
async def list_users(bot: Client, message: Message):
    raju = await message.reply("⏳ <b>𝐠𝐞𝐭𝐭𝐢𝐧𝐠 𝐮s𝐞𝐫 𝐥𝐢s𝐭...</b>", parse_mode=enums.ParseMode.HTML)

    users = await db.get_all_users()
    out = f"<b> 𝐮s𝐞𝐫s s𝐚𝐯𝐞𝐝 𝐢𝐧 𝐝𝐚𝐭𝐚𝐛𝐚s𝐞 ({len(users)})</b>\n━━━━━━━━━━━━━━━━━━━━━━\n"

    for user in users[:60]:
        name = html.escape(str(user.get("name", "User")))
        out += f"• <a href='tg://user?id={user['id']}'>{name}</a> (<code>{user['id']}</code>)"
        if user.get("ban_status", {}).get("is_banned"):
            out += "  <b>[𝐛𝐚𝐧𝐧𝐞𝐝]</b>"
        out += "\n"

    btn = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(" 𝐢𝐧𝐭𝐞𝐫𝐚𝐜𝐭𝐢𝐯𝐞 𝐮s𝐞𝐫 𝐛𝐫𝐨𝐰s𝐞𝐫", callback_data="admin_users_page_1"),
            InlineKeyboardButton(" 𝐞x𝐩𝐨𝐫𝐭 𝐮s𝐞𝐫s", callback_data="adm_panel#export_users"),
        ]
    ])

    try:
        await raju.edit_text(out, reply_markup=btn, parse_mode=enums.ParseMode.HTML)
    except MessageTooLong:
        with open("users.txt", "w", encoding="utf-8") as outfile:
            outfile.write(out)
        await message.reply_document("users.txt", caption=f" <b>𝐮s𝐞𝐫 𝐥𝐢s𝐭 ({len(users)})</b>", reply_markup=btn, parse_mode=enums.ParseMode.HTML)
        await raju.delete()
        os.remove("users.txt")


@Client.on_message(filters.command(["chats", "channels"], prefixes=COMMAND_PREFIXES) & filters.user(ADMINS))
async def list_chats(bot: Client, message: Message):
    raju = await message.reply("⏳ <b>𝐠𝐞𝐭𝐭𝐢𝐧𝐠 𝐜𝐡𝐚𝐭 &amp; 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐥𝐢s𝐭...</b>", parse_mode=enums.ParseMode.HTML)

    chats = await db.get_all_chats()
    channels = await db.get_all_channels()
    out = f"<b> 𝐠𝐫𝐨𝐮𝐩s ({len(chats)}) &amp;  𝐜𝐡𝐚𝐧𝐧𝐞𝐥s ({len(channels)})</b>\n━━━━━━━━━━━━━━━━━━━━━━\n\n"

    if chats:
        out += "<b> 𝐫𝐞𝐠𝐢s𝐭𝐞𝐫𝐞𝐝 𝐠𝐫𝐨𝐮𝐩s:</b>\n"
        for chat in chats:
            title = html.escape(str(chat.get("title", "𝐮𝐧𝐤𝐧𝐨𝐰𝐧")))
            out += f"• <b>{title}</b> — <code>{chat['id']}</code>"
            if chat.get("chat_status", {}).get("is_disabled"):
                out += " ( 𝐝𝐢s𝐚𝐛𝐥𝐞𝐝)"
            out += "\n"
        out += "\n"

    if channels:
        out += "<b> 𝐜𝐨𝐧𝐧𝐞𝐜𝐭𝐞𝐝 𝐜𝐡𝐚𝐧𝐧𝐞𝐥s:</b>\n"
        for ch in channels:
            title = html.escape(str(ch.get("title", "𝐜𝐡𝐚𝐧𝐧𝐞𝐥")))
            out += f"• <b>{title}</b> — <code>{ch.get('chat_id')}</code>\n"

    try:
        await raju.edit_text(out, parse_mode=enums.ParseMode.HTML)
    except MessageTooLong:
        with open("chats.txt", "w", encoding="utf-8") as outfile:
            outfile.write(out)
        await message.reply_document("chats.txt", caption=" <b>𝐜𝐡𝐚𝐭 &amp; 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐥𝐢s𝐭</b>", parse_mode=enums.ParseMode.HTML)
        await raju.delete()
        os.remove("chats.txt")
