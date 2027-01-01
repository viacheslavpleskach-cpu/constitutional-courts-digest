"""Офлайн-перевірка збирача NAS: попередження, коли Румунія, Молдова чи Латвія не відповідає. Автор: В'ячеслав Плескач

Запуск: python3 -I tests/test_nas_zbii.py
"""
import datetime as dt
import json
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "nas"), str(ROOT / "scripts")]
import court_collector as cc  # noqa: E402
import courts  # noqa: E402

LOG, ZARAZ, VIDP = [], [None], {}
cc.log = LOG.append
cc.time = types.SimpleNamespace(sleep=lambda s: None)


class Chas(dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return ZARAZ[0].replace(tzinfo=tz)


cc.datetime = Chas
RSS = ('<?xml version="1.0"?><rss><channel><item><title>Anunț</title><guid>g1</guid><link>https://x/1</link>'
       '<pubDate>Mon, 01 Jun 2026 10:00:00 +0000</pubDate></item></channel></rss>')
LV = ('<div class="views-row"><a href="/lv/jaunums/a/">Sāk izskatīt lietu</a>'
      '<time datetime="2026-05-01T10:00:00Z"></time></div>')
SPRAVNI = {"ccr.ro": (200, RSS), "constcourt.md": (200, RSS), "satversmestiesa.lv": (200, LV)}


def fetch(url, binary=False):
    st, txt = next(v for k, v in VIDP.items() if k in url)
    if isinstance(st, Exception):
        raise st
    return st, txt, url


cc.fetch = fetch
cc.SOURCES = [("RO", cc.src_ro), ("MD", cc.src_md), ("LV", cc.src_lv), ("SI", lambda seen: [])]


def zapusk(*zaraz, **zbii):
    """Повний запуск о вказаному часі; zbii: RO/MD/LV=(HTTP, текст). Повертає (записи стану, журнал, попередження)."""
    ZARAZ[0] = Chas(*zaraz)
    VIDP.clear()
    VIDP.update(SPRAVNI)
    for code, v in zbii.items():
        VIDP[{"RO": "ccr.ro", "MD": "constcourt.md", "LV": "satversmestiesa.lv"}[code]] = v
    LOG.clear()
    cc.run_once()
    feed = json.loads(cc.FEED_FILE.read_text(encoding="utf-8"))
    stany = [r for r in feed if r["id"].endswith(":stan")]
    assert sorted(r["court"] for r in stany) == ["LV", "MD", "NAS", "RO", "SI"], stany     # по одному запису на джерело
    assert courts.from_nas(cc.FEED_FILE, dt.date(2026, 6, 1), dt.date(2027, 12, 31)) == []
    return ({r["court"]: r for r in stany}, [x for x in LOG if "УВАГА" in x],
            courts.nas_uvaha(cc.FEED_FILE, dt.date(*zaraz[:3])))


with tempfile.TemporaryDirectory() as tmp:
    cc.OUT = Path(tmp)
    cc.STATE_FILE, cc.FEED_FILE = cc.OUT / "state.json", cc.OUT / "feed.json"

    # 1) усе відповідає
    stany, log, khmara = zapusk(2027, 1, 2, 1)
    assert not log and khmara == "" and all(not stany[k]["zbii"] for k in ("RO", "MD", "LV")), (stany, log)

    # 2) Молдова мовчить: до 3 днів — без попередження, понад 3 — попередження лише про неї
    stany, log, khmara = zapusk(2027, 1, 5, 1, MD=(0, ""))
    assert not log and khmara == "" and stany["MD"]["zbii"] == "мережева помилка", (stany, log, khmara)
    stany, log, khmara = zapusk(2027, 1, 5, 13, MD=(0, ""))
    assert len(log) == 1 and log[0].startswith("MD: УВАГА"), log
    assert khmara.startswith("УВАГА: MD — джерело не відповідає 3 дн.") and "RO" not in khmara, khmara

    # 3) відновилася — попередження зникає, відлік починається заново
    stany, log, khmara = zapusk(2027, 1, 6, 1)
    assert not log and khmara == "" and stany["MD"]["vdalo"].startswith("2027-01-06"), (stany, khmara)

    # 4) інші види збою: HTTP-помилка, перевірка браузера, порожній список, зламаний XML, виняток
    for code, vidp, slovo in (("RO", (503, ""), "HTTP 503"), ("RO", (200, "Just a moment"), "перевірка браузера"),
                              ("LV", (200, "<html></html>"), "порожній список"), ("MD", (200, "<rss>"), "ParseError"),
                              ("MD", (200, "<rss></rss>"), "порожня стрічка"), ("LV", (ValueError("x"), ""), "ValueError")):
        zapusk(2027, 1, 6, 2)
        stany, log, khmara = zapusk(2027, 1, 9, 13, **{code: vidp})
        assert slovo in stany[code]["zbii"] and len(log) == 1 and f"{code} —" in khmara and slovo in khmara, (code, stany, log)

    # 5) збій уже триває під час першого запуску нової версії: відлік — від цього запуску
    cc.STATE_FILE.unlink()
    assert zapusk(2027, 1, 2, 1, MD=(0, ""))[2] == ""
    assert "MD —" in zapusk(2027, 1, 5, 13, MD=(0, ""))[2]

print("test_nas_zbii: OK")
