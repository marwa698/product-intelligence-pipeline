"""
etl/price.py : turn the text of a price into a number, whatever the number style is.

    "£51.77"        -> 51.77          (US / UK style: dot = decimals)
    "EGP 1,200.50"  -> 1200.50        (comma = thousands)
    "1.200,50 €"    -> 1200.50        (European style: dot = thousands, comma = decimals)
    "1 200,50"      -> 1200.50        (space / non-breaking space = thousands)
    "1'200.50"      -> 1200.50        (Swiss style)
    "12,50"         -> 12.50
    "£-5.00"        -> -5.00          (the minus sign is kept so a negative price is caught later)

How the style is chosen (format "auto", the default)
----------------------------------------------------
* both "." and "," in the number  -> the LAST one is the decimal separator.
* the same separator several times -> thousands separator ("1.234.567", "1,234,567").
* one separator, 1-2 digits after  -> decimal separator ("12,50", "51.77").
* one separator, exactly 3 digits after ("1.200", "1,200") is ambiguous. It is read as a THOUSANDS
  separator, except when the integer part is 0 ("0.500") or the currency normally has 3 decimals
  (KWD, BHD, OMR, JOD).  If a website is different, set `price_format` to "us" or "eu" on its source.

format "us" : "," = thousands, "." = decimals.   format "eu" : "." = thousands, "," = decimals.
Returns None when the text holds no number.  The module has no dependency on pandas or the DB.
"""
import re

PRICE_FORMATS = ("auto", "us", "eu")
THREE_DECIMAL_CURRENCIES = {"KWD", "BHD", "OMR", "JOD"}
# 3-letter codes accepted when the price text has no symbol, e.g. "EGP 1.200,00".
# Unknown codes are NOT guessed: the row is rejected as "missing currency".
CURRENCY_CODES = ["USD", "EUR", "GBP", "EGP", "SAR", "AED", "KWD", "QAR", "BHD", "OMR", "JOD", "CAD", "AUD",
                  "CHF", "JPY", "CNY", "INR", "TRY", "RUB", "SEK", "NOK", "DKK", "PLN", "ZAR", "BRL", "MXN",
                  "NZD", "SGD", "HKD", "KRW"]
_CODE = re.compile(r"\b(" + "|".join(CURRENCY_CODES) + r")\b")

# A number with grouped thousands ("1.200,50", "1 200,50", "1,234,567.89") or a plain number ("1200,50").
_NUMBER = re.compile(
    r"\d{1,3}(?:[\s\u00a0\u202f'’.,]\d{3})+(?:[.,]\d{1,3})?(?!\d)"
    r"|\d+(?:[.,]\d+)*"
)
_SPACES = re.compile(r"[\s\u00a0\u202f'’]")


def _interpret(chunk, fmt, currency):
    t = _SPACES.sub("", chunk)
    if fmt == "us":
        return float(t.replace(",", ""))
    if fmt == "eu":
        return float(t.replace(".", "").replace(",", "."))

    dots, commas = t.count("."), t.count(",")
    if dots and commas:                                   # the last separator is the decimal one
        dec, thou = ("." , ",") if t.rfind(".") > t.rfind(",") else (",", ".")
        return float(t.replace(thou, "").replace(dec, "."))
    sep = "." if dots else "," if commas else None
    if sep is None:
        return float(t)
    if t.count(sep) > 1:                                  # 1.234.567  /  1,234,567
        return float(t.replace(sep, ""))
    whole, frac = t.split(sep)
    ambiguous = len(frac) == 3 and 1 <= len(whole) <= 3 and int(whole) > 0
    if ambiguous and (currency or "").upper() not in THREE_DECIMAL_CURRENCIES:
        return float(whole + frac)                        # "1.200" / "1,200" -> 1200
    return float(whole + "." + frac)                      # "12,50" / "51.77" / "0.500"


def parse_price_number(text, fmt="auto", currency=None):
    """Return the price as a float (negative if the text has a minus sign), or None."""
    if text is None:
        return None
    try:                                                  # pandas <NA> / NaN are "missing", not text
        if text != text or str(text) in ("<NA>", "nan"):
            return None
    except (TypeError, ValueError):
        return None
    if fmt not in PRICE_FORMATS:
        raise ValueError(f"price_format must be one of {PRICE_FORMATS}")
    s = str(text)
    m = _NUMBER.search(s)
    if not m:
        return None
    try:
        value = _interpret(m.group(0), fmt, currency)
    except ValueError:
        return None
    negative = re.search(r"-\s*[£$€A-Za-z]{0,3}\s*$", s[:m.start()]) is not None
    return -value if negative else value


def canonical_price_text(text, fmt="auto", default_currency=None):
    """'1.200,50 €' -> '€1200.50',  '1.200,50' + default EGP -> 'EGP 1200.50'.

    Used by the scraper when a source sets `price_format`, so the cleaner (which has no source
    settings) always receives the unambiguous US style. Returns the original text if it cannot be read.
    """
    if text is None:
        return None
    s = str(text)
    symbol = re.search(r"[£$€]", s)
    code = _CODE.search(s.upper())
    cur = symbol.group(0) if symbol else (code.group(1) if code else (default_currency or ""))
    value = parse_price_number(s, fmt, cur if not symbol else None)
    if value is None:
        return s
    num = f"{value:.2f}"
    if symbol:
        return f"{cur}{num}"
    return f"{cur} {num}" if cur else num
