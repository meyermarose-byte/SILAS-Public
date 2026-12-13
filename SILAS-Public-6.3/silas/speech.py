"""Convert assistant prose to speech at the Fish Audio boundary."""
from datetime import date
from html import unescape
from html.parser import HTMLParser
import json
import re
import unicodedata

from markdown_it import MarkdownIt

_MARKDOWN = MarkdownIt("commonmark", {"html": True})
_CITATIONS = re.compile(r"〖[^〗]*〗|【[^】]*】|\[(?:\^?[0-9]+(?:\s*[,–-]\s*[0-9]+)*|link omitted)\]|\bturn\d+(?:search|view|fetch)\d+\b", re.I)
_URL = re.compile(r"(?:https?://|www\.)[^\s<>]+", re.I)


class SpeechText(HTMLParser):
    blocks = {"p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "br", "blockquote", "tr"}
    hidden = {"script", "style", "pre", "svg", "iframe", "template"}

    def __init__(self):
        super().__init__()
        self.parts = []
        self.suppressed = []

    def handle_starttag(self, tag, attrs):
        if tag in self.hidden:
            self.suppressed.append(tag)
        elif tag in self.blocks and not self.suppressed:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if self.suppressed:
            if self.suppressed[-1] == tag:
                self.suppressed.pop()
        elif tag in self.blocks:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.suppressed:
            self.parts.append(data)


def remove_json(text):
    """Skip complete JSON payloads anywhere in prose, including nested objects."""
    decoder = json.JSONDecoder()
    parts = []
    offset = 0
    for match in re.finditer(r"[{\[]", text):
        if match.start() < offset:
            continue
        try:
            value, end = decoder.raw_decode(text, match.start())
        except ValueError:
            continue
        if isinstance(value, dict) or isinstance(value, list) and any(
            not isinstance(item, (int, float)) for item in value
        ):
            parts.append(text[offset:match.start()])
            offset = end
    parts.append(text[offset:])
    return "".join(parts)


_NUMBER = r"[+−-]?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)"
_QUANTITY = re.compile(rf"(?<![\w.])({_NUMBER})(?:\s?(°\s?[FC]|%|km/h|km|cm|mm|kg|mg|ml|mph|kph|mi|ft|inches|miles|m|g|L)\b|\s?(%))?", re.I)
_UNITS = {
    "km": "kilometre", "cm": "centimetre", "mm": "millimetre", "kg": "kilogram",
    "mg": "milligram", "ml": "millilitre", "mi": "mile", "ft": "foot",
    "m": "metre", "g": "gram", "l": "litre", "inches": "inch", "miles": "mile",
}


_SMALL = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
          "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
          "seventeen", "eighteen", "nineteen")
_TENS = ("", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")
_ORDINAL = {"one": "first", "two": "second", "three": "third", "five": "fifth",
            "eight": "eighth", "nine": "ninth", "twelve": "twelfth"}


def cardinal(value):
    if value < 20:
        return _SMALL[value]
    if value < 100:
        tens, ones = divmod(value, 10)
        return _TENS[tens] + ("-" + _SMALL[ones] if ones else "")
    for scale, name in ((10**12, "trillion"), (10**9, "billion"), (10**6, "million"),
                        (1000, "thousand"), (100, "hundred")):
        if value >= scale:
            count, remainder = divmod(value, scale)
            result = f"{cardinal(count)} {name}"
            if remainder:
                result += (" and " if remainder < 100 else " ") + cardinal(remainder)
            return result


def ordinal(value):
    words = cardinal(value)
    first, separator, tail = words.rpartition("-")
    suffix = _ORDINAL[tail] if tail in _ORDINAL else tail[:-1] + "ieth" if tail.endswith("y") else tail + "th"
    return first + separator + suffix


def number_words(value, *, year=False):
    value = value.replace(",", "").replace("−", "-")
    sign = "minus " if value.startswith("-") else "plus " if value.startswith("+") else ""
    whole, _, fraction = value.lstrip("+-").partition(".")
    whole = whole or "0"
    if len(whole) > 15:
        return sign + " ".join(_SMALL[int(digit)] for digit in whole)
    value = int(whole)
    if year and 1100 <= value < 2000:
        high, low = divmod(value, 100)
        words = cardinal(high) + (" hundred" if not low else " " + ("oh " if low < 10 else "") + cardinal(low))
    else:
        words = cardinal(value)
    if fraction:
        words += " point " + " ".join(_SMALL[int(digit)] for digit in fraction)
    return sign + words


def date_words(match):
    try:
        value = date.fromisoformat(match[0])
    except ValueError:
        return match[0]
    return (f"the {ordinal(value.day)} of "
            f"{value:%B}, {number_words(str(value.year), year=True)}")


def time_words(match):
    hour, minute, meridiem = match.groups()
    spoken = number_words(hour)
    if minute == "00":
        return spoken + (" " + " ".join(meridiem.replace(".", "").upper()) if meridiem else " o’clock")
    spoken += (" oh " if minute.startswith("0") else " ") + number_words(minute)
    return spoken + (" " + " ".join(meridiem.replace(".", "").upper()) if meridiem else "")


def quantity_words(match):
    number, unit, percent = match.groups()
    unit = (unit or percent or "").casefold().replace(" ", "")
    words = number_words(number, year=not unit and number.isdigit() and 1000 <= int(number) <= 2099)
    if unit == "%":
        return words + " percent"
    if unit in ("°c", "°f"):
        return words + " degrees " + ("Celsius" if unit == "°c" else "Fahrenheit")
    if unit in ("mph", "kph", "km/h"):
        return words + (" miles per hour" if unit == "mph" else " kilometres per hour")
    if unit:
        name = _UNITS[unit]
        if number not in ("1", "-1", "1.0"):
            name = {"foot": "feet", "inch": "inches"}.get(name, name + "s")
        return words + " " + name
    return words


def numeric_speech(text):
    text = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", date_words, text)
    text = re.sub(r"\b([01]?\d|2[0-3]):([0-5]\d)(?:\s*([ap]\.?m\.?)(?![\w]))?\b", time_words, text, flags=re.I)
    text = re.sub(r"\bHDMI\s*([1-4])\b", lambda m: "H D M I " + number_words(m[1]), text, flags=re.I)
    def currency(match):
        sign, symbol, amount = match.groups()
        name, minor = {"$": ("dollar", "cent"), "£": ("pound", "penny"), "€": ("euro", "cent")}[symbol]
        whole, _, cents = amount.replace(",", "").partition(".")
        whole = whole or "0"
        if len(cents) > 2:
            return number_words(sign + amount) + " " + name + "s"
        major = number_words(sign + whole) + " " + name + ("s" if int(whole) != 1 else "")
        fraction = int(cents.ljust(2, "0") or "0")
        if fraction:
            unit = ("penny" if fraction == 1 else "pence") if minor == "penny" else ("cent" if fraction == 1 else "cents")
            major += " and " + number_words(str(fraction)) + " " + unit
        return major
    text = re.sub(rf"([+−-]?)([$£€])\s*({_NUMBER.removeprefix('[+−-]?')})", currency, text)
    return _QUANTITY.sub(quantity_words, text)


def normalize_speech(display):
    from .research import ResearchedReply

    research = isinstance(display, ResearchedReply)
    text = unicodedata.normalize("NFKC", unescape(str(display)))
    text = "".join(c for c in text if c in "\n\t" or not unicodedata.category(c).startswith("C"))
    text = remove_json(text)
    lines = []
    for line in text.splitlines():
        if research and re.fullmatch(r"\s*#{1,6}\s+(?:sources?|citations?|references)\s*[:#]*", line, re.I):
            break
        if research and re.match(r"\s*#{1,6}\s", line):
            continue
        if not re.match(r"\s*(?:sources?|citations?|tool metadata)\s*:", line, re.I):
            if re.fullmatch(rf"\s*{_NUMBER}[.!]?\s*", line):
                line = numeric_speech(line)
            lines.append(line)
    parser = SpeechText()
    parser.feed(_MARKDOWN.render("\n".join(lines)))
    plain = _CITATIONS.sub("", "".join(parser.parts))
    plain = _URL.sub(lambda m: m[0][-1] if m[0][-1] in ".,!?" else "", plain)
    plain = re.sub(r"\\([\\`*_{}\[\]()#+.!-])", r"\1", plain)
    plain = re.sub(r"[*_`#|~\[\]{}^]+", "", plain)
    plain = "".join(c for c in plain if c == "°" or unicodedata.category(c) not in ("So", "Sk"))
    sentences = []
    for segment in plain.splitlines():
        segment = numeric_speech(segment)
        segment = re.sub(r"\s+([,.:;!?])", r"\1", " ".join(segment.split())).strip(" -")
        if any(c.isalnum() for c in segment) and segment.casefold() not in ("see.", "read more.", "source."):
            sentences.append(segment if segment[-1] in ".!?:;" else segment + ".")
    return " ".join(sentences)
