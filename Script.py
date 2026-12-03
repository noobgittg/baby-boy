class script(object):
    START_TXT = """<b><blockquote>👋 𝐡𝐞𝐥𝐥𝐨 {}  • ✨ 𝐰𝐞𝐥𝐜𝐨𝐦𝐞 𝐭𝐨 𝐦𝐦𝐰 𝐮𝐥𝐭𝐫𝐚 𝐦𝐚x v8.0</blockquote>
🤖 𝐦𝐲 𝐧𝐚𝐦𝐞 𝐢s <a href=https://t.me/{}>{}</a> 
⚡ 𝐢 𝐚𝐦 𝐚𝐧 <b>𝐮𝐥𝐭𝐫𝐚-𝐟𝐚s𝐭 𝐚𝐥𝐥-𝐢𝐧-𝐨𝐧𝐞 𝐠𝐫𝐨𝐮𝐩 &amp; 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐦𝐚𝐧𝐚𝐠𝐞𝐫, 𝐟𝐚𝐮𝐥𝐭-𝐭𝐨𝐥𝐞𝐫𝐚𝐧𝐭 𝐟𝐟𝐦𝐩𝐞𝐠 𝐜𝐨𝐦𝐩𝐫𝐞ss𝐨𝐫, 𝐡𝐭𝐭𝐩 206 4-𝐩𝐥𝐚𝐲𝐞𝐫 s𝐭𝐫𝐞𝐚𝐦𝐞𝐫 &amp; 𝐚𝐮𝐭𝐨-𝐫𝐞𝐧𝐚𝐦𝐞𝐫</b> 

🎬 <b>𝐮𝐥𝐭𝐫𝐚 𝐦𝐞𝐝𝐢𝐚, 𝐫𝐞𝐜𝐨𝐯𝐞𝐫𝐲 &amp; s𝐭𝐫𝐞𝐚𝐦 s𝐮𝐢𝐭𝐞 (<code>/autoset</code>):</b>
• ⚡ <b>𝐚𝐮𝐭𝐨 𝐜𝐚𝐩𝐭𝐢𝐨𝐧 • 𝐚𝐮𝐭𝐨 𝐫𝐞𝐧𝐚𝐦𝐞 • 𝐚𝐮𝐭𝐨 𝐟𝐨𝐫𝐰𝐚𝐫𝐝 • 𝐡𝐭𝐭𝐩 206 s𝐭𝐫𝐞𝐚𝐦 (𝐩𝐥𝐚𝐲𝐢𝐭 • 𝐦x • 𝐯𝐥𝐜 • s 𝐩𝐥𝐚𝐲𝐞𝐫) • 5-𝐦𝐢𝐧 𝐭𝐮𝐫𝐛𝐨 𝐟𝐟𝐦𝐩𝐞𝐠 • 𝐚𝐮𝐭𝐨 𝐭𝐚s𝐤 𝐫𝐞𝐜𝐨𝐯𝐞𝐫𝐲 • 𝐟𝐢𝐥𝐞 𝐩𝐫𝐨 s𝐭𝐮𝐝𝐢𝐨</b>

🛡️ <b>𝐩𝐫𝐨 𝐠𝐫𝐨𝐮𝐩 𝐡𝐞𝐥𝐩𝐝𝐞s𝐤 &amp; 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐡𝐞𝐥𝐩𝐞𝐫 (<code>/helpdesk</code> • <code>/channelhelp</code>):</b>
• 📌 <b>70+ 𝐠𝐫𝐨𝐮𝐩 𝐦𝐨𝐝𝐞𝐫𝐚𝐭𝐢𝐨𝐧 &amp; 16 𝐥𝐨𝐜𝐤s • 35+ 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐩𝐨s𝐭, s𝐜𝐡𝐞𝐝𝐮𝐥𝐞 &amp; 𝐭𝐞𝐦𝐩𝐥𝐚𝐭𝐞 𝐭𝐨𝐨𝐥s • 24/7 𝐮𝐩𝐭𝐢𝐦𝐞 𝐦𝐨𝐧𝐢𝐭𝐨𝐫 (<code>/uptime</code>)</b>

🚀 <b>𝐭𝐚𝐩 𝐚𝐧𝐲 𝐦𝐨𝐝𝐮𝐥𝐞 𝐛𝐞𝐥𝐨𝐰 𝐟𝐨𝐫 𝐢𝐧s𝐭𝐚𝐧𝐭 𝐳𝐞𝐫𝐨-𝐥𝐚𝐠 𝐨𝐩𝐞𝐫𝐚𝐭𝐢𝐨𝐧!</b></b>"""

    CUSTOM_FILE_CAPTION = """<b>📁 <b>𝐟𝐢𝐥𝐞 𝐧𝐚𝐦𝐞 :</b> <code>{file_name}</code>
💾 <b>𝐟𝐢𝐥𝐞 s𝐢𝐳𝐞 :</b> <code>{file_size}</code>

╔═════••═════╗
▣ 📢 <a href=https://t.me/mallumovieworldmain1> 𝐮𝐩𝐝𝐚𝐭𝐞s 𝐜𝐡𝐚𝐧𝐧𝐞𝐥</a> 
╚═════••═════╝

<blockquote>⚡ 𝐩𝐨𝐰𝐞𝐫𝐞𝐝 𝐛𝐲 𝐦𝐦𝐰 𝐮𝐥𝐭𝐫𝐚 𝐦𝐚x v8.0 𝐞𝐧𝐠𝐢𝐧𝐞</blockquote></b>"""

    STATUS_TXT = """<b>📊 <b>𝐮𝐥𝐭𝐫𝐚 𝐦𝐚x 𝐞𝐧𝐠𝐢𝐧𝐞 &amp; 𝐝𝐚𝐭𝐚𝐛𝐚s𝐞 s𝐭𝐚𝐭𝐮s</b> 
━━━━━━━━━━━━━━━━━━━━━━
<blockquote>👥 <b>𝐫𝐞𝐠𝐢s𝐭𝐞𝐫𝐞𝐝 𝐮s𝐞𝐫s :</b> <code>{}</code>
💬 <b>𝐚𝐜𝐭𝐢𝐯𝐞 𝐠𝐫𝐨𝐮𝐩s :</b> <code>{}</code>
📢 <b>𝐦𝐚𝐧𝐚𝐠𝐞𝐝 𝐜𝐡𝐚𝐧𝐧𝐞𝐥s :</b> <code>{}</code></blockquote>

⚙️ <b>𝐡𝐞𝐥𝐩𝐝𝐞s𝐤, 𝐫𝐞𝐜𝐨𝐯𝐞𝐫𝐲 &amp; 𝐚𝐮𝐭𝐨𝐦𝐚𝐭𝐢𝐨𝐧 𝐝𝐚𝐭𝐚</b>
<blockquote>• 📝 <b>s𝐚𝐯𝐞𝐝 𝐧𝐨𝐭𝐞s :</b> <code>{}</code> │ 🔍 <b>𝐟𝐢𝐥𝐭𝐞𝐫s :</b> <code>{}</code>
• ⚠️ <b>𝐚𝐜𝐭𝐢𝐯𝐞 𝐰𝐚𝐫𝐧s :</b> <code>{}</code> │ 📋 <b>𝐦𝐨𝐝 𝐥𝐨𝐠s :</b> <code>{}</code>
• 🔄 <b>𝐛𝐚𝐜𝐤𝐠𝐫𝐨𝐮𝐧𝐝 𝐭𝐚s𝐤s :</b> <code>{}</code></blockquote>

💾 <b>𝐦𝐨𝐧𝐠𝐨𝐝𝐛 s𝐭𝐨𝐫𝐚𝐠𝐞</b>
<blockquote>• 📦 <b>𝐮s𝐞𝐝 s𝐭𝐨𝐫𝐚𝐠𝐞 :</b> <code>{:.2f} 𝐦𝐛</code>
• 🟢 <b>𝐟𝐫𝐞𝐞 s𝐭𝐨𝐫𝐚𝐠𝐞 :</b> <code>{:.2f} 𝐦𝐛</code></blockquote></b>"""

    LOG_TEXT_G = """💬 <b>𝐧𝐞𝐰 𝐠𝐫𝐨𝐮𝐩 𝐫𝐞𝐠𝐢s𝐭𝐞𝐫𝐞𝐝</b> 

<b><blockquote>◤𝐦𝐦𝐰 𝐮𝐥𝐭𝐫𝐚 𝐦𝐚x◢ ™</blockquote></b>
• 📌 <b>𝐠𝐫𝐨𝐮𝐩 :</b> {} (<code>{}</code>)
• 👥 <b>𝐭𝐨𝐭𝐚𝐥 𝐦𝐞𝐦𝐛𝐞𝐫s :</b> <code>{}</code>
• 👤 <b>𝐚𝐝𝐝𝐞𝐝 𝐛𝐲 :</b> {}
"""

    LOG_TEXT_C = """📢 <b>𝐧𝐞𝐰 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐜𝐨𝐧𝐧𝐞𝐜𝐭𝐞𝐝</b> 

<b><blockquote>◤𝐦𝐦𝐰 𝐮𝐥𝐭𝐫𝐚 𝐦𝐚x◢ ™</blockquote></b>
• 📌 <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 :</b> {} (<code>{}</code>)
• 👥 <b>s𝐮𝐛s𝐜𝐫𝐢𝐛𝐞𝐫s :</b> <code>{}</code>
• 👤 <b>𝐜𝐨𝐧𝐧𝐞𝐜𝐭𝐞𝐝 𝐛𝐲 :</b> {}
"""

    LOG_TEXT_P = """👤 <b>𝐧𝐞𝐰 𝐮s𝐞𝐫 𝐫𝐞𝐠𝐢s𝐭𝐞𝐫𝐞𝐝</b> 

<b><blockquote>◤𝐦𝐦𝐰 𝐮𝐥𝐭𝐫𝐚 𝐦𝐚x◢ ™</blockquote></b>
• 🆔 <b>𝐢𝐝 :</b> <code>{}</code>
• ✨ <b>𝐧𝐚𝐦𝐞 :</b> {}
"""

    ABOUT_TXT = """<b>ℹ️ 𝐚𝐛𝐨𝐮𝐭 𝐦𝐦𝐰 𝐮𝐥𝐭𝐫𝐚 𝐦𝐚x v8.0</b> 

<blockquote>○ 🤖 <b>𝐧𝐚𝐦𝐞 :</b> <i>𝐦𝐦𝐰 𝐮𝐥𝐭𝐫𝐚 𝐦𝐚x 𝐚𝐥𝐥-𝐢𝐧-𝐨𝐧𝐞 𝐩𝐫𝐨 𝐞𝐧𝐠𝐢𝐧𝐞</i>
○ 👨‍💻 <b>𝐜𝐫𝐞𝐚𝐭𝐞𝐝 𝐛𝐲 :</b> <a href='https://t.me/mallumovieworldmain1'>𝐦𝐦𝐰 𝐛𝐨𝐭𝐳</a>
○ 📚 <b>𝐥𝐢𝐛𝐫𝐚𝐫𝐲 :</b> <a href='https://docs.pyrogram.org/'>𝐩𝐲𝐫𝐨𝐟𝐨𝐫𝐤 2.3.45 (𝐩𝐲𝐭𝐡𝐨𝐧 3.12 + 𝐮𝐯𝐥𝐨𝐨𝐩)</a>
○ 🔄 <b>𝐭𝐚s𝐤 𝐫𝐞𝐜𝐨𝐯𝐞𝐫𝐲 :</b> 𝐝𝐮𝐚𝐥-𝐥𝐚𝐲𝐞𝐫 𝐩𝐞𝐫s𝐢s𝐭𝐞𝐧𝐭 𝐚𝐮𝐭𝐨-𝐫𝐞s𝐮𝐦𝐞 (<code>/taskreport</code>)
○ 🎬 <b>s𝐭𝐫𝐞𝐚𝐦 𝐞𝐧𝐠𝐢𝐧𝐞 :</b> 𝐡𝐭𝐭𝐩 206 𝐛𝐲𝐭𝐞-𝐫𝐚𝐧𝐠𝐞 + 4 𝐞x𝐭𝐞𝐫𝐧𝐚𝐥 𝐩𝐥𝐚𝐲𝐞𝐫s (𝐩𝐥𝐚𝐲𝐢𝐭, 𝐦x, 𝐯𝐥𝐜, s 𝐩𝐥𝐚𝐲𝐞𝐫)
○ ⚡ <b>𝐫𝐚𝐭𝐞 𝐥𝐢𝐦𝐢𝐭𝐞𝐫 :</b> 𝐜𝐞𝐧𝐭𝐫𝐚𝐥𝐢𝐳𝐞𝐝 𝐳𝐞𝐫𝐨-𝐟𝐥𝐨𝐨𝐝𝐰𝐚𝐢𝐭 𝐜𝐨𝐚𝐥𝐞s𝐜𝐢𝐧𝐠 (𝐮𝐧𝐥𝐢𝐦𝐢𝐭𝐞𝐝 𝐜𝐨𝐧𝐜𝐮𝐫𝐫𝐞𝐧𝐜𝐲)
○ 💾 <b>𝐝𝐚𝐭𝐚𝐛𝐚s𝐞 :</b> <a href='https://www.mongodb.com/'>𝐦𝐨𝐧𝐠𝐨 𝐝𝐛 + 𝐨(1) 𝐥1/𝐥2 𝐟𝐚s𝐭 𝐜𝐚𝐜𝐡𝐞</a>
○ 🚀 <b>𝐯𝐞𝐫s𝐢𝐨𝐧 :</b> v8.0 <i>[ 𝐮𝐥𝐭𝐫𝐚 𝐦𝐚x 𝐜𝐨𝐮𝐧𝐜𝐢𝐥 𝐞𝐝𝐢𝐭𝐢𝐨𝐧 ]</i></blockquote>"""

    HELP = """<b><blockquote>📖 𝐦𝐦𝐰 𝐮𝐥𝐭𝐫𝐚 𝐦𝐚x v8.0 — 𝐦𝐚s𝐭𝐞𝐫 𝐠𝐮𝐢𝐝𝐞 </blockquote>
━━━━━━━━━━━━━━━━━━━━━━

🎬 <b>𝐚𝐮𝐭𝐨, 𝐦𝐞𝐝𝐢𝐚 &amp; 𝐫𝐞𝐜𝐨𝐯𝐞𝐫𝐲 𝐩𝐫𝐨 𝐟𝐞𝐚𝐭𝐮𝐫𝐞s (<code>/autoset</code>):</b>
• 📝 <b>𝐚𝐮𝐭𝐨 𝐜𝐚𝐩𝐭𝐢𝐨𝐧:</b> <code>/autocaption</code>, <code>/setcaption</code>, <code>/addcaption</code>, <code>/caption</code>, <code>/delcaption</code>
• ✏️ <b>𝐚𝐮𝐭𝐨 𝐫𝐞𝐧𝐚𝐦𝐞:</b> <code>/autorename</code>, <code>/setformat</code>, <code>/setprefix</code>, <code>/setsuffix</code>, <code>/rename</code>
• ⚡ <b>𝐜𝐨𝐦𝐩𝐫𝐞ss &amp; 𝐫𝐞𝐜𝐨𝐯𝐞𝐫𝐲:</b> <code>/compress</code>, <code>/autocompress</code>, <code>/ffmpeg</code>, <code>/recover</code>, <code>/taskreport</code>
• 🌐 <b>𝐚𝐮𝐭𝐨 &amp; 𝐟𝐢𝐥𝐞 s𝐭𝐫𝐞𝐚𝐦:</b> <code>/autostream</code>, <code>/stream</code>, <code>/getfile</code>, <code>/revokestream</code>, <code>/myfiles</code>

🛡️ <b>𝐩𝐫𝐨 𝐠𝐫𝐨𝐮𝐩 𝐦𝐚𝐧𝐚𝐠𝐞𝐦𝐞𝐧𝐭 &amp; 𝐡𝐞𝐥𝐩𝐝𝐞s𝐤 (<code>/helpdesk</code>):</b>
• 👮 <b>𝐚𝐝𝐦𝐢𝐧 &amp; 𝐥𝐨𝐜𝐤s:</b> <code>/promote</code>, <code>/demote</code>, <code>/ban</code>, <code>/mute</code>, <code>/warn</code>, <code>/purge</code>, <code>/lock</code>, <code>/unlock</code>, <code>/antiflood</code>, <code>/raidmode</code>

📢 <b>𝐩𝐫𝐨 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐦𝐚𝐧𝐚𝐠𝐞𝐦𝐞𝐧𝐭 &amp; 𝐡𝐞𝐥𝐩𝐞𝐫 (<code>/channelhelp</code>):</b>
• 📌 <b>𝐜𝐡𝐚𝐧𝐧𝐞𝐥 s𝐮𝐢𝐭𝐞:</b> <code>/connect</code>, <code>/cpost</code>, <code>/cedit</code>, <code>/cschedule</code>, <code>/cbatch</code>, <code>/cautostream</code>, <code>/cautocaption</code>
━━━━━━━━━━━━━━━━━━━━━━</b>"""
