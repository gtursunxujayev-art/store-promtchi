import re

from store.i18n import TEXTS
from store.legal import PAGES

OLD = re.compile(r"[oOgG][ʻ'‘`]")
DIGRAPH = re.compile(r"\b\w*(sh|ch)\w*\b", re.IGNORECASE)
BRANDS = {"promtchi", "promtchiadmin"}


def uz_texts():
    yield from TEXTS["uz"].values()
    for page in PAGES.values():
        doc = page["uz"]
        yield doc["title"]
        yield doc["lead"]
        for h, ps in doc["sections"]:
            yield h
            yield from ps


def test_same_keys():
    assert set(TEXTS["uz"]) == set(TEXTS["ru"])


def test_uzbek_new_alphabet():
    for text in uz_texts():
        assert not OLD.search(text), text
        words = {m.group(0).lower() for m in DIGRAPH.finditer(text)}
        assert words <= BRANDS | {"promtchi.uz"} or not (words - BRANDS), text
