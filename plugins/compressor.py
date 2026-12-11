import os, re, time, secrets, asyncio
from typing import Tuple, Optional, Dict, Any
from pyrogram import Client, filters
from pyrogram.errors import FloodWait
from pyrogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery, ForceReply
from config import Config
from info import COMMAND_PREFIXES, LOG_CHANNEL
from plugins.core_db import user_repo, file_repo, task_repo
from plugins.core_utils import cache, to_smallcaps, format_watermark, humanbytes, time_formatter, clean_temp_files, sanitize_filename, safe_temp_filepath, progress_for_pyrogram, safe_edit_text, safe_reply_text, safe_send_message, safe_forward_message, bounded_media_job, execute_with_floodwait, safe_send_document, pro_floodwait_sleep, _flood_wait_seconds, task_manager, spawn_mega_task
from plugins.core_services import get_media_attributes, get_detailed_mediainfo, telegram_media_metadata, compress_media, compress_audio, compress_to_target_size, remux_container, validate_media_output, check_media_streams, resolve_thumbnail, extract_and_format_caption, schedule_deletion, download_media_with_auth_recovery, get_ffmpeg_status, optimize_code_file, compress_file_to_zip
from plugins.media_types import is_code_file, detect_code_language, is_audio_mime, is_video_mime, normalize_mime, extract_message_media

MAX_BOT_FILE_SIZE = int(getattr(Config, "LARGE_FILE_THRESHOLD_BYTES", 2 * 1024 * 1024 * 1024))
_RECOVERY_LOCK = None
_RECOVERY_LOCK_LOOP = None
def _get_recovery_lock():
    global _RECOVERY_LOCK, _RECOVERY_LOCK_LOOP
    try: loop = asyncio.get_running_loop()
    except RuntimeError: loop = None
    if _RECOVERY_LOCK is None or _RECOVERY_LOCK_LOOP is not loop:
        _RECOVERY_LOCK = asyncio.Lock(); _RECOVERY_LOCK_LOOP = loop
    return _RECOVERY_LOCK
_IN_FLIGHT: Dict[str, str] = {}

@Client.on_message(filters.command(["ffmpeg"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def ffmpeg_status_cmd(client, message):
    st = await get_ffmpeg_status()
    rep = task_manager.get_recovery_report()
    badge = " READY" if st.get("ok") else " NOT FOUND"
    await safe_reply_text(message, f" <b>{to_smallcaps('ffmpeg & media encoder status')}</b>\n\n• <b>{to_smallcaps('status')}</b> : <code>{badge}</code>\n• <b>{to_smallcaps('ffmpeg binary')}</b> : <code>{st.get('ffmpeg_bin','ffmpeg')}</code>\n• <b>{to_smallcaps('ffprobe binary')}</b> : <code>{st.get('ffprobe_bin','ffprobe')}</code>\n• <b>{to_smallcaps('version')}</b> : <code>{st.get('version','Unknown')}</code>\n• <b>{to_smallcaps('video codecs')}</b> : <code>libx264 • {'libx265 • ' if st.get('has_h265') else ''}yuv420p • +faststart</code>\n• <b>{to_smallcaps('audio codecs')}</b> : <code>AAC • libmp3lame</code>\n• <b>{to_smallcaps('task recovery')}</b> : <code>Active (Completed: {rep['completed_tasks']} • Recovered: {rep['recovered_tasks']})</code>\n\n {to_smallcaps('use /compress or /autocompress!')}{format_watermark()}", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(f"♻️ {to_smallcaps('recovery report')}", callback_data="task_rec#report"), InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home"), InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data="close_data")]]))

def _build_recovery_keyboard():
    return InlineKeyboardMarkup([ [InlineKeyboardButton(f" {to_smallcaps('resume all (auto)')}", callback_data="task_rec#run"), InlineKeyboardButton(f"🔄 {to_smallcaps('refresh')}", callback_data="task_rec#report")], [InlineKeyboardButton(f"📥 {to_smallcaps('finish downloads')}", callback_data="task_rec#dl"), InlineKeyboardButton(f"✏️ {to_smallcaps('finish compress/rename')}", callback_data="task_rec#proc")], [InlineKeyboardButton(f"📋 {to_smallcaps('task queue')}", callback_data="pvt_dash#home"), InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home"), InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data="close_data")] ])

@Client.on_message(filters.command(["recover","taskreport"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def task_recovery_report_cmd(client, message):
    if message.command[0].lower() == "recover":
        status = await safe_reply_text(message, f" <b>{to_smallcaps('stage-aware recovery launched in background...')}</b>", reply_markup=_build_recovery_keyboard())
        async def _bg():
            report = await recover_and_complete_pending_tasks(client, trigger_source="manual_command")
            await safe_edit_text(status, format_task_execution_report_text(report), reply_markup=_build_recovery_keyboard())
        spawn_mega_task(_bg(), name=f"recover-cmd-{message.id}"); return
    report = await generate_task_execution_report()
    await safe_reply_text(message, format_task_execution_report_text(report), reply_markup=_build_recovery_keyboard())

@Client.on_callback_query(filters.regex(r"^task_rec#(run|dl|proc|report)$"))
async def task_recovery_callback(client, query):
    act = query.matches[0].group(1)
    if act in ("run","dl","proc"):
        stage = None if act=="run" else ("downloading" if act=="dl" else "processing")
        label = "resuming all pending tasks..." if act=="run" else ("completing downloads..." if act=="dl" else "completing compress/rename...")
        await query.answer(to_smallcaps(label))
        await safe_edit_text(query.message, f" <b>{to_smallcaps(label)}</b>", reply_markup=_build_recovery_keyboard())
        async def _bg():
            report = await recover_and_complete_pending_tasks(client, trigger_source=f"callback_{act}", stage_filter=stage)
            await safe_edit_text(query.message, format_task_execution_report_text(report), reply_markup=_build_recovery_keyboard())
        spawn_mega_task(_bg(), name=f"recover-cb-{act}-{query.id}"); return
    await query.answer(" TASK EXECUTION REPORT")
    await safe_edit_text(query.message, format_task_execution_report_text(await generate_task_execution_report()), reply_markup=_build_recovery_keyboard())

@Client.on_message(filters.private & filters.command(["autocompress"], prefixes=COMMAND_PREFIXES))
async def toggle_autocompress_cmd(client, message):
    uid = message.from_user.id
    u = await user_repo.get_or_create(uid, message.from_user.first_name, message.from_user.username)
    new = not bool(u.get("auto_compress", False))
    if len(message.command) > 1: new = message.command[1].strip().lower() in ("on","true","1","yes","enable")
    await user_repo.update_user(uid, {"auto_compress": new})
    await safe_reply_text(message, f" <b>{to_smallcaps('auto-compressor mode')}</b>\n\n• <b>{to_smallcaps('status')}</b> : <code>{' ENABLED' if new else ' DISABLED'}</code>\n• <b>{to_smallcaps('default preset')}</b> : <code>720p HD (Superfast CRF 28)</code>{format_watermark()}", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(f"⚙️ {to_smallcaps('settings')}", callback_data="nav_settings"), InlineKeyboardButton(f"🏠 {to_smallcaps('home')}", callback_data="nav_home")]]))

async def run_auto_compress_workflow(client, media_msg, user_id):
    u = await user_repo.get_user(user_id)
    res = str((u.get("resolution") if u else "720p") or "720p").lower().replace("p","").strip()
    scale_h = int(res) if res.isdigit() else 720
    preset = str((u.get("compression_preset") if u else "turbo") or "turbo").lower()
    if preset not in ("hyper","turbo","ultrafast","superfast","veryfast","fast","hevc"): preset="turbo"
    status = await safe_reply_text(media_msg, f" <b>{to_smallcaps(f'auto-compressing media ({scale_h}p {preset})...')}</b>", quote=True)
    return await perform_compression_job(client, media_msg, status, user_id, scale_h, 28, preset, False, None)

_RE_RES = re.compile(r"\b(240|360|480|540|720|1080)p\b")
_RE_CRF = re.compile(r"\bcrf\s*(\d{2})\b")
_RE_AUD = re.compile(r"\b(48k|64k|96k|128k|160k|192k|copy)\b")
_RE_SPD = re.compile(r"\b(hyper|turbo|ultrafast|superfast|veryfast|fast|quality|hevc)\b")
_RE_PCT = re.compile(r"\b(\d{1,2}(?:\.\d+)?)\s*%")
_RE_GB = re.compile(r"\b(\d+(?:\.\d+)?)\s*(?:gb|g)\b")
_RE_MB = re.compile(r"\b(\d+(?:\.\d+)?)\s*(?:mb|m)?\b")
def parse_custom_compress_input(text: str, orig_size_bytes: int = 0) -> Dict[str, Any]:
    raw = (text or "").strip().lower()
    r: Dict[str, Any] = {"target_mb": None, "scale_h": None, "speed": None, "audio_br": None, "crf": None, "has_custom_res": False}
    if not raw: return r
    m = _RE_RES.search(raw)
    if m: r["scale_h"]=int(m.group(1)); r["has_custom_res"]=True; raw=raw[:m.start()]+" "+raw[m.end():]
    elif "auto" in raw: r["scale_h"]=0
    m = _RE_CRF.search(raw)
    if m: r["crf"]=max(16,min(40,int(m.group(1)))); raw=raw[:m.start()]+" "+raw[m.end():]
    m = _RE_AUD.search(raw)
    if m: r["audio_br"]=m.group(1); raw=raw[:m.start()]+" "+raw[m.end():]
    m = _RE_SPD.search(raw)
    if m:
        t=m.group(1); r["speed"]="superfast" if t=="quality" else ("hyper" if t=="ultrafast" else t); raw=raw[:m.start()]+" "+raw[m.end():]
    m = _RE_PCT.search(raw)
    if m and orig_size_bytes>0:
        pct=max(5.0,min(95.0,float(m.group(1)))); orig_mb=orig_size_bytes/1048576.0
        r["target_mb"]=round(max(1.0,min(1900.0,orig_mb*pct/100.0)),1); raw=raw[:m.start()]+" "+raw[m.end():]
    if r["target_mb"] is None:
        m=_RE_GB.search(raw)
        if m: r["target_mb"]=round(max(1.0,min(1900.0,float(m.group(1))*1024.0)),1)
        else:
            m=_RE_MB.search(raw)
            if m:
                v=float(m.group(1))
                if v<=4.0 and "." in m.group(1): v*=1024.0
                if v>=1.0: r["target_mb"]=round(max(1.0,min(1900.0,v)),1)
    return r

async def _get_or_init_custom_comp_cfg(user_id, msg_id, orig_size_bytes, duration_sec=0):
    key=f"custcomp_cfg_{user_id}_{msg_id}"
    cfg=await cache.get(key)
    if isinstance(cfg, dict) and cfg.get("target_mb"): return cfg
    orig_mb=orig_size_bytes/1048576.0 if orig_size_bytes>0 else 1000.0
    if orig_mb>2000: d=700.0
    elif orig_mb>1000: d=450.0
    elif orig_mb>400: d=250.0
    else: d=max(1.0,round(orig_mb*0.45,1))
    long_or_big = duration_sec>=2400 or orig_mb>=1200
    cfg={"target_mb":float(d),"scale_h":480 if long_or_big else 0,"speed":"hyper","audio_br":"auto","crf":28,"has_custom_res":bool(long_or_big)}
    await cache.set(key,cfg,ttl=1800); return cfg

@Client.on_message(filters.private & filters.command(["compress","customcompress","fastcompress"], prefixes=COMMAND_PREFIXES))
async def compress_command_handler(client, message):
    from plugins.rename import resolve_target_media_message
    uid=message.from_user.id if message.from_user else message.chat.id
    target=await resolve_target_media_message(client, message, user_id=uid)
    if not target or extract_message_media(target)[0] is None:
        return await safe_reply_text(message, f" <b>{to_smallcaps('please reply to a video or audio file to compress.')}</b>\n• {to_smallcaps('usage')}: <code>/compress 450MB 480p</code>{format_watermark()}")
    cmd=(message.command[0] if message.command else "compress").lower()
    raw_args=message.text.split(None,1)[1].strip() if (message.text and len(message.text.split(None,1))>1) else ""
    media=extract_message_media(target)[0]; orig=int(getattr(media,"file_size",0) or 0); dur=int(getattr(media,"duration",0) or 0)
    if cmd in ("customcompress","ccomp","fastcompress") or raw_args.lower()=="custom":
        if raw_args and raw_args.lower()!="custom":
            p=parse_custom_compress_input(raw_args,orig); cfg=await _get_or_init_custom_comp_cfg(uid,target.id,orig,dur)
            if p.get("target_mb"): cfg["target_mb"]=p["target_mb"]
            if p.get("scale_h") is not None: cfg["scale_h"]=p["scale_h"]; cfg["has_custom_res"]=bool(p["scale_h"]>0)
            if p.get("speed"): cfg["speed"]=p["speed"]
            if p.get("audio_br"): cfg["audio_br"]=p["audio_br"]
            await cache.set(f"custcomp_cfg_{uid}_{target.id}",cfg,ttl=1800)
        return await show_custom_compress_menu(target,message,user_id=uid,is_callback=False)
    target_mb=None
    if raw_args:
        p=parse_custom_compress_input(raw_args,orig); target_mb=p.get("target_mb")
        if target_mb or p.get("scale_h") is not None:
            cfg=await _get_or_init_custom_comp_cfg(uid,target.id,orig,dur)
            if target_mb: cfg["target_mb"]=target_mb; await cache.set(f"comp_target_{uid}_{target.id}",target_mb,ttl=600)
            if p.get("scale_h") is not None: cfg["scale_h"]=p["scale_h"]; cfg["has_custom_res"]=bool(p["scale_h"]>0)
            if p.get("speed"): cfg["speed"]=p["speed"]
            await cache.set(f"custcomp_cfg_{uid}_{target.id}",cfg,ttl=1800)
    await show_compression_menu(target,message,custom_target_mb=target_mb)

@Client.on_callback_query(filters.regex(r"^compress_menu_(\d+)"))
async def compress_menu_callback(client, query):
    mid=int(query.matches[0].group(1)); orig=await client.get_messages(query.message.chat.id,mid)
    if not orig or not orig.media: return await query.answer(to_smallcaps("media not found!"),show_alert=False)
    await query.answer(" FFMPEG COMPRESSOR"); await show_compression_menu(orig,query.message,is_callback=True)

async def show_compression_menu(media_msg, target_msg, is_callback=False, custom_target_mb=None):
    mid=media_msg.id; media=extract_message_media(media_msg)[0]
    fname=sanitize_filename(getattr(media,"file_name",None) or "video.mp4").replace("`","'")
    fsize=int(getattr(media,"file_size",0) or 0); dur=int(getattr(media,"duration",0) or 0)
    mime=normalize_mime(getattr(media,"mime_type","")); is_code=is_code_file(getattr(media,"file_name",""),mime)
    is_va=bool(media_msg.video or media_msg.audio or is_video_mime(mime) or is_audio_mime(mime)) and not is_code
    btn=[]
    if is_code:
        lang=detect_code_language(getattr(media,"file_name",""),mime).upper()
        btn.append([InlineKeyboardButton(f" MINIFY & OPTIMIZE {lang} CODE",callback_data=f"do_comp_{mid}_0_0_codeopt")])
        btn.append([InlineKeyboardButton(" COMPRESS TO .ZIP (L9)",callback_data=f"do_comp_{mid}_0_0_zip"),InlineKeyboardButton(" CODE PRO STUDIO",callback_data=f"codepro_menu_{mid}")])
    elif not is_va: btn.append([InlineKeyboardButton(" COMPRESS FILE TO .ZIP (FAST L9)",callback_data=f"do_comp_{mid}_0_0_zip")])
    btn.append([InlineKeyboardButton(" CUSTOM COMPRESS (SIZE & QUALITY 5-10M)",callback_data=f"custcomp_open_{mid}")])
    if fsize>MAX_BOT_FILE_SIZE: btn.append([InlineKeyboardButton(" AUTO-FIT < 2GB (1.85 GB FFMPEG)",callback_data=f"do_comptarget_{mid}_1850")])
    btn.extend([ [InlineKeyboardButton(" 5-MIN TURBO COMPRESS (FASTEST)",callback_data=f"do_comp_{mid}_480_30_hyper")], [InlineKeyboardButton(" FAST (720P HD)",callback_data=f"do_comp_{mid}_720_28_superfast"),InlineKeyboardButton(" 480P SD (ULTRA FAST)",callback_data=f"do_comp_{mid}_480_30_ultrafast")], [InlineKeyboardButton(" SMALL SIZE (360P)",callback_data=f"do_comp_{mid}_360_32_hyper"),InlineKeyboardButton(" 1080P (FULL HD)",callback_data=f"do_comp_{mid}_1080_24_veryfast")], [InlineKeyboardButton(" BALANCED (CRF 24)",callback_data=f"do_comp_{mid}_0_24_fast"),InlineKeyboardButton(" HIGH QUALITY (CRF 20)",callback_data=f"do_comp_{mid}_0_20_fast")], [InlineKeyboardButton(" H.265 HEVC (720P)",callback_data=f"do_comp_{mid}_720_28_hevc"),InlineKeyboardButton(" FAST REMUX (MP4)",callback_data=f"do_comp_{mid}_0_0_remux")], [InlineKeyboardButton(" TARGET: 700 MB",callback_data=f"do_comptarget_{mid}_700"),InlineKeyboardButton(" TARGET: 350 MB",callback_data=f"do_comptarget_{mid}_350")] ])
    t_mb=custom_target_mb or await cache.get(f"comp_target_{target_msg.chat.id}_{mid}")
    if t_mb and int(t_mb) not in (1850,700,350): btn.append([InlineKeyboardButton(f" CUSTOM TARGET: {int(t_mb)} MB",callback_data=f"do_comptarget_{mid}_{int(t_mb)}")])
    btn.append([InlineKeyboardButton(f"🎬 {to_smallcaps('file stream link')}",callback_data=f"stream_{mid}"),InlineKeyboardButton(f"🔙 {to_smallcaps('back')}",callback_data=f"back_to_media_{mid}")])
    btn.append([InlineKeyboardButton(f"🏠 {to_smallcaps('home')}",callback_data="nav_home"),InlineKeyboardButton(f"❌ {to_smallcaps('close')}",callback_data="close_data")])
    note=f"\n <b>{to_smallcaps('oversized file (> 2gb) detected')}</b>\n" if fsize>MAX_BOT_FILE_SIZE else ""
    text=f" <b>{to_smallcaps('ffmpeg pro video & audio compressor')}</b>\n\n• <b>{to_smallcaps('file name')}</b> : <code>{fname}</code>\n• <b>{to_smallcaps('current size')}</b> : <code>{humanbytes(fsize)}</code>\n• ⏱ <b>{to_smallcaps('duration')}</b> : <code>{time_formatter(seconds=dur) if dur>0 else 'Auto-Detect'}</code>\n{note}\n <b>{to_smallcaps('tap custom compress to choose exact size & quality, or pick a preset:')}</b>{format_watermark()}"
    if is_callback: await safe_edit_text(target_msg,text,reply_markup=InlineKeyboardMarkup(btn))
    else: await safe_reply_text(target_msg,text,reply_markup=InlineKeyboardMarkup(btn))

async def show_custom_compress_menu(media_msg, target_msg, user_id, is_callback=True):
    mid=media_msg.id; media=extract_message_media(media_msg)[0]
    fname=sanitize_filename(getattr(media,"file_name",None) or "video.mp4").replace("`","'")
    orig=int(getattr(media,"file_size",0) or 0); dur=int(getattr(media,"duration",0) or 0)

    orig_mb=orig/1048576.0 if orig>0 else 1000.0
    est_dur=max(60,dur) if dur>0 else (max(60,int(orig/(280*1024))) if orig>5242880 else 1800)
    dur_str=time_formatter(seconds=dur) if dur>0 else (f"~{time_formatter(seconds=est_dur)} (Auto)" if orig>5242880 else "Auto-Detect")
    cfg=await _get_or_init_custom_comp_cfg(user_id,mid,orig,dur)
    target_mb=float(cfg.get("target_mb") or 500.0); scale_h=int(cfg.get("scale_h") or 0); speed=str(cfg.get("speed") or "hyper"); audio_br=str(cfg.get("audio_br") or "auto")
    saved=round(max(0.0,(1.0-target_mb/max(0.1,orig_mb))*100.0),1) if orig_mb>target_mb else 0.0
    total_kbps=int(target_mb*8192.0*0.94/max(1,est_dur)); v_kbps=max(65,total_kbps-64)
    res_label=f"{scale_h}p" if scale_h>0 else "Auto Smart"
    labels={"hyper":" 5–10 Min Hyper Turbo","turbo":" 10–15 Min Fast Turbo","superfast":" 15–20 Min HD Quality"}
    short={"hyper":" 5-10m","turbo":" 10-15m","superfast":" 15-20m"}.get(speed," 5-10m")
    chk=lambda c:" " if c else ""
    btn=[[InlineKeyboardButton(f" START CUSTOM COMPRESS ({int(target_mb) if target_mb>=5 else target_mb}MB • {res_label} • {short})",callback_data=f"custcomp_run_{mid}")],[InlineKeyboardButton(" TYPE CUSTOM SIZE / QUALITY (E.G. 450MB 480p)",callback_data=f"custcomp_ask_{mid}")],
    [InlineKeyboardButton(f"{chk(int(target_mb)==150)}150MB",callback_data=f"custcomp_sz_{mid}_150"),InlineKeyboardButton(f"{chk(int(target_mb)==250)}250MB",callback_data=f"custcomp_sz_{mid}_250"),InlineKeyboardButton(f"{chk(int(target_mb)==400)}400MB",callback_data=f"custcomp_sz_{mid}_400"),InlineKeyboardButton(f"{chk(int(target_mb)==500)}500MB",callback_data=f"custcomp_sz_{mid}_500")],
    [InlineKeyboardButton(f"{chk(int(target_mb)==700)}700MB",callback_data=f"custcomp_sz_{mid}_700"),InlineKeyboardButton(f"{chk(int(target_mb)==1000)}1.0GB",callback_data=f"custcomp_sz_{mid}_1000"),InlineKeyboardButton(f"{chk(int(target_mb)==1400)}1.4GB",callback_data=f"custcomp_sz_{mid}_1400"),InlineKeyboardButton(f"{chk(int(target_mb)==1850)}1.85GB",callback_data=f"custcomp_sz_{mid}_1850")],
    [InlineKeyboardButton(" 25% SIZE",callback_data=f"custcomp_pct_{mid}_25"),InlineKeyboardButton(" 40% SIZE",callback_data=f"custcomp_pct_{mid}_40"),InlineKeyboardButton(" 50% SIZE",callback_data=f"custcomp_pct_{mid}_50"),InlineKeyboardButton(" 70% SIZE",callback_data=f"custcomp_pct_{mid}_70")],
    [InlineKeyboardButton(f"{chk(scale_h==0)}AUTO",callback_data=f"custcomp_res_{mid}_0"),InlineKeyboardButton(f"{chk(scale_h==360)}360P",callback_data=f"custcomp_res_{mid}_360"),InlineKeyboardButton(f"{chk(scale_h==480)}480P",callback_data=f"custcomp_res_{mid}_480"),InlineKeyboardButton(f"{chk(scale_h==540)}540P",callback_data=f"custcomp_res_{mid}_540"),InlineKeyboardButton(f"{chk(scale_h==720)}720P",callback_data=f"custcomp_res_{mid}_720"),InlineKeyboardButton(f"{chk(scale_h==1080)}1080P",callback_data=f"custcomp_res_{mid}_1080")],
    [InlineKeyboardButton(f"{chk(speed=='hyper')} 5-10M HYPER",callback_data=f"custcomp_spd_{mid}_hyper"),InlineKeyboardButton(f"{chk(speed=='turbo')} 10-15M FAST",callback_data=f"custcomp_spd_{mid}_turbo"),InlineKeyboardButton(f"{chk(speed=='superfast')} 15-20M HD",callback_data=f"custcomp_spd_{mid}_superfast")],
    [InlineKeyboardButton(f"{chk(audio_br=='auto')} AUTO",callback_data=f"custcomp_aud_{mid}_auto"),InlineKeyboardButton(f"{chk(audio_br=='64k')}64K",callback_data=f"custcomp_aud_{mid}_64k"),InlineKeyboardButton(f"{chk(audio_br=='96k')}96K",callback_data=f"custcomp_aud_{mid}_96k"),InlineKeyboardButton(f"{chk(audio_br=='128k')}128K",callback_data=f"custcomp_aud_{mid}_128k"),InlineKeyboardButton(f"{chk(audio_br=='copy')}COPY",callback_data=f"custcomp_aud_{mid}_copy")],
    [InlineKeyboardButton(" 1-TAP: 350MB • 360P (5M)",callback_data=f"custcomp_quick_{mid}_350_360_hyper"),InlineKeyboardButton(" 1-TAP: 500MB • 480P (7M)",callback_data=f"custcomp_quick_{mid}_500_480_hyper")],
    [InlineKeyboardButton(f"🔙 {to_smallcaps('back to presets')}",callback_data=f"compress_menu_{mid}"),InlineKeyboardButton(f"🏠 {to_smallcaps('home')}",callback_data="nav_home"),InlineKeyboardButton(f"❌ {to_smallcaps('close')}",callback_data="close_data")]]
    text=f" <b>{to_smallcaps('custom ultra-fast compressor studio (5–10 min)')}</b>\n\n• <b>{to_smallcaps('file name')}</b> : <code>{fname}</code>\n• <b>{to_smallcaps('original size')}</b> : <code>{humanbytes(orig)}</code> | ⏱ <b>{to_smallcaps('duration')}</b> : <code>{dur_str}</code>\n• <b>{to_smallcaps('target size')}</b> : <code>{int(target_mb) if target_mb>=5 else target_mb} MB</code> (<code>-{saved}%</code> {to_smallcaps('reduction')})\n• <b>{to_smallcaps('quality / res')}</b> : <code>{res_label}</code> (<code>~{v_kbps} kbps</code> video)\n• <b>{to_smallcaps('audio mode')}</b> : <code>{audio_br.upper()}</code>\n• <b>{to_smallcaps('speed engine')}</b> : <code>{labels.get(speed,labels['hyper'])}</code>\n\n <b>{to_smallcaps('select size, resolution & speed below, then tap start:')}</b>{format_watermark()}"
    if is_callback: await safe_edit_text(target_msg,text,reply_markup=InlineKeyboardMarkup(btn))
    else: await safe_reply_text(target_msg,text,reply_markup=InlineKeyboardMarkup(btn))

@Client.on_callback_query(filters.regex(r"^custcomp_(open|sz|pct|res|spd|aud|ask|run|quick)_(\d+)(?:_([a-zA-Z0-9.]+))?(?:_(\d+)_([a-z]+))?$"))
async def custom_compress_callback_handler(client, query):
    action=query.matches[0].group(1); mid=int(query.matches[0].group(2)); a1=query.matches[0].group(3); a2=query.matches[0].group(4); a3=query.matches[0].group(5)
    uid=query.from_user.id if query.from_user else query.message.chat.id
    orig_msg=await client.get_messages(query.message.chat.id,mid)
    if not orig_msg or not orig_msg.media: return await query.answer(to_smallcaps("original media not found!"),show_alert=False)
    media=extract_message_media(orig_msg)[0]; orig=int(getattr(media,"file_size",0) or 0); dur=int(getattr(media,"duration",0) or 0)
    cfg=await _get_or_init_custom_comp_cfg(uid,mid,orig,dur)
    if action=="open": await query.answer(" CUSTOM ULTRA-FAST COMPRESSOR"); return await show_custom_compress_menu(orig_msg,query.message,uid,is_callback=True)
    if action in ("sz","pct","res","spd","aud") and a1 is not None:
        if action=="sz": cfg["target_mb"]=max(1.0,min(1900.0,float(a1)))
        elif action=="pct":
            pct=max(10.0,min(90.0,float(a1))); cfg["target_mb"]=round(max(1.0,min(1900.0,(orig/1048576.0 if orig>0 else 1000.0)*pct/100.0)),1)
        elif action=="res": cfg["scale_h"]=int(a1); cfg["has_custom_res"]=bool(int(a1)>0)
        elif action=="spd": cfg["speed"]=str(a1).lower()
        elif action=="aud": cfg["audio_br"]=str(a1).lower()
        await cache.set(f"custcomp_cfg_{uid}_{mid}",cfg,ttl=1800); await query.answer(" UPDATED")
        return await show_custom_compress_menu(orig_msg,query.message,uid,is_callback=True)
    if action=="ask":
        await query.answer(" TYPE CUSTOM SIZE & QUALITY")
        await cache.set(f"waiting_custom_comp_{uid}",{"msg_id":mid,"orig_size":orig,"menu_msg_id":query.message.id},ttl=900)
        await safe_send_message(client,chat_id=query.message.chat.id,text=f" <b>{to_smallcaps('enter custom size & quality')}</b>\n\n• <code>450MB 480p</code> • <code>700MB 720p</code> • <code>40%</code>\n {to_smallcaps('send')} <code>/cancel</code> {to_smallcaps('to abort.')}{format_watermark()}",reply_markup=ForceReply(placeholder="e.g. 450MB 480p"))
        return
    if action=="quick" and a1 and a2 and a3: target_mb=max(1.0,min(1900.0,float(a1))); scale_h=int(a2); speed=str(a3).lower(); audio_br=str(cfg.get("audio_br") or "auto"); respect=bool(scale_h>0)
    else: target_mb=max(1.0,min(1900.0,float(cfg.get("target_mb") or 500.0))); scale_h=int(cfg.get("scale_h") or 0); speed=str(cfg.get("speed") or "hyper"); audio_br=str(cfg.get("audio_br") or "auto"); respect=bool(cfg.get("has_custom_res") and scale_h>0)
    await query.answer(f" STARTING {int(target_mb)}MB ULTRA-FAST COMPRESSION...")
    cancel=InlineKeyboardMarkup([[InlineKeyboardButton(f"❌ {to_smallcaps('cancel compression')}",callback_data="cancel_op")]])
    status=await safe_edit_text(query.message,f" <b>{to_smallcaps('initializing custom ultra-fast ffmpeg engine...')}</b>\n• <b>{to_smallcaps('target size')}</b> : <code>{target_mb} MB</code>\n• <b>{to_smallcaps('quality / res')}</b> : <code>{f'{scale_h}p' if scale_h>0 else 'Auto Smart'}</code>",reply_markup=cancel)
    await perform_compression_job(client,orig_msg,status,uid,scale_h,int(cfg.get("crf") or 28),speed,True,target_mb,audio_br,respect)

async def handle_custom_compress_text_input(client, message, wait_data):
    uid=message.from_user.id if message.from_user else message.chat.id
    mid=int(wait_data.get("msg_id",0)) if isinstance(wait_data,dict) else int(wait_data or 0)
    orig=int(wait_data.get("orig_size",0)) if isinstance(wait_data,dict) else 0
    orig_msg=await client.get_messages(message.chat.id,mid)
    if not orig_msg or not orig_msg.media: return await safe_reply_text(message,f" <b>{to_smallcaps('original media no longer exists!')}</b>")
    media=extract_message_media(orig_msg)[0]
    if orig<=0: orig=int(getattr(media,"file_size",0) or 0)
    dur=int(getattr(media,"duration",0) or 0); cfg=await _get_or_init_custom_comp_cfg(uid,mid,orig,dur)
    p=parse_custom_compress_input(message.text or "",orig)
    if p.get("target_mb") is not None: cfg["target_mb"]=p["target_mb"]
    if p.get("scale_h") is not None: cfg["scale_h"]=p["scale_h"]; cfg["has_custom_res"]=bool(p["scale_h"]>0)
    if p.get("speed"): cfg["speed"]=p["speed"]
    if p.get("audio_br"): cfg["audio_br"]=p["audio_br"]
    if p.get("crf"): cfg["crf"]=p["crf"]
    await cache.set(f"custcomp_cfg_{uid}_{mid}",cfg,ttl=1800)
    target_mb=max(1.0,min(1900.0,float(cfg.get("target_mb") or 500.0))); scale_h=int(cfg.get("scale_h") or 0); speed=str(cfg.get("speed") or "hyper"); audio_br=str(cfg.get("audio_br") or "auto"); respect=bool(cfg.get("has_custom_res") and scale_h>0)
    is_target=True
    if p.get("target_mb") is None and p.get("crf") is not None: is_target=False
    cancel=InlineKeyboardMarkup([[InlineKeyboardButton(f"❌ {to_smallcaps('cancel compression')}",callback_data="cancel_op")]])
    status=await safe_reply_text(message,f" <b>{to_smallcaps('starting custom ultra-fast compression...')}</b>\n• <b>{to_smallcaps('target size')}</b> : <code>{target_mb} MB</code>\n• <b>{to_smallcaps('quality / res')}</b> : <code>{f'{scale_h}p' if scale_h>0 else 'Auto Smart'}</code>",reply_markup=cancel)
    return await perform_compression_job(client,orig_msg,status,uid,scale_h,int(cfg.get("crf") or 28),speed,is_target,target_mb if is_target else None,audio_br,respect)

@Client.on_callback_query(filters.regex(r"^do_comp(target)?_(\d+)_(\d+)(?:_(\d+)_([a-z]+))?"))
async def execute_compression(client, query):
    is_target=bool(query.matches[0].group(1)); mid=int(query.matches[0].group(2)); uid=query.from_user.id
    if is_target: target_mb=min(1900.0,float(query.matches[0].group(3))); scale_h=0; crf=28; preset="hyper"
    else: scale_h=int(query.matches[0].group(3)); crf=int(query.matches[0].group(4)); preset=query.matches[0].group(5); target_mb=None
    orig_msg=await client.get_messages(query.message.chat.id,mid)
    if not orig_msg or not orig_msg.media: return await query.answer(to_smallcaps("original media not found!"),show_alert=False)
    await query.answer(" STARTING FFMPEG COMPRESSION...")
    cancel=InlineKeyboardMarkup([[InlineKeyboardButton(f"❌ {to_smallcaps('cancel compression')}",callback_data="cancel_op")]])
    status=await safe_edit_text(query.message,f"⏳ <b>{to_smallcaps('initializing ffmpeg compression workflow...')}</b>",reply_markup=cancel)
    await perform_compression_job(client,orig_msg,status,uid,scale_h,crf,preset,is_target,target_mb,bool(scale_h>0))

@bounded_media_job
async def perform_compression_job(client, original_msg, status, user_id, scale_h, crf, preset, is_target_mode=False, target_mb=None, task_id=None, is_recovery=False, audio_bitrate="auto", respect_custom_height=False):
    mid=original_msg.id; chat_id=original_msg.chat.id if original_msg.chat else user_id
    media=extract_message_media(original_msg)[0]; clean_name=sanitize_filename(getattr(media,"file_name",None) or f"video_{mid}.mp4")
    exp_size=int(getattr(media,"file_size",0) or 0); mime=getattr(media,"mime_type","video/mp4") or "video/mp4"; tg_fid=getattr(media,"file_id",None)
    key=f"compress:{chat_id}:{mid}:{scale_h}:{crf}:{preset}:{int(target_mb or 0)}"
    if not is_recovery and not task_id:
        infl=_IN_FLIGHT.get(key)
        if infl and task_manager.get_task(infl): task_manager.record_metric(skipped=1); return await task_repo.get_task(infl)
        doc=await task_repo.find_by_idempotency_key(key)
        if doc and doc.get("status")=="completed" and doc.get("output_message_id"):
            try:
                out=await client.get_messages(chat_id,int(doc["output_message_id"]))
                if out and out.media:
                    task_manager.record_metric(skipped=1)
                    if status: await safe_edit_text(status,f" <b>{to_smallcaps('this compression task was already completed!')}</b>\n• 🆔 <code>{doc['task_id']}</code>{format_watermark()}")
                    return doc
            except Exception: pass
    if not task_id: task_id=f"comp_{user_id}_{mid}_{scale_h}_{preset}_{secrets.token_hex(3)}"; task_manager.record_metric(detected=1)
    _IN_FLIGHT[key]=task_id
    existing=await task_repo.get_task(task_id)
    dl_dir=existing["work_dir"] if (existing and existing.get("work_dir")) else os.path.abspath(os.path.join(Config.DOWNLOAD_DIR,"persistent_tasks",task_id))
    os.makedirs(dl_dir,exist_ok=True)
    input_path=existing.get("input_path") if (existing and existing.get("input_path")) else safe_temp_filepath(dl_dir, clean_name, prefix="in_")
    u=await user_repo.get_user(user_id)
    from plugins.core_utils import clean_display_filename
    prefix=str((u.get("prefix") if u else "") or "").strip(); suffix=str((u.get("suffix") if u else "") or "").strip()
    base=clean_display_filename(clean_name,preserve_ext=False)
    if prefix and not base.startswith(prefix): base=f"{prefix} {base}"
    if suffix and not base.endswith(suffix): base=f"{base} {suffix}"
    is_hevc=(preset=="hevc"); eff="ultrafast" if is_hevc else preset; vcodec="libx265" if is_hevc else "libx264"
    res_tag=f"{scale_h}p " if scale_h>0 else ""; codec_tag="HEVC " if is_hevc else ""; ext=os.path.splitext(clean_name)[1] or ".mp4"; is_code=is_code_file(clean_name,mime)
    if u and u.get("auto_rename"):
        from plugins.rename import apply_rename_template
        ren=apply_rename_template(clean_name,u,media); rbase,_=os.path.splitext(ren)
        default_out_name=sanitize_filename(f"{rbase}{ext}") if (preset=="codeopt" or (is_code and preset not in ("zip","remux") and not is_target_mode)) else sanitize_filename(f"{rbase}.zip") if preset=="zip" else sanitize_filename(f"{rbase}.mp4")
    elif preset=="codeopt" or (is_code and preset not in ("zip","remux") and not is_target_mode): default_out_name=sanitize_filename(f"optimized {base}{ext}")
    elif preset=="zip": default_out_name=sanitize_filename(f"compressed {base}.zip")
    elif is_target_mode and target_mb: default_out_name=sanitize_filename(f"compressed {int(min(1900.0,float(target_mb)))}MB {res_tag}{base}.mp4")
    elif preset=="remux": default_out_name=sanitize_filename(f"remuxed {base}.mp4")
    else: default_out_name=sanitize_filename(f"compressed {codec_tag}{res_tag or 'CRF '}{base}.mp4")
    output_path=existing.get("output_path") if (existing and existing.get("output_path")) else safe_temp_filepath(dl_dir, default_out_name)
    status_chat=status.chat.id if (status and getattr(status,"chat",None)) else chat_id; status_id=status.id if status else 0
    params={"scale_h":scale_h,"crf":crf,"preset":preset,"is_target_mode":is_target_mode,"target_mb":target_mb,"audio_bitrate":audio_bitrate,"respect_custom_height":respect_custom_height,"clean_name":clean_name,"expected_input_size":exp_size}
    if not existing: await task_repo.create_task(task_id=task_id,task_type="compress",user_id=user_id,chat_id=chat_id,original_message_id=mid,status_chat_id=status_chat,status_message_id=status_id,file_name=clean_name,file_size=exp_size,mime_type=mime,tg_file_id=tg_fid,work_dir=dl_dir,input_path=input_path,output_path=output_path,params=params,idempotency_key=key,max_retries=Config.TASK_MAX_RETRIES)
    else: await task_repo.update_task(task_id,{"status":"running","recovered":bool(is_recovery or existing.get("recovered",False)),"recovery_count":int(existing.get("recovery_count",0))+(1 if is_recovery else 0),"work_dir":dl_dir,"input_path":input_path,"output_path":output_path})
    await task_manager.register_task(task_id=task_id,user_id=user_id,task_type="compress",work_dir=dl_dir,asyncio_task=asyncio.current_task(),stage=existing.get("stage","initialized") if existing else "initialized",params=params)
    max_retries=int((existing or {}).get("max_retries",Config.TASK_MAX_RETRIES) or 4); start=time.time()
    try:
        saved_stage=str((existing or {}).get("stage") or "").lower(); already=False
        if os.path.exists(output_path) and os.path.getsize(output_path)>0:
            already=True if (preset in ("codeopt","zip") or is_code) else await validate_media_output(output_path)
        inp_exists=os.path.exists(input_path) and os.path.getsize(input_path)>0
        inp_ok=(exp_size<=0 or os.path.getsize(input_path)>=int(exp_size*0.99) or saved_stage in ("downloaded","encoding","encoded","uploading")) if inp_exists else False
        if not (already or (inp_exists and inp_ok)):
            task_manager.update_stage(task_id,"downloading","running"); await task_repo.update_task(task_id,{"status":"running","stage":"downloading"})
            if status is None:
                status=await safe_reply_text(original_msg,f" <b>{to_smallcaps('downloading media for ffmpeg')}</b>... <code>0%</code>")
                if status: await task_repo.update_task(task_id,{"status_message_id":status.id})
            else: await safe_edit_text(status,f" <b>{to_smallcaps('downloading media for ffmpeg')}</b>...\n[▱▱▱▱▱▱▱▱▱▱] <code>0%</code>\n <b>{to_smallcaps('file')}</b> : <code>{clean_name}</code>{format_watermark()}")
            ok=False; last_err=None
            for a in range(max_retries):
                try:
                    if a > 0:
                        try:
                            refreshed_m = await client.get_messages(chat_id, mid)
                            if refreshed_m and not getattr(refreshed_m, "empty", False):
                                original_msg = refreshed_m
                        except Exception:
                            pass
                    dl_res = await download_media_with_auth_recovery(client=client,message=original_msg,file_name=input_path,progress=progress_for_pyrogram,progress_args=(" downloading media for ffmpeg",status,start))
                    if dl_res and os.path.exists(dl_res) and os.path.getsize(dl_res) > 0:
                        if os.path.abspath(dl_res) != os.path.abspath(input_path):
                            try:
                                os.replace(dl_res, input_path)
                            except OSError:
                                input_path = dl_res
                                await task_repo.update_task(task_id, {"input_path": input_path})
                        ok = True
                        break
                    if os.path.exists(input_path) and os.path.getsize(input_path) > 0:
                        ok = True
                        break
                    last_err = RuntimeError("Downloaded file was empty or unavailable after Telegram fetch")
                except asyncio.CancelledError: raise
                except Exception as e:
                    last_err=e; task_manager.record_metric(retries=1,error=str(e)); await task_repo.record_task_error(task_id,f"Download attempt {a+1} failed: {e}",stage="downloading"); await task_repo.update_task(task_id,{"retry_count":a+1,"status":"retrying"})
                    await asyncio.sleep(min(2.0 * (a + 1), 6.0))
            if not ok:
                cur=await task_repo.get_task(task_id) or {}
                if int(cur.get("recovery_count",0))<max_retries: await task_repo.update_task(task_id,{"status":"interrupted","stage":"downloading"}); await safe_edit_text(status,f"⏳ <b>{to_smallcaps('download interrupted; queued for auto-resume')}</b> : <code>{last_err or 'retrying'}</code>")
                else: await task_repo.update_task(task_id,{"status":"failed","stage":"downloading","retry_count":max_retries}); task_manager.record_metric(failed=1,error=str(last_err)); clean_temp_files(input_path,dl_dir); await safe_edit_text(status,f" <b>{to_smallcaps('download failed')}</b> : <code>{last_err or 'file missing'}</code>")
                return await task_repo.get_task(task_id)
            await task_repo.update_task(task_id,{"status":"running","stage":"downloaded","progress_pct":25.0,"file_size":os.path.getsize(input_path)}); task_manager.update_stage(task_id,"downloaded","running")
        orig_size=os.path.getsize(input_path) if os.path.exists(input_path) else int(exp_size or os.path.getsize(output_path))
        is_doc=bool(preset in ("codeopt","zip") or is_code)
        if not is_doc:
            if os.path.exists(input_path):
                from plugins.core_services import validate_source_media
                src_probe = await validate_source_media(input_path)
                if not src_probe.get('ok') and src_probe.get('error_type') == 'corrupt_source':
                    await task_repo.update_task(task_id, {'status': 'failed', 'stage': 'validation'})
                    task_manager.record_metric(failed=1, error=src_probe.get('error_detail', 'corrupt source'))
                    clean_temp_files(input_path, output_path, dl_dir)
                    await safe_edit_text(status, f"❌ <b>{to_smallcaps('corrupt source media detected by ffprobe!')}</b>\n• <code>{src_probe.get('error_detail', 'unreadable media')}</code>{format_watermark()}")
                    return await task_repo.get_task(task_id)
                streams=src_probe.get('streams') or await check_media_streams(input_path); attrs=await get_media_attributes(input_path)
            else: streams=await check_media_streams(output_path); attrs=await get_media_attributes(output_path)
            if not streams.get("has_video") and not streams.get("has_audio"): is_doc=True
        else: streams={"has_video":False,"has_audio":False,"duration":0}; attrs={"width":0,"height":0,"duration":0}
        tg_dur=int(streams.get("duration") or attrs.get("duration") or getattr(media,"duration",0) or 0); is_audio=(not is_doc) and (not streams["has_video"]) and streams["has_audio"]
        if is_doc and not already:
            out_name=sanitize_filename(f"{os.path.splitext(default_out_name)[0]}{ext if (preset=='codeopt' or (is_code and preset!='zip')) else ext+'.zip'}") if (u and u.get("auto_rename")) else sanitize_filename(f"optimized {base}{ext}") if (preset=="codeopt" or (is_code and preset!="zip")) else sanitize_filename(f"compressed {base}.zip")
            output_path=os.path.join(dl_dir,out_name); await task_repo.update_task(task_id,{"output_path":output_path})
        elif is_audio and not already:
            out_name=sanitize_filename(f"{os.path.splitext(default_out_name)[0]}.m4a") if (u and u.get("auto_rename")) else sanitize_filename(f"compressed {base}.m4a")
            output_path=os.path.join(dl_dir,out_name); await task_repo.update_task(task_id,{"output_path":output_path})
        else: out_name=os.path.basename(output_path)
        if not already:
            task_manager.update_stage(task_id,"encoding","running"); await task_repo.update_task(task_id,{"status":"running","stage":"encoding","progress_pct":35.0})
            success=False
            for a in range(max_retries):
                try:
                    if os.path.exists(output_path): clean_temp_files(output_path)
                    if is_doc:
                        if preset=="codeopt" or (is_code and preset!="zip"):
                            await safe_edit_text(status,f" <b>{to_smallcaps('optimizing code file...')}</b>"); success=await optimize_code_file(input_path,output_path,clean_name)
                        else: await safe_edit_text(status,f" <b>{to_smallcaps('compressing file to .zip...')}</b>"); success=await compress_file_to_zip(input_path,output_path,clean_name)
                    elif is_audio:
                        abr=str(audio_bitrate if audio_bitrate not in ("auto","copy") else "96k"); await safe_edit_text(status,f" <b>{to_smallcaps(f'compressing audio (aac {abr})...')}</b>"); success=await compress_audio(input_path,output_path,bitrate=abr)
                    elif is_target_mode and target_mb:
                        stm=min(1900.0,float(target_mb)); await safe_edit_text(status,f" <b>{to_smallcaps('encoding video to target size')}</b> (<code>{stm} MB • {f'{scale_h}p' if scale_h>0 else 'Auto Smart'}</code>)")
                        success=await compress_to_target_size(input_path,output_path,stm,tg_dur,scale_h,status,task_id,eff if a==0 else "hyper",audio_bitrate,respect_custom_height)
                    elif preset=="remux" and a==0:
                        await safe_edit_text(status,f" <b>{to_smallcaps('fast remuxing to mp4...')}</b>"); success=await remux_container(input_path,output_path)
                        if not success: success=await compress_media(input_path,output_path,26,"hyper",scale_h,status,tg_dur,task_id)
                    else:
                        max_mb=1880.0 if orig_size>MAX_BOT_FILE_SIZE else None; vc=vcodec if a==0 else "libx264"; pr=eff if a==0 else "hyper"
                        await safe_edit_text(status,f" <b>{to_smallcaps('encoding video with ffmpeg')} ({'H.265' if vc=='libx265' else 'H.264'})...</b>\n• <b>{to_smallcaps('resolution')}</b> : <code>{scale_h if scale_h>0 else 'Auto/Original'}p</code>\n• <b>{to_smallcaps('preset')}</b> : <code>{pr}</code> (CRF <code>{crf}</code>)")
                        success=await compress_media(input_path,output_path,crf,pr,scale_h,status,tg_dur,max_mb,vc,audio_bitrate,task_id,respect_custom_height)
                    if success and ((is_doc and os.path.exists(output_path) and os.path.getsize(output_path)>0) or await validate_media_output(output_path)): break
                    success=False; await task_repo.record_task_error(task_id,f"Encode attempt {a+1}/{max_retries} failed",stage="encoding"); await task_repo.update_task(task_id,{"retry_count":a+1,"status":"retrying"})
                    pass
                except asyncio.CancelledError: raise
                except Exception as e:
                    success=False; await task_repo.record_task_error(task_id,f"Encode exception: {e}",stage="encoding"); await task_repo.update_task(task_id,{"retry_count":a+1,"status":"retrying"})
                    pass
            if not success or not ((is_doc and os.path.exists(output_path) and os.path.getsize(output_path)>0) or await validate_media_output(output_path)):
                await task_repo.update_task(task_id,{"status":"failed","stage":"encoding"}); task_manager.record_metric(failed=1,error="encode failed"); clean_temp_files(input_path,output_path,dl_dir)
                await safe_edit_text(status,f" <b>{to_smallcaps('ffmpeg compression failed!')}</b>{format_watermark()}",reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(f"🔙 {to_smallcaps('back to media')}",callback_data=f"back_to_media_{mid}"),InlineKeyboardButton(f"🏠 {to_smallcaps('home')}",callback_data="nav_home")]]))
                return await task_repo.get_task(task_id)
            comp_size=os.path.getsize(output_path)
            if comp_size>MAX_BOT_FILE_SIZE and not is_audio and os.path.exists(input_path):
                await safe_edit_text(status,f" <b>{to_smallcaps('output exceeded 2gb; auto-fit pass (< 1.85 gb)...')}</b>")
                refit=os.path.join(dl_dir,f"fit_{out_name}"); fit=await compress_to_target_size(input_path,refit,1850.0,tg_dur,min(scale_h if scale_h>0 else 480,720),status,task_id,"hyper")
                if fit and os.path.exists(refit): os.replace(refit,output_path)
            await task_repo.update_task(task_id,{"status":"running","stage":"encoded","progress_pct":80.0}); task_manager.update_stage(task_id,"encoded","running")
        comp_size=os.path.getsize(output_path); diff=orig_size-comp_size
        if diff>=0: saved_pct=round(diff/orig_size*100,1) if orig_size>0 else 0.0; delta=f"-{saved_pct}% {to_smallcaps('saved')}"
        else: inc=round(abs(diff)/orig_size*100,1) if orig_size>0 else 0.0; saved_pct=-inc; delta=f"+{inc}% ({to_smallcaps('input already compressed')})"
        probe_info,thumb_path=await asyncio.gather(asyncio.create_task(get_detailed_mediainfo(output_path)),asyncio.create_task(resolve_thumbnail(client,user_id,dl_dir,output_path,tg_dur)))
        vs=(probe_info or {}).get("video_streams") or []; dur=int((probe_info or {}).get("duration") or tg_dur); w=int(vs[0].get("width") if vs and vs[0].get("width") else 1280); h=int(vs[0].get("height") if vs and vs[0].get("height") else 720)
        if not isinstance(thumb_path,str) or not os.path.exists(thumb_path): thumb_path=None
        base_cap=await extract_and_format_caption(user_id,file_path=output_path,original_caption=original_msg.caption or "",file_id=str(mid),metadata=probe_info)
        footer=f"\n\n <b>{to_smallcaps('ffmpeg compression stats')}</b> :\n• <code>{clean_name}</code>  <code>{out_name}</code>\n• <code>{humanbytes(orig_size)}</code>  <code>{humanbytes(comp_size)}</code> (<code>{delta}</code>)"
        final_cap=base_cap+footer if len(base_cap)+len(footer)<=1024 else base_cap
        task_manager.update_stage(task_id,"uploading","running"); await task_repo.update_task(task_id,{"status":"running","stage":"uploading","progress_pct":85.0})
        up_start=time.time(); await safe_edit_text(status,f" <b>{to_smallcaps('uploading compressed media...')}</b>")
        target_chat=status.chat.id if (status and getattr(status,"chat",None)) else chat_id; sent=None; last_err=None
        from utils import temp as _t
        attach=bool(_t.BOT_CONFIG.get("auto_stream_global",True) and u and u.get("auto_stream",False)); fid=secrets.token_urlsafe(10) if attach else ""; w_url=f"{Config.BASE_URL}/watch/{fid}" if fid else ""; d_url=f"{Config.BASE_URL}/download/{fid}" if fid else ""
        cur_thumb=thumb_path
        for a in range(max_retries):
            try:
                if is_doc: sent=await safe_send_document(client,target_chat,output_path,out_name,final_cap,cur_thumb,True,progress_for_pyrogram,(" uploading compressed file",status,up_start))
                elif is_audio: sent=await execute_with_floodwait(client.send_audio,chat_id=target_chat,audio=output_path,file_name=out_name,caption=final_cap,duration=dur,thumb=cur_thumb,progress=progress_for_pyrogram,progress_args=(" uploading compressed audio",status,up_start))
                else:
                    try: sent=await execute_with_floodwait(client.send_video,chat_id=target_chat,video=output_path,file_name=out_name,caption=final_cap,duration=dur,width=w,height=h,thumb=cur_thumb,supports_streaming=True,progress=progress_for_pyrogram,progress_args=(" uploading compressed video",status,up_start))
                    except FloodWait as fw: await pro_floodwait_sleep(_flood_wait_seconds(fw),f"compress_upload#{a+1}",chat_id=target_chat); continue
                    except Exception: sent=await safe_send_document(client,target_chat,output_path,out_name,final_cap,None,True,progress_for_pyrogram,(" uploading compressed file",status,up_start))
                if sent is not None: break
            except FloodWait as fw: await pro_floodwait_sleep(_flood_wait_seconds(fw),f"compress_upload_outer#{a+1}",chat_id=target_chat); continue
            except asyncio.CancelledError: raise
            except Exception as e:
                cur_thumb=None; last_err=e; await task_repo.record_task_error(task_id,f"Upload attempt {a+1} failed: {e}",stage="uploading"); await task_repo.update_task(task_id,{"retry_count":a+1,"status":"retrying"})
                pass
        if sent is None: await task_repo.update_task(task_id,{"status":"interrupted","stage":"encoded"}); await safe_edit_text(status,f" <b>{to_smallcaps('upload delayed; queued for auto-recovery')}</b> : <code>{last_err}</code>"); return await task_repo.get_task(task_id)
        if sent:
            try:
                if attach and fid:
                    out_media=extract_message_media(sent)[0]
                    await file_repo.save_file(file_id=fid,chat_id=sent.chat.id,message_id=sent.id,file_name=out_name,file_size=getattr(out_media,"file_size",comp_size),mime_type=getattr(out_media,"mime_type","video/mp4"),user_id=user_id,metadata=telegram_media_metadata(out_media,sent),tg_file_id=getattr(out_media,"file_id",None))
                    kb=InlineKeyboardMarkup([[InlineKeyboardButton(f" {to_smallcaps('watch (4 players)')}",url=w_url),InlineKeyboardButton(f"⬇ {to_smallcaps('fast download')}",url=d_url)],[InlineKeyboardButton(f"🎬 {to_smallcaps('stream card')}",callback_data=f"stream_{sent.id}"),InlineKeyboardButton(f"✏️ {to_smallcaps('rename')}",callback_data=f"rename_{sent.id}")]])
                    await sent.edit_reply_markup(reply_markup=kb)
                    bin_chan=Config.BIN_CHANNEL if Config.BIN_CHANNEL!=0 else sent.chat.id
                    if bin_chan!=sent.chat.id:
                        async def _bg_fwd(fid_val,s_msg,b_ch):
                            try:
                                fwd=await safe_forward_message(s_msg,b_ch)
                                if fwd and getattr(fwd,"chat",None): await file_repo.update_file(fid_val,{"chat_id":fwd.chat.id,"message_id":fwd.id})
                            except Exception: pass
                        spawn_mega_task(_bg_fwd(fid,sent,bin_chan),name="mmw-comp-fwd")
                else:
                    btns=[InlineKeyboardButton(f"🎬 {to_smallcaps('generate file stream')}",callback_data=f"stream_{sent.id}")]
                    if comp_size<=MAX_BOT_FILE_SIZE: btns.append(InlineKeyboardButton(f"✏️ {to_smallcaps('rename')}",callback_data=f"rename_{sent.id}"))
                    await sent.edit_reply_markup(reply_markup=InlineKeyboardMarkup([btns]))
            except Exception: pass
        doc=await task_repo.update_task(task_id,{"status":"completed","stage":"completed","progress_pct":100.0,"output_message_id":getattr(sent,"id",0),"output_file_id":fid,"completed_at":float(time.time())})
        task_manager.update_stage(task_id,"completed","completed"); task_manager.record_metric(completed=1,recovered=(1 if is_recovery else 0))
        clean_temp_files(input_path,output_path,thumb_path,dl_dir)
        if status:
            try: await status.delete()
            except Exception: pass
        del_time=u.get("auto_delete_time",0) if u else 0
        if del_time>0 and sent: await schedule_deletion(sent.chat.id,sent.id,del_time)
        return doc
    except asyncio.CancelledError:
        t=task_manager.get_task(task_id)
        if t and t.is_cancelled: await task_repo.update_task(task_id,{"status":"cancelled","stage":"cancelled"}); clean_temp_files(input_path,output_path,dl_dir)
        else: await task_repo.update_task(task_id,{"status":"interrupted"})
        raise
    finally:
        _IN_FLIGHT.pop(key,None); t=task_manager.get_task(task_id); preserve=bool(t and not t.is_cancelled and t.status!="completed"); await task_manager.cleanup_task(task_id,preserve_workspace=preserve)

async def checkpoint_active_tasks_before_shutdown(reason="restart"):
    n=0
    for tid,mt in list(task_manager._tasks.items()):
        if mt.is_cancelled or mt.status in ("completed","cancelled","skipped"): continue
        if mt.process and mt.process.returncode is None:
            try: mt.process.terminate()
            except Exception: pass
        await task_repo.update_task(tid,{"status":"interrupted","stage":mt.stage or "encoding","last_error":f"Interrupted by {reason}; preserved for recovery"}); n+=1
    return n

async def _recover_single_task(bot, doc):
    tid=str(doc.get("task_id","")); ttype=str(doc.get("task_type","compress")); uid=int(doc.get("user_id",0) or 0); chat_id=int(doc.get("chat_id",0) or uid); orig_id=int(doc.get("original_message_id",0) or 0)
    status_chat=int(doc.get("status_chat_id",0) or chat_id); status_id=int(doc.get("status_message_id",0) or 0); params=dict(doc.get("params") or {})
    if task_manager.get_task(tid): return "skipped"
    if doc.get("status")=="completed" and doc.get("output_message_id"): task_manager.record_metric(skipped=1); return "skipped"
    orig=None
    if bot and getattr(bot,"is_connected",False) and chat_id and orig_id:
        try: orig=await bot.get_messages(chat_id,orig_id)
        except Exception: pass
    status_msg=None
    if bot and getattr(bot,"is_connected",False) and status_chat and status_id:
        try: status_msg=await bot.get_messages(status_chat,status_id)
        except Exception: pass
    inp=doc.get("input_path",""); out=doc.get("output_path",""); has_local=(inp and os.path.exists(inp)) or (out and os.path.exists(out))
    if (not orig or not getattr(orig,"media",None)) and not has_local:
        await task_repo.record_task_error(tid,"Original message and local media unavailable",stage="recovery"); await task_repo.update_task(tid,{"status":"failed","retry_count":int(doc.get("max_retries",Config.TASK_MAX_RETRIES))}); task_manager.record_metric(failed=1,error="source unavailable"); return "failed"
    if orig is None and has_local:
        class _Local:
            def __init__(self,d):
                self.id=int(d.get("original_message_id",1) or 1); self.chat=type("Chat",(),{"id":int(d.get("chat_id",0) or uid)})(); self.caption=d.get("params",{}).get("caption",""); mv=str(d.get("mime_type","video/mp4") or "").lower()
                m=type("M",(),{"file_name":d.get("file_name","file.mp4"),"file_size":int(d.get("file_size",0) or 0),"mime_type":d.get("mime_type","video/mp4"),"duration":int(d.get("params",{}).get("duration",0) or 0),"width":1280,"height":720,"file_id":d.get("tg_file_id"),"thumbs":None})()
                self.video=m if mv.startswith("video/") else None; self.audio=m if mv.startswith("audio/") else None; self.document=m if (not self.video and not self.audio) else None; self.media=True
        orig=_Local(doc)
    if ttype=="rename":
        from plugins.rename import run_rename_workflow
        res=await run_rename_workflow(client=bot,original_msg=orig,reply_msg=status_msg or orig,user_id=uid,target_id=orig_id,new_name=params.get("new_name") or doc.get("file_name","renamed.mp4"),upload_type=params.get("upload_type","vid"),is_edit=bool(status_msg),task_id=tid,is_recovery=True)
    else:
        res=await perform_compression_job(client=bot,original_msg=orig,status=status_msg,user_id=uid,scale_h=int(params.get("scale_h",720)),crf=int(params.get("crf",28)),preset=str(params.get("preset","turbo")),is_target_mode=bool(params.get("is_target_mode",False)),target_mb=params.get("target_mb"),task_id=tid,is_recovery=True,audio_bitrate=str(params.get("audio_bitrate","auto")),respect_custom_height=bool(params.get("respect_custom_height",False)))
    final=res or await task_repo.get_task(tid) or {}
    return "completed" if final.get("status")=="completed" else "failed"

async def recover_and_complete_pending_tasks(bot, trigger_source="startup", stage_filter=None):
    if not getattr(Config,"TASK_RECOVERY_ENABLED",True): return await generate_task_execution_report()
    async with _get_recovery_lock():
        task_manager._recovery_metrics["last_recovery_run_ts"]=float(time.time()); task_manager._recovery_metrics["status"]=f"recovering ({trigger_source})"
        rec=await task_repo.get_recoverable_tasks()
        if stage_filter=="downloading": rec=[t for t in rec if str(t.get("stage") or "initialized").lower() in ("initialized","queued","downloading","recovery")]
        elif stage_filter=="processing": rec=[t for t in rec if str(t.get("stage") or "").lower() in ("downloaded","encoding","renaming","encoded","uploading")]
        if not rec: task_manager._recovery_metrics["status"]="completed_all_healthy"; return await generate_task_execution_report()
        outcomes=await asyncio.gather(*(_recover_single_task(bot,t) for t in rec),return_exceptions=True)
        for t,out in zip(rec,outcomes):
            if isinstance(out,Exception): await task_repo.record_task_error(t.get("task_id","unknown"),f"Recovery exception: {out}",stage="recovery"); task_manager.record_metric(failed=1,error=str(out))
        report=await generate_task_execution_report()
        if LOG_CHANNEL and bot and getattr(bot,"is_connected",False) and rec:
            try: await safe_send_message(bot,chat_id=int(LOG_CHANNEL),text=format_task_execution_report_text(report))
            except Exception: pass
        return report

async def generate_task_execution_report():
    await task_repo.load_journal_into_db(); all_t=await task_repo.get_all_tasks(limit=500); mem=task_manager.get_recovery_report()
    total=len(all_t); comp=sum(1 for t in all_t if t.get("status")=="completed"); recov=sum(1 for t in all_t if t.get("status")=="completed" and t.get("recovered"))
    fail=sum(1 for t in all_t if t.get("status")=="failed" and int(t.get("retry_count",0))>=int(t.get("max_retries",Config.TASK_MAX_RETRIES)))
    skip=sum(1 for t in all_t if t.get("status") in ("skipped","cancelled")); pend=sum(1 for t in all_t if t.get("status") in ("queued","running","downloading","downloaded","encoding","encoded","uploading","interrupted","retrying"))
    retries=sum(int(t.get("retry_count",0)) for t in all_t)
    errs=[f"{t.get('task_id')}: {t.get('last_error')}" for t in all_t if t.get("status")=="failed" and t.get("last_error")]
    ok=(pend==0 and fail==0); status="ALL_TASKS_COMPLETED_SUCCESSFULLY" if ok else ("PROCESSING_ACTIVE_TASKS" if pend>0 else "COMPLETED_WITH_ERRORS"); task_manager._recovery_metrics["status"]=status
    return {"total_tasks_detected":max(total,int(mem.get("total_detected",0))),"completed_tasks":max(comp,int(mem.get("completed_tasks",0))),"recovered_tasks":max(recov,int(mem.get("recovered_tasks",0))),"failed_tasks":fail,"skipped_tasks":max(skip,int(mem.get("skipped_tasks",0))),"in_progress_tasks":pend,"retry_counts":max(retries,int(mem.get("total_retries",0))),"processing_status":status,"remaining_errors":errs[:15],"all_tasks_completed":ok,"timestamp":float(time.time())}

def format_task_execution_report_text(report):
    errs=report.get("remaining_errors") or []; err_str="\n".join(f"  • <code>{e}</code>" for e in errs[:5]) if errs else "  • <code>None (0 errors)</code>"
    confirm=" <b>EVERY TASK WAS SUCCESSFULLY COMPLETED!</b>" if report.get("all_tasks_completed") else f"⏳ <b>ACTIVE / PENDING TASKS: <code>{report.get('in_progress_tasks',0)}</code></b>"
    return f" <b>{to_smallcaps('persistent task recovery & execution report')}</b>\n\n• <b>{to_smallcaps('total tasks detected')}</b> : <code>{report.get('total_tasks_detected',0)}</code>\n• <b>{to_smallcaps('completed tasks')}</b> : <code>{report.get('completed_tasks',0)}</code>\n• <b>{to_smallcaps('recovered tasks')}</b> : <code>{report.get('recovered_tasks',0)}</code>\n• <b>{to_smallcaps('failed tasks')}</b> : <code>{report.get('failed_tasks',0)}</code>\n• ⏭ <b>{to_smallcaps('skipped tasks')}</b> : <code>{report.get('skipped_tasks',0)}</code>\n• <b>{to_smallcaps('retry counts')}</b> : <code>{report.get('retry_counts',0)}</code>\n• <b>{to_smallcaps('processing status')}</b> : <code>{report.get('processing_status','READY')}</code>\n\n <b>{to_smallcaps('remaining errors')}</b> :\n{err_str}\n\n{confirm}{format_watermark()}"

async def run_task_recovery_watchdog(bot, interval=None):
    eff=max(5,int(interval or getattr(Config,"TASK_WATCHDOG_INTERVAL",15))); _wd_ev=asyncio.Event()
    try: await recover_and_complete_pending_tasks(bot,trigger_source="startup_recovery")
    except asyncio.CancelledError: raise
    except Exception: pass
    while True:
        try:
            try:
                await asyncio.wait_for(_wd_ev.wait(), timeout=eff)
                break
            except asyncio.TimeoutError:
                pass
            rec=await task_repo.get_recoverable_tasks(sync_journal=False)
            if [t for t in rec if not task_manager.get_task(str(t.get("task_id","")))]: await recover_and_complete_pending_tasks(bot,trigger_source="watchdog")
        except asyncio.CancelledError: raise
        except Exception: pass

def _safe_cleanup_task_workdir(work_dir):
    if not work_dir: return
    try:
        base=os.path.abspath(Config.DOWNLOAD_DIR); target=os.path.abspath(str(work_dir))
        if target!=base and target.startswith(base+os.sep) and os.path.exists(target): clean_temp_files(target)
    except Exception: pass

async def _delete_single_task_safely(task_id):
    doc=await task_repo.get_task(task_id)
    if not doc: return False,"Task ID not found."
    await task_manager.cancel_task(task_id); await task_repo.delete_task(task_id); _safe_cleanup_task_workdir(doc.get("work_dir")); return True,f"Task {task_id} deleted and workspace cleaned."

async def _render_tasks_list_view(user_id):
    is_admin=user_id in Config.ADMINS; tasks=await (task_repo.get_all_tasks(limit=12) if is_admin else task_repo.get_user_tasks(user_id,limit=12)); scope="GLOBAL ADMIN VIEW" if is_admin else "YOUR PERSONAL TASKS"
    if not tasks:
        return f" <b>{to_smallcaps('persistent task manager')}</b> (<code>{scope}</code>)\n\nℹ <b>{to_smallcaps('no persistent tasks found.')}</b>{format_watermark()}", InlineKeyboardMarkup([[InlineKeyboardButton(f"♻️ {to_smallcaps('recovery report')}",callback_data="task_rec#report"),InlineKeyboardButton(f"🏠 {to_smallcaps('home')}",callback_data="nav_home")]])
    lines=[f" <b>{to_smallcaps('persistent task manager')}</b> (<code>{scope}</code>)\n",f"• <b>{to_smallcaps('showing')}</b> : <code>{len(tasks)}</code> {to_smallcaps('recent task(s)')}\n"]; buttons=[]
    for t in tasks[:8]:
        tid=str(t.get("task_id","")); lines.append(f"• <code>{tid}</code> │ <code>{str(t.get('task_type','media')).upper()}</code> │ <code>{str(t.get('status','unknown')).upper()}</code> │ <code>{str(t.get('file_name','Media'))[:32]}</code>")
        buttons.append([InlineKeyboardButton(f"🗑️ {to_smallcaps('delete')} {tid[:18]}",callback_data=f"task_del#{tid}")])
    lines.append(f"\n {to_smallcaps('commands')}: <code>/delete_task &lt;id&gt;</code> • <code>/clear_tasks</code> • <code>/recover</code>{format_watermark()}")
    clear=[InlineKeyboardButton(f"🧹 {to_smallcaps('clear finished')}",callback_data="task_clear#mine")]
    if is_admin: clear.append(InlineKeyboardButton(f"🧹 {to_smallcaps('clear all global')}",callback_data="task_clear#global"))
    buttons.append(clear); buttons.append([InlineKeyboardButton(f"♻️ {to_smallcaps('run recovery')}",callback_data="task_rec#run"),InlineKeyboardButton(f"🏠 {to_smallcaps('home')}",callback_data="nav_home"),InlineKeyboardButton(f"❌ {to_smallcaps('close')}",callback_data="close_data")])
    return "\n".join(lines),InlineKeyboardMarkup(buttons)

@Client.on_message(filters.command(["tasks"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def list_tasks_command(client, message):
    if not message.from_user: return
    text,kb=await _render_tasks_list_view(message.from_user.id); await safe_reply_text(message,text,reply_markup=kb)

@Client.on_message(filters.command(["delete_task"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def delete_task_command(client, message):
    if not message.from_user: return
    uid=message.from_user.id
    if len(message.command)<2: return await safe_reply_text(message,f" <b>{to_smallcaps('usage')}</b> : <code>/delete_task &lt;task_id&gt;</code>{format_watermark()}")
    tid=message.command[1].strip(); doc=await task_repo.get_task(tid)
    if not doc: return await safe_reply_text(message,f" <b>{to_smallcaps('task not found')}</b> : <code>{tid}</code>{format_watermark()}")
    if int(doc.get("user_id") or 0)!=uid and uid not in Config.ADMINS: return await safe_reply_text(message,f" <b>{to_smallcaps('you are not authorized to delete this task!')}</b>{format_watermark()}")
    ok,msg=await _delete_single_task_safely(tid); await safe_reply_text(message,f"{'✅' if ok else '❌'} <b>{to_smallcaps(msg)}</b>{format_watermark()}")

@Client.on_message(filters.command(["clear_tasks"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def clear_tasks_command(client, message):
    if not message.from_user: return
    uid=message.from_user.id; is_admin=uid in Config.ADMINS; arg=message.command[1].strip().lower() if len(message.command)>1 else "finished"
    statuses=None if arg=="all" else (["failed","cancelled"] if arg=="failed" else (["completed"] if arg=="completed" else ["completed","failed","cancelled","skipped"]))
    target=None if (is_admin and arg=="all") else uid; deleted=await task_repo.clear_tasks(user_id=target,statuses=statuses)
    for d in deleted:
        if d.get("task_id"): await task_manager.cancel_task(str(d["task_id"]))
        _safe_cleanup_task_workdir(d.get("work_dir"))
    await safe_reply_text(message,f" <b>{to_smallcaps('task cleanup completed')}</b>\n\n• <b>{to_smallcaps('removed records')}</b> : <code>{len(deleted)}</code>\n• <b>{to_smallcaps('scope')}</b> : <code>{'Global' if target is None else 'Personal'} ({arg})</code>{format_watermark()}")

@Client.on_callback_query(filters.regex(r"^task_(del|clear)#(.+)$"))
async def task_management_callback(client, query):
    uid=query.from_user.id if query.from_user else 0; action=query.matches[0].group(1); payload=query.matches[0].group(2)
    if action=="del":
        doc=await task_repo.get_task(payload)
        if not doc: return await query.answer(to_smallcaps("task already removed!"),show_alert=False)
        if int(doc.get("user_id") or 0)!=uid and uid not in Config.ADMINS: return await query.answer(to_smallcaps("unauthorized!"),show_alert=False)
        await _delete_single_task_safely(payload); await query.answer(to_smallcaps("task deleted!"))
    else:
        if payload=="global":
            if uid not in Config.ADMINS: return await query.answer(to_smallcaps("admins only!"),show_alert=False)
            deleted=await task_repo.clear_tasks(user_id=None,statuses=["completed","failed","cancelled","skipped"])
        else: deleted=await task_repo.clear_tasks(user_id=uid,statuses=["completed","failed","cancelled","skipped"])
        for d in deleted: _safe_cleanup_task_workdir(d.get("work_dir"))
        await query.answer(to_smallcaps(f"cleared {len(deleted)} task(s)!"))
    text,kb=await _render_tasks_list_view(uid); await safe_edit_text(query.message,text,reply_markup=kb)
