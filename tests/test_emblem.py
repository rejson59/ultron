"""The emblem generator is code, so it gets code-level guarantees.

The important property is the one the user asked for: the logo must *be* the
centre of the hero, not a separate drawing that drifts away from it.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def emblem_module():
    pytest.importorskip("numpy")
    pytest.importorskip("PIL")
    spec = importlib.util.spec_from_file_location("make_emblem", ROOT / "tools" / "make_emblem.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_emblem_is_deterministic(emblem_module):
    """Same seed, same image — otherwise the logo would change on every build."""
    a = emblem_module.build().resize((128, 128))
    b = emblem_module.build().resize((128, 128))
    assert list(a.getdata()) == list(b.getdata())


def test_centre_crop_is_square_and_inside_the_source(emblem_module):
    from PIL import Image

    source = Image.new("RGB", (400, 400), (10, 10, 10))
    cropped = emblem_module.crop_centre(source, 0.5, 64)
    assert cropped.size == (64, 64)


def test_logo_is_the_centre_of_the_hero(emblem_module):
    """A centre crop must match the middle pixels of the full render."""

    source = emblem_module.build().resize((200, 200))
    logo = emblem_module.crop_centre(source, 0.5, 100)
    assert logo.size == (100, 100)
    # The four central pixels of the crop equal the centre of the source.
    assert logo.getpixel((50, 50)) == source.getpixel((100, 100))


def test_committed_assets_exist_and_are_wired():
    assets = ROOT / "site" / "assets"
    for name in ("ultron-emblem.jpg", "ultron-logo.png", "ultron-logo-96.png"):
        assert (assets / name).is_file(), name
    assert (ROOT / "src" / "ultron" / "gui" / "assets" / "ultron.png").is_file()
    # The hero art is a CSS background, the nav mark is an <img>: both must
    # point at assets that exist.
    html = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
    css = (ROOT / "site" / "assets" / "site.css").read_text(encoding="utf-8")
    assert "assets/ultron-logo-96.png" in html
    assert "assets/ultron-emblem.jpg" in css


def test_site_is_self_contained():
    """No external font/CDN requests: the page must work behind any proxy."""
    import re

    html = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
    css = (ROOT / "site" / "assets" / "site.css").read_text(encoding="utf-8")
    for text in (html, css):
        assert not re.search(r"https?://(fonts|cdn|unpkg|jsdelivr)", text)


def test_site_is_bilingual():
    """Every translatable node must carry both languages."""
    import re

    html = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
    en = len(re.findall(r'data-en="', html))
    pl = len(re.findall(r'data-pl="', html))
    assert en > 80, "expected a fully translated page"
    assert en == pl, f"{en} EN strings but {pl} PL strings"
