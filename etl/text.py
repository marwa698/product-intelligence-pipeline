"""
etl/text.py  -  one place that cleans TEXT coming from websites (names, categories).

Problems seen on real data (Samsung Egypt):
  * the site writes invisible direction marks as the text "&lrm;"      ->  "&lrm;98"&lrm; Crystal UHD ..."
  * other rows carry the real invisible character (U+200E) once or several times around the size
  * the size is written in different ways (43", 85" ...) and sometimes several sizes are glued together

What we do:
  1. decode HTML entities that end with ";" (&lrm; &amp; &#8206;)  - only the safe "&name;" form
  2. remove every invisible "format" character (LRM, RLM, zero-width space, BOM, bidi isolates)
  3. a size at the START of a product name becomes "<first number> <INCH_WORD>"  (85", 85 in, 43" 98" -> "43 بوصة")
The raw JSON is never changed: the cleaning happens in the clean step, so the original text is still there as evidence.
"""
import html
import re
import unicodedata

import pandas as pd

INCH_WORD = "بوصة"

_ENTITY = re.compile(r"&(?:#\d+|#[xX][0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]{1,31});")
_INCH = r"""(?:["″”“]{1,2}|''|inch(?:es)?\b|in\b|""" + INCH_WORD + r")"
_LEADING_SIZES = re.compile(r"^(\d{1,3})\s*" + _INCH + r"(?:\s*\d{1,3}\s*" + _INCH + r")*\s*", re.IGNORECASE)


def _missing(value):
    return value is None or value is pd.NA or (isinstance(value, float) and value != value)


def clean_text(value):
    """Decode entities, drop invisible characters, collapse spaces. Missing / empty -> None."""
    if _missing(value):
        return None
    s = str(value)
    for _ in range(2):                                     # a few sites encode twice
        decoded = _ENTITY.sub(lambda m: html.unescape(m.group(0)), s)
        if decoded == s:
            break
        s = decoded
    s = unicodedata.normalize("NFC", s).replace("\u00a0", " ")
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Cf")   # Cf = invisible format characters
    s = re.sub(r"\s+", " ", s).strip()
    return s or None


def normalize_product_name(value):
    """clean_text + a leading screen size written as '<first number> بوصة'."""
    s = clean_text(value)
    if s is None:
        return None
    s = re.sub(r"^\?+(?=\d)", "", s)                       # stray "?" that stands for a lost direction mark
    s = re.sub(r"(?<=[\"″”“])\?+", "", s)
    m = _LEADING_SIZES.match(s)
    if m:
        s = f"{m.group(1)} {INCH_WORD} " + s[m.end():]
    return re.sub(r"\s+", " ", s).strip() or None
