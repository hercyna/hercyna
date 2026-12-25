"""Unicode form and category checks for pack fields that appear on a web page."""

from __future__ import annotations

import unicodedata

_INVISIBLE = frozenset("\u034f\u115f\u1160\u17b4\u17b5\u180b\u180c\u180d\u180e\u180f\u2800\u3164\uffa0")


def is_clean_unicode(text: str) -> bool:
    """True when `text` is NFC, has at least one visible character and holds no control, format or blank filler."""
    if unicodedata.normalize("NFC", text) != text:
        return False
    visible = False
    for ch in text:
        code = ord(ch)
        cat = unicodedata.category(ch)
        if (cat[0] == "C" or cat in ("Zl", "Zp") or (cat == "Zs" and ch != " ")
                or ch in _INVISIBLE or 0xFE00 <= code <= 0xFE0F or 0xE0100 <= code <= 0xE01EF):
            return False
        if cat[0] in ("L", "N", "P", "S"):
            visible = True
    return visible


def nfkc_casefold(text: str) -> str:
    """Compatibility-normalized casefolded form, so stylized characters cannot hide reserved words."""
    return unicodedata.normalize("NFKC", text).casefold()
