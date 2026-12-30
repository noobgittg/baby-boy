"""
Centralized Kurigram Color Button Styler (MMW BOTZ).

Keeps semantic ButtonStyle colors (primary/success/danger) on InlineKeyboardButton
and KeyboardButton without Telegram Premium custom emojis or button icons.
"""

from __future__ import annotations

import functools
import inspect
import logging
from typing import Any, Dict, List, Optional, Sequence, Tuple

from config import Config

logger = logging.getLogger("MMWColorButtons")

_REPLY_BTN_HOOK_INSTALLED = False


def utf16_len(text: str) -> int:
    if not text:
        return 0
    return len(text.encode("utf-16-le")) // 2


def coerce_custom_emoji_id(val: Any) -> Optional[int]:
    return None


def get_configured_emoji_map(override_map: Optional[Dict[str, Any]] = None) -> Dict[str, int]:
    return {}


def is_custom_emoji_enabled() -> bool:
    return False


def is_custom_emoji_error(exc: BaseException) -> bool:
    return False


def note_custom_emoji_rejection(exc: BaseException) -> None:
    return None


def build_custom_emoji_entities(
    text: str,
    emoji_map: Optional[Dict[str, Any]] = None,
    existing_entities: Optional[Sequence[Any]] = None,
    max_entities: int = 80,
) -> Tuple[str, List[Any], int]:
    return text, list(existing_entities or []), 0


def prepare_message_custom_emojis(
    value: Any,
    kwargs: Dict[str, Any],
    entities_key: str = "entities",
) -> Tuple[Any, bool, Dict[str, Any]]:
    return value, False, {"orig_text": value, "entities_key": entities_key}


def restore_message_fallback(kwargs: Dict[str, Any], state: Dict[str, Any]) -> Any:
    return state.get("orig_text", "")


def styled_inline_button(
    text: str,
    callback_data: Optional[str] = None,
    url: Optional[str] = None,
    style: Optional[str] = None,
    icon_custom_emoji_id: Optional[int] = None,
    **kwargs: Any,
) -> Any:
    from plugins.core_utils import styled_button
    return styled_button(
        text,
        callback_data=callback_data,
        url=url,
        style=style,
        **kwargs,
    )


def styled_reply_button(
    text: str,
    style: Optional[str] = None,
    icon_custom_emoji_id: Optional[int] = None,
    request_contact: Optional[bool] = None,
    request_location: Optional[bool] = None,
    **kwargs: Any,
) -> Any:
    from pyrogram.types import KeyboardButton
    from plugins.core_utils import _infer_button_style_and_icon, _resolve_button_style

    kw: Dict[str, Any] = dict(kwargs)
    kw.pop("icon_custom_emoji_id", None)
    if request_contact is not None:
        kw["request_contact"] = bool(request_contact)
    if request_location is not None:
        kw["request_location"] = bool(request_location)

    if getattr(Config, "BTN_COLOR_AUTO_ENABLED", True):
        inferred_style, _ = _infer_button_style_and_icon(text, None, None)
        eff_style = style if style is not None else inferred_style
        resolved_style = _resolve_button_style(eff_style)
        if resolved_style is not None:
            kw["style"] = resolved_style

    try:
        return KeyboardButton(text, **kw)
    except TypeError:
        kw.pop("style", None)
        return KeyboardButton(text, **kw)


def build_reply_keyboard(
    rows: Sequence[Sequence[Any]],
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
        if not supports_style:
            return False

        @functools.wraps(orig_init)
        def _mmw_kb_styled_init(self, *args, **kwargs):
            kwargs.pop("icon_custom_emoji_id", None)
            if getattr(Config, "BTN_COLOR_AUTO_ENABLED", True):
                txt = args[0] if args else kwargs.get("text", "")
                inferred_style, _ = _infer_button_style_and_icon(txt, None, None)
                cur_st = kwargs.get("style")
                if cur_st is None:
                    resolved = _resolve_button_style(inferred_style)
                    if resolved is not None:
                        kwargs["style"] = resolved
                elif isinstance(cur_st, str):
                    resolved = _resolve_button_style(cur_st)
                    if resolved is not None:
                        kwargs["style"] = resolved
            return orig_init(self, *args, **kwargs)

        _mmw_kb_styled_init._mmw_kb_styled_wrapped = True
        _KB.__init__ = _mmw_kb_styled_init
        _REPLY_BTN_HOOK_INSTALLED = True
        return True
    except Exception:
        return False
