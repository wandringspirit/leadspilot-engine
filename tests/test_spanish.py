"""A Spanish page for every US roofer and plumber website (sites/i18n.py, sites/lang/es.json)."""
from __future__ import annotations

import html
import json
import re
from pathlib import Path

import pytest

from sites import i18n
from sites.render import ROOT, load_pack, render_lead

SAMPLES = ROOT / "samples"
TRADES = ROOT / "trades"


def lead(sample: str, **overrides) -> dict:
    data = json.loads((SAMPLES / f"{sample}.json").read_text(encoding="utf-8"))
    data.update(overrides)
    return data


def texts(page: str) -> set[str]:
    """Every piece of text and translatable attribute on a page that has a letter in it."""
    found = set()
    for i, part in enumerate(i18n._SKIP.split(page)):
        if i % 2:
            continue
        found.update(m.group(1) for m in i18n._TEXT.finditer(part))
        found.update(m.group(2) for m in i18n._ATTR.finditer(part))
    return {html.unescape(t).strip() for t in found if re.search(r"[A-Za-z]", t)}


@pytest.fixture(scope="module", params=[("roofer", "roofer-dallas"), ("plumber", "plumber-houston"),
                                        ("plumber-a", "plumber-houston")])
def site(request, tmp_path_factory):
    trade, sample = request.param
    out = tmp_path_factory.mktemp(trade)
    data = lead(sample)
    render_lead(load_pack(TRADES / f"{trade}.json"), data, out)
    return data, out, (out / "index.html").read_text(encoding="utf-8"), (out / "es" / "index.html").read_text(encoding="utf-8")


def test_a_us_site_gets_a_spanish_page_beside_the_english_one(site):
    _, out, en, es = site
    assert '<html lang="en">' in en and '<html lang="es">' in es
    assert 'href="site.css"' in en and 'href="../site.css"' in es and 'src="../site.js"' in es
    assert not (out / "es" / "site.css").exists(), "the Spanish page shares the English page's files"
    for src in re.findall(r'<img src="([^"]+)"', es):
        assert src.startswith(("../assets/", "https://")), src
        if src.startswith("../"):
            assert (out / "es" / src).resolve().is_file(), src
    # the dropdown: each page marks its own language and links to the other
    assert 'href="./es/"' in en and 'href="../"' in es
    assert re.search(r'href="\.\./es/"[^>]*aria-current="true"', es) or re.search(r'aria-current="true"[^>]*>Español', es)
    assert ">ES</button>" in es and ">EN</button>" in en


def test_nothing_on_the_spanish_page_is_left_in_english(site):
    data, _, en, es = site
    names = {data["business"], data["city"], f'{data["city"]}, {data["state"]}', data["email"]}
    names |= {a["name"] for a in data.get("service_area", [])}
    left = [t for t in texts(es) & texts(en)
            if t not in names and t not in i18n.NAMES.values() and not re.fullmatch(r"[\d.,]+ mi|#\w+|[A-Za-z]{1,3}", t)
            and data["business"].split()[0] not in t and t not in ("noindex, nofollow", "Fax")
            and not t.startswith("width=")]
    assert left == [], left


def test_a_request_from_the_spanish_page_reads_in_english_for_the_business(site):
    _, _, en, es = site
    assert '<input type="hidden" name="lang" value="es">' in es and 'name="lang"' not in en
    # the options show in Spanish but send their English words
    values = re.findall(r'<option value="([^"]+)"', es)
    assert values and values == re.findall(r'<option value="([^"]+)"', en)
    assert "As soon as possible" in values


def test_the_held_words_are_in_the_pages_own_language(site):
    _, _, en, es = site
    assert 'data-held="Your new website is being set up."' in en
    assert 'data-held="Su nuevo sitio web se está preparando."' in es and 'data-held="En preparación"' in es


@pytest.mark.parametrize("country", ["CA", "AU", "NZ"])
def test_sites_outside_the_us_stay_english_only(tmp_path, country):
    out = tmp_path / "site"
    pack = load_pack(TRADES / "roofer.json")
    render_lead(pack, lead("roofer-dallas"), out)
    assert (out / "es" / "index.html").exists()
    render_lead(pack, lead("roofer-dallas", country=country), out)       # rebuilt: the Spanish page goes
    page = (out / "index.html").read_text(encoding="utf-8")
    assert not (out / "es").exists() and "data-lang-btn" not in page and 'name="lang"' not in page


def test_packs_without_languages_get_no_switch(tmp_path):
    out = tmp_path / "hvac"
    render_lead(load_pack(TRADES / "hvac.json"), lead("hvac-phoenix"), out)
    assert not (out / "es").exists() and "data-lang-btn" not in (out / "index.html").read_text(encoding="utf-8")


def test_the_pack_keeps_what_is_never_shown_and_the_options_english_words():
    cat = {"text": {"Leak repair": "Reparación de fugas", "photo": "foto", "Roof": "Techo"}, "patterns": []}
    pack = {"kind": "photo", "trade": "roofer", "quote_for": {"for": ["Leak repair"]},
            "quote_options": [{"label": "Leak repair", "value": "leak", "icon": "drop"}], "title": "Roof"}
    out = i18n.translate_pack(pack, cat)
    assert out["kind"] == "photo" and out["quote_for"] == {"for": ["Leak repair"]} and out["title"] == "Techo"
    assert out["quote_options"][0] == {"label": "Reparación de fugas", "value": "leak", "icon": "drop", "en": "Leak repair"}


def test_the_page_words_keep_their_spaces_and_escapes():
    cat = {"text": {"Call us": "Llámenos", "A & B": "A y B"},
           "patterns": [(re.compile(r"^Call (\(\d.*)$"), r"Llame al \1")]}
    page = '<p>  Call us </p><a title="A &amp; B">Call (214) 555-0187</a><script>var s = "Call us";</script>'
    assert i18n.translate_html(page, cat) == (
        '<p>  Llámenos </p><a title="A y B">Llame al (214) 555-0187</a><script>var s = "Call us";</script>')


def test_the_catalog_is_well_formed():
    raw = json.loads((ROOT / "lang" / "es.json").read_text(encoding="utf-8"))
    split = {"Your {{ city }}"}                 # "Your Houston / plumber." becomes "Su plomero / en Houston."
    for english, spanish in raw["text"].items():
        assert spanish.strip(), english
        for braces in re.findall(r"\{\{[^}]+\}\}", english if english not in split else ""):
            assert braces in spanish, (english, braces)
    for pattern, _ in raw["patterns"]:
        re.compile(pattern)
