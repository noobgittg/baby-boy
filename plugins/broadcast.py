import asyncio
import time
import datetime
from typing import Dict
from pyrogram import Client, filters, enums
from pyrogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from info import COMMAND_PREFIXES
from database.users_chats_db import db
from utils import broadcast_messages, is_admin_sync, make_progress_bar, safe_edit_message

_ACTIVE_BROADCASTS: Dict[int, bool] = {}

def _cancel_kb(bcast_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(" ᴄᴀɴᴄᴇʟ ʙʀᴏᴀᴅᴄᴀꜱᴛ", callback_data=f"bcast_cancel#{bcast_id}")
    ]])

@Client.on_callback_query(filters.regex(r"^bcast_cancel#(\d+)$"))
async def cancel_broadcast_cb(client: Client, query: CallbackQuery):
    if not query.from_user or not is_admin_sync(query.from_user.id):
        return await query.answer(" ᴀᴅᴍɪɴꜱ ᴏɴʟʏ!", show_alert=True)
    bid = int(query.matches[0].group(1))
    if bid in _ACTIVE_BROADCASTS:
        _ACTIVE_BROADCASTS[bid] = False
        await query.answer(" ᴄᴀɴᴄᴇʟʟɪɴɢ ʙʀᴏᴀᴅᴄᴀꜱᴛ...", show_alert=True)
    else:
        await query.answer("ℹ ʙʀᴏᴀᴅᴄᴀꜱᴛ ᴀʟʀᴇᴀᴅʏ ꜰɪɴɪꜱʜᴇᴅ.", show_alert=True)

@Client.on_message(filters.command("cancel_broadcast", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def cancel_broadcast_cmd(bot: Client, message: Message):
    if not message.from_user or not is_admin_sync(message.from_user.id):
        return await message.reply_text(" <b>ᴀᴅᴍɪɴꜱ ᴏɴʟʏ!</b>", parse_mode=enums.ParseMode.HTML)
    active = 0
    for bid in list(_ACTIVE_BROADCASTS.keys()):
        if _ACTIVE_BROADCASTS.get(bid):
            _ACTIVE_BROADCASTS[bid] = False
            active += 1
    await message.reply_text(
        f" <b>ꜱᴛᴏᴘᴘᴇᴅ <code>{active}</code> ᴀᴄᴛɪᴠᴇ ʙʀᴏᴀᴅᴄᴀꜱᴛ(s)!</b>",
        parse_mode=enums.ParseMode.HTML,
    )

@Client.on_message(filters.command(["broadcast", "pin_broadcast"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def verupikkals(bot: Client, message: Message):
    if not message.from_user or not is_admin_sync(message.from_user.id):
        return await message.reply_text(" <b>ᴀᴅᴍɪɴꜱ ᴏɴʟʏ!</b>", parse_mode=enums.ParseMode.HTML)

    if not message.reply_to_message:
        return await message.reply_text(
            " <b>ʀᴇᴘʟʏ ᴛᴏ ᴀ ᴍᴇꜱꜱᴀɢᴇ ᴛᴏ ʙʀᴏᴀᴅᴄᴀꜱᴛ ɪᴛ ᴛᴏ ᴀʟʟ ᴜꜱᴇʀꜱ!</b>\n"
            "• <code>/broadcast</code> — ꜱᴛᴀɴᴅᴀʀᴅ ʙʀᴏᴀᴅᴄᴀꜱᴛ\n"
            "• <code>/pin_broadcast</code> — ʙʀᴏᴀᴅᴄᴀꜱᴛ &amp; ᴘɪɴ ᴍᴇꜱꜱᴀɢᴇ\n"
            "• <code>/cancel_broadcast</code> — ꜱᴛᴏᴘ ᴀᴄᴛɪᴠᴇ ʙʀᴏᴀᴅᴄᴀꜱᴛ",
            parse_mode=enums.ParseMode.HTML,
        )

    pin_mode = message.command[0].lower() == "pin_broadcast"
    users = await db.get_all_users()
    b_msg = message.reply_to_message
    total_users = len(users)
    if total_users == 0:
        return await message.reply_text("ℹ <b>ɴᴏ ʀᴇɢɪꜱᴛᴇʀᴇᴅ ᴜꜱᴇʀꜱ ꜰᴏᴜɴᴅ ɪɴ ᴅᴀᴛᴀʙᴀꜱᴇ.</b>", parse_mode=enums.ParseMode.HTML)

    sts = await message.reply_text(
        f" <b>{' ᴘɪɴ ' if pin_mode else ''}ʙʀᴏᴀᴅᴄᴀꜱᴛ ɪɴɪᴛɪᴀᴛᴇᴅ...</b>\n"
        f" <b>ᴛᴀʀɢᴇᴛ ᴜꜱᴇʀꜱ:</b> <code>{total_users}</code>",
        reply_markup=_cancel_kb(message.id),
        parse_mode=enums.ParseMode.HTML,
    )
    _ACTIVE_BROADCASTS[message.id] = True
    start_time = time.time()
    done = blocked = deleted = failed = success = 0
    cancelled = False
    sem = asyncio.Semaphore(10)

    async def _send_user(user_doc):
        uid = int(user_doc.get("id") or user_doc.get("user_id") or 0)
        if not uid:
            return False, "Error"
        async with sem:
            return await broadcast_messages(uid, b_msg, pin=pin_mode, is_chat=False)

    try:
        batch_size = 25
        for idx in range(0, total_users, batch_size):
            if not _ACTIVE_BROADCASTS.get(message.id, False):
                cancelled = True
                break
            chunk = users[idx : idx + batch_size]
            results = await asyncio.gather(*(_send_user(u) for u in chunk), return_exceptions=True)
            for res in results:
                done += 1
                if isinstance(res, BaseException) or not isinstance(res, tuple):
                    failed += 1
                    continue
                pti, sh = res
                if pti:
                    success += 1
                elif sh == "Blocked":
                    blocked += 1
                elif sh == "Deleted":
                    deleted += 1
                else:
                    failed += 1
            pct = (done / total_users) * 100.0
            await safe_edit_message(
                sts,
                f" <b>ʙʀᴏᴀᴅᴄᴀꜱᴛ ᴘʀᴏɢʀᴇꜱs</b> \n"
                f"<code>[{make_progress_bar(pct)}] {pct:.1f}%</code>\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f" <b>ᴛᴏᴛᴀʟ ᴜꜱᴇʀꜱ:</b> <code>{total_users}</code>\n"
                f" <b>ᴄᴏᴍᴘʟᴇᴛᴇᴅ:</b> <code>{done} / {total_users}</code>\n"
                f" <b>ꜱᴜᴄᴄᴇꜱs:</b> <code>{success}</code> │  <b>ʙʟᴏᴄᴋᴇᴅ:</b> <code>{blocked}</code>\n"
                f" <b>ᴅᴇʟᴇᴛᴇᴅ:</b> <code>{deleted}</code> │  <b>ꜰᴀɪʟᴇᴅ:</b> <code>{failed}</code>",
                reply_markup=_cancel_kb(message.id),
                parse_mode=enums.ParseMode.HTML,
            )
    finally:
        _ACTIVE_BROADCASTS.pop(message.id, None)

    time_taken = datetime.timedelta(seconds=int(time.time() - start_time))
    await db.update_bot_config({"total_broadcasts": int((await db.get_bot_config()).get("total_broadcasts", 0)) + 1})
    header = " <b>ʙʀᴏᴀᴅᴄᴀꜱᴛ ᴄᴀɴᴄᴇʟʟᴇᴅ!</b>" if cancelled else " <b>ʙʀᴏᴀᴅᴄᴀꜱᴛ ᴄᴏᴍᴘʟᴇᴛᴇᴅ!</b> "
    await safe_edit_message(
        sts,
        f"{header}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"⏱ <b>ᴛɪᴍᴇ ᴛᴀᴋᴇɴ:</b> <code>{time_taken}</code>\n"
        f" <b>ᴛᴏᴛᴀʟ ᴜꜱᴇʀꜱ:</b> <code>{total_users}</code>\n"
        f" <b>ᴄᴏᴍᴘʟᴇᴛᴇᴅ:</b> <code>{done} / {total_users}</code>\n"
        f" <b>ꜱᴜᴄᴄᴇꜱs:</b> <code>{success}</code>\n"
        f" <b>ʙʟᴏᴄᴋᴇᴅ:</b> <code>{blocked}</code>\n"
        f" <b>ᴅᴇʟᴇᴛᴇᴅ:</b> <code>{deleted}</code>\n"
        f" <b>ꜰᴀɪʟᴇᴅ:</b> <code>{failed}</code>",
        parse_mode=enums.ParseMode.HTML,
    )

@Client.on_message(filters.command(["grp_broadcast"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def grp_brodcst(bot: Client, message: Message):
    if not message.from_user or not is_admin_sync(message.from_user.id):
        return await message.reply_text(" <b>ᴀᴅᴍɪɴꜱ ᴏɴʟʏ!</b>", parse_mode=enums.ParseMode.HTML)

    if not message.reply_to_message:
        return await message.reply_text(
            " <b>ʀᴇᴘʟʏ ᴛᴏ ᴀ ᴍᴇꜱꜱᴀɢᴇ ᴛᴏ ʙʀᴏᴀᴅᴄᴀꜱᴛ ɪᴛ ᴛᴏ ᴀʟʟ ɢʀᴏᴜᴘꜱ!</b>",
            parse_mode=enums.ParseMode.HTML,
        )

    chats = await db.get_all_chats()
    b_msg = message.reply_to_message
    total_chats = len(chats)
    if total_chats == 0:
        return await message.reply_text("ℹ <b>ɴᴏ ʀᴇɢɪꜱᴛᴇʀᴇᴅ ɢʀᴏᴜᴘꜱ ꜰᴏᴜɴᴅ ɪɴ ᴅᴀᴛᴀʙᴀꜱᴇ.</b>", parse_mode=enums.ParseMode.HTML)

    sts = await message.reply_text(
        f" <b>ɢʀᴏᴜᴘ ʙʀᴏᴀᴅᴄᴀꜱᴛ ɪɴɪᴛɪᴀᴛᴇᴅ...</b>\n"
        f" <b>ᴛᴀʀɢᴇᴛ ɢʀᴏᴜᴘꜱ:</b> <code>{total_chats}</code>",
        reply_markup=_cancel_kb(message.id),
        parse_mode=enums.ParseMode.HTML,
    )
    _ACTIVE_BROADCASTS[message.id] = True
    start_time = time.time()
    done = failed = success = 0
    cancelled = False
    sem = asyncio.Semaphore(10)

    async def _send_chat(chat_doc):
        cid = int(chat_doc.get("id") or chat_doc.get("chat_id") or 0)
        if not cid:
            return False, "Error"
        async with sem:
            return await broadcast_messages(cid, b_msg, is_chat=True)

    try:
        batch_size = 20
        for idx in range(0, total_chats, batch_size):
            if not _ACTIVE_BROADCASTS.get(message.id, False):
                cancelled = True
                break
            chunk = chats[idx : idx + batch_size]
            results = await asyncio.gather(*(_send_chat(c) for c in chunk), return_exceptions=True)
            for res in results:
                done += 1
                if not isinstance(res, BaseException) and isinstance(res, tuple) and res[0]:
                    success += 1
                else:
                    failed += 1
            pct = (done / total_chats) * 100.0
            await safe_edit_message(
                sts,
                f" <b>ɢʀᴏᴜᴘ ʙʀᴏᴀᴅᴄᴀꜱᴛ ᴘʀᴏɢʀᴇꜱs</b> \n"
                f"<code>[{make_progress_bar(pct)}] {pct:.1f}%</code>\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f" <b>ᴛᴏᴛᴀʟ ᴄʜᴀᴛꜱ:</b> <code>{total_chats}</code>\n"
                f" <b>ᴄᴏᴍᴘʟᴇᴛᴇᴅ:</b> <code>{done} / {total_chats}</code>\n"
                f" <b>ꜱᴜᴄᴄᴇꜱs:</b> <code>{success}</code> │  <b>ꜰᴀɪʟᴇᴅ:</b> <code>{failed}</code>",
                reply_markup=_cancel_kb(message.id),
                parse_mode=enums.ParseMode.HTML,
            )
    finally:
        _ACTIVE_BROADCASTS.pop(message.id, None)

    time_taken = datetime.timedelta(seconds=int(time.time() - start_time))
    await db.update_bot_config({"total_broadcasts": int((await db.get_bot_config()).get("total_broadcasts", 0)) + 1})
    header = " <b>ɢʀᴏᴜᴘ ʙʀᴏᴀᴅᴄᴀꜱᴛ ᴄᴀɴᴄᴇʟʟᴇᴅ!</b>" if cancelled else " <b>ɢʀᴏᴜᴘ ʙʀᴏᴀᴅᴄᴀꜱᴛ ᴄᴏᴍᴘʟᴇᴛᴇᴅ!</b> "
    await safe_edit_message(
        sts,
        f"{header}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"⏱ <b>ᴛɪᴍᴇ ᴛᴀᴋᴇɴ:</b> <code>{time_taken}</code>\n"
        f" <b>ᴛᴏᴛᴀʟ ᴄʜᴀᴛꜱ:</b> <code>{total_chats}</code>\n"
        f" <b>ᴄᴏᴍᴘʟᴇᴛᴇᴅ:</b> <code>{done} / {total_chats}</code>\n"
        f" <b>ꜱᴜᴄᴄᴇꜱs:</b> <code>{success}</code>\n"
        f" <b>ꜰᴀɪʟᴇᴅ:</b> <code>{failed}</code>",
        parse_mode=enums.ParseMode.HTML,
    )

@Client.on_message(filters.command(["chnl_broadcast"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def chnl_brodcst(bot: Client, message: Message):
    if not message.from_user or not is_admin_sync(message.from_user.id):
        return await message.reply_text(" <b>ᴀᴅᴍɪɴꜱ ᴏɴʟʏ!</b>", parse_mode=enums.ParseMode.HTML)

    if not message.reply_to_message:
        return await message.reply_text(
            " <b>ʀᴇᴘʟʏ ᴛᴏ ᴀ ᴍᴇꜱꜱᴀɢᴇ ᴛᴏ ʙʀᴏᴀᴅᴄᴀꜱᴛ ɪᴛ ᴛᴏ ᴀʟʟ ᴄᴏɴɴᴇᴄᴛᴇᴅ ᴄʜᴀɴɴᴇʟꜱ!</b>",
            parse_mode=enums.ParseMode.HTML,
        )

    channels = await db.get_all_channels()
    b_msg = message.reply_to_message
    total_chnls = len(channels)

    if total_chnls == 0:
        return await message.reply_text("ℹ <b>ɴᴏ ᴄᴏɴɴᴇᴄᴛᴇᴅ ᴄʜᴀɴɴᴇʟꜱ ꜰᴏᴜɴᴅ ɪɴ ᴅᴀᴛᴀʙᴀꜱᴇ.</b>", parse_mode=enums.ParseMode.HTML)

    sts = await message.reply_text(
        f" <b>ᴄʜᴀɴɴᴇʟ ʙʀᴏᴀᴅᴄᴀꜱᴛ ɪɴɪᴛɪᴀᴛᴇᴅ...</b>\n"
        f" <b>ᴛᴀʀɢᴇᴛ ᴄʜᴀɴɴᴇʟꜱ:</b> <code>{total_chnls}</code>",
        reply_markup=_cancel_kb(message.id),
        parse_mode=enums.ParseMode.HTML,
    )
    _ACTIVE_BROADCASTS[message.id] = True
    start_time = time.time()
    done = failed = success = 0
    cancelled = False
    sem = asyncio.Semaphore(10)

    async def _send_chnl(ch_doc):
        cid = int(ch_doc.get("chat_id") or ch_doc.get("id") or 0)
        if not cid:
            return False, "Error"
        async with sem:
            return await broadcast_messages(cid, b_msg, is_chat=True)

    try:
        batch_size = 20
        for idx in range(0, total_chnls, batch_size):
            if not _ACTIVE_BROADCASTS.get(message.id, False):
                cancelled = True
                break
            chunk = channels[idx : idx + batch_size]
            results = await asyncio.gather(*(_send_chnl(c) for c in chunk), return_exceptions=True)
            for res in results:
                done += 1
                if not isinstance(res, BaseException) and isinstance(res, tuple) and res[0]:
                    success += 1
                else:
                    failed += 1
            pct = (done / total_chnls) * 100.0
            await safe_edit_message(
                sts,
                f" <b>ᴄʜᴀɴɴᴇʟ ʙʀᴏᴀᴅᴄᴀꜱᴛ ᴘʀᴏɢʀᴇꜱs</b> \n"
                f"<code>[{make_progress_bar(pct)}] {pct:.1f}%</code>\n"
                f"━━━━━━━━━━━━━━━━━━━━━━\n"
                f" <b>ᴛᴏᴛᴀʟ ᴄʜᴀɴɴᴇʟꜱ:</b> <code>{total_chnls}</code>\n"
                f" <b>ᴄᴏᴍᴘʟᴇᴛᴇᴅ:</b> <code>{done} / {total_chnls}</code>\n"
                f" <b>ꜱᴜᴄᴄᴇꜱs:</b> <code>{success}</code> │  <b>ꜰᴀɪʟᴇᴅ:</b> <code>{failed}</code>",
                reply_markup=_cancel_kb(message.id),
                parse_mode=enums.ParseMode.HTML,
            )
    finally:
        _ACTIVE_BROADCASTS.pop(message.id, None)

    time_taken = datetime.timedelta(seconds=int(time.time() - start_time))
    await db.update_bot_config({"total_broadcasts": int((await db.get_bot_config()).get("total_broadcasts", 0)) + 1})
    header = " <b>ᴄʜᴀɴɴᴇʟ ʙʀᴏᴀᴅᴄᴀꜱᴛ ᴄᴀɴᴄᴇʟʟᴇᴅ!</b>" if cancelled else " <b>ᴄʜᴀɴɴᴇʟ ʙʀᴏᴀᴅᴄᴀꜱᴛ ᴄᴏᴍᴘʟᴇᴛᴇᴅ!</b> "
    await safe_edit_message(
        sts,
        f"{header}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"⏱ <b>ᴛɪᴍᴇ ᴛᴀᴋᴇɴ:</b> <code>{time_taken}</code>\n"
        f" <b>ᴛᴏᴛᴀʟ ᴄʜᴀɴɴᴇʟꜱ:</b> <code>{total_chnls}</code>\n"
        f" <b>ᴄᴏᴍᴘʟᴇᴛᴇᴅ:</b> <code>{done} / {total_chnls}</code>\n"
        f" <b>ꜱᴜᴄᴄᴇꜱs:</b> <code>{success}</code>\n"
        f" <b>ꜰᴀɪʟᴇᴅ:</b> <code>{failed}</code>",
        parse_mode=enums.ParseMode.HTML,
    )
