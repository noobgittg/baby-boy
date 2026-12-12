import asyncio
import html
from pyrogram import Client, enums, filters
from pyrogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton
from config import Config
from database.users_chats_db import db
from info import ADMINS, COMMAND_PREFIXES, GRP_LNK, LOG_CHANNEL
from Script import script
from utils import is_admin_sync, temp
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
    styled_button,
)

_HOME_KB_CACHE = {}

def build_home_buttons(user_id: int = 0, hide_admin: bool = False) -> InlineKeyboardMarkup:
    is_adm = bool(user_id and not hide_admin and is_admin_sync(user_id))
    cached_kb = _HOME_KB_CACHE.get(is_adm)
    if cached_kb is not None:
        return cached_kb

    rows = [
        [
            styled_button(f"📋 {to_smallcaps('task recovery')}", callback_data="task_rec#report", style="primary"),
            styled_button(f"⚙️ {to_smallcaps('auto-set wizard')}", callback_data="autoset|home", style="success"),
        ],
        [
            styled_button(f"🆘 {to_smallcaps('group helpdesk')}", callback_data="hdesk|home", style="primary"),
            styled_button(f"📢 {to_smallcaps('channel helper')}", callback_data="chdesk|home", style="primary"),
        ],
        [
            styled_button(f"🔁 {to_smallcaps('auto-forward')}", callback_data="autofwd|home", style="success"),
            styled_button(f"🗂️ {to_smallcaps('my files vault')}", callback_data="pvt_vault#page_0", style="primary"),
        ],
        [
            styled_button(f"🎛️ {to_smallcaps('presets & tasks')}", callback_data="pvt_dash#home", style="primary"),
            styled_button(f"🎨 {to_smallcaps('post & feature studio')}", callback_data="postedit|home", style="success"),
        ],
        [
            styled_button(f"❓ {to_smallcaps('help & media tools')}", callback_data="nav_help", style="primary"),
            styled_button(f"⚙️ {to_smallcaps('settings & auto')}", callback_data="nav_settings", style="primary"),
        ],
        [
            styled_button(f"👥 {to_smallcaps('group editor')}", callback_data="gfeat|open", style="primary"),
            styled_button(f"📡 {to_smallcaps('channel editor')}", callback_data="cfeat|open", style="primary"),
        ],
        [
            styled_button(f"📝 {to_smallcaps('notes & filters')}", callback_data="hdesk|notes_help", style="primary"),
            styled_button(f"⏱️ {to_smallcaps('24/7 uptime')}", callback_data="up_list#0", style="success"),
        ],
        [
            styled_button(f"📊 {to_smallcaps('system status')}", callback_data="nav_status", style="primary"),
            styled_button(f"ℹ️ {to_smallcaps('about bot')}", callback_data="nav_about", style="primary"),
        ],
        [
            styled_button(f"🚀 {to_smallcaps('forward panel')}", callback_data="fwdp|home", style="primary"),
            styled_button(f"💻 {to_smallcaps('code runner')}", callback_data="runner|home", style="success"),
        ],
    ]

    if is_adm:
        rows.append([
            styled_button(f"👑 {to_smallcaps('master admin panel')}", callback_data="adm_panel#home", style="danger"),
            styled_button(f"🛠️ {to_smallcaps('pro custom studio')}", callback_data="admpro|home", style="success"),
        ])
        rows.append([
            styled_button(f"🛡️ {to_smallcaps('uptime admin')}", callback_data="upad_home", style="danger"),
            styled_button(f"📊 {to_smallcaps('live health & fw')}", callback_data="admpro|health", style="primary"),
        ])

    rows.extend([
        [styled_button(f"❌ {to_smallcaps('close')}", callback_data="close_data", style="danger")],
        [
            styled_button(f"💬 {to_smallcaps('support group')}", url=GRP_LNK, style="primary"),
            styled_button(f"📣 {to_smallcaps('updates channel')}", url=Config.WATERMARK_URL, style="success"),
        ],
    ])
    kb = InlineKeyboardMarkup(rows)
    _HOME_KB_CACHE[is_adm] = kb
    return kb

def build_home_text(user_or_mention=None, bot_username: str = "", bot_name: str = "") -> str:
    if isinstance(user_or_mention, str):
        mention = user_or_mention or "ꜰʀɪᴇɴᴅ"
    elif user_or_mention is not None and hasattr(user_or_mention, "mention"):
        mention = user_or_mention.mention
    else:
        mention = "ꜰʀɪᴇɴᴅ"
    username = html.escape((bot_username or temp.U_NAME or "MMWProBot").lstrip("@"), quote=True)
    name = html.escape(bot_name or temp.B_NAME or "MULTI TASK BOT – MMW BOTZ ™", quote=True)
    return script.START_TXT.format(mention, username, name)

def build_start_text(user, bot_username: str, bot_name: str) -> str:
    """The only welcome-message source is Script.py -> script.START_TXT."""
    mention = user.mention if user else "ꜰʀɪᴇɴᴅ"
    username = html.escape((bot_username or "MMWProBot").lstrip("@"), quote=True)
    name = html.escape(bot_name or "MULTI TASK BOT – MMW BOTZ ™", quote=True)
    return script.START_TXT.format(mention, username, name)

async def _show_help(message: Message, user, uid: int):
    from plugins.callbacks import render_help_menu
    return await render_help_menu(
        message, user, is_admin_sync(uid), is_edit=False
    )

@Client.on_message(
    filters.command(
        ["start", "help", "helps", "modules", "commands", "guide",
         "about", "status", "settings"],
        prefixes=COMMAND_PREFIXES,
    ) & filters.incoming
)
async def command_start_family(client: Client, message: Message):
    user = message.from_user
    uid = user.id if user else 0
    cmd = message.command[0].lower() if message.command else "start"

    if uid and await user_repo.is_banned(uid):
        return await safe_reply_text(
            message,
            f"🚫 {to_smallcaps('you are banned from using this bot.')}\n\n"
            f"📄 {to_smallcaps('reason')} : "
            f"<code>{to_smallcaps('violation of terms or admin restriction')}</code>",
            parse_mode=enums.ParseMode.HTML,
        )

    is_group = message.chat.type in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP)

    if is_group:
        if not await db.get_chat(message.chat.id):
            total = 0
            try:
                total = await safe_get_chat_members_count(client, message.chat.id)
            except Exception:
                pass

            if LOG_CHANNEL and temp.BOT_CONFIG.get("log_new_groups", True):
                async def _log_group():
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
                        pass

                spawn_mega_task(_log_group(), name="mmw-log-new-group")

            await db.add_chat(message.chat.id, message.chat.title or "Group")

        if cmd in ("help", "helps", "modules", "commands", "guide"):
            return await _show_help(message, user, uid)

        buttons = [
            [
                styled_button(f"📋 {to_smallcaps('task recovery')}", callback_data="task_rec#report", style="primary"),
                styled_button(f"⚙️ {to_smallcaps('auto-set wizard')}", callback_data="autoset|home", style="success"),
            ],
            [
                styled_button(f"🆘 {to_smallcaps('group helpdesk')}", callback_data="hdesk|home", style="primary"),
                styled_button(f"📢 {to_smallcaps('channel helper')}", callback_data="chdesk|home", style="primary"),
            ],
            [
                InlineKeyboardButton(f"⚙️ {to_smallcaps('group settings')}", callback_data="hdesk|settings"),
                InlineKeyboardButton(f"❓ {to_smallcaps('help & guide')}", callback_data="nav_help"),
            ],
            [styled_button(f"❌ {to_smallcaps('close')}", callback_data="close_data", style="danger")],
        ]

        if is_admin_sync(uid):
            buttons.insert(2, [
                InlineKeyboardButton(
                    f"👑 {to_smallcaps('master admin panel')}",
                    callback_data="adm_panel#home",
                )
            ])

        return await safe_reply_text(
            message,
            build_start_text(user, temp.U_NAME, temp.B_NAME),
            reply_markup=InlineKeyboardMarkup(buttons),
            parse_mode=enums.ParseMode.HTML,
            link_preview_options=make_link_preview_options(True),
        )

    if user:
        is_new = not await db.is_user_exist(uid)
        await user_repo.get_or_create(uid, user.first_name, user.username)
        await db.add_user(uid, user.first_name)

        if is_new and LOG_CHANNEL and temp.BOT_CONFIG.get("log_new_users", True):
            async def _log_new_user():
                try:
                    await asyncio.wait_for(
                        client.send_message(
                            LOG_CHANNEL,
                            script.LOG_TEXT_P.format(uid, user.mention),
                            parse_mode=enums.ParseMode.HTML,
                        ),
                        timeout=8.0,
                    )
                except Exception:
                    pass

            spawn_mega_task(_log_new_user(), name="mmw-log-new-user")

    if Config.FORCE_SUB_CHANNEL and not is_admin_sync(uid):
        try:
            member = await asyncio.wait_for(
                client.get_chat_member(Config.FORCE_SUB_CHANNEL, uid),
                timeout=5.0,
            )
            status = str(member.status).lower()
            if status.endswith(("left", "kicked", "banned")):
                raise ValueError("Not subscribed")
        except Exception:
            channel = str(Config.FORCE_SUB_CHANNEL)
            invite_link = (
                channel if channel.startswith(("http://", "https://"))
                else f"https://t.me/{channel.lstrip('@')}"
            )
            buttons = [
                [InlineKeyboardButton(
                    f"📣 {to_smallcaps('join official channel')}",
                    url=invite_link,
                )],
                [InlineKeyboardButton(
                    f"✅ {to_smallcaps('verify & continue')}",
                    callback_data="nav_home",
                )],
            ]
            return await safe_reply_text(
                message,
                f"🔒 {to_smallcaps('access requires channel membership')}\n\n"
                f"👋 {to_smallcaps('hello')} {user.mention if user else 'friend'} !\n"
                f"📢 {to_smallcaps('you must join our official updates channel to unlock all bot features.')}\n\n"
                f"👉 {to_smallcaps('click the button below to join, then click verify!')}",
                reply_markup=InlineKeyboardMarkup(buttons),
                parse_mode=enums.ParseMode.HTML,
                link_preview_options=make_link_preview_options(True),
            )

    if cmd == "start" and len(message.command) > 1:
        payload = message.command[1].strip()
        low_arg = payload.lower()

        if low_arg in ("help", "guide", "modules"):
            return await _show_help(message, user, uid)

        if low_arg in ("helpdesk", "grouphelp"):
            from plugins.help_desk_features import build_helpdesk_menu_view
            text, markup = build_helpdesk_menu_view("home", {})
            return await safe_reply_text(
                message, text, reply_markup=markup,
                parse_mode=enums.ParseMode.HTML,
            )

        if low_arg in ("channelhelp", "chhelp", "cpanel"):
            from plugins.channel_manager import build_channel_help_view
            text, markup = await build_channel_help_view(client, uid, "home")
            return await safe_reply_text(
                message, text, reply_markup=markup,
                parse_mode=enums.ParseMode.HTML,
            )

        if low_arg in ("autoset", "autosetup"):
            from plugins.autoset import build_autoset_view
            text, markup = await build_autoset_view(
                client, uid, message.chat.id, message.chat.type
            )
            return await safe_reply_text(
                message, text, reply_markup=markup,
                parse_mode=enums.ParseMode.HTML,
            )

        if low_arg in ("autoforward", "forwards"):
            from plugins.autoforward import build_autoforward_panel
            text, markup = await build_autoforward_panel(uid)
            return await safe_reply_text(
                message, text, reply_markup=markup,
                parse_mode=enums.ParseMode.HTML,
            )

        if low_arg == "about":
            return await safe_reply_text(
                message,
                script.ABOUT_TXT,
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton(
                        f"🏠 {to_smallcaps('back to home')}",
                        callback_data="nav_home",
                    )
                ]]),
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
                    file_doc["chat_id"], file_doc["message_id"]
                )
                if msg and msg.media:
                    await execute_with_floodwait(msg.copy, chat_id=message.chat.id)
                    return
                return await safe_reply_text(
                    message,
                    f"⚠️ {to_smallcaps('original media no longer exists in storage channel!')}",
                    parse_mode=enums.ParseMode.HTML,
                )
            except Exception as exc:
                return await safe_reply_text(
                    message,
                    f"❌ {to_smallcaps('failed to send file')} : "
                    f"<code>{html.escape(str(exc))}</code>",
                    parse_mode=enums.ParseMode.HTML,
                )

        return await safe_reply_text(
            message,
            f"🔎 {to_smallcaps('file not found or stream link has been revoked!')}",
            parse_mode=enums.ParseMode.HTML,
        )

    if cmd == "start":
        return await safe_reply_text(
            message,
            build_start_text(user, temp.U_NAME, temp.B_NAME),
            reply_markup=build_home_buttons(uid),
            parse_mode=enums.ParseMode.HTML,
            link_preview_options=make_link_preview_options(True),
        )

    if cmd in ("help", "helps", "modules", "commands", "guide"):
        return await _show_help(message, user, uid)

    if cmd == "settings":
        from plugins.callbacks import render_settings_menu
        return await render_settings_menu(message, user, is_edit=False)

    if cmd in ("about", "status"):
        users_count, chats_count, chnl_count = await asyncio.gather(
            db.total_users_count(),
            db.total_chat_count(),
            db.total_channels_count(),
        )
        files_count, all_fwd_rules = await asyncio.gather(
            file_repo.get_total_files(),
            db.get_all_autoforward_rules(),
        )
        rep = task_manager.get_recovery_report()
        status_text = (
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
            f"• 🔁 {to_smallcaps('auto-forward routes')} : <code>{len(all_fwd_rules)}</code>\n"
            f"• ✅ {to_smallcaps('server health')} : "
            f"<code>Operational</code>"
        )
        buttons = [
            [
                styled_button(f"📋 {to_smallcaps('task recovery')}", callback_data="task_rec#report", style="primary"),
                styled_button(f"⚙️ {to_smallcaps('auto-set wizard')}", callback_data="autoset|home", style="success"),
            ],
            [
                InlineKeyboardButton(f"🔄 {to_smallcaps('refresh')}", callback_data="nav_status"),
                InlineKeyboardButton(f"🏠 {to_smallcaps('back to home')}", callback_data="nav_home"),
            ],
            [styled_button(f"❌ {to_smallcaps('close')}", callback_data="close_data", style="danger")],
        ]
        return await safe_reply_text(
            message,
            status_text,
            reply_markup=InlineKeyboardMarkup(buttons),
            parse_mode=enums.ParseMode.HTML,
            link_preview_options=make_link_preview_options(True),
        )

@Client.on_message(
    filters.command("send", prefixes=COMMAND_PREFIXES)
    & filters.user(ADMINS)
    & filters.incoming
)
async def send_msg_to_user(bot: Client, message: Message):
    """Admin command: copy the replied-to message to a target user."""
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
        if uid <= 0:
            raise ValueError("Invalid user ID")

        target_user = await bot.get_users(uid)
        await execute_with_floodwait(
            message.reply_to_message.copy,
            chat_id=target_user.id,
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
    except Exception as exc:
        return await safe_reply_text(
            message,
            f"❌ {to_smallcaps('error')}: "
            f"<code>{html.escape(str(exc))}</code>",
            parse_mode=enums.ParseMode.HTML,
        )
