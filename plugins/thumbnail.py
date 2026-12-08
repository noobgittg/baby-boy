from info import COMMAND_PREFIXES
from pyrogram import Client, enums, filters
from pyrogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery
from config import Config
from plugins.core_db import user_repo
from plugins.core_utils import to_smallcaps, format_watermark, is_valid_url, make_link_preview_options
from utils import format_watermark_html, safe_edit_message


@Client.on_message(filters.private & filters.photo)
async def auto_save_photo_as_thumb(client: Client, message: Message):
    """Automatically saves any photo sent in private chat as the user's custom thumbnail."""
    if not message.from_user or not message.photo:
        return
    user_id = message.from_user.id
    photo_obj = message.photo[-1] if isinstance(message.photo, list) else message.photo
    thumb_id = getattr(photo_obj, "file_id", None)
    if not thumb_id:
        return
    await user_repo.update_user(user_id, {"thumb_id": thumb_id})
    buttons = [
        [
            InlineKeyboardButton(f"🖼️ {to_smallcaps('view thumb')}", callback_data="settings_view_thumb"),
            InlineKeyboardButton(f"🗑️ {to_smallcaps('delete thumb')}", callback_data="thumb_del_cb")
        ],
        [
            InlineKeyboardButton(f"⚙️ {to_smallcaps('settings')}", callback_data="nav_settings"),
            InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home")
        ]
    ]
    await message.reply_text(
        f" <b>{to_smallcaps('auto thumbnail saved')}</b> \n\n"
        f" <b>{to_smallcaps('your photo has been automatically saved as your custom thumbnail!')}</b>\n\n"
        f" {to_smallcaps('it will be applied to all your renamed and compressed videos.')}"
        f"{format_watermark()}",
        reply_markup=InlineKeyboardMarkup(buttons),
        quote=True
    )


@Client.on_message(filters.private & filters.command(["setthumb"], prefixes=COMMAND_PREFIXES))
async def set_thumb_handler(client: Client, message: Message):
    user_id = message.from_user.id
    if message.reply_to_message and message.reply_to_message.photo:
        r_photo = message.reply_to_message.photo[-1] if isinstance(message.reply_to_message.photo, list) else message.reply_to_message.photo
        thumb_id = getattr(r_photo, "file_id", None)
        await user_repo.update_user(user_id, {"thumb_id": thumb_id})
        return await message.reply_text(
            f" <b>{to_smallcaps('thumbnail updated')}</b> \n\n"
            f" <b>{to_smallcaps('custom thumbnail saved successfully!')}</b>\n\n"
            f" {to_smallcaps('this thumbnail will be automatically applied to all your renamed and compressed videos.')}"
            f"{format_watermark()}"
        )

    if len(message.command) > 1:
        url = message.text.split(None, 1)[1].strip()
        if not is_valid_url(url):
            return await message.reply_text(
                f" <b>{to_smallcaps('invalid image url provided!')}</b>\n\n"
                f"• {to_smallcaps('please provide a valid http/https direct image link.')}"
                f"{format_watermark()}"
            )
        await user_repo.update_user(user_id, {"tham_url": url})
        return await message.reply_text(
            f" <b>{to_smallcaps('tham_url updated')}</b> \n\n"
            f" <b>{to_smallcaps('automatic tham_url updated successfully!')}</b>\n\n"
            f"•  <b>{to_smallcaps('cached url')}</b> : <code>{url}</code>"
            f"{format_watermark()}"
        )

    await message.reply_text(
        f" <b>{to_smallcaps('thumbnail manager guide')}</b> \n\n"
        f"•  <b>{to_smallcaps('auto photo')}</b> : {to_smallcaps('just send any photo directly to set it as your thumbnail!')}\n"
        f"•  <b>{to_smallcaps('reply photo')}</b> : {to_smallcaps('reply to any photo with')} <code>/setthumb</code>.\n"
        f"•  <b>{to_smallcaps('via url')}</b> : <code>/setthumb [image_direct_url]</code>\n"
        f"•  <b>{to_smallcaps('view active thumbnail')}</b> : <code>/thumb</code>\n"
        f"•  <b>{to_smallcaps('delete custom thumbnail')}</b> : <code>/delthumb</code>"
        f"{format_watermark()}"
    )


@Client.on_message(filters.private & filters.command(["thumb"], prefixes=COMMAND_PREFIXES))
async def view_thumb_handler(client: Client, message: Message):
    user_id = message.from_user.id
    u = await user_repo.get_user(user_id)
    thumb_id = u.get("thumb_id") if u else None

    if thumb_id:
        buttons = [
            [
                InlineKeyboardButton(f"🗑️ {to_smallcaps('delete thumbnail')}", callback_data="thumb_del_cb"),
            ],
            [
                InlineKeyboardButton(f"🔙 {to_smallcaps('back to settings')}", callback_data="nav_settings"),
                InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home")
            ]
        ]
        await message.reply_photo(
            photo=thumb_id,
            caption=(
                f" <b>{to_smallcaps('your active custom thumbnail')}</b> \n\n"
                f"•  <b>{to_smallcaps('status')}</b> : <code>{to_smallcaps('custom photo active')}</code>\n"
                f"•  <b>{to_smallcaps('auto-apply')}</b> : <code>{to_smallcaps('enabled for rename & compress')}</code>"
                f"{format_watermark()}"
            ),
            reply_markup=InlineKeyboardMarkup(buttons)
        )
    else:
        tham_url = (u.get("tham_url") if u else None) or Config.THAM_URL
        buttons = [
            [
                InlineKeyboardButton(f"⚙️ {to_smallcaps('settings')}", callback_data="nav_settings"),
                InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home")
            ]
        ]
        await message.reply_text(
            f" <b>{to_smallcaps('your thumbnail status')}</b> \n\n"
            f"ℹ <b>{to_smallcaps('no custom photo thumbnail set.')}</b>\n\n"
            f"•  <b>{to_smallcaps('automatic tham_url fallback')}</b> :\n<code>{tham_url}</code>\n\n"
            f" {to_smallcaps('simply send any photo to set a custom thumbnail!')}"
            f"{format_watermark()}",
            reply_markup=InlineKeyboardMarkup(buttons),
            link_preview_options=make_link_preview_options(True)
        )


@Client.on_message(filters.private & filters.command(["delthumb"], prefixes=COMMAND_PREFIXES))
async def del_thumb_handler(client: Client, message: Message):
    user_id = message.from_user.id
    await user_repo.update_user(user_id, {"thumb_id": None})
    await message.reply_text(
        f" <b>{to_smallcaps('thumbnail deleted')}</b> \n\n"
        f" <b>{to_smallcaps('your custom thumbnail has been deleted.')}</b>"
        f"{format_watermark()}",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton(f"⚙️ {to_smallcaps('settings')}", callback_data="nav_settings"),
            InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home")
        ]])
    )


@Client.on_callback_query(filters.regex(r"^thumb_del_cb$"))
async def thumb_del_callback(client: Client, query: CallbackQuery):
    await user_repo.update_user(query.from_user.id, {"thumb_id": None})
    await query.answer(to_smallcaps("thumbnail deleted!"), show_alert=True)
    buttons = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(f"🔙 {to_smallcaps('back to settings')}", callback_data="nav_settings"),
            InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home"),
        ]
    ])
    await safe_edit_message(
        query.message,
        f" <b>{to_smallcaps('thumbnail deleted')}</b> \n\n"
        f" <b>{to_smallcaps('your custom thumbnail has been deleted.')}</b>"
        f"{format_watermark_html()}",
        reply_markup=buttons,
        parse_mode=enums.ParseMode.HTML,
    )
