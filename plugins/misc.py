import ast
import html
import io
import json
import logging
import operator
from urllib.parse import quote_plus
try:
    import aiohttp
except ImportError:
    aiohttp = None
from pyrogram import Client, filters, enums
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton, Message
from info import COMMAND_PREFIXES
from utils import get_file_id
from plugins.webss_logs import paste_to_pasty
from plugins.help_desk_features import hd_info_cmd

logger = logging.getLogger("GokuMisc")

_SAFE_OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


def _safe_eval_math(node):
    if isinstance(node, ast.Expression):
        return _safe_eval_math(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_OPERATORS:
        left = _safe_eval_math(node.left)
        right = _safe_eval_math(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise ValueError("Exponent too large")
        return _SAFE_OPERATORS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_OPERATORS:
        return _SAFE_OPERATORS[type(node.op)](_safe_eval_math(node.operand))
    raise ValueError("Unsupported math expression")


@Client.on_message(filters.command(["whois", "uinfo"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def who_is_handler(client: Client, message: Message):
    """Unified user profile lookup delegating to Helpdesk hd_info_cmd without code duplication."""
    logger.info(" /whois 𝐢𝐧𝐯𝐨𝐤𝐞𝐝 › 𝐮s𝐞𝐫=%s 𝐜𝐡𝐚𝐭=%s", message.from_user.id if message.from_user else 0, message.chat.id)
    await hd_info_cmd(client, message)


@Client.on_message(filters.command(["stickerid", "fileid"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def sticker_file_id_cmd(client: Client, message: Message):
    """Inspect sticker_id, unique_id, and media file_id of any replied message."""
    if not message.reply_to_message:
        return await message.reply_text(
            " <b>𝐫𝐞𝐩𝐥𝐲 𝐭𝐨 𝐚 s𝐭𝐢𝐜𝐤𝐞𝐫 𝐨𝐫 𝐦𝐞𝐝𝐢𝐚 𝐟𝐢𝐥𝐞 𝐰𝐢𝐭𝐡 <code>/stickerid</code>!</b>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    finfo = get_file_id(message.reply_to_message)
    if not finfo:
        return await message.reply_text(
            " <b>𝐧𝐨 s𝐭𝐢𝐜𝐤𝐞𝐫 𝐨𝐫 𝐦𝐞𝐝𝐢𝐚 𝐟𝐨𝐮𝐧𝐝 𝐢𝐧 𝐭𝐡𝐞 𝐫𝐞𝐩𝐥𝐢𝐞𝐝 𝐦𝐞ss𝐚𝐠𝐞.</b>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    logger.info(" /stickerid › 𝐭𝐲𝐩𝐞=%s 𝐜𝐡𝐚𝐭=%s", finfo.message_type, message.chat.id)
    out = (
        f" <b>𝐦𝐞𝐝𝐢𝐚 &amp; s𝐭𝐢𝐜𝐤𝐞𝐫 𝐢𝐧s𝐩𝐞𝐜𝐭𝐨𝐫</b> \n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"• <b>𝐦𝐞𝐝𝐢𝐚 𝐭𝐲𝐩𝐞:</b> <code>{finfo.message_type}</code>\n"
        f"• <b>𝐟𝐢𝐥𝐞 𝐢𝐝:</b> <code>{finfo.file_id}</code>\n"
        f"• <b>𝐮𝐧𝐢𝐪𝐮𝐞 𝐢𝐝:</b> <code>{getattr(finfo, 'file_unique_id', '𝐧/𝐚')}</code>"
    )
    if getattr(finfo, "set_name", None):
        out += f"\n• <b>s𝐭𝐢𝐜𝐤𝐞𝐫 𝐩𝐚𝐜𝐤:</b> <code>{finfo.set_name}</code>"
    if getattr(finfo, "emoji", None):
        out += f"\n• <b>𝐞𝐦𝐨𝐣𝐢:</b> {finfo.emoji}"

    await message.reply_text(out, quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command(["json", "raw"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def message_json_cmd(client: Client, message: Message):
    """Dump raw Pyrogram Message object as formatted JSON."""
    target_msg = message.reply_to_message or message
    raw_str = str(target_msg)
    logger.info(" /json 𝐢𝐧𝐯𝐨𝐤𝐞𝐝 › 𝐦s𝐠_𝐢𝐝=%s 𝐥𝐞𝐧=%s", target_msg.id, len(raw_str))

    if len(raw_str) <= 3800:
        await message.reply_text(
            f" <b>𝐫𝐚𝐰 𝐦𝐞ss𝐚𝐠𝐞 𝐣s𝐨𝐧</b> \n━━━━━━━━━━━━━━━━━━━━━━\n<pre>{html.escape(raw_str)}</pre>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
    else:
        bio = io.BytesIO(raw_str.encode("utf-8"))
        bio.name = f"message_{target_msg.id}.json"
        await message.reply_document(
            document=bio,
            caption=f" <b>𝐫𝐚𝐰 𝐦𝐞ss𝐚𝐠𝐞 𝐣s𝐨𝐧 (𝐢𝐝: <code>{target_msg.id}</code>)</b>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )


@Client.on_message(filters.command("paste", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def paste_text_cmd(client: Client, message: Message):
    """Upload replied text or argument text to Pasty cloud paste service."""
    content = ""
    if len(message.command) > 1:
        content = message.text.split(None, 1)[1].strip()
    elif message.reply_to_message:
        content = message.reply_to_message.text or message.reply_to_message.caption or ""

    if not content:
        return await message.reply_text(
            " <b>𝐮s𝐚𝐠𝐞:</b> <code>/paste &lt;text&gt;</code> 𝐨𝐫 𝐫𝐞𝐩𝐥𝐲 𝐭𝐨 𝐚 𝐭𝐞x𝐭 𝐦𝐞ss𝐚𝐠𝐞 𝐰𝐢𝐭𝐡 <code>/paste</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    wait = await message.reply_text("⏳ <b>𝐮𝐩𝐥𝐨𝐚𝐝𝐢𝐧𝐠 𝐭𝐨 𝐜𝐥𝐨𝐮𝐝 𝐩𝐚s𝐭𝐞...</b>", quote=True, parse_mode=enums.ParseMode.HTML)
    ok, paste_url, raw_url = await paste_to_pasty(content, "txt")
    logger.info(" /paste › 𝐥𝐞𝐧=%s s𝐮𝐜𝐜𝐞ss=%s", len(content), ok)

    if ok and paste_url:
        btn = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(" 𝐨𝐩𝐞𝐧 𝐩𝐚s𝐭𝐞", url=paste_url),
                InlineKeyboardButton(" 𝐫𝐚𝐰 𝐭𝐞x𝐭", url=raw_url or paste_url),
            ]
        ])
        await wait.edit_text(
            f" <b>𝐩𝐚s𝐭𝐞 𝐜𝐫𝐞𝐚𝐭𝐞𝐝 s𝐮𝐜𝐜𝐞ss𝐟𝐮𝐥𝐥𝐲!</b> \n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"• <b>𝐥𝐢𝐧𝐤:</b> <code>{paste_url}</code>\n"
            f"• <b>𝐫𝐚𝐰:</b> <code>{raw_url}</code>",
            reply_markup=btn,
            parse_mode=enums.ParseMode.HTML,
            disable_web_page_preview=True,
        )
    else:
        bio = io.BytesIO(content.encode("utf-8"))
        bio.name = "paste.txt"
        await wait.delete()
        await message.reply_document(bio, caption=" <b>𝐩𝐚s𝐭𝐞 𝐟𝐢𝐥𝐞</b>", parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command(["tr", "translate"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def translate_text_cmd(client: Client, message: Message):
    """Translate text into any target language code (default: en) via Google Translate GTX endpoint."""
    target_lang = "en"
    text_to_tr = ""

    if message.reply_to_message:
        base_txt = message.reply_to_message.text or message.reply_to_message.caption or ""
        if len(message.command) > 1:
            target_lang = message.command[1].strip().lower()
        text_to_tr = base_txt
    elif len(message.command) >= 3:
        target_lang = message.command[1].strip().lower()
        text_to_tr = message.text.split(None, 2)[2].strip()
    elif len(message.command) == 2:
        text_to_tr = message.command[1].strip()

    if not text_to_tr:
        return await message.reply_text(
            " <b>𝐮s𝐚𝐠𝐞:</b>\n"
            "• 𝐫𝐞𝐩𝐥𝐲 𝐭𝐨 𝐚 𝐦𝐞ss𝐚𝐠𝐞: <code>/tr ml</code> 𝐨𝐫 <code>/tr en</code>\n"
            "• 𝐝𝐢𝐫𝐞𝐜𝐭: <code>/tr hi Hello world</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    wait = await message.reply_text(" <b>𝐭𝐫𝐚𝐧s𝐥𝐚𝐭𝐢𝐧𝐠...</b>", quote=True, parse_mode=enums.ParseMode.HTML)
    url = (
        f"https://translate.googleapis.com/translate_a/single"
        f"?client=gtx&sl=auto&tl={quote_plus(target_lang)}&dt=t&q={quote_plus(text_to_tr[:1500])}"
    )
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=10) as resp:
                data = await resp.json(content_type=None)
                translated = "".join(part[0] for part in data[0] if part and part[0])
                src_lang = data[2] if len(data) > 2 else "auto"
        logger.info(" /tr › %s -> %s (%s chars)", src_lang, target_lang, len(translated))
        await wait.edit_text(
            f" <b>𝐭𝐫𝐚𝐧s𝐥𝐚𝐭𝐢𝐨𝐧 ({html.escape(str(src_lang))}  {html.escape(target_lang)})</b> \n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"<blockquote>{html.escape(translated)}</blockquote>",
            parse_mode=enums.ParseMode.HTML,
        )
    except Exception as e:
        logger.error(" /tr 𝐟𝐚𝐢𝐥𝐞𝐝 › %s", e)
        await wait.edit_text(f" <b>𝐭𝐫𝐚𝐧s𝐥𝐚𝐭𝐢𝐨𝐧 𝐟𝐚𝐢𝐥𝐞𝐝:</b> <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command(["calc", "math"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def safe_calculator_cmd(client: Client, message: Message):
    """Evaluate safe arithmetic expressions."""
    if len(message.command) < 2:
        return await message.reply_text(
            " <b>𝐮s𝐚𝐠𝐞:</b> <code>/calc (25 * 4) + 150 / 3</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
    expr = message.text.split(None, 1)[1].strip()
    try:
        tree = ast.parse(expr, mode="eval")
        res = _safe_eval_math(tree)
        logger.info(" /calc › %s = %s", expr, res)
        await message.reply_text(
            f" <b>𝐜𝐚𝐥𝐜𝐮𝐥𝐚𝐭𝐨𝐫</b> \n"
            f"• <b>𝐞x𝐩𝐫𝐞ss𝐢𝐨𝐧:</b> <code>{html.escape(expr)}</code>\n"
            f"• <b>𝐫𝐞s𝐮𝐥𝐭:</b> <code>{res}</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
    except Exception as e:
        await message.reply_text(
            f" <b>𝐢𝐧𝐯𝐚𝐥𝐢𝐝 𝐞x𝐩𝐫𝐞ss𝐢𝐨𝐧:</b> <code>{html.escape(str(e))}</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )


@Client.on_message(filters.command("qr", prefixes=COMMAND_PREFIXES) & filters.incoming)
async def qr_generator_cmd(client: Client, message: Message):
    """Generate a high-resolution QR code image for any text or URL."""
    payload = ""
    if len(message.command) > 1:
        payload = message.text.split(None, 1)[1].strip()
    elif message.reply_to_message:
        payload = message.reply_to_message.text or message.reply_to_message.caption or ""

    if not payload:
        return await message.reply_text(
            " <b>𝐮s𝐚𝐠𝐞:</b> <code>/qr &lt;text or url&gt;</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )

    qr_url = f"https://api.qrserver.com/v1/create-qr-code/?size=512x512&margin=12&data={quote_plus(payload[:900])}"
    logger.info(" /qr 𝐠𝐞𝐧𝐞𝐫𝐚𝐭𝐞𝐝 › 𝐮s𝐞𝐫=%s 𝐥𝐞𝐧=%s", message.from_user.id if message.from_user else 0, len(payload))
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(qr_url, timeout=15) as resp:
                if resp.status != 200:
                    raise RuntimeError(f"HTTP {resp.status}")
                img_bytes = await resp.read()
        bio = io.BytesIO(img_bytes)
        bio.name = "qrcode.png"
        await message.reply_photo(
            photo=bio,
            caption=f" <b>𝐪𝐫 𝐜𝐨𝐝𝐞 𝐠𝐞𝐧𝐞𝐫𝐚𝐭𝐞𝐝</b> \n• <b>𝐝𝐚𝐭𝐚:</b> <code>{html.escape(payload[:200])}</code>",
            quote=True,
            parse_mode=enums.ParseMode.HTML,
        )
    except Exception as e:
        await message.reply_text(f" <b>𝐪𝐫 𝐞𝐫𝐫𝐨𝐫:</b> <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)
