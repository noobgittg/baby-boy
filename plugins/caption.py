from info import COMMAND_PREFIXES
import html
from pyrogram import Client, enums, filters
from pyrogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery
from plugins.core_db import user_repo
from plugins.core_utils import to_smallcaps, format_watermark, safe_edit_text, safe_reply_text, make_link_preview_options


@Client.on_message(filters.private & filters.command(["autocaption"], prefixes=COMMAND_PREFIXES))
async def toggle_autocaption_cmd(client: Client, message: Message):
    if not message.from_user:
        return
    user = await user_repo.get_or_create(message.from_user.id, message.from_user.first_name, message.from_user.username)
    if len(message.command) > 1:
        arg = message.command[1].strip().lower()
        enabled = arg in ("on", "true", "1", "yes", "enable")
    else:
        enabled = not bool(user.get("auto_caption", True))
    await user_repo.update_user(message.from_user.id, {"auto_caption": enabled})
    state = "🟢 ᴇɴᴀʙʟᴇᴅ" if enabled else "🔴 ᴅɪꜱᴀʙʟᴇᴅ"
    tbtn = f"🔴 {to_smallcaps('disable auto-caption')}" if enabled else f"🟢 {to_smallcaps('enable auto-caption')}"
    await safe_reply_text(message,
        f"📝 <b>{to_smallcaps('auto-caption mode')}</b>\n\n"
        f"<blockquote>🔹 <b>{to_smallcaps('status')}</b> : <code>{state}</code></blockquote>\n\n"
        f"💡 <i>{to_smallcaps('use /setcaption to define a template, or tap below to toggle auto-caption.')}</i>"
        f"{format_watermark()}",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton(tbtn, callback_data="caption_toggle_cb")],
            [
                InlineKeyboardButton(f"⚙️ {to_smallcaps('settings')}", callback_data="nav_settings"),
                InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home")
            ]
        ])
    )


@Client.on_callback_query(filters.regex(r"^caption_toggle_cb$"))
async def caption_toggle_callback(client: Client, query: CallbackQuery):
    u = await user_repo.get_or_create(query.from_user.id, query.from_user.first_name, query.from_user.username)
    enabled = not bool(u.get("auto_caption", True))
    await user_repo.update_user(query.from_user.id, {"auto_caption": enabled})
    state = "🟢 ᴇɴᴀʙʟᴇᴅ" if enabled else "🔴 ᴅɪꜱᴀʙʟᴇᴅ"
    tbtn = f"🔴 {to_smallcaps('disable auto-caption')}" if enabled else f"🟢 {to_smallcaps('enable auto-caption')}"
    await query.answer(to_smallcaps(f"auto-caption {'enabled' if enabled else 'disabled'}!"))
    await safe_edit_text(
        query.message,
        f"📝 <b>{to_smallcaps('auto-caption mode')}</b>\n\n"
        f"<blockquote>🔹 <b>{to_smallcaps('status')}</b> : <code>{state}</code></blockquote>\n\n"
        f"💡 <i>{to_smallcaps('use /setcaption to define a template, or tap below to toggle auto-caption.')}</i>"
        f"{format_watermark()}",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton(tbtn, callback_data="caption_toggle_cb")],
            [
                InlineKeyboardButton(f"⚙️ {to_smallcaps('settings')}", callback_data="nav_settings"),
                InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home")
            ]
        ])
    )

@Client.on_message(filters.private & filters.command(["setcaption"], prefixes=COMMAND_PREFIXES))
async def set_caption_handler(client: Client, message: Message):
    if len(message.command) < 2:
        help_text = (
            f"📝 <b>{to_smallcaps('dynamic caption templating guide')}</b>\n\n"
            f"•  <b>{to_smallcaps('usage')}</b> : <code>/setcaption [template]</code>\n\n"
            f"•  <b>{to_smallcaps('supported dynamic variables')}</b> :\n"
            f"  • <code>{'{filename}'}</code> : {to_smallcaps('file name (e.g. movie.mkv)')}\n"
            f"  • <code>{'{filesize}'}</code> : {to_smallcaps('human-readable size (e.g. 1.25 GB)')}\n"
            f"  • <code>{'{duration}'}</code> : {to_smallcaps('video length (e.g. 02:15:30)')}\n"
            f"  • <code>{'{language}'}</code> : {to_smallcaps('audio languages')}\n"
            f"  • <code>{'{audio_track}'}</code> : {to_smallcaps('audio codec & channels')}\n"
            f"  • <code>{'{ext}'}</code> : {to_smallcaps('file extension (e.g. mp4, mkv)')}\n"
            f"  • <code>{'{original_caption}'}</code> : {to_smallcaps('original media caption')}\n"
            f"  • <code>{'{date}'}</code> : {to_smallcaps('current utc timestamp')}\n\n"
            f"•  <b>{to_smallcaps('example template')}</b> :\n"
            f"<code> {to_smallcaps('file')}: {{filename}}\\n {to_smallcaps('size')}: {{filesize}}\\n⏱ {to_smallcaps('time')}: {{duration}}</code>"
            f"{format_watermark()}"
        )
        return await safe_reply_text(message, help_text)

    caption = message.text.split(None, 1)[1].strip()
    if not caption:
        return await safe_reply_text(message, 
            f"⚠️ <b>{to_smallcaps('caption template cannot be empty.')}</b>{format_watermark()}"
        )
    if len(caption) > 900:
        return await safe_reply_text(message, 
            f"⚠️ <b>{to_smallcaps('caption template is too long (maximum 900 characters).')}</b>{format_watermark()}"
        )
    await user_repo.update_user(message.from_user.id, {"custom_caption": caption, "auto_caption": True})
    await safe_reply_text(message, 
        f"✅ <b>{to_smallcaps('custom caption saved')}</b>\n\n"
        f"✨ <b>{to_smallcaps('your template has been saved successfully!')}</b>\n\n"
        f"<blockquote>📄 <b>{to_smallcaps('preview')}</b> :\n<code>{html.escape(caption)}</code></blockquote>\n\n"
        f"💡 <i>{to_smallcaps('this caption will be automatically applied to all renamed & compressed files.')}</i>"
        f"{format_watermark()}",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton(f"⚙️ {to_smallcaps('settings')}", callback_data="nav_settings"),
            InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home")
        ]])
    )

@Client.on_message(filters.private & filters.command(["addcaption"], prefixes=COMMAND_PREFIXES))
async def add_caption_to_list(client: Client, message: Message):
    if not message.from_user:
        return
    if len(message.command) < 2:
        return await safe_reply_text(message, 
            f"➕ <b>{to_smallcaps('add to cap[] queue')}</b>\n\n"
            f"•  <b>{to_smallcaps('usage')}</b> : <code>/addcaption [template]</code>\n\n"
            f" {to_smallcaps('adds a new template to your dynamic captions list.')}"
            f"{format_watermark()}"
        )
    caption = message.text.split(None, 1)[1].strip()
    if not caption or len(caption) > 900:
        return await safe_reply_text(message,
            f"⚠️ <b>{to_smallcaps('caption must be 1–900 characters.')}</b>{format_watermark()}"
        )
    await user_repo.add_caption(message.from_user.id, caption)
    await user_repo.update_user(message.from_user.id, {"auto_caption": True})
    await safe_reply_text(message, 
        f"✅ <b>{to_smallcaps('caption added')}</b>\n\n"
        f"✨ <b>{to_smallcaps('added to your dynamic captions list (cap[])!')}</b>\n\n"
        f"<blockquote>📄 <b>{to_smallcaps('template')}</b> :\n<code>{html.escape(caption)}</code></blockquote>"
        f"{format_watermark()}"
    )

@Client.on_message(filters.private & filters.command(["caption"], prefixes=COMMAND_PREFIXES))
async def view_caption_handler(client: Client, message: Message):
    u = await user_repo.get_user(message.from_user.id)
    c = u.get("custom_caption") if u else None
    cap_list = u.get("captions_list", []) if u else []

    text = f"📝 <b>{to_smallcaps('your caption settings')}</b>\n\n"
    if c:
        text += f"<blockquote>📌 <b>{to_smallcaps('active caption template')}</b> :\n<code>{html.escape(str(c))}</code></blockquote>\n\n"
    else:
        text += f"<blockquote>📌 <b>{to_smallcaps('active caption template')}</b> : <code>{to_smallcaps('default (fallback to file caption)')}</code></blockquote>\n\n"

    if cap_list:
        text += f" <b>{to_smallcaps('saved dynamic captions (cap[])')}</b> :\n"
        for i, cap in enumerate(cap_list, 1):
            text += f"  {i}. <code>{html.escape(str(cap))}</code>\n"
        text += "\n"

    text += f" {to_smallcaps('use')} <code>/setcaption [template]</code> {to_smallcaps('to update or')} <code>/delcaption</code> {to_smallcaps('to reset.')}"
    text += format_watermark()

    buttons = [
        [
            InlineKeyboardButton(f"📝 {to_smallcaps('reset captions')}", callback_data="caption_reset_cb"),
        ],
        [
            InlineKeyboardButton(f"🔙 {to_smallcaps('back to settings')}", callback_data="nav_settings"),
            InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home")
        ]
    ]
    await safe_reply_text(message, text, reply_markup=InlineKeyboardMarkup(buttons), link_preview_options=make_link_preview_options(True))

@Client.on_message(filters.private & filters.command(["delcaption"], prefixes=COMMAND_PREFIXES))
async def del_caption_handler(client: Client, message: Message):
    await user_repo.update_user(message.from_user.id, {"custom_caption": None, "captions_list": []})
    await safe_reply_text(message, 
        f"🗑️ <b>{to_smallcaps('captions reset')}</b>\n\n"
        f"✅ <b>{to_smallcaps('all custom captions have been reset to default!')}</b>"
        f"{format_watermark()}",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton(f"⚙️ {to_smallcaps('settings')}", callback_data="nav_settings"),
            InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home")
        ]])
    )

@Client.on_callback_query(filters.regex(r"^caption_reset_cb$"))
async def caption_reset_callback(client: Client, query: CallbackQuery):
    await user_repo.update_user(query.from_user.id, {"custom_caption": None, "captions_list": []})
    await query.answer(to_smallcaps("captions reset!"), show_alert=True)
    await safe_edit_text(query.message, 
        f"🗑️ <b>{to_smallcaps('captions reset')}</b>\n\n"
        f"✅ <b>{to_smallcaps('all your custom captions have been reset to default.')}</b>"
        f"{format_watermark()}",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton(f"🔙 {to_smallcaps('back to settings')}", callback_data="nav_settings"),
            InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home")
        ]])
    )
