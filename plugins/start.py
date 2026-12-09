import asyncio

import html

from pyrogram import Client, enums, filters
from pyrogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton

from config import Config
from database.users_chats_db import db
from info import ADMINS, COMMAND_PREFIXES, GRP_LNK, LOG_CHANNEL
from Script import script
from utils import format_watermark_html, is_admin_sync, temp
from plugins.core_db import user_repo, file_repo
from plugins.core_utils import (
    to_smallcaps,
    logger,
    task_manager,
    safe_reply_text,
    execute_with_floodwait,
    make_link_preview_options,
    safe_get_chat_members_count,
    spawn_mega_task,
)


def build_home_buttons(user_id: int = 0, hide_admin: bool = False) -> InlineKeyboardMarkup:
    is_adm = False if hide_admin else is_admin_sync(user_id)

    rows = [
        [
            InlineKeyboardButton(f"📋 {to_smallcaps('task recovery')}", callback_data="task_rec#report"),
            InlineKeyboardButton(f"⚙️ {to_smallcaps('auto-set wizard')}", callback_data="autoset|home"),
        ],
        [
            InlineKeyboardButton(f"🆘 {to_smallcaps('group helpdesk')}", callback_data="hdesk|home"),
            InlineKeyboardButton(f"📢 {to_smallcaps('channel helper')}", callback_data="chdesk|home"),
        ],
        [
            InlineKeyboardButton(f"🔁 {to_smallcaps('auto-forward')}", callback_data="autofwd|home"),
            InlineKeyboardButton(f"🗂️ {to_smallcaps('my files vault')}", callback_data="pvt_vault#page_0"),
        ],
        [
            InlineKeyboardButton(f"🎛️ {to_smallcaps('presets & tasks')}", callback_data="pvt_dash#home"),
            InlineKeyboardButton(f"🎨 {to_smallcaps('post & feature studio')}", callback_data="postedit|home"),
        ],
        [
            InlineKeyboardButton(f"❓ {to_smallcaps('help & media tools')}", callback_data="nav_help"),
            InlineKeyboardButton(f"⚙️ {to_smallcaps('settings & auto')}", callback_data="nav_settings"),
        ],
        [
            InlineKeyboardButton(f"👥 {to_smallcaps('group editor')}", callback_data="gfeat|open"),
            InlineKeyboardButton(f"📡 {to_smallcaps('channel editor')}", callback_data="cfeat|open"),
        ],
        [
            InlineKeyboardButton(f"📝 {to_smallcaps('notes & filters')}", callback_data="hdesk|notes_help"),
            InlineKeyboardButton(f"⏱️ {to_smallcaps('24/7 uptime')}", callback_data="up_list#0"),
        ],
        [
            InlineKeyboardButton(f"📊 {to_smallcaps('system status')}", callback_data="nav_status"),
            InlineKeyboardButton(f"ℹ️ {to_smallcaps('about bot')}", callback_data="nav_about"),
        ],
    ]

    if is_adm:
        rows.append([
            InlineKeyboardButton(f"👑 {to_smallcaps('master admin panel')}", callback_data="adm_panel#home"),
            InlineKeyboardButton(f"🛡️ {to_smallcaps('uptime admin')}", callback_data="upad_home"),
        ])

    rows.append([
        InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data="close_data"),
    ])

    rows.append([
        InlineKeyboardButton(f"💬 {to_smallcaps('support group')}", url=GRP_LNK),
        InlineKeyboardButton(f"📣 {to_smallcaps('updates channel')}", url=Config.WATERMARK_URL),
    ])

    return InlineKeyboardMarkup(rows)


def build_home_text(mention: str) -> str:
    return (
        f"🚀 {to_smallcaps('multi task bot – mmw botz ™')} 🚀\n\n"
        f"<blockquote>👋 {to_smallcaps('hello')} {mention} !\n"
        f"⚡ {to_smallcaps('fastest mode active • unlimited concurrency • zero floodwait')}</blockquote>\n\n"
        f"🎯 {to_smallcaps('ultra media, recovery & automation suite')} :\n"
        f"• 🗜️ {to_smallcaps('fault-tolerant compressor')} : "
        f"{to_smallcaps('5-min turbo h.264/hevc + auto task recovery across restarts')} "
        f"(<code>/compress</code>)\n"
        f"• 🎬 {to_smallcaps('http 206 8-player + movi stream')} : "
        f"<code>Movi • PLAYit • MX • VLC • nPlayer • KM • Pot • S Player</code> "
        f"(<code>/stream</code>)\n"
        f"• ✏️ {to_smallcaps('ultra renamer & captions')} : "
        f"{to_smallcaps('templates, prefix/suffix, custom thumb & metadata')} "
        f"(<code>/autorename</code>)\n"
        f"• ♻️ {to_smallcaps('persistent task recovery')} : "
        f"{to_smallcaps('auto-resumes pending tasks across restarts & rebuilds')} "
        f"(<code>/taskreport</code>)\n"
        f"• 🏢 {to_smallcaps('group & channel studio')} : "
        f"<code>/helpdesk</code> • <code>/channelhelp</code> • "
        f"<code>/autoset</code> • <code>/autoforward</code>\n\n"
        f"👉 {to_smallcaps('quick action')} : "
        f"{to_smallcaps('send or forward any media file, or tap a button below!')}"
        f"{format_watermark_html()}"
    )


def build_start_text(user, bot_username: str, bot_name: str) -> str:
    mention = user.mention if user else "ꜰʀɪᴇɴᴅ"
    username = html.escape(
        (bot_username or "MMWProBot").lstrip("@"),
        quote=True
    )
    name = html.escape(
        bot_name or "MULTI TASK BOT – MMW BOTZ ™"
    )

    return script.START_TXT.format(
        mention,
        username,
        name
    )


@Client.on_message(
    filters.command(
        ["start", "help", "about", "status", "settings"],
        prefixes=COMMAND_PREFIXES,
    ) & filters.incoming
)
async def command_start_family(client: Client, message: Message):
    user = message.from_user
    uid = user.id if user else 0
    cmd = message.command[0].lower() if message.command else "start"

    logger.info(
        " /%s ɪɴᴠᴏᴋᴇᴅ › ᴜꜱᴇʀ=%s ᴄʜᴀᴛ=%s ᴛʏᴘᴇ=%s",
        cmd,
        uid,
        message.chat.id,
        message.chat.type,
    )

    if uid and await user_repo.is_banned(uid):
        return await safe_reply_text(
            message,
            f"🚫 {to_smallcaps('you are banned from using this bot.')}\n\n"
            f"📄 {to_smallcaps('reason')} : "
            f"<code>{to_smallcaps('violation of terms or admin restriction')}</code>"
            f"{format_watermark_html()}",
            parse_mode=enums.ParseMode.HTML,
        )

    if message.chat.type in (
        enums.ChatType.GROUP,
        enums.ChatType.SUPERGROUP,
    ):
        if not await db.get_chat(message.chat.id):
            total = 0

            try:
                total = await safe_get_chat_members_count(client, message.chat.id)
            except Exception:
                pass

            if LOG_CHANNEL and temp.BOT_CONFIG.get("log_new_groups", True):
                try:
                    adder = user.mention if user else "ᴜɴᴋɴᴏᴡɴ"

                    await client.send_message(
                        LOG_CHANNEL,
                        script.LOG_TEXT_G.format(
                            html.escape(message.chat.title or "Group"),
                            message.chat.id,
                            total,
                            adder,
                        ),
                        parse_mode=enums.ParseMode.HTML,
                    )
                except Exception:
                    logger.exception("Failed to log new group")

            await db.add_chat(
                message.chat.id,
                message.chat.title or "Group"
            )

        if cmd in ("help", "helps", "modules", "commands", "guide"):
            from plugins.callbacks import render_help_menu

            return await render_help_menu(
                message,
                user,
                is_admin_sync(uid),
                is_edit=False,
            )

        buttons = [
            [
                InlineKeyboardButton(f"📋 {to_smallcaps('task recovery')}", callback_data="task_rec#report"),
                InlineKeyboardButton(f"⚙️ {to_smallcaps('auto-set wizard')}", callback_data="autoset|home"),
            ],
            [
                InlineKeyboardButton(f"🆘 {to_smallcaps('group helpdesk')}", callback_data="hdesk|home"),
                InlineKeyboardButton(f"📢 {to_smallcaps('channel helper')}", callback_data="chdesk|home"),
            ],
            [
                InlineKeyboardButton(f"⚙️ {to_smallcaps('group settings')}", callback_data="hdesk|settings"),
                InlineKeyboardButton(f"❓ {to_smallcaps('help & guide')}", callback_data="nav_help"),
            ],
            [
                InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data="close_data"),
            ],
        ]

        if is_admin_sync(uid):
            buttons.insert(
                2,
                [
                    InlineKeyboardButton(
                        f"👑 {to_smallcaps('master admin panel')}",
                        callback_data="adm_panel#home",
                    )
                ],
            )

        start_text = build_start_text(
            user,
            temp.U_NAME,
            temp.B_NAME,
        )

        return await safe_reply_text(
            message,
            start_text,
            reply_markup=InlineKeyboardMarkup(buttons),
            parse_mode=enums.ParseMode.HTML,
            link_preview_options=make_link_preview_options(True),
        )

    if user:
        is_new = not await db.is_user_exist(uid)

        await user_repo.get_or_create(
            uid,
            user.first_name,
            user.username,
        )
        await db.add_user(uid, user.first_name)

        if is_new and LOG_CHANNEL and temp.BOT_CONFIG.get("log_new_users", True):
            async def _bg_log_new_user():
                try:
                    await asyncio.wait_for(
                        client.send_message(
                            LOG_CHANNEL,
                            script.LOG_TEXT_P.format(
                                uid,
                                user.mention,
                            ),
                            parse_mode=enums.ParseMode.HTML,
                        ),
                        timeout=10.0,
                    )
                except Exception:
                    logger.debug("New user log skipped for %s", uid)
            spawn_mega_task(_bg_log_new_user(), name="mmw-log-new-user")

    if Config.FORCE_SUB_CHANNEL and not is_admin_sync(uid):
        try:
            member = await asyncio.wait_for(
                client.get_chat_member(
                    Config.FORCE_SUB_CHANNEL,
                    uid,
                ),
                timeout=6.0,
            )

            if str(member.status).lower() in (
                "kicked",
                "left",
                "chatmemberstatus.banned",
                "chatmemberstatus.left",
            ):
                raise Exception("Not subscribed")

        except Exception:
            invite_link = (
                Config.FORCE_SUB_CHANNEL
                if str(Config.FORCE_SUB_CHANNEL).startswith("http")
                else f"https://t.me/{str(Config.FORCE_SUB_CHANNEL).replace('@', '')}"
            )

            btn = [
                [
                    InlineKeyboardButton(
                        f"📣 {to_smallcaps('join official channel')}",
                        url=invite_link,
                    )
                ],
                [
                    InlineKeyboardButton(
                        f"✅ {to_smallcaps('verify & continue')}",
                        callback_data="nav_home",
                    )
                ],
            ]

            return await safe_reply_text(
                message,
                f"🔒 {to_smallcaps('access requires channel membership')}\n\n"
                f"👋 {to_smallcaps('hello')} "
                f"{user.mention if user else 'friend'} !\n"
                f"📢 {to_smallcaps('you must join our official updates channel to unlock all bot features.')}\n\n"
                f"👉 {to_smallcaps('click the button below to join, then click verify!')}"
                f"{format_watermark_html()}",
                reply_markup=InlineKeyboardMarkup(btn),
                parse_mode=enums.ParseMode.HTML,
                link_preview_options=make_link_preview_options(True),
            )

    if cmd == "start" and len(message.command) > 1:
        payload = message.command[1].strip()
        low_arg = payload.lower()

        if low_arg in ("help", "guide", "modules"):
            from plugins.callbacks import render_help_menu

            return await render_help_menu(
                message,
                user,
                is_admin_sync(uid),
                is_edit=False,
            )

        if low_arg in ("helpdesk", "grouphelp"):
            from plugins.help_desk_features import build_helpdesk_menu_view

            text, markup = build_helpdesk_menu_view("home", {})

            return await safe_reply_text(
                message,
                text,
                reply_markup=markup,
                parse_mode=enums.ParseMode.HTML,
            )

        if low_arg in ("channelhelp", "chhelp", "cpanel"):
            from plugins.channel_manager import build_channel_help_view

            text, markup = await build_channel_help_view(
                client,
                uid,
                "home",
            )

            return await safe_reply_text(
                message,
                text,
                reply_markup=markup,
                parse_mode=enums.ParseMode.HTML,
            )

        if low_arg in ("autoset", "autosetup"):
            from plugins.autoset import build_autoset_view

            text, markup = await build_autoset_view(
                client,
                uid,
                message.chat.id,
                message.chat.type,
            )

            return await safe_reply_text(
                message,
                text,
                reply_markup=markup,
                parse_mode=enums.ParseMode.HTML,
            )

        if low_arg in ("autoforward", "forwards"):
            from plugins.autoforward import build_autoforward_panel

            text, markup = await build_autoforward_panel(uid)

            return await safe_reply_text(
                message,
                text,
                reply_markup=markup,
                parse_mode=enums.ParseMode.HTML,
            )

        if low_arg == "about":
            return await safe_reply_text(
                message,
                script.ABOUT_TXT,
                reply_markup=InlineKeyboardMarkup([
                    [
                        InlineKeyboardButton(
                            f"🏠 {to_smallcaps('back to home')}",
                            callback_data="nav_home",
                        )
                    ]
                ]),
                parse_mode=enums.ParseMode.HTML,
                link_preview_options=make_link_preview_options(True),
            )

        file_id = payload

        if payload.startswith("file_"):
            file_id = payload[5:]
        elif payload.startswith("getfile_"):
            file_id = payload[8:]
        elif payload.startswith("get_"):
            file_id = payload[4:]

        file_doc = await file_repo.get_file(file_id)

        if file_doc:
            try:
                msg = await client.get_messages(
                    file_doc["chat_id"],
                    file_doc["message_id"],
                )

                if msg and msg.media:
                    await execute_with_floodwait(
                        msg.copy,
                        chat_id=message.chat.id,
                    )
                    return

                return await safe_reply_text(
                    message,
                    f"⚠️ {to_smallcaps('original media no longer exists in storage channel!')}",
                    parse_mode=enums.ParseMode.HTML,
                )

            except Exception as e:
                logger.exception("Error copying media file: %s", file_id)

                return await safe_reply_text(
                    message,
                    f"❌ {to_smallcaps('failed to send file')} : "
                    f"<code>{html.escape(str(e))}</code>",
                    parse_mode=enums.ParseMode.HTML,
                )

        return await safe_reply_text(
            message,
            f"🔎 {to_smallcaps('file not found or stream link has been revoked!')}"
            f"{format_watermark_html()}",
            parse_mode=enums.ParseMode.HTML,
        )

    is_adm = is_admin_sync(uid)

    if cmd == "start":
        start_text = build_start_text(
            user,
            temp.U_NAME,
            temp.B_NAME,
        )

        return await safe_reply_text(
            message,
            text=start_text,
            reply_markup=build_home_buttons(uid),
            parse_mode=enums.ParseMode.HTML,
            link_preview_options=make_link_preview_options(True),
        )

    elif cmd in ("help", "helps", "modules", "commands", "guide"):
        from plugins.callbacks import render_help_menu

        return await render_help_menu(
            message,
            user,
            is_adm,
            is_edit=False,
        )

    elif cmd == "settings":
        from plugins.callbacks import render_settings_menu

        return await render_settings_menu(
            message,
            user,
            is_edit=False,
        )

    elif cmd in ("about", "status"):
        users_count = await db.total_users_count()
        chats_count = await db.total_chat_count()
        chnl_count = await db.total_channels_count()
        files_count = await file_repo.get_total_files()
        fwd_rules = len(await db.get_all_autoforward_rules())
        rep = task_manager.get_recovery_report()

        text = (
            f"📊 {to_smallcaps('multi task bot – mmw botz ™ — live system telemetry')} 📊\n\n"
            f"• ⚙️ {to_smallcaps('engine')} : "
            f"<code>MULTI TASK BOT – MMW BOTZ ™ (Fastest Mode)</code>\n"
            f"• ⚡ {to_smallcaps('stream mode')} : "
            f"<code>turbo HTTP 206 byte-range (8 Players + Movi)</code>\n"
            f"• ♻️ {to_smallcaps('task recovery')} : "
            f"<code>Completed: {rep['completed_tasks']} • Recovered: {rep['recovered_tasks']}</code>\n"
            f"• 👥 {to_smallcaps('registered users')} : <code>{users_count}</code>\n"
            f"• 💬 {to_smallcaps('active groups')} : <code>{chats_count}</code>\n"
            f"• 📡 {to_smallcaps('managed channels')} : <code>{chnl_count}</code>\n"
            f"• 🗂️ {to_smallcaps('indexed stream files')} : <code>{files_count}</code>\n"
            f"• 🔁 {to_smallcaps('auto-forward routes')} : <code>{fwd_rules}</code>\n"
            f"• ✅ {to_smallcaps('server health')} : "
            f"<code>Operational &amp; Zero-FloodWait</code>"
            f"{format_watermark_html()}"
        )

        buttons = [
            [
                InlineKeyboardButton(f"📋 {to_smallcaps('task recovery')}", callback_data="task_rec#report"),
                InlineKeyboardButton(f"⚙️ {to_smallcaps('auto-set wizard')}", callback_data="autoset|home"),
            ],
            [
                InlineKeyboardButton(f"🔄 {to_smallcaps('refresh')}", callback_data="nav_status"),
                InlineKeyboardButton(f"🏠 {to_smallcaps('back to home')}", callback_data="nav_home"),
            ],
            [
                InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data="close_data"),
            ],
        ]

        return await safe_reply_text(
            message,
            text,
            reply_markup=InlineKeyboardMarkup(buttons),
            parse_mode=enums.ParseMode.HTML,
            link_preview_options=make_link_preview_options(True),
        )


@Client.on_message(
    filters.command("send", prefixes=COMMAND_PREFIXES) & filters.user(ADMINS)
)
async def send_msg_to_user(bot: Client, message: Message):
    """Admin command to reply to a message and copy it to a target user."""

    if not message.reply_to_message:
        return await safe_reply_text(
            message,
            f"⚠️ {to_smallcaps('reply to a message with')} "
            f"<code>/send &lt;user_id&gt;</code> !",
            parse_mode=enums.ParseMode.HTML,
        )

    if len(message.command) < 2:
        return await safe_reply_text(
            message,
            f"👉 {to_smallcaps('please provide a target user id')} : "
            f"<code>/send 123456789</code>",
            parse_mode=enums.ParseMode.HTML,
        )

    target_uid = message.command[1].strip()

    try:
        uid = int(target_uid)
        target_user = await bot.get_users(uid)

        await execute_with_floodwait(
            message.reply_to_message.copy,
            chat_id=target_user.id,
        )

        logger.info(
            " /send ᴅᴇʟɪᴠᴇʀᴇᴅ › ᴀᴅᴍɪɴ=%s ᴛᴀʀɢᴇᴛ=%s",
            message.from_user.id,
            target_user.id,
        )

        return await safe_reply_text(
            message,
            f"✅ {to_smallcaps('message sent to')} "
            f"{target_user.mention} (<code>{target_user.id}</code>) !",
            parse_mode=enums.ParseMode.HTML,
        )

    except (ValueError, TypeError):
        return await safe_reply_text(
            message,
            f"⚠️ {to_smallcaps('invalid user id')}",
            parse_mode=enums.ParseMode.HTML,
        )

    except Exception as e:
        logger.exception(" /send ꜰᴀɪʟᴇᴅ › ᴛᴀʀɢᴇᴛ=%s", target_uid)

        return await safe_reply_text(
            message,
            f"❌ {to_smallcaps('error')}: "
            f"<code>{html.escape(str(e))}</code>",
            parse_mode=enums.ParseMode.HTML,
        )
