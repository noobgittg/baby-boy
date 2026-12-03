import time
import datetime
import asyncio
import logging
from typing import Dict
from pyrogram import Client, filters, enums
from pyrogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from info import ADMINS, COMMAND_PREFIXES
from database.users_chats_db import db
from utils import broadcast_messages, is_admin_sync, make_progress_bar, safe_edit_message

logger = logging.getLogger("MMWBroadcast")

_ACTIVE_BROADCASTS: Dict[int, bool] = {}


def _cancel_kb(bcast_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(" 𝐜𝐚𝐧𝐜𝐞𝐥 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭", callback_data=f"bcast_cancel#{bcast_id}")
    ]])


@Client.on_callback_query(filters.regex(r"^bcast_cancel#(\d+)$"))
async def cancel_broadcast_cb(client: Client, query: CallbackQuery):
    if not query.from_user or not is_admin_sync(query.from_user.id):
        return await query.answer(" 𝐚𝐝𝐦𝐢𝐧s 𝐨𝐧𝐥𝐲!", show_alert=True)
    bid = int(query.matches[0].group(1))
    if bid in _ACTIVE_BROADCASTS:
        _ACTIVE_BROADCASTS[bid] = False
        await query.answer(" 𝐜𝐚𝐧𝐜𝐞𝐥𝐥𝐢𝐧𝐠 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭...", show_alert=True)
    else:
        await query.answer("ℹ 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭 𝐚𝐥𝐫𝐞𝐚𝐝𝐲 𝐟𝐢𝐧𝐢s𝐡𝐞𝐝.", show_alert=True)


@Client.on_message(filters.command("cancel_broadcast", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def cancel_broadcast_cmd(bot: Client, message: Message):
    if not message.from_user or not is_admin_sync(message.from_user.id):
        return await message.reply_text(" <b>𝐚𝐝𝐦𝐢𝐧s 𝐨𝐧𝐥𝐲!</b>", parse_mode=enums.ParseMode.HTML)
    active = 0
    for bid in list(_ACTIVE_BROADCASTS.keys()):
        if _ACTIVE_BROADCASTS.get(bid):
            _ACTIVE_BROADCASTS[bid] = False
            active += 1
    await message.reply_text(
        f" <b>s𝐭𝐨𝐩𝐩𝐞𝐝 <code>{active}</code> 𝐚𝐜𝐭𝐢𝐯𝐞 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭(s)!</b>",
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_message(filters.command(["broadcast", "pin_broadcast"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def verupikkals(bot: Client, message: Message):
    if not message.from_user or not is_admin_sync(message.from_user.id):
        return await message.reply_text(" <b>𝐚𝐝𝐦𝐢𝐧s 𝐨𝐧𝐥𝐲!</b>", parse_mode=enums.ParseMode.HTML)

    if not message.reply_to_message:
        return await message.reply_text(
            " <b>𝐫𝐞𝐩𝐥𝐲 𝐭𝐨 𝐚 𝐦𝐞ss𝐚𝐠𝐞 𝐭𝐨 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭 𝐢𝐭 𝐭𝐨 𝐚𝐥𝐥 𝐮s𝐞𝐫s!</b>\n"
            "• <code>/broadcast</code> — s𝐭𝐚𝐧𝐝𝐚𝐫𝐝 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭\n"
            "• <code>/pin_broadcast</code> — 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭 &amp; 𝐩𝐢𝐧 𝐦𝐞ss𝐚𝐠𝐞\n"
            "• <code>/cancel_broadcast</code> — s𝐭𝐨𝐩 𝐚𝐜𝐭𝐢𝐯𝐞 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭",
            parse_mode=enums.ParseMode.HTML,
        )

    pin_mode = message.command[0].lower() == "pin_broadcast"
    users = await db.get_all_users()
    b_msg = message.reply_to_message
    total_users = len(users)
    if total_users == 0:
        return await message.reply_text("ℹ <b>𝐧𝐨 𝐫𝐞𝐠𝐢s𝐭𝐞𝐫𝐞𝐝 𝐮s𝐞𝐫s 𝐟𝐨𝐮𝐧𝐝 𝐢𝐧 𝐝𝐚𝐭𝐚𝐛𝐚s𝐞.</b>", parse_mode=enums.ParseMode.HTML)

    logger.info(
        " 𝐮s𝐞𝐫 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭 s𝐭𝐚𝐫𝐭𝐞𝐝 › 𝐚𝐝𝐦𝐢𝐧=%s 𝐭𝐨𝐭𝐚𝐥_𝐮s𝐞𝐫s=%s 𝐩𝐢𝐧=%s",
        message.from_user.id,
        total_users,
        pin_mode,
    )

    sts = await message.reply_text(
        f" <b>{' 𝐩𝐢𝐧 ' if pin_mode else ''}𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭 𝐢𝐧𝐢𝐭𝐢𝐚𝐭𝐞𝐝...</b>\n"
        f" <b>𝐭𝐚𝐫𝐠𝐞𝐭 𝐮s𝐞𝐫s:</b> <code>{total_users}</code>",
        reply_markup=_cancel_kb(message.id),
        parse_mode=enums.ParseMode.HTML,
    )
    _ACTIVE_BROADCASTS[message.id] = True
    start_time = time.time()
    done = blocked = deleted = failed = success = 0
    cancelled = False

    try:
        for user in users:
            if not _ACTIVE_BROADCASTS.get(message.id, False):
                cancelled = True
                break
            uid = int(user.get("id") or user.get("user_id") or 0)
            if not uid:
                done += 1
                failed += 1
                continue

            pti, sh = await broadcast_messages(uid, b_msg, pin=pin_mode, is_chat=False)
            if pti:
                success += 1
            else:
                if sh == "Blocked":
                    blocked += 1
                elif sh == "Deleted":
                    deleted += 1
                else:
                    failed += 1
            done += 1
            await asyncio.sleep(0.2)
            if done % 15 == 0:
                pct = (done / total_users) * 100.0
                await safe_edit_message(
                    sts,
                    f" <b>𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭 𝐩𝐫𝐨𝐠𝐫𝐞ss</b> \n"
                    f"<code>[{make_progress_bar(pct)}] {pct:.1f}%</code>\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━\n"
                    f" <b>𝐭𝐨𝐭𝐚𝐥 𝐮s𝐞𝐫s:</b> <code>{total_users}</code>\n"
                    f" <b>𝐜𝐨𝐦𝐩𝐥𝐞𝐭𝐞𝐝:</b> <code>{done} / {total_users}</code>\n"
                    f" <b>s𝐮𝐜𝐜𝐞ss:</b> <code>{success}</code> │  <b>𝐛𝐥𝐨𝐜𝐤𝐞𝐝:</b> <code>{blocked}</code>\n"
                    f" <b>𝐝𝐞𝐥𝐞𝐭𝐞𝐝:</b> <code>{deleted}</code> │  <b>𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{failed}</code>",
                    reply_markup=_cancel_kb(message.id),
                    parse_mode=enums.ParseMode.HTML,
                )
    finally:
        _ACTIVE_BROADCASTS.pop(message.id, None)

    time_taken = datetime.timedelta(seconds=int(time.time() - start_time))
    await db.update_bot_config({"total_broadcasts": int((await db.get_bot_config()).get("total_broadcasts", 0)) + 1})
    header = " <b>𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭 𝐜𝐚𝐧𝐜𝐞𝐥𝐥𝐞𝐝!</b>" if cancelled else " <b>𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭 𝐜𝐨𝐦𝐩𝐥𝐞𝐭𝐞𝐝!</b> "
    logger.info(
        "%s › 𝐝𝐨𝐧𝐞=%s s𝐮𝐜𝐜𝐞ss=%s 𝐛𝐥𝐨𝐜𝐤𝐞𝐝=%s 𝐝𝐞𝐥𝐞𝐭𝐞𝐝=%s 𝐟𝐚𝐢𝐥𝐞𝐝=%s 𝐭𝐢𝐦𝐞=%s",
        " 𝐜𝐚𝐧𝐜𝐞𝐥𝐥𝐞𝐝" if cancelled else " 𝐜𝐨𝐦𝐩𝐥𝐞𝐭𝐞𝐝",
        done, success, blocked, deleted, failed, time_taken,
    )
    await safe_edit_message(
        sts,
        f"{header}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"⏱ <b>𝐭𝐢𝐦𝐞 𝐭𝐚𝐤𝐞𝐧:</b> <code>{time_taken}</code>\n"
        f" <b>𝐭𝐨𝐭𝐚𝐥 𝐮s𝐞𝐫s:</b> <code>{total_users}</code>\n"
        f" <b>𝐜𝐨𝐦𝐩𝐥𝐞𝐭𝐞𝐝:</b> <code>{done} / {total_users}</code>\n"
        f" <b>s𝐮𝐜𝐜𝐞ss:</b> <code>{success}</code>\n"
        f" <b>𝐛𝐥𝐨𝐜𝐤𝐞𝐝:</b> <code>{blocked}</code>\n"
        f" <b>𝐝𝐞𝐥𝐞𝐭𝐞𝐝:</b> <code>{deleted}</code>\n"
        f" <b>𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{failed}</code>",
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_message(filters.command(["grp_broadcast", "group_broadcast"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def grp_brodcst(bot: Client, message: Message):
    if not message.from_user or not is_admin_sync(message.from_user.id):
        return await message.reply_text(" <b>𝐚𝐝𝐦𝐢𝐧s 𝐨𝐧𝐥𝐲!</b>", parse_mode=enums.ParseMode.HTML)

    if not message.reply_to_message:
        return await message.reply_text(
            " <b>𝐫𝐞𝐩𝐥𝐲 𝐭𝐨 𝐚 𝐦𝐞ss𝐚𝐠𝐞 𝐭𝐨 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭 𝐢𝐭 𝐭𝐨 𝐚𝐥𝐥 𝐠𝐫𝐨𝐮𝐩s!</b>",
            parse_mode=enums.ParseMode.HTML,
        )

    chats = await db.get_all_chats()
    b_msg = message.reply_to_message
    total_chats = len(chats)
    if total_chats == 0:
        return await message.reply_text("ℹ <b>𝐧𝐨 𝐫𝐞𝐠𝐢s𝐭𝐞𝐫𝐞𝐝 𝐠𝐫𝐨𝐮𝐩s 𝐟𝐨𝐮𝐧𝐝 𝐢𝐧 𝐝𝐚𝐭𝐚𝐛𝐚s𝐞.</b>", parse_mode=enums.ParseMode.HTML)

    logger.info(" 𝐠𝐫𝐨𝐮𝐩 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭 s𝐭𝐚𝐫𝐭𝐞𝐝 › 𝐭𝐨𝐭𝐚𝐥_𝐜𝐡𝐚𝐭s=%s", total_chats)
    sts = await message.reply_text(
        f" <b>𝐠𝐫𝐨𝐮𝐩 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭 𝐢𝐧𝐢𝐭𝐢𝐚𝐭𝐞𝐝...</b>\n"
        f" <b>𝐭𝐚𝐫𝐠𝐞𝐭 𝐠𝐫𝐨𝐮𝐩s:</b> <code>{total_chats}</code>",
        reply_markup=_cancel_kb(message.id),
        parse_mode=enums.ParseMode.HTML,
    )
    _ACTIVE_BROADCASTS[message.id] = True
    start_time = time.time()
    done = failed = success = 0
    cancelled = False

    try:
        for chat in chats:
            if not _ACTIVE_BROADCASTS.get(message.id, False):
                cancelled = True
                break
            cid = int(chat.get("id") or chat.get("chat_id") or 0)
            if not cid:
                done += 1
                failed += 1
                continue
            pti, _ = await broadcast_messages(cid, b_msg, is_chat=True)
            if pti:
                success += 1
            else:
                failed += 1
            done += 1
            await asyncio.sleep(0.5)
            if done % 10 == 0:
                pct = (done / total_chats) * 100.0
                await safe_edit_message(
                    sts,
                    f" <b>𝐠𝐫𝐨𝐮𝐩 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭 𝐩𝐫𝐨𝐠𝐫𝐞ss</b> \n"
                    f"<code>[{make_progress_bar(pct)}] {pct:.1f}%</code>\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━\n"
                    f" <b>𝐭𝐨𝐭𝐚𝐥 𝐜𝐡𝐚𝐭s:</b> <code>{total_chats}</code>\n"
                    f" <b>𝐜𝐨𝐦𝐩𝐥𝐞𝐭𝐞𝐝:</b> <code>{done} / {total_chats}</code>\n"
                    f" <b>s𝐮𝐜𝐜𝐞ss:</b> <code>{success}</code> │  <b>𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{failed}</code>",
                    reply_markup=_cancel_kb(message.id),
                    parse_mode=enums.ParseMode.HTML,
                )
    finally:
        _ACTIVE_BROADCASTS.pop(message.id, None)

    time_taken = datetime.timedelta(seconds=int(time.time() - start_time))
    await db.update_bot_config({"total_broadcasts": int((await db.get_bot_config()).get("total_broadcasts", 0)) + 1})
    header = " <b>𝐠𝐫𝐨𝐮𝐩 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭 𝐜𝐚𝐧𝐜𝐞𝐥𝐥𝐞𝐝!</b>" if cancelled else " <b>𝐠𝐫𝐨𝐮𝐩 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭 𝐜𝐨𝐦𝐩𝐥𝐞𝐭𝐞𝐝!</b> "
    logger.info(" 𝐠𝐫𝐨𝐮𝐩 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭 𝐟𝐢𝐧𝐢s𝐡𝐞𝐝 › 𝐝𝐨𝐧𝐞=%s s𝐮𝐜𝐜𝐞ss=%s 𝐟𝐚𝐢𝐥𝐞𝐝=%s", done, success, failed)
    await safe_edit_message(
        sts,
        f"{header}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"⏱ <b>𝐭𝐢𝐦𝐞 𝐭𝐚𝐤𝐞𝐧:</b> <code>{time_taken}</code>\n"
        f" <b>𝐭𝐨𝐭𝐚𝐥 𝐜𝐡𝐚𝐭s:</b> <code>{total_chats}</code>\n"
        f" <b>𝐜𝐨𝐦𝐩𝐥𝐞𝐭𝐞𝐝:</b> <code>{done} / {total_chats}</code>\n"
        f" <b>s𝐮𝐜𝐜𝐞ss:</b> <code>{success}</code>\n"
        f" <b>𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{failed}</code>",
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_message(filters.command(["chnl_broadcast", "channel_broadcast"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def chnl_brodcst(bot: Client, message: Message):
    if not message.from_user or not is_admin_sync(message.from_user.id):
        return await message.reply_text(" <b>𝐚𝐝𝐦𝐢𝐧s 𝐨𝐧𝐥𝐲!</b>", parse_mode=enums.ParseMode.HTML)

    if not message.reply_to_message:
        return await message.reply_text(
            " <b>𝐫𝐞𝐩𝐥𝐲 𝐭𝐨 𝐚 𝐦𝐞ss𝐚𝐠𝐞 𝐭𝐨 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭 𝐢𝐭 𝐭𝐨 𝐚𝐥𝐥 𝐜𝐨𝐧𝐧𝐞𝐜𝐭𝐞𝐝 𝐜𝐡𝐚𝐧𝐧𝐞𝐥s!</b>",
            parse_mode=enums.ParseMode.HTML,
        )

    channels = await db.get_all_channels()
    b_msg = message.reply_to_message
    total_chnls = len(channels)
    logger.info(" 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭 s𝐭𝐚𝐫𝐭𝐞𝐝 › 𝐭𝐨𝐭𝐚𝐥_𝐜𝐡𝐚𝐧𝐧𝐞𝐥s=%s", total_chnls)

    if total_chnls == 0:
        return await message.reply_text("ℹ <b>𝐧𝐨 𝐜𝐨𝐧𝐧𝐞𝐜𝐭𝐞𝐝 𝐜𝐡𝐚𝐧𝐧𝐞𝐥s 𝐟𝐨𝐮𝐧𝐝 𝐢𝐧 𝐝𝐚𝐭𝐚𝐛𝐚s𝐞.</b>", parse_mode=enums.ParseMode.HTML)

    sts = await message.reply_text(
        f" <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭 𝐢𝐧𝐢𝐭𝐢𝐚𝐭𝐞𝐝...</b>\n"
        f" <b>𝐭𝐚𝐫𝐠𝐞𝐭 𝐜𝐡𝐚𝐧𝐧𝐞𝐥s:</b> <code>{total_chnls}</code>",
        reply_markup=_cancel_kb(message.id),
        parse_mode=enums.ParseMode.HTML,
    )
    _ACTIVE_BROADCASTS[message.id] = True
    start_time = time.time()
    done = failed = success = 0
    cancelled = False

    try:
        for ch in channels:
            if not _ACTIVE_BROADCASTS.get(message.id, False):
                cancelled = True
                break
            cid = int(ch.get("chat_id") or ch.get("id") or 0)
            if not cid:
                done += 1
                failed += 1
                continue
            pti, _ = await broadcast_messages(cid, b_msg, is_chat=True)
            if pti:
                success += 1
            else:
                failed += 1
            done += 1
            await asyncio.sleep(0.5)
            if done % 10 == 0:
                pct = (done / total_chnls) * 100.0
                await safe_edit_message(
                    sts,
                    f" <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭 𝐩𝐫𝐨𝐠𝐫𝐞ss</b> \n"
                    f"<code>[{make_progress_bar(pct)}] {pct:.1f}%</code>\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━\n"
                    f" <b>𝐭𝐨𝐭𝐚𝐥 𝐜𝐡𝐚𝐧𝐧𝐞𝐥s:</b> <code>{total_chnls}</code>\n"
                    f" <b>𝐜𝐨𝐦𝐩𝐥𝐞𝐭𝐞𝐝:</b> <code>{done} / {total_chnls}</code>\n"
                    f" <b>s𝐮𝐜𝐜𝐞ss:</b> <code>{success}</code> │  <b>𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{failed}</code>",
                    reply_markup=_cancel_kb(message.id),
                    parse_mode=enums.ParseMode.HTML,
                )
    finally:
        _ACTIVE_BROADCASTS.pop(message.id, None)

    time_taken = datetime.timedelta(seconds=int(time.time() - start_time))
    await db.update_bot_config({"total_broadcasts": int((await db.get_bot_config()).get("total_broadcasts", 0)) + 1})
    header = " <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭 𝐜𝐚𝐧𝐜𝐞𝐥𝐥𝐞𝐝!</b>" if cancelled else " <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭 𝐜𝐨𝐦𝐩𝐥𝐞𝐭𝐞𝐝!</b> "
    logger.info(" 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐛𝐫𝐨𝐚𝐝𝐜𝐚s𝐭 𝐟𝐢𝐧𝐢s𝐡𝐞𝐝 › 𝐝𝐨𝐧𝐞=%s s𝐮𝐜𝐜𝐞ss=%s 𝐟𝐚𝐢𝐥𝐞𝐝=%s", done, success, failed)
    await safe_edit_message(
        sts,
        f"{header}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"⏱ <b>𝐭𝐢𝐦𝐞 𝐭𝐚𝐤𝐞𝐧:</b> <code>{time_taken}</code>\n"
        f" <b>𝐭𝐨𝐭𝐚𝐥 𝐜𝐡𝐚𝐧𝐧𝐞𝐥s:</b> <code>{total_chnls}</code>\n"
        f" <b>𝐜𝐨𝐦𝐩𝐥𝐞𝐭𝐞𝐝:</b> <code>{done} / {total_chnls}</code>\n"
        f" <b>s𝐮𝐜𝐜𝐞ss:</b> <code>{success}</code>\n"
        f" <b>𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{failed}</code>",
        parse_mode=enums.ParseMode.HTML,
    )
