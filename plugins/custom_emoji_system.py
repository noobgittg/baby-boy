"""
Centralized Kurigram Custom Emoji & Keyboard Icon System (MMW BOTZ).

Provides:
1. Exact UTF-16 offset/length calculation for Telegram MessageEntity(CUSTOM_EMOJI).
2. Dual-mode text/caption formatter:
   - HTML mode: safe <emoji id="..."> injection (protects <code>/<pre>/<emoji>/tags).
   - Plain/Entity mode: MessageEntity(type=MessageEntityType.CUSTOM_EMOJI, offset, length, custom_emoji_id).
3. Centralized reusable button builders & global Kurigram stylers for BOTH
   InlineKeyboardButton and KeyboardButton (style + icon_custom_emoji_id).
4. Automatic, zero-crash fallback to standard Unicode emojis + ButtonStyle colors
   when Telegram rejects custom emojis (e.g., bot owner without Telegram Premium).
"""

from __future__ import annotations

import functools
import inspect
import logging
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from config import Config

logger = logging.getLogger("MMWCustomEmoji")

_EMOJI_PATTERN_CACHE: Dict[Tuple[Tuple[str, int], ...], re.Pattern] = {}
_HTML_TAG_DETECT_RE = re.compile(r"</?(?:b|strong|i|em|u|ins|s|strike|del|code|pre|a|blockquote|tg-spoiler|emoji)\b", re.I)
_REPLY_BTN_HOOK_INSTALLED = False
_CUSTOM_EMOJI_SOFT_DISABLED = False

_CUSTOM_EMOJI_ERR_TOKENS = (
    "CUSTOM_EMOJI",
    "DOCUMENT_INVALID",
    "PREMIUM_ACCOUNT_REQUIRED",
    "EMOJI_INVALID",
    "EMOJI_NOT_MODIFIED",
    "BUTTON_ICON",
    "UNSUPPORTED START TAG",
    "ENTITY_BOUNDS_INVALID",
    "MESSAGE_ENTITIES_TOO_LONG",
    "ENTITIES_TOO_LONG",
)

_RESTRICT_DISABLE_TOKENS = (
    "PREMIUM_ACCOUNT_REQUIRED",
    "CUSTOM_EMOJI_NOT_ALLOWED",
)


def utf16_len(text: str) -> int:
    """Return the exact UTF-16 code-unit length required by Telegram Bot API / MTProto entities."""
    if not text:
        return 0
    return len(text.encode("utf-16-le")) // 2


def coerce_custom_emoji_id(val: Any) -> Optional[int]:
    """Validate and coerce a custom_emoji_id to a positive 64-bit integer, or None if invalid."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val if val > 0 else None
    s = str(val).strip()
    if s.isdigit():
        iv = int(s)
        return iv if iv > 0 else None
    return None


def get_configured_emoji_map(override_map: Optional[Dict[str, Any]] = None) -> Dict[str, int]:
    """Return a clean dict of {unicode_emoji: int_custom_emoji_id} from Config or override."""
    raw = override_map if override_map is not None else (getattr(Config, "TEXT_EMOJI_MAP", None) or {})
    cleaned: Dict[str, int] = {}
    for k, v in raw.items():
        if not k or not isinstance(k, str):
            continue
        cid = coerce_custom_emoji_id(v)
        if cid is not None:
            cleaned[k] = cid
    return cleaned


def _compile_emoji_regex(emoji_map: Dict[str, int]) -> Optional[re.Pattern]:
    if not emoji_map:
        return None
    cache_key = tuple(sorted(emoji_map.items()))
    pat = _EMOJI_PATTERN_CACHE.get(cache_key)
    if pat is None:
        # Longest keys first so multi-codepoint / VS-16 sequences match before bare codepoints
        keys = sorted(emoji_map.keys(), key=len, reverse=True)
        pat = re.compile("|".join(re.escape(k) for k in keys))
        if len(_EMOJI_PATTERN_CACHE) > 16:
            _EMOJI_PATTERN_CACHE.clear()
        _EMOJI_PATTERN_CACHE[cache_key] = pat
    return pat


def is_custom_emoji_enabled() -> bool:
    """True when custom text/caption emojis are enabled in Config and not soft-disabled by server restriction."""
    if _CUSTOM_EMOJI_SOFT_DISABLED:
        return False
    return bool(getattr(Config, "TEXT_EMOJI_AUTO_ENABLED", True))


def is_custom_emoji_error(exc: BaseException) -> bool:
    """Detect whether a Telegram API error was caused by custom emoji entities, tags, or button icons."""
    msg = str(exc or "").upper()
    return any(tok in msg for tok in _CUSTOM_EMOJI_ERR_TOKENS)


def note_custom_emoji_rejection(exc: BaseException) -> None:
    """If Telegram explicitly reports a server-side Premium/bot restriction, soft-disable custom emojis to avoid retry overhead."""
    global _CUSTOM_EMOJI_SOFT_DISABLED
    if not getattr(Config, "CUSTOM_EMOJI_AUTO_DISABLE_ON_RESTRICT", True):
        return
    msg = str(exc or "").upper()
    if any(tok in msg for tok in _RESTRICT_DISABLE_TOKENS):
        if not _CUSTOM_EMOJI_SOFT_DISABLED:
            _CUSTOM_EMOJI_SOFT_DISABLED = True
            logger.info("Custom emoji soft-disabled after Telegram server restriction (%s); using standard Unicode + colored buttons.", msg[:120])


def build_custom_emoji_entities(
    text: str,
    emoji_map: Optional[Dict[str, Any]] = None,
    existing_entities: Optional[Sequence[Any]] = None,
    max_entities: int = 80,
) -> Tuple[str, List[Any], int]:
    """
    Scan plain text and build Kurigram MessageEntity(MessageEntityType.CUSTOM_EMOJI) list
    with exact UTF-16 offsets and lengths, merged cleanly with any existing entities.

    Returns: (text, merged_entities, added_count)
    """
    if not isinstance(text, str) or not text:
        return text, list(existing_entities or []), 0

    cmap = get_configured_emoji_map(emoji_map)
    pat = _compile_emoji_regex(cmap)
    if pat is None:
        return text, list(existing_entities or []), 0

    try:
        from pyrogram.enums import MessageEntityType
        from pyrogram.types import MessageEntity
    except Exception:
        return text, list(existing_entities or []), 0

    existing = list(existing_entities or [])
    # Protected UTF-16 spans where custom emoji entities must NOT be placed
    blocked_spans: List[Tuple[int, int]] = []
    for ent in existing:
        etype = getattr(ent, "type", None)
        etype_name = getattr(etype, "name", str(etype or "")).upper()
        if any(k in etype_name for k in ("CODE", "PRE", "CUSTOM_EMOJI", "URL", "EMAIL", "PHONE")):
            off = int(getattr(ent, "offset", 0) or 0)
            ln = int(getattr(ent, "length", 0) or 0)
            blocked_spans.append((off, off + ln))

    def _overlaps_blocked(off: int, ln: int) -> bool:
        end = off + ln
        for b_start, b_end in blocked_spans:
            if off < b_end and end > b_start:
                return True
        return False

    new_entities: List[Any] = []
    # Incremental UTF-16 offset tracking in O(N)
    last_py_idx = 0
    cur_u16_off = 0
    budget = max(0, int(max_entities) - len(existing))

    for m in pat.finditer(text):
        if len(new_entities) >= budget:
            break
        start_idx, end_idx = m.start(), m.end()
        if start_idx > last_py_idx:
            cur_u16_off += utf16_len(text[last_py_idx:start_idx])
        matched = m.group(0)
        m_u16_len = utf16_len(matched)
        last_py_idx = end_idx

        cid = cmap.get(matched)
        if cid is not None and m_u16_len > 0 and not _overlaps_blocked(cur_u16_off, m_u16_len):
            new_entities.append(
                MessageEntity(
                    type=MessageEntityType.CUSTOM_EMOJI,
                    offset=cur_u16_off,
                    length=m_u16_len,
                    custom_emoji_id=int(cid),
                )
            )
            blocked_spans.append((cur_u16_off, cur_u16_off + m_u16_len))
        cur_u16_off += m_u16_len

    if not new_entities:
        return text, existing, 0

    merged = existing + new_entities
    merged.sort(key=lambda e: (int(getattr(e, "offset", 0) or 0), -int(getattr(e, "length", 0) or 0)))
    return text, merged, len(new_entities)


def prepare_message_custom_emojis(
    value: Any,
    kwargs: Dict[str, Any],
    entities_key: str = "entities",
) -> Tuple[Any, bool, Dict[str, Any]]:
    """
    Prepare text or caption for Kurigram send/edit calls using the safest mode:
    - If `entities` / `caption_entities` are explicitly provided OR text is plain (no HTML tags
      and parse_mode is None/DISABLED): attaches exact UTF-16 MessageEntity(CUSTOM_EMOJI)
      without forcing HTML parsing.
    - If parse_mode is HTML (or text contains HTML tags): injects <emoji id="..."> safely.
    - If parse_mode is MARKDOWN: skips safely to preserve Markdown formatting.

    Returns: (prepared_text, changed, rollback_state)
    """
    rollback = {
        "orig_text": value,
        "had_entities": entities_key in kwargs,
        "orig_entities": list(kwargs[entities_key]) if kwargs.get(entities_key) is not None else None,
        "had_parse_mode": "parse_mode" in kwargs,
        "orig_parse_mode": kwargs.get("parse_mode"),
        "entities_key": entities_key,
    }
    if not isinstance(value, str) or not value or not is_custom_emoji_enabled():
        return value, False, rollback

    pm = kwargs.get("parse_mode")
    pm_name = getattr(pm, "name", str(pm or "")).upper()
    if "MARKDOWN" in pm_name:
        return value, False, rollback

    has_explicit_entities = kwargs.get(entities_key) is not None
    has_html_tags = bool(_HTML_TAG_DETECT_RE.search(value))
    use_entity_mode = has_explicit_entities or ("DISABLED" in pm_name) or (pm is None and not has_html_tags)

    if use_entity_mode:
        _, merged_ents, added = build_custom_emoji_entities(
            value,
            existing_entities=kwargs.get(entities_key),
        )
        if added > 0:
            kwargs[entities_key] = merged_ents
            # Telegram ignores parse_mode when entities are supplied, so clear parse_mode cleanly
            if "parse_mode" in kwargs:
                kwargs.pop("parse_mode", None)
            return value, True, rollback
        return value, False, rollback

    # HTML mode: use safe <emoji id="..."> tag injection
    try:
        from plugins.core_utils import apply_animated_text_emojis
        max_l = 1024 if entities_key == "caption_entities" else 4096
        new_val, changed = apply_animated_text_emojis(value, pm, max_len=max_l)
        if changed:
            if kwargs.get("parse_mode") is None:
                from pyrogram import enums as _pm_enums
                kwargs["parse_mode"] = _pm_enums.ParseMode.HTML
            return new_val, True, rollback
    except Exception:
        pass
    return value, False, rollback


def restore_message_fallback(kwargs: Dict[str, Any], rollback: Dict[str, Any]) -> Any:
    """Restore original plain/HTML text and entities AND strip button custom emoji icons for clean fallback."""
    ek = rollback.get("entities_key", "entities")
    if rollback.get("had_entities"):
        kwargs[ek] = rollback.get("orig_entities")
    else:
        kwargs.pop(ek, None)

    if rollback.get("had_parse_mode"):
        kwargs["parse_mode"] = rollback.get("orig_parse_mode")
    else:
        kwargs.pop("parse_mode", None)

    if "reply_markup" in kwargs and kwargs["reply_markup"] is not None:
        strip_keyboard_custom_emoji_icons(kwargs["reply_markup"])

    return rollback.get("orig_text")


def strip_keyboard_custom_emoji_icons(reply_markup: Any) -> Any:
    """Strip icon_custom_emoji_id from both InlineKeyboardMarkup and ReplyKeyboardMarkup while keeping colors & labels."""
    if reply_markup is None:
        return None
    for attr in ("inline_keyboard", "keyboard"):
        rows = getattr(reply_markup, attr, None)
        if not rows:
            continue
        try:
            for row in rows:
                if not isinstance(row, (list, tuple)):
                    continue
                for btn in row:
                    if hasattr(btn, "icon_custom_emoji_id"):
                        try:
                            setattr(btn, "icon_custom_emoji_id", None)
                        except Exception:
                            pass
        except Exception:
            pass
    return reply_markup


def build_inline_button(
    text: str,
    *,
    callback_data: Any = None,
    url: Optional[str] = None,
    web_app: Any = None,
    style: Any = None,
    icon_custom_emoji_id: Any = None,
    **kwargs: Any,
) -> Any:
    """Reusable Kurigram-compatible InlineKeyboardButton builder with safe style & custom emoji icon support."""
    from pyrogram.types import InlineKeyboardButton

    btn_kwargs: Dict[str, Any] = dict(kwargs)
    if callback_data is not None:
        btn_kwargs["callback_data"] = callback_data
    if url is not None:
        btn_kwargs["url"] = url
    if web_app is not None:
        btn_kwargs["web_app"] = web_app
    if style is not None:
        btn_kwargs["style"] = style
    cid = coerce_custom_emoji_id(icon_custom_emoji_id)
    if cid is not None and not _CUSTOM_EMOJI_SOFT_DISABLED:
        btn_kwargs["icon_custom_emoji_id"] = cid
    return InlineKeyboardButton(text=text, **btn_kwargs)


def build_reply_button(
    text: str,
    *,
    request_contact: Optional[bool] = None,
    request_location: Optional[bool] = None,
    web_app: Any = None,
    style: Any = None,
    icon_custom_emoji_id: Any = None,
    **kwargs: Any,
) -> Any:
    """Reusable Kurigram-compatible KeyboardButton builder with safe style & custom emoji icon support."""
    from pyrogram.types import KeyboardButton

    sig = inspect.signature(KeyboardButton.__init__)
    btn_kwargs: Dict[str, Any] = dict(kwargs)
    if request_contact is not None:
        btn_kwargs["request_contact"] = request_contact
    if request_location is not None:
        btn_kwargs["request_location"] = request_location
    if web_app is not None:
        btn_kwargs["web_app"] = web_app
    if style is not None and "style" in sig.parameters:
        btn_kwargs["style"] = style
    cid = coerce_custom_emoji_id(icon_custom_emoji_id)
    if cid is not None and "icon_custom_emoji_id" in sig.parameters and not _CUSTOM_EMOJI_SOFT_DISABLED:
        btn_kwargs["icon_custom_emoji_id"] = cid
    return KeyboardButton(text=text, **btn_kwargs)


def build_inline_keyboard(rows: Sequence[Sequence[Any]]) -> Any:
    from pyrogram.types import InlineKeyboardMarkup
    return InlineKeyboardMarkup([list(r) for r in rows if r])


def build_reply_keyboard(
    rows: Sequence[Sequence[Any]],
    *,
    resize_keyboard: bool = True,
    one_time_keyboard: bool = False,
    selective: bool = False,
    placeholder: Optional[str] = None,
) -> Any:
    from pyrogram.types import ReplyKeyboardMarkup
    kw: Dict[str, Any] = {
        "resize_keyboard": resize_keyboard,
        "one_time_keyboard": one_time_keyboard,
        "selective": selective,
    }
    if placeholder:
        kw["placeholder"] = placeholder
    return ReplyKeyboardMarkup([list(r) for r in rows if r], **kw)


def install_global_reply_keyboard_styler() -> bool:
    """
    Hook Kurigram's KeyboardButton.__init__ (reply keyboards) so every reply keyboard button
    across the repository automatically gets semantic ButtonStyle and icon_custom_emoji_id
    whenever supported by Kurigram, while preserving labels and layouts.
    """
    global _REPLY_BTN_HOOK_INSTALLED
    if _REPLY_BTN_HOOK_INSTALLED:
        return True
    try:
        from pyrogram.types import KeyboardButton as _KB
        from plugins.core_utils import _infer_button_style_and_icon, _resolve_button_style

        orig_init = _KB.__init__
        if getattr(orig_init, "_mmw_kb_styled_wrapped", False):
            _REPLY_BTN_HOOK_INSTALLED = True
            return True

        sig = inspect.signature(orig_init)
        supports_style = "style" in sig.parameters
        supports_icon = "icon_custom_emoji_id" in sig.parameters
        if not supports_style and not supports_icon:
            return False

        @functools.wraps(orig_init)
        def _mmw_kb_styled_init(self, *args, **kwargs):
            if getattr(Config, "BTN_COLOR_AUTO_ENABLED", True):
                txt = args[0] if args else kwargs.get("text", "")
                inferred_style, inferred_icon = _infer_button_style_and_icon(txt, None, None)
                if supports_style:
                    cur_st = kwargs.get("style")
                    if cur_st is None:
                        resolved = _resolve_button_style(inferred_style)
                        if resolved is not None:
                            kwargs["style"] = resolved
                    elif isinstance(cur_st, str):
                        resolved = _resolve_button_style(cur_st)
                        if resolved is not None:
                            kwargs["style"] = resolved
                if supports_icon and getattr(Config, "BTN_ICON_AUTO_ENABLED", True) and not _CUSTOM_EMOJI_SOFT_DISABLED:
                    cur_ic = coerce_custom_emoji_id(kwargs.get("icon_custom_emoji_id"))
                    if cur_ic is not None:
                        kwargs["icon_custom_emoji_id"] = cur_ic
                    elif kwargs.get("icon_custom_emoji_id") is None:
                        icon_map = getattr(Config, "BTN_ICON_MAP", None) or {}
                        st_obj = kwargs.get("style")
                        st_key = getattr(st_obj, "name", "").lower() if st_obj is not None else inferred_style
                        eff_ic = coerce_custom_emoji_id(icon_map.get(st_key)) or coerce_custom_emoji_id(inferred_icon)
                        if eff_ic is not None:
                            kwargs["icon_custom_emoji_id"] = eff_ic
            return orig_init(self, *args, **kwargs)

        _mmw_kb_styled_init._mmw_kb_styled_wrapped = True
        _KB.__init__ = _mmw_kb_styled_init
        _REPLY_BTN_HOOK_INSTALLED = True
        return True
    except Exception:
        return False
