# -*- coding: utf-8 -*-
"""
Utilities for Persian/Arabic text reshaping (for ReportLab PDFs) and numeral normalization.
Works with arabic_reshaper & python-bidi if installed, and includes a built-in pure-Python
Unicode contextual shaper fallback so it never fails even offline without extra packages.
"""

PERSIAN_TO_ENGLISH_MAP = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩٫،/",
    "01234567890123456789..."
)

ENGLISH_TO_PERSIAN_MAP = str.maketrans(
    "0123456789",
    "۰۱۲۳۴۵۶۷۸۹"
)


def normalize_numeric_string(text: str) -> str:
    """Convert Persian/Arabic numerals and decimal separators to standard ASCII digits."""
    if text is None:
        return ""
    s = str(text).strip()
    # If it looks like a time (e.g. 08:30) or date (1402/05/12), preserve ':' or '/' if needed
    # Wait: if it has 2 slashes (date like 1402/05/12), keep slash
    if s.count("/") == 2:
        trans = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
        return s.translate(trans)
    if ":" in s:
        trans = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
        return s.translate(trans)
    s = s.translate(PERSIAN_TO_ENGLISH_MAP)
    # Keep only valid numeric characters: digits, single dot, leading minus
    cleaned = []
    has_dot = False
    for idx, ch in enumerate(s):
        if ch.isdigit():
            cleaned.append(ch)
        elif ch == "." and not has_dot:
            cleaned.append(".")
            has_dot = True
        elif ch == "-" and idx == 0:
            cleaned.append("-")
    return "".join(cleaned)


def to_persian_digits(text: str) -> str:
    if text is None:
        return ""
    return str(text).translate(ENGLISH_TO_PERSIAN_MAP)


def reshape_persian_for_pdf(text: str) -> str:
    """Reshape Persian text for ReportLab canvas rendering."""
    if not text:
        return ""
    s = str(text).strip()
    try:
        import arabic_reshaper
        from bidi.algorithm import get_display
        reshaped = arabic_reshaper.reshape(s)
        return get_display(reshaped)
    except Exception:
        # Built-in lightweight fallback if arabic_reshaper is not installed
        return _fallback_persian_reshape(s)


# Minimal contextual forms map for Persian characters (Isolated, Final, Initial, Medial)
_FORMS = {
    'آ': ('ﺁ', 'ﺂ', 'ﺁ', 'ﺂ'),
    'ا': ('ﺍ', 'ﺎ', 'ﺍ', 'ﺎ'),
    'ب': ('ﺏ', 'ﺐ', 'ﺑ', 'ﺒ'),
    'پ': ('ﭖ', 'ﭗ', 'ﭘ', 'ﭙ'),
    'ت': ('ﺕ', 'ﺖ', 'ﺗ', 'ﺘ'),
    'ث': ('ﺙ', 'ﺚ', 'ﺛ', 'ﺜ'),
    'ج': ('ﺝ', 'ﺞ', 'ﺟ', 'ﺠ'),
    'چ': ('ﭺ', 'ﭻ', 'ﭼ', 'ﭽ'),
    'ح': ('ﺡ', 'ﺢ', 'ﺣ', 'ﺤ'),
    'خ': ('ﺥ', 'ﺦ', 'ﺧ', 'ﺨ'),
    'د': ('ﺩ', 'ﺪ', 'ﺩ', 'ﺪ'),
    'ذ': ('ﺫ', 'ﺬ', 'ﺫ', 'ﺬ'),
    'ر': ('ﺭ', 'ﺮ', 'ﺭ', 'ﺮ'),
    'ز': ('ﺯ', 'ﺰ', 'ﺯ', 'ﺰ'),
    'ژ': ('ﮊ', 'ﮋ', 'ﮊ', 'ﮋ'),
    'س': ('ﺱ', 'ﺲ', 'ﺳ', 'ﺴ'),
    'ش': ('ﺵ', 'ﺶ', 'ﺷ', 'ﺸ'),
    'ص': ('ﺹ', 'ﺺ', 'ﺻ', 'ﺼ'),
    'ض': ('ﺽ', 'ﺾ', 'ﺿ', 'ﻀ'),
    'ط': ('ﻁ', 'ﻂ', 'ﻃ', 'ﻄ'),
    'ظ': ('ﻅ', 'ﻆ', 'ﻇ', 'ﻈ'),
    'ع': ('ﻉ', 'ﻊ', 'ﻋ', 'ﻌ'),
    'غ': ('ﻍ', 'ﻎ', 'ﻏ', 'ﻐ'),
    'ف': ('ﻑ', 'ﻒ', 'ﻓ', 'ﻔ'),
    'ق': ('ﻕ', 'ﻖ', 'ﻗ', 'ﻘ'),
    'ک': ('ﮎ', 'ﮏ', 'ﮐ', 'ﮑ'),
    'ك': ('ﮎ', 'ﮏ', 'ﮐ', 'ﮑ'),
    'گ': ('ﮒ', 'ﮓ', 'ﮔ', 'ﮕ'),
    'ل': ('ﻝ', 'ﻞ', 'ﻟ', 'ﻠ'),
    'م': ('ﻡ', 'ﻢ', 'ﻣ', 'ﻤ'),
    'ن': ('ﻥ', 'ﻦ', 'ﻧ', 'ﻨ'),
    'و': ('ﻭ', 'ﻮ', 'ﻭ', 'ﻮ'),
    'ه': ('ﻩ', 'ﻪ', 'ﻫ', 'ﻬ'),
    'ی': ('ﯼ', 'ﯽ', 'ﯾ', 'ﯿ'),
    'ي': ('ﯼ', 'ﯽ', 'ﯾ', 'ﯿ'),
    'ئ': ('ﺉ', 'ﺊ', 'ﺋ', 'ﺌ'),
}
_NON_LEFT_JOINERS = set(['آ', 'ا', 'د', 'ذ', 'ر', 'ز', 'ژ', 'و'])


def _fallback_persian_reshape(text: str) -> str:
    chars = list(text)
    n = len(chars)
    out = []
    for i, c in enumerate(chars):
        if c not in _FORMS:
            out.append(c)
            continue
        prev_c = chars[i - 1] if i > 0 else None
        next_c = chars[i + 1] if i < n - 1 else None
        join_prev = (prev_c in _FORMS) and (prev_c not in _NON_LEFT_JOINERS)
        join_next = (next_c in _FORMS) and (c not in _NON_LEFT_JOINERS)
        iso, fin, ini, med = _FORMS[c]
        if join_prev and join_next:
            out.append(med)
        elif join_prev and not join_next:
            out.append(fin)
        elif not join_prev and join_next:
            out.append(ini)
        else:
            out.append(iso)
    # Reverse RTL runs while keeping LTR numbers intact
    has_rtl = any(c in _FORMS for c in chars)
    if not has_rtl:
        return "".join(out)
    # Tokenize into RTL and LTR chunks
    tokens = []
    curr = []
    curr_is_ltr = None
    for ch in out:
        is_ltr = ch.isascii() and (ch.isalnum() or ch in ".:/-")
        if curr_is_ltr is None or is_ltr == curr_is_ltr:
            curr.append(ch)
            curr_is_ltr = is_ltr
        else:
            tokens.append((curr_is_ltr, "".join(curr)))
            curr = [ch]
            curr_is_ltr = is_ltr
    if curr:
        tokens.append((curr_is_ltr, "".join(curr)))
    visual_parts = []
    for is_ltr, tok in reversed(tokens):
        if is_ltr:
            visual_parts.append(tok)
        else:
            # Swap parentheses if any
            swapped = tok[::-1].translate(str.maketrans("()[]{}", ")(][}{"))
            visual_parts.append(swapped)
    return "".join(visual_parts)
