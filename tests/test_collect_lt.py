"""Офлайн-перевірка collect_LT з підміненим fetch (без мережі). Автор: В'ячеслав Плескач

Запуск: python3 -I tests/test_collect_lt.py
"""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import courts  # noqa: E402

SIGN = "<p><em>Konstitucinio Teismo informacija</em></p>"
ACT = '<a href="https://lrkt.lt/lt/teismo-aktai/paieska/135/%s/content">nutarimu</a>'


def item(title, day, body, link="https://www.teise.pro/index.php/x/y/"):
    return (f"<item><title>{title}</title><link>{link}</link><pubDate>{day} 12:00:00 +0000</pubDate>"
            f"<description><![CDATA[anons]]></description><content:encoded><![CDATA[{body}]]></content:encoded></item>")


def rss(*items):
    return '<?xml version="1.0"?><rss version="2.0"><channel>' + "".join(items) + "</channel></rss>"


RULING = item("KT: nuostata prieštarauja Konstitucijai", "Tue, 22 Dec 2026",
              f"<p>Konstitucinis Teismas šios dienos {ACT % 'ta3327'} pripažino, kad punktas prieštarauja Konstitucijai.</p>" + SIGN)
UPHELD = item("KT: atleistas nepažeidžiant Konstitucijos", "Thu, 29 Oct 2026",
              f"<p>Šios dienos {ACT % 'ta3303'} neprieštaraujančiais Konstitucijai pripažino</p>" + SIGN)
NOLINK = item("KT: sąlyga pagrįsta", "Wed, 17 Jun 2026", "<p>Nutarime pripažinta, kad neprieštarauja Konstitucijai</p>" + SIGN,
              link="https://www.teise.pro/index.php/2026/06/17/kt-salyga/")
CLOSED = item("Nutraukta byla pagal prašymus", "Tue, 15 Dec 2026", "<p>Nutarime prieštarauja</p>" + SIGN)
REPORT = item("Paskelbtas metinis pranešimas", "Mon, 14 Dec 2026", "<p>Teismo veikla</p>" + SIGN)
COMMENT = item("V. A. Komentaras", "Mon, 21 Dec 2026", f"<p>{ACT % 'ta3262'} prieštarauja Konstitucijai</p>")
OLD = item("KT: senas", "Mon, 05 Jan 2026", f"<p>{ACT % 'ta3000'} nutarime prieštarauja</p>" + SIGN)


def news(title, day, n):
    return item(title, day, "", link=f"https://www.lrt.lt/naujienos/lietuvoje/2/{n}/tekstas")


def run(teise, lrt=(200, rss())):
    courts.WARNINGS.clear()
    calls = []

    def fake(url, pause=1.5, **kw):
        if "lrt.lt" in url:
            return lrt
        page = int(url.rsplit("paged=", 1)[1]) if "paged=" in url else 1
        calls.append(page)
        assert pause >= 10, "teise.pro: Crawl-delay 10"
        return teise[page - 1] if page <= len(teise) else (404, "")
    courts.fetch = fake
    out = courts.collect_LT(date(2026, 6, 1), date(2026, 12, 26))
    return {c["number"]: c for c in out}, courts.WARNINGS.get("LT"), calls


# 1) рішення з посиланням і без нього — merits; коментар без підпису суду не береться; решта — excluded; зупинка на старій даті
got, warn, calls = run([(200, rss(RULING, COMMENT, CLOSED, REPORT)), (200, rss(UPHELD, NOLINK, OLD)), (200, rss(OLD))])
assert warn is None and calls == [1, 2], (warn, calls)
assert {k for k, c in got.items() if c["prefilter"] == "merits"} == {"ta3327", "ta3303", "teise.pro kt-salyga"}, got.keys()
assert got["ta3327"]["doc_url"].endswith("/ta3327/content") and "teise.pro" in got["ta3327"]["url"]
assert got["ta3327"]["date"] == "2026-12-22" and "ta3262" not in got and "ta3000" not in got
assert sum(c["prefilter"] == "excluded" for c in got.values()) >= 1

# 2) LRT: новина про вже знайдене рішення не дублюється, про невідоме — береться (зокрема «nepažeidžiant»)
lrt = rss(news("KT: Vyriausybė viršijo įgaliojimus", "Tue, 22 Dec 2026", 3152339),
          news("Seimo kancleris atleistas nepažeidžiant Konstitucijos", "Thu, 12 Nov 2026", 3097327),
          news("Opozicija kreipsis į Teismą", "Wed, 18 Nov 2026", 3000001))
got, warn, _ = run([(200, rss(RULING, OLD))], (200, lrt))
assert {k for k in got if k.startswith("LRT")} == {"LRT 3097327"}, got.keys()

# 3) teise.pro недоступний — лишається LRT і попередження, а не «тихий успіх»
got, warn, _ = run([(503, "")], (200, lrt))
assert "HTTP 503" in warn and "LRT 3152339" in got, (warn, got.keys())

# 4) збій на другій сторінці — знайдене зберігається разом із попередженням
got, warn, _ = run([(200, rss(RULING)), (0, "")])
assert "ta3327" in got and "сторінка 2" in warn

# 5) стрічка скінчилася раніше за початок періоду — це не збій
got, warn, _ = run([(200, rss(RULING))])
assert "ta3327" in got and warn is None

# 6) LRT недоступний — рішення є, збій названо
got, warn, _ = run([(200, rss(RULING, OLD))], (500, ""))
assert "ta3327" in got and "LRT" in warn

print("collect_LT: усі 6 сценаріїв — OK")
