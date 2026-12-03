import asyncio
import html
import logging
import time
from typing import Dict, Set

from pyrogram import Client, enums, filters
from pyrogram.errors import FloodWait
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message, CallbackQuery

from database.users_chats_db import db
from info import COMMAND_PREFIXES
from utils import get_readable_time, is_chat_or_global_admin, safe_edit_message
from plugins.help_desk_features import verify_group_and_permissions

logger = logging.getLogger("GokuAfkExtras")

_ACTIVE_TAGALL_CHATS: Set[int] = set()


@Client.on_message(filters.command("afk", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def set_afk_cmd(client: Client, message: Message):
    """Set user status as AFK (Away From Keyboard) with an optional reason."""
    if not message.from_user:
        return
    msg_txt = getattr(message, "text", None) or getattr(message, "caption", None) or ""
    reason = msg_txt.split(None, 1)[1].strip() if len(msg_txt.split(None, 1)) > 1 else "𝐛𝐮s𝐲 / 𝐚𝐰𝐚𝐲 𝐟𝐫𝐨𝐦 𝐤𝐞𝐲𝐛𝐨𝐚𝐫𝐝"
    await db.set_afk(message.from_user.id, reason)
    await message.reply_text(
        f" <b>{message.from_user.mention} 𝐢s 𝐧𝐨𝐰 𝐚𝐟𝐤!</b>\n"
        f" <b>𝐫𝐞𝐚s𝐨𝐧:</b> <code>{html.escape(reason[:180])}</code>",
        quote=True,
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_message(filters.group & filters.incoming & ~filters.service, group=6)
async def afk_watchdog(client: Client, message: Message):
    """Monitor incoming group messages to clear sender AFK or notify when an AFK user is mentioned/replied to."""
    if message.from_user and not message.from_user.is_bot:
        cmd_word = (message.text or "").split()[0].lower().lstrip("/!.") if message.text else ""
        if cmd_word != "afk":
            prev_afk = await db.clear_afk(message.from_user.id)
            if prev_afk:
                dur = get_readable_time(time.time() - float(prev_afk.get("since", time.time())))
                try:
                    await message.reply_text(
                        f" <b>𝐰𝐞𝐥𝐜𝐨𝐦𝐞 𝐛𝐚𝐜𝐤 {message.from_user.mention}!</b> \n"
                        f"⏱ <i>𝐲𝐨𝐮 𝐰𝐞𝐫𝐞 𝐚𝐟𝐤 𝐟𝐨𝐫 <code>{dur}</code>.</i>",
                        quote=True,
                        parse_mode=enums.ParseMode.HTML,
                    )
                except Exception:
                    pass

    checked_ids: Set[int] = set()
    if message.reply_to_message and message.reply_to_message.from_user:
        ru = message.reply_to_message.from_user
        if not ru.is_bot and (not message.from_user or ru.id != message.from_user.id):
            checked_ids.add(ru.id)
            afk_doc = await db.get_afk(ru.id)
            if afk_doc:
                dur = get_readable_time(time.time() - float(afk_doc.get("since", time.time())))
                try:
                    await message.reply_text(
                        f" <b>{ru.mention} 𝐢s 𝐜𝐮𝐫𝐫𝐞𝐧𝐭𝐥𝐲 𝐚𝐟𝐤!</b>\n"
                        f"• <b>s𝐢𝐧𝐜𝐞:</b> <code>{dur} 𝐚𝐠𝐨</code>\n"
                        f"• <b>𝐫𝐞𝐚s𝐨𝐧:</b> <code>{html.escape(str(afk_doc.get('reason', '𝐛𝐮s𝐲')))}</code>",
                        quote=True,
                        parse_mode=enums.ParseMode.HTML,
                    )
                except Exception:
                    pass

    for ent in (message.entities or []):
        if ent.type == enums.MessageEntityType.TEXT_MENTION and ent.user and ent.user.id not in checked_ids:
            checked_ids.add(ent.user.id)
            afk_doc = await db.get_afk(ent.user.id)
            if afk_doc:
                dur = get_readable_time(time.time() - float(afk_doc.get("since", time.time())))
                try:
                    await message.reply_text(
                        f" <b>{ent.user.mention} 𝐢s 𝐜𝐮𝐫𝐫𝐞𝐧𝐭𝐥𝐲 𝐚𝐟𝐤!</b>\n"
                        f"• <b>s𝐢𝐧𝐜𝐞:</b> <code>{dur} 𝐚𝐠𝐨</code>\n"
                        f"• <b>𝐫𝐞𝐚s𝐨𝐧:</b> <code>{html.escape(str(afk_doc.get('reason', '𝐛𝐮s𝐲')))}</code>",
                        quote=True,
                        parse_mode=enums.ParseMode.HTML,
                    )
                except Exception:
                    pass


@Client.on_message(filters.command(["tagall", "mentionall", "utag"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def tag_all_cmd(client: Client, message: Message):
    """Mention group members in batches of 5 with FloodWait protection."""
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, require_bot_admin=False, allow_channel=False
    )
    if not ok:
        return

    chat_id = message.chat.id
    if chat_id in _ACTIVE_TAGALL_CHATS:
        return await message.reply_text(
            " <b>𝐚 𝐭𝐚𝐠-𝐚𝐥𝐥 s𝐞ss𝐢𝐨𝐧 𝐢s 𝐚𝐥𝐫𝐞𝐚𝐝𝐲 𝐫𝐮𝐧𝐧𝐢𝐧𝐠 𝐢𝐧 𝐭𝐡𝐢s 𝐠𝐫𝐨𝐮𝐩!</b>\n"
            "<i>𝐮s𝐞 <code>/canceltag</code> 𝐭𝐨 s𝐭𝐨𝐩 𝐢𝐭.</i>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    note_text = ""
    if len(message.command) > 1:
        note_text = message.text.split(None, 1)[1].strip()
    elif message.reply_to_message:
        note_text = message.reply_to_message.text or message.reply_to_message.caption or ""
    if not note_text:
        note_text = " <b>𝐚𝐭𝐭𝐞𝐧𝐭𝐢𝐨𝐧 𝐞𝐯𝐞𝐫𝐲𝐨𝐧𝐞!</b>"

    _ACTIVE_TAGALL_CHATS.add(chat_id)
    logger.info(" /tagall s𝐭𝐚𝐫𝐭𝐞𝐝 › 𝐜𝐡𝐚𝐭=%s 𝐚𝐝𝐦𝐢𝐧=%s", chat_id, message.from_user.id if message.from_user else 0)

    batch = []
    total_tagged = 0
    try:
        async for member in client.get_chat_members(chat_id):
            if chat_id not in _ACTIVE_TAGALL_CHATS:
                break
            u = member.user
            if not u or u.is_bot or u.is_deleted:
                continue
            batch.append(u.mention)
            total_tagged += 1
            if len(batch) == 5:
                try:
                    await client.send_message(
                        chat_id,
                        f" {note_text}\n\n" + " • ".join(batch),
                        parse_mode=enums.ParseMode.HTML,
                    )
                except FloodWait as fw:
                    await asyncio.sleep(int(getattr(fw, "value", 5)) + 1)
                batch.clear()
                await asyncio.sleep(2.2)

        if batch and chat_id in _ACTIVE_TAGALL_CHATS:
            await client.send_message(
                chat_id,
                f" {note_text}\n\n" + " • ".join(batch),
                parse_mode=enums.ParseMode.HTML,
            )
        await message.reply_text(
            f" <b>𝐭𝐚𝐠-𝐚𝐥𝐥 𝐜𝐨𝐦𝐩𝐥𝐞𝐭𝐞𝐝!</b> 𝐦𝐞𝐧𝐭𝐢𝐨𝐧𝐞𝐝 <code>{total_tagged}</code> 𝐦𝐞𝐦𝐛𝐞𝐫s.",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
    except Exception as e:
        logger.error(" /tagall 𝐞𝐫𝐫𝐨𝐫 › %s", e)
    finally:
        _ACTIVE_TAGALL_CHATS.discard(chat_id)


@Client.on_message(filters.command(["canceltag", "stoptag"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def cancel_tag_cmd(client: Client, message: Message):
    """Stop an active TagAll session in the group."""
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, require_bot_admin=False, allow_channel=False
    )
    if not ok:
        return
    if message.chat.id in _ACTIVE_TAGALL_CHATS:
        _ACTIVE_TAGALL_CHATS.discard(message.chat.id)
        await message.reply_text(" <b>𝐭𝐚𝐠-𝐚𝐥𝐥 s𝐞ss𝐢𝐨𝐧 s𝐭𝐨𝐩𝐩𝐞𝐝!</b>", quote=True, parse_mode=enums.ParseMode.HTML)
    else:
        await message.reply_text("ℹ <b>𝐧𝐨 𝐚𝐜𝐭𝐢𝐯𝐞 𝐭𝐚𝐠-𝐚𝐥𝐥 s𝐞ss𝐢𝐨𝐧 𝐢𝐧 𝐭𝐡𝐢s 𝐠𝐫𝐨𝐮𝐩.</b>", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command(["zombies", "clean_deleted", "autobannow"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def zombies_cleaner_cmd(client: Client, message: Message):
    """Scan for and ban/remove deleted/deactivated accounts ('Deleted Account') from a group."""
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, "can_restrict_members", "can_restrict_members", allow_channel=False
    )
    if not ok:
        return

    cmd = message.command[0].lower()
    clean_now = (cmd == "autobannow") or (len(message.command) > 1 and message.command[1].lower() in ("clean", "kick", "purge", "yes", "ban"))
    wait = await message.reply_text(" <b>s𝐜𝐚𝐧𝐧𝐢𝐧𝐠 𝐠𝐫𝐨𝐮𝐩 𝐟𝐨𝐫 𝐝𝐞𝐥𝐞𝐭𝐞𝐝 / 𝐝𝐞𝐚𝐜𝐭𝐢𝐯𝐚𝐭𝐞𝐝 𝐚𝐜𝐜𝐨𝐮𝐧𝐭s...</b>", quote=True, parse_mode=enums.ParseMode.HTML)

    zombie_ids = []
    total_scanned = 0
    try:
        async for m in client.get_chat_members(message.chat.id):
            total_scanned += 1
            if m.user and m.user.is_deleted:
                zombie_ids.append(m.user.id)
    except Exception as e:
        return await wait.edit_text(f" <b>s𝐜𝐚𝐧 𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)

    if not zombie_ids:
        await db.update_helpdesk_config(
            message.chat.id,
            {
                "autoban_stats": {
                    "scanned": total_scanned,
                    "found": 0,
                    "banned": 0,
                    "timestamp": time.time(),
                    "admin_id": message.from_user.id if message.from_user else 0,
                }
            },
        )
        return await wait.edit_text(
            f" <b>𝐠𝐫𝐨𝐮𝐩 𝐢s 𝐜𝐥𝐞𝐚𝐧! 𝐧𝐨 𝐝𝐞𝐥𝐞𝐭𝐞𝐝 𝐚𝐜𝐜𝐨𝐮𝐧𝐭s 𝐟𝐨𝐮𝐧𝐝.</b> (s𝐜𝐚𝐧𝐧𝐞𝐝: <code>{total_scanned}</code>)",
            parse_mode=enums.ParseMode.HTML,
        )

    if not clean_now:
        btn = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(f" 𝐛𝐚𝐧 {len(zombie_ids)} 𝐝𝐞𝐥𝐞𝐭𝐞𝐝 𝐚𝐜𝐜𝐨𝐮𝐧𝐭s", callback_data="xtra|clean_zombies"),
                InlineKeyboardButton(" 𝐜𝐚𝐧𝐜𝐞𝐥", callback_data="close_data"),
            ]
        ])
        return await wait.edit_text(
            f" <b>𝐟𝐨𝐮𝐧𝐝 <code>{len(zombie_ids)}</code> 𝐝𝐞𝐥𝐞𝐭𝐞𝐝 𝐚𝐜𝐜𝐨𝐮𝐧𝐭(s) (𝐨𝐮𝐭 𝐨𝐟 <code>{total_scanned}</code> s𝐜𝐚𝐧𝐧𝐞𝐝)!</b>\n\n"
            "<i>𝐭𝐚𝐩 𝐛𝐞𝐥𝐨𝐰 𝐨𝐫 𝐮s𝐞 <code>/autobannow</code> 𝐭𝐨 𝐛𝐚𝐧 𝐭𝐡𝐞𝐦:</i>",
            reply_markup=btn,
            parse_mode=enums.ParseMode.HTML,
        )

    banned = 0
    for zid in zombie_ids:
        try:
            await client.ban_chat_member(message.chat.id, zid)
            await asyncio.sleep(0.2)
            if cmd != "autobannow":
                await client.unban_chat_member(message.chat.id, zid)
            banned += 1
        except Exception:
            pass
    await db.update_helpdesk_config(
        message.chat.id,
        {
            "autoban_stats": {
                "scanned": total_scanned,
                "found": len(zombie_ids),
                "banned": banned,
                "timestamp": time.time(),
                "admin_id": message.from_user.id if message.from_user else 0,
            }
        },
    )
    logger.info(" /%s 𝐜𝐨𝐦𝐩𝐥𝐞𝐭𝐞𝐝 › 𝐜𝐡𝐚𝐭=%s s𝐜𝐚𝐧𝐧𝐞𝐝=%s 𝐛𝐚𝐧𝐧𝐞𝐝=%s", cmd, message.chat.id, total_scanned, banned)
    await wait.edit_text(
        f" <b>𝐚𝐮𝐭𝐨-𝐛𝐚𝐧 s𝐜𝐚𝐧 𝐜𝐨𝐦𝐩𝐥𝐞𝐭𝐞!</b>\n"
        f"•  <b>s𝐜𝐚𝐧𝐧𝐞𝐝:</b> <code>{total_scanned}</code>\n"
        f"•  <b>𝐝𝐞𝐥𝐞𝐭𝐞𝐝/𝐝𝐞𝐚𝐜𝐭𝐢𝐯𝐚𝐭𝐞𝐝 𝐛𝐚𝐧𝐧𝐞𝐝:</b> <code>{banned}</code>",
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_message(filters.command("autobanstats", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def autoban_stats_cmd(client: Client, message: Message):
    """Show the latest auto-ban scan result for the group."""
    if message.chat.type not in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP):
        return await message.reply_text(" <b>𝐮s𝐞 <code>/autobanstats</code> 𝐢𝐧s𝐢𝐝𝐞 𝐚 𝐠𝐫𝐨𝐮𝐩!</b>", quote=True, parse_mode=enums.ParseMode.HTML)
    cfg = await db.get_helpdesk_config(message.chat.id)
    st = cfg.get("autoban_stats") or {}
    if not st or not st.get("timestamp"):
        return await message.reply_text(
            "ℹ <b>𝐧𝐨 𝐚𝐮𝐭𝐨-𝐛𝐚𝐧 s𝐜𝐚𝐧 𝐡𝐚s 𝐛𝐞𝐞𝐧 𝐫𝐮𝐧 𝐢𝐧 𝐭𝐡𝐢s 𝐠𝐫𝐨𝐮𝐩 𝐲𝐞𝐭.</b>\n"
            " <i>𝐫𝐮𝐧 <code>/autobannow</code> 𝐭𝐨 s𝐜𝐚𝐧 𝐚𝐧𝐝 𝐛𝐚𝐧 𝐝𝐞𝐥𝐞𝐭𝐞𝐝/𝐝𝐞𝐚𝐜𝐭𝐢𝐯𝐚𝐭𝐞𝐝 𝐚𝐜𝐜𝐨𝐮𝐧𝐭s!</i>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
    ago = get_readable_time(max(0, time.time() - float(st.get("timestamp", time.time()))))
    await message.reply_text(
        f" <b>𝐥𝐚𝐭𝐞s𝐭 𝐚𝐮𝐭𝐨-𝐛𝐚𝐧 s𝐜𝐚𝐧 s𝐭𝐚𝐭s — {html.escape(message.chat.title or 'Group')}</b> \n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"•  <b>𝐦𝐞𝐦𝐛𝐞𝐫s s𝐜𝐚𝐧𝐧𝐞𝐝:</b> <code>{st.get('scanned', 0)}</code>\n"
        f"•  <b>𝐝𝐞𝐥𝐞𝐭𝐞𝐝 𝐟𝐨𝐮𝐧𝐝:</b> <code>{st.get('found', 0)}</code>\n"
        f"•  <b>𝐚𝐜𝐜𝐨𝐮𝐧𝐭s 𝐛𝐚𝐧𝐧𝐞𝐝:</b> <code>{st.get('banned', 0)}</code>\n"
        f"• ⏱ <b>𝐥𝐚s𝐭 s𝐜𝐚𝐧:</b> <code>{ago} 𝐚𝐠𝐨</code>",
        quote=True,
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_callback_query(filters.regex(r"^xtra\|clean_zombies$"))
async def clean_zombies_cb(client: Client, query: CallbackQuery):
    chat_id = query.message.chat.id if query.message else 0
    uid = query.from_user.id if query.from_user else 0
    if not await is_chat_or_global_admin(client, chat_id, user_id=uid):
        return await query.answer(" 𝐚𝐝𝐦𝐢𝐧s 𝐨𝐧𝐥𝐲!", show_alert=True)

    await query.answer(" 𝐜𝐥𝐞𝐚𝐧𝐢𝐧𝐠 𝐳𝐨𝐦𝐛𝐢𝐞s...")
    kicked = 0
    try:
        async for m in client.get_chat_members(chat_id):
            if m.user and m.user.is_deleted:
                try:
                    await client.ban_chat_member(chat_id, m.user.id)
                    await asyncio.sleep(0.2)
                    await client.unban_chat_member(chat_id, m.user.id)
                    kicked += 1
                except Exception:
                    pass
    except Exception:
        pass
    await safe_edit_message(
        query.message,
        f" <b>s𝐮𝐜𝐜𝐞ss𝐟𝐮𝐥𝐥𝐲 𝐫𝐞𝐦𝐨𝐯𝐞𝐝 <code>{kicked}</code> 𝐝𝐞𝐥𝐞𝐭𝐞𝐝 𝐚𝐜𝐜𝐨𝐮𝐧𝐭s!</b>",
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_message(filters.command(["bots", "botlist"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def list_group_bots_cmd(client: Client, message: Message):
    """List all bots present in the group or channel."""
    if message.chat.type not in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP, enums.ChatType.CHANNEL):
        return await message.reply_text(" <b>𝐮s𝐞 <code>/bots</code> 𝐢𝐧s𝐢𝐝𝐞 𝐚 𝐠𝐫𝐨𝐮𝐩 𝐨𝐫 𝐜𝐡𝐚𝐧𝐧𝐞𝐥!</b>", quote=True, parse_mode=enums.ParseMode.HTML)

    bots = []
    try:
        async for m in client.get_chat_members(message.chat.id):
            if m.user and m.user.is_bot:
                badge = " [𝐚𝐝𝐦𝐢𝐧]" if m.status in (enums.ChatMemberStatus.ADMINISTRATOR, enums.ChatMemberStatus.OWNER) else ""
                bots.append(f"• {badge} {m.user.mention} (<code>@{m.user.username or 'bot'}</code>)")
    except Exception as e:
        return await message.reply_text(f" <b>𝐞𝐫𝐫𝐨𝐫:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)

    await message.reply_text(
        f" <b>𝐛𝐨𝐭s 𝐢𝐧 {html.escape(message.chat.title or 'Chat')} ({len(bots)}):</b> \n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        + ("\n".join(bots[:60]) if bots else "𝐧𝐨 𝐛𝐨𝐭s 𝐟𝐨𝐮𝐧𝐝."),
        quote=True,
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_message(filters.command(["poll", "cpoll"], prefixes=COMMAND_PREFIXES))
async def create_poll_cmd(client: Client, message: Message):
    """Create an interactive Telegram poll in the group or channel."""
    ok, _, _, _ = await verify_group_and_permissions(
        client, message, require_bot_admin=False, allow_channel=True
    )
    if not ok:
        return

    raw = message.text.split(None, 1)[1].strip() if message.text and len(message.text.split(None, 1)) > 1 else ""
    parts = [p.strip() for p in raw.split("|") if p.strip()]
    if len(parts) < 3:
        return await message.reply_text(
            " <b>𝐮s𝐚𝐠𝐞:</b> <code>/poll Question | Option 1 | Option 2 | Option 3</code>\n"
            "<i>(𝐩𝐫𝐨𝐯𝐢𝐝𝐞 𝐚 𝐪𝐮𝐞s𝐭𝐢𝐨𝐧 𝐚𝐧𝐝 2–10 𝐨𝐩𝐭𝐢𝐨𝐧s s𝐞𝐩𝐚𝐫𝐚𝐭𝐞𝐝 𝐛𝐲 <code>|</code>)</i>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    question = parts[0][:255]
    raw_options = [o[:100] for o in parts[1:11]]
    try:
        from pyrogram.types import InputPollOption
        options = [InputPollOption(text=o) for o in raw_options]
    except ImportError:
        class _PollOpt(str):
            def __new__(cls, v: str):
                obj = super().__new__(cls, v)
                obj.text = v
                obj.entities = []
                return obj
        options = [_PollOpt(o) for o in raw_options]
    try:
        await client.send_poll(
            message.chat.id,
            question=question,
            options=options,
            is_anonymous=False if message.chat.type != enums.ChatType.CHANNEL else True,
        )
        logger.info(" /poll 𝐜𝐫𝐞𝐚𝐭𝐞𝐝 › 𝐜𝐡𝐚𝐭=%s 𝐨𝐩𝐭𝐢𝐨𝐧s=%s", message.chat.id, len(options))
    except Exception as e:
        await message.reply_text(f" <b>𝐩𝐨𝐥𝐥 𝐞𝐫𝐫𝐨𝐫:</b> <code>{html.escape(str(e))}</code>", quote=True, parse_mode=enums.ParseMode.HTML)
