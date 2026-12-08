"""A website in another language: one catalog per language, ``sites/lang/<lang>.json``.

A pack that lists ``"languages": ["en", "es"]`` gets each extra language as its own page at
``/<slug>/<lang>/``. Two things are translated, both from the same catalog:

* the trade pack, before its ``{{ city }}``-style values are filled in (``translate_pack``): every
  display string is looked up as it is written in the pack, ``{{ city }}`` and all;
* the page's own words, after it is rendered (``translate_html``): each piece of text between tags
  and each ``alt``, ``aria-label``, ``placeholder``, ``title``, ``content`` and ``data-held``
  attribute is looked up as it is (spaces at either end kept). Text that holds a business's name, a
  city or a phone number is matched by the catalog's ``patterns`` (a regular expression and its
  replacement, ``\\1`` for each group).

The catalog::

    {"text": {"English": "Spanish", ...}, "patterns": [["^Call (.+)$", "Llame al \\\\1"], ...]}

``untranslated`` lists what a page still says in English, for the tests.
"""
from __future__ import annotations

import html
import json
import re
from functools import lru_cache
from pathlib import Path

LANG = Path(__file__).resolve().parent / "lang"

#: language names for the switch, each in its own language
NAMES = {"en": "English", "es": "Español"}

#: pack keys whose strings are never shown as text (sources, colours, keys, numbers, positions)
NOT_TEXT = {"src", "photo", "icon", "key", "slug", "value", "color", "accent", "accent_text", "accent_soft",
            "pos", "svg", "id", "service", "side", "schema_type", "design", "states", "role", "crop", "x", "y",
            "logo_icon", "hero_fx", "symbols", "rain", "max", "per_dpm", "shower", "extends", "languages",
            "logo_strip", "for", "else", "quote_for", "name", "pick", "unit_key", "trade", "kind"}

_SKIP = re.compile(r"(<script\b.*?</script>|<style\b.*?</style>)", re.S | re.I)
_TEXT = re.compile(r">([^<>]+)<")
_ATTR = re.compile(r'(\s(?:alt|aria-label|placeholder|title|content|data-held)=")([^"]*)(")')


@lru_cache(maxsize=None)
def catalog(lang: str) -> dict:
    data = json.loads((LANG / f"{lang}.json").read_text(encoding="utf-8"))
    return {"text": data.get("text", {}),
            "patterns": [(re.compile(p), r) for p, r in data.get("patterns", [])]}


def lookup(text: str, cat: dict) -> str | None:
    """The translation of one piece of text, or None."""
    if text in cat["text"]:
        return cat["text"][text]
    for pattern, replacement in cat["patterns"]:
        if pattern.fullmatch(text):
            return pattern.sub(replacement, text)
    return None


def translate_pack(value, cat: dict, key: str = ""):
    """The pack with its display strings translated; a string with no translation stays English.

    Quote options keep their English label as ``en``, so the request the business gets reads in English.
    """
    if key in NOT_TEXT:
        return value                                  # never shown: kept whole, nested values too
    if isinstance(value, str):
        if not any(c.isalpha() for c in value) or value.startswith(("assets/", "https://")):
            return value
        found = lookup(value, cat)
        return value if found is None else found
    if isinstance(value, list):
        return [translate_pack(v, cat, key) for v in value]
    if isinstance(value, dict):
        out = {k: translate_pack(v, cat, k) for k, v in value.items()}
        if key == "quote_options" or ("label" in value and "value" in value and "icon" in value):
            out["en"] = value.get("label", "")
        return out
    return value


def _swap(core: str, cat: dict, attr: bool) -> str | None:
    plain = html.unescape(core)
    found = lookup(plain, cat)
    return None if found is None else html.escape(found, quote=attr)


def translate_html(page: str, cat: dict) -> str:
    """The rendered page with its own words translated (scripts and styles left alone)."""
    def text(m: re.Match) -> str:
        raw = m.group(1)
        core = raw.strip()
        if not core:
            return m.group(0)
        new = _swap(core, cat, attr=False)
        if new is None:
            return m.group(0)
        start = raw.index(core)
        return ">" + raw[:start] + new + raw[start + len(core):] + "<"

    def attr(m: re.Match) -> str:
        new = _swap(m.group(2), cat, attr=True) if m.group(2).strip() else None
        return m.group(0) if new is None else m.group(1) + new + m.group(3)

    parts = _SKIP.split(page)
    for i in range(0, len(parts), 2):                  # the odd parts are scripts and styles
        parts[i] = _ATTR.sub(attr, _TEXT.sub(text, parts[i]))
    return "".join(parts)


def untranslated(page: str, allowed: set[str] = frozenset()) -> list[str]:
    """Words still in English on a translated page: every piece of text (and translatable attribute)
    with a letter in it that is not in ``allowed`` (names, places, numbers that stay as they are)."""
    left = []
    for i, part in enumerate(_SKIP.split(page)):
        if i % 2:
            continue
        for core in [m.group(1).strip() for m in _TEXT.finditer(part)] + [m.group(2) for m in _ATTR.finditer(part)]:
            core = html.unescape(core).strip()
            if core and re.search(r"[A-Za-z]", core) and core not in allowed:
                left.append(core)
    return left
