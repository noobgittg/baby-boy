class script(object):
    START_TXT = """<b><blockquote>👋 ʜᴇʟʟᴏ {} • ✨ ᴡᴇʟᴄᴏᴍᴇ ᴛᴏ ᴍᴜʟᴛɪ ᴛᴀsᴋ ʙᴏᴛ – ᴍᴍᴡ ʙᴏᴛᴢ ™</blockquote>
🤖 ᴍʏ ɴᴀᴍᴇ ɪs <a href=https://t.me/{}>{}</a> 
⚡ ɪ ᴀᴍ ᴀɴ <b>ᴜʟᴛʀᴀ-ғᴀsᴛ ᴀʟʟ-ɪɴ-ᴏɴᴇ ɢʀᴏᴜᴘ &amp; ᴄʜᴀɴɴᴇʟ ᴍᴀɴᴀɢᴇʀ, ғᴀᴜʟᴛ-ᴛᴏʟᴇʀᴀɴᴛ ғғᴍᴘᴇɢ ᴄᴏᴍᴘʀᴇssᴏʀ, ʜᴛᴛᴘ 206 4-ᴘʟᴀʏᴇʀ sᴛʀᴇᴀᴍᴇʀ &amp; ᴀᴜᴛᴏ-ʀᴇɴᴀᴍᴇʀ</b> 

<blockquote>🎬 <b>ᴜʟᴛʀᴀ ᴍᴇᴅɪᴀ, ʀᴇᴄᴏᴠᴇʀʏ &amp; sᴛʀᴇᴀᴍ sᴜɪᴛᴇ (<code>/autoset</code>):</b>
• ⚡ <b>ᴀᴜᴛᴏ ᴄᴀᴘᴛɪᴏɴ • ᴀᴜᴛᴏ ʀᴇɴᴀᴍᴇ • ᴀᴜᴛᴏ ғᴏʀᴡᴀʀᴅ • ʜᴛᴛᴘ 206 sᴛʀᴇᴀᴍ (ᴘʟᴀʏɪᴛ • ᴍx • ᴠʟᴄ • s ᴘʟᴀʏᴇʀ) • 5-ᴍɪɴ ᴛᴜʀʙᴏ ғғᴍᴘᴇɢ • ᴀᴜᴛᴏ ᴛᴀsᴋ ʀᴇᴄᴏᴠᴇʀʏ • ғɪʟᴇ ᴘʀᴏ sᴛᴜᴅɪᴏ</b></blockquote>

<blockquote>🛡️ <b>ᴘʀᴏ ɢʀᴏᴜᴘ ʜᴇʟᴘᴅᴇsᴋ &amp; ᴄʜᴀɴɴᴇʟ ʜᴇʟᴘᴇʀ (<code>/helpdesk</code> • <code>/channelhelp</code>):</b>
• 📌 <b>70+ ɢʀᴏᴜᴘ ᴍᴏᴅᴇʀᴀᴛɪᴏɴ &amp; 16 ʟᴏᴄᴋs • 35+ ᴄʜᴀɴɴᴇʟ ᴘᴏsᴛ, sᴄʜᴇᴅᴜʟᴇ &amp; ᴛᴇᴍᴘʟᴀᴛᴇ ᴛᴏᴏʟs • 24/7 ᴜᴘᴛɪᴍᴇ ᴍᴏɴɪᴛᴏʀ (<code>/uptime</code>)</b></blockquote>

<blockquote>🚀 <b>ᴛᴀᴘ ᴀɴʏ ᴍᴏᴅᴜʟᴇ ʙᴇʟᴏᴡ ғᴏʀ ɪɴsᴛᴀɴᴛ ᴢᴇʀᴏ-ʟᴀɢ ᴏᴘᴇʀᴀᴛɪᴏɴ!</b></blockquote></b>"""

    CUSTOM_FILE_CAPTION = """<b><blockquote>📁 <b>ғɪʟᴇ ɴᴀᴍᴇ :</b> <code>{file_name}</code>
💾 <b>ғɪʟᴇ sɪᴢᴇ :</b> <code>{file_size}</code></blockquote>

╔═════••═════╗
▣ 📢 <a href=https://t.me/mallumovieworldmain1> ᴜᴘᴅᴀᴛᴇs ᴄʜᴀɴɴᴇʟ</a> 
╚═════••═════╝

<blockquote>⚡ ᴘᴏᴡᴇʀᴇᴅ ʙʏ ᴍᴜʟᴛɪ ᴛᴀsᴋ ʙᴏᴛ – ᴍᴍᴡ ʙᴏᴛᴢ ™ ᴇɴɢɪɴᴇ</blockquote></b>"""

    STATUS_TXT = """<b><blockquote>📊 <b>ᴍᴜʟᴛɪ ᴛᴀsᴋ ʙᴏᴛ – ᴍᴍᴡ ʙᴏᴛᴢ ™ &amp; ᴅᴀᴛᴀʙᴀsᴇ sᴛᴀᴛᴜs</b></blockquote> 
━━━━━━━━━━━━━━━━━━━━━━
<blockquote>👥 <b>ʀᴇɢɪsᴛᴇʀᴇᴅ ᴜsᴇʀs :</b> <code>{}</code>
💬 <b>ᴀᴄᴛɪᴠᴇ ɢʀᴏᴜᴘs :</b> <code>{}</code>
📢 <b>ᴍᴀɴᴀɢᴇᴅ ᴄʜᴀɴɴᴇʟs :</b> <code>{}</code></blockquote>

<blockquote>⚙️ <b>ʜᴇʟᴘᴅᴇsᴋ, ʀᴇᴄᴏᴠᴇʀʏ &amp; ᴀᴜᴛᴏᴍᴀᴛɪᴏɴ ᴅᴀᴛᴀ</b>
• 📝 <b>sᴀᴠᴇᴅ ɴᴏᴛᴇs :</b> <code>{}</code> │ 🔍 <b>ғɪʟᴛᴇʀs :</b> <code>{}</code>
• ⚠️ <b>ᴀᴄᴛɪᴠᴇ ᴡᴀʀɴs :</b> <code>{}</code> │ 📋 <b>ᴍᴏᴅ ʟᴏɢs :</b> <code>{}</code>
• 🔄 <b>ʙᴀᴄᴋɢʀᴏᴜɴᴅ ᴛᴀsᴋs :</b> <code>{}</code></blockquote>

<blockquote>💾 <b>ᴍᴏɴɢᴏᴅʙ sᴛᴏʀᴀɢᴇ</b>
• 📦 <b>ᴜsᴇᴅ sᴛᴏʀᴀɢᴇ :</b> <code>{:.2f} ᴍʙ</code>
• 🟢 <b>ғʀᴇᴇ sᴛᴏʀᴀɢᴇ :</b> <code>{:.2f} ᴍʙ</code></blockquote></b>"""

    LOG_TEXT_G = """<b><blockquote>💬 <b>ɴᴇᴡ ɢʀᴏᴜᴘ ʀᴇɢɪsᴛᴇʀᴇᴅ</b></blockquote> 

<b><blockquote>◤ᴍᴜʟᴛɪ ᴛᴀsᴋ ʙᴏᴛ – ᴍᴍᴡ ʙᴏᴛᴢ◢ ™</blockquote></b>
<blockquote>• 📌 <b>ɢʀᴏᴜᴘ :</b> {} (<code>{}</code>)
• 👥 <b>ᴛᴏᴛᴀʟ ᴍᴇᴍʙᴇʀs :</b> <code>{}</code>
• 👤 <b>ᴀᴅᴅᴇᴅ ʙʏ :</b> {}</blockquote>"""

    LOG_TEXT_C = """<b><blockquote>📢 <b>ɴᴇᴡ ᴄʜᴀɴɴᴇʟ ᴄᴏɴɴᴇᴄᴛᴇᴅ</b></blockquote> 

<b><blockquote>◤ᴍᴜʟᴛɪ ᴛᴀsᴋ ʙᴏᴛ – ᴍᴍᴡ ʙᴏᴛᴢ◢ ™</blockquote></b>
<blockquote>• 📌 <b>ᴄʜᴀɴɴᴇʟ :</b> {} (<code>{}</code>)
• 👥 <b>sᴜʙsᴄʀɪʙᴇʀs :</b> <code>{}</code>
• 👤 <b>ᴄᴏɴɴᴇᴄᴛᴇᴅ ʙʏ :</b> {}</blockquote>"""

    LOG_TEXT_P = """<b><blockquote>👤 <b>ɴᴇᴡ ᴜsᴇʀ ʀᴇɢɪsᴛᴇʀᴇᴅ</b></blockquote> 

<b><blockquote>◤ᴍᴜʟᴛɪ ᴛᴀsᴋ ʙᴏᴛ – ᴍᴍᴡ ʙᴏᴛᴢ◢ ™</blockquote></b>
<blockquote>• 🆔 <b>ɪᴅ :</b> <code>{}</code>
• ✨ <b>ɴᴀᴍᴇ :</b> {}</blockquote>"""

    ABOUT_TXT = """<b><blockquote>ℹ️ <b>ᴀʙᴏᴜᴛ ᴍᴜʟᴛɪ ᴛᴀsᴋ ʙᴏᴛ – ᴍᴍᴡ ʙᴏᴛᴢ ™</b></blockquote> 

<blockquote>○ 🤖 <b>ɴᴀᴍᴇ :</b> <i>ᴍᴜʟᴛɪ ᴛᴀsᴋ ʙᴏᴛ – ᴍᴍᴡ ʙᴏᴛᴢ ™</i>
○ 👨‍💻 <b>ᴄʀᴇᴀᴛᴇᴅ ʙʏ :</b> <a href='https://t.me/mallumovieworldmain1'>ᴍᴍᴡ ʙᴏᴛᴢ</a>
○ 📚 <b>ʟɪʙʀᴀʀʏ :</b> <a href='https://docs.pyrogram.org/'>ᴘʏʀᴏғᴏʀᴋ 2.3.45 (ᴘʏᴛʜᴏɴ 3.12 + ᴜᴠʟᴏᴏᴘ)</a>
○ 🔄 <b>ᴛᴀsᴋ ʀᴇᴄᴏᴠᴇʀʏ :</b> ᴅᴜᴀʟ-ʟᴀʏᴇʀ ᴘᴇʀsɪsᴛᴇɴᴛ ᴀᴜᴛᴏ-ʀᴇsᴜᴍᴇ (<code>/taskreport</code>)
○ 🎬 <b>sᴛʀᴇᴀᴍ ᴇɴɢɪɴᴇ :</b> ʜᴛᴛᴘ 206 ʙʏᴛᴇ-ʀᴀɴɢᴇ + 4 ᴇxᴛᴇʀɴᴀʟ ᴘʟᴀʏᴇʀs (ᴘʟᴀʏɪᴛ, ᴍx, ᴠʟᴄ, s ᴘʟᴀʏᴇʀ)
○ ⚡ <b>ʀᴀᴛᴇ ʟɪᴍɪᴛᴇʀ :</b> ᴄᴇɴᴛʀᴀʟɪᴢᴇᴅ ᴢᴇʀᴏ-ғʟᴏᴏᴅᴡᴀɪᴛ ᴄᴏᴀʟᴇsᴄɪɴɢ (ᴜɴʟɪᴍɪᴛᴇᴅ ᴄᴏɴᴄᴜʀʀᴇɴᴄʏ)
○ 💾 <b>ᴅᴀᴛᴀʙᴀsᴇ :</b> <a href='https://www.mongodb.com/'>ᴍᴏɴɢᴏ ᴅʙ + ᴏ(1) ʟ1/ʟ2 ғᴀsᴛ ᴄᴀᴄʜᴇ</a>
○ 🚀 <b>ᴠᴇʀsɪᴏɴ :</b> ᴠ8.0 <i>[ ᴜʟᴛʀᴀ ᴍᴀx ᴄᴏᴜɴᴄɪʟ ᴇᴅɪᴛɪᴏɴ ]</i></blockquote></b>"""

    HELP = """<b><blockquote>📖 ᴍᴜʟᴛɪ ᴛᴀsᴋ ʙᴏᴛ – ᴍᴍᴡ ʙᴏᴛᴢ ™ — ᴍᴀsᴛᴇʀ ɢᴜɪᴅᴇ</blockquote>
━━━━━━━━━━━━━━━━━━━━━━

<blockquote>🎬 <b>ᴀᴜᴛᴏ, ᴍᴇᴅɪᴀ &amp; ʀᴇᴄᴏᴠᴇʀʏ ᴘʀᴏ ғᴇᴀᴛᴜʀᴇs (<code>/autoset</code>):</b>
• 📝 <b>ᴀᴜᴛᴏ ᴄᴀᴘᴛɪᴏɴ:</b> <code>/autocaption</code>, <code>/setcaption</code>, <code>/addcaption</code>, <code>/caption</code>, <code>/delcaption</code>
• ✏️ <b>ᴀᴜᴛᴏ ʀᴇɴᴀᴍᴇ:</b> <code>/autorename</code>, <code>/setformat</code>, <code>/setprefix</code>, <code>/setsuffix</code>, <code>/rename</code>
• ⚡ <b>ᴄᴏᴍᴘʀᴇss &amp; ʀᴇᴄᴏᴠᴇʀʏ:</b> <code>/compress</code>, <code>/autocompress</code>, <code>/ffmpeg</code>, <code>/recover</code>, <code>/taskreport</code>
• 🌐 <b>ᴀᴜᴛᴏ &amp; ғɪʟᴇ sᴛʀᴇᴀᴍ:</b> <code>/autostream</code>, <code>/stream</code>, <code>/getfile</code>, <code>/revokestream</code>, <code>/myfiles</code></blockquote>

<blockquote>🛡️ <b>ᴘʀᴏ ɢʀᴏᴜᴘ ᴍᴀɴᴀɢᴇᴍᴇɴᴛ &amp; ʜᴇʟᴘᴅᴇsᴋ (<code>/helpdesk</code>):</b>
• 👮 <b>ᴀᴅᴍɪɴ &amp; ʟᴏᴄᴋs:</b> <code>/promote</code>, <code>/demote</code>, <code>/ban</code>, <code>/mute</code>, <code>/warn</code>, <code>/purge</code>, <code>/lock</code>, <code>/unlock</code>, <code>/antiflood</code>, <code>/raidmode</code></blockquote>

<blockquote>📢 <b>ᴘʀᴏ ᴄʜᴀɴɴᴇʟ ᴍᴀɴᴀɢᴇᴍᴇɴᴛ &amp; ʜᴇʟᴘᴇʀ (<code>/channelhelp</code>):</b>
• 📌 <b>ᴄʜᴀɴɴᴇʟ sᴜɪᴛᴇ:</b> <code>/connect</code>, <code>/cpost</code>, <code>/cedit</code>, <code>/cschedule</code>, <code>/cbatch</code>, <code>/cautostream</code>, <code>/cautocaption</code></blockquote>
━━━━━━━━━━━━━━━━━━━━━━</b>"""
