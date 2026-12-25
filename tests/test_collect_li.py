"""Офлайн-перевірка збирача LI і приймання PDF (без мережі). Автор: В'ячеслав Плескач

Запуск: python3 -I tests/test_collect_li.py
"""
import json
import sys
import tempfile
from argparse import Namespace
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import collect  # noqa: E402
import courts  # noqa: E402
import obrobka  # noqa: E402
from common import robots_zaborona  # noqa: E402

Z = "https://gerichtsentscheide.li/default.aspx?z="


def row(nr, kw, z):
    return (f'<tr>\n<td>-</td>\n<td style="width: 2px;">StGH</td>\n<td style="width: 2px;"><a href="{Z}{z}" '
            f'target="_blank">{nr}</a></td>\n<td>{kw}</td>\n</tr>\n')


PAGE = "<table><tbody>" + row("2026/061", "Gestaltungsplan; nachtr&auml;gliche &Auml;nderung", "a_1") + \
       row("2026/051", "Retrozessionen; Zinsen", "b_2") + row("2024/010", "Altes", "c_3") + "</tbody></table>"
since, until = date(2026, 12, 1), date(2026, 12, 25)

T409 = ("Kundmachung vom 17. November 2026 der Teilaufhebung von Art. 47 Abs. 5 des Gesetzes durch das Urteil des Fürstlich "
        "Liechtensteinischen Staatsgerichtshofes vom 1. September 2026 (StGH 2026/17)")
T350 = T409.replace("2026/17", "2025/9 und StGH 2025/10")


def lg(lid, title):
    return f'<tr><td>1</td><td><a href="/chrono/{lid}000?search_text=x">{title}</a></td></tr>\n'


LGBL = "<table>" + lg("2025019", "Gesetz über die Abänderung des Gesetzes über den Staatsgerichtshof") + lg("2026410", T409) + \
       lg("2026409", T409) + lg("2026350", T350) + lg("2018176", T409) + "</table>"
ISSUED = {"2026410": "10. Dezember 2026", "2026409": "10. Dezember 2026", "2026350": "20. November 2026"}


def doc_ok(lid):
    return 200, (f"<html><body>ausgegeben am {ISSUED[lid]} Die Wortfolge in Art. 47 Abs. 5 wird als verfassungswidrig "
                 "aufgehoben.</body></html>")


COD = "https://codices.coe.int/api"
GER = ("<p>hat in der Sitzung vom 1. September 2026</p><p>zu Recht erkannt:</p><p>1. Aufgehoben.</p>\n<p>SACHVERHALT</p>"
       "<p>1. Lang.</p>")


def search(*titles):
    return 200, json.dumps({"searchResult": [{"id": f"id{i}", "type": "PRECIS", "title": t} for i, t in enumerate(titles)]})


def site(urteile=(200, PAGE), lgbl=(200, LGBL), doc=None, cod=(200, '{"searchResult": []}')):
    def f(url, **k):
        if "stgh.li" in url:
            return urteile
        if url.startswith(COD):
            return (cod if url.endswith("/search") else (200, GER) if "/staticFiles/" in url else
                    (200, '{"path": "GER/LIE/Abc-1.html"}'))
        return (doc or doc_ok(url[-10:-3])) if "/chrono/html/" in url else lgbl
    return f


# 1) stgh.li: ключові слова — лише свого рядка, старі роки не беруться; вісник: період за датою випуску, дубль — один кандидат
courts.fetch = site()
got = courts.collect_LI(since, until)
print("1:", [(c["number"], c["title_orig"][:45]) for c in got])
assert [(c["number"], c["title_orig"]) for c in got[:2]] == [
    ("StGH 2026/061", "Gestaltungsplan; nachträgliche Änderung"), ("StGH 2026/051", "Retrozessionen; Zinsen")]
assert got[0]["url"] == Z + "a_1" and len(got) == 3 and "LI" not in courts.WARNINGS
v = got[2]
assert (v["id"], v["date"], v["published"], v["prefilter"]) == ("LI:StGH 2026/017", "2026-09-01", "2026-12-10", "merits")
assert v["text_inline"].count("LGBl. 2026 Nr.") == 2 and v["doc_url"].endswith("/chrono/html/2026409000")
two = courts.collect_LI(date(2026, 11, 20), until)[2]
assert (two["id"], two["number"]) == ("LI:StGH 2025/009", "StGH 2025/009, 2025/010")

# 2) збій одного джерела — «ЧАСТКОВО» зі знайденим в іншому; збій обох — помилка; непрочитане повідомлення — попередження
courts.fetch = site(urteile=(503, ""))
assert len(courts.collect_LI(since, until)) == 1 and "stgh.li HTTP 503" in courts.WARNINGS["LI"]
courts.fetch = site(lgbl=(200, "<p>neu</p>"))
assert len(courts.collect_LI(since, until)) == 2 and "розмітка" in courts.WARNINGS["LI"]
courts.fetch = site(urteile=(200, "<p>neu</p>"), lgbl=(500, ""), cod=(503, ""))
try:
    courts.collect_LI(since, until)
    raise AssertionError("очікувалася помилка")
except RuntimeError as e:
    print("2:", e)
courts.fetch = site(doc=(500, ""))
assert len(courts.collect_LI(since, until)) == 2 and "не прочитано" in courts.WARNINGS["LI"]

# 2а) відхилене за ключовими словами рішення повертається на розгляд, коли про скасування повідомив вісник; один раз
old = dict(got[0], id=v["id"], status="rejected", reject_reason="за ключовими словами")
assert collect.update_existing(old, v) and old["status"] == "new" and old["prefilter"] == "merits"
assert old["reject_reason_before"] and old["title_orig"] == v["title_orig"]
old["status"] = "rejected"
assert not collect.update_existing(old, v) and old["status"] == "rejected"

# 2б) CODICES: повний текст доповнює вісник; рішення до початку дайджесту не береться; кандидат відкривається один раз
courts.fetch = site(cod=search("LIE-2026-3-001 01.09.2026 StGH 2026/017 ", "LIE-2026-1-001 31.03.2026 StGH 2025/134 "))
got2 = courts.collect_LI(since, until)
full = {c["id"]: c for c in got2}
assert "LI:StGH 2025/134" not in full and len(got2) == 3 and "LI" not in courts.WARNINGS
f17 = full["LI:StGH 2026/017"]
assert f17["doc_url"] == COD + "/staticFiles/ger/lie/abc-1.html" and f17["visnyk"] and f17["prefilter"] == "merits"
assert "LGBl. 2026 Nr. 409" in f17["text_inline"] and f17["text_inline"].endswith("Spruch: 1. Aufgehoben.")
karta = dict(v, status="done")
assert collect.update_existing(karta, f17) and karta["status"] == "new" and "доповнити" in karta["reason"]
assert karta["text_inline"].count("LGBl. 2026 Nr. 409") == 1 and karta["text_inline"].endswith("Spruch: 1. Aufgehoben.")
karta["status"] = "done"
assert not collect.update_existing(karta, f17) and karta["status"] == "done"
pdf = dict(got[0], id=v["id"], status="rejected", text_pdf="x", visnyk=True)
assert not collect.update_existing(pdf, f17) and pdf["status"] == "rejected"
courts.fetch = site(cod=search("LIE-2026-3-002 01.09.2026 StGH 2026/099 "))
only = [c for c in courts.collect_LI(since, until) if c["number"] == "StGH 2026/099"]
assert only and only[0]["lyshe_dopovnyty"] and not any(c.get("lyshe_dopovnyty") for c in got2)
with tempfile.TemporaryDirectory() as td:      # нового кандидата з самого CODICES collect.py не створює
    collect.KANDYDATY, collect.log_cost = Path(td) / "k.jsonl", lambda *a, **k: None
    sys.argv = ["collect.py", "--since", "2026-12-01", "--until", "2026-12-25", "--courts", "LI", "--run", "t"]
    collect.main()
    ids = {c["id"] for c in collect.read_jsonl(collect.KANDYDATY)}
    assert "LI:StGH 2026/017" in ids and "LI:StGH 2026/099" not in ids
courts.fetch = site(cod=(503, ""))
assert len(courts.collect_LI(since, until)) == 3 and "codices" in courts.WARNINGS["LI"]

# 3) з gerichtsentscheide.li нічого не завантажується
assert robots_zaborona(Z + "x") and robots_zaborona("https://www.gerichtsentscheidungen.li/")
assert not robots_zaborona("https://www.stgh.li/urteile") and not robots_zaborona("")


def no_net(*a, **k):
    raise AssertionError("мережевий запит")


obrobka.fetch = no_net
print("3:", obrobka.get_text(got[0]))
assert obrobka.get_text(got[0])[0] == ""

# 4) приймання PDF у тимчасовій базі
TEXT = ("Der Staatsgerichtshof als Verfassungsgerichtshof hat in seiner\nnicht-öffentlichen Sitzung vom 1. September 2026, an "
        "welcher teilnahmen: X\nzu Recht erkannt:\n1. Die Wortfolge in Art. 1 wird als verfassungswidrig aufgehoben.\n"
        "2. Kosten.\nSACHVERHALT\n1. Vgl. StGH 2019/029.\n" + "Erwägung. " * 200)
with tempfile.TemporaryDirectory() as td:
    td = Path(td)
    obrobka.KANDYDATY, obrobka.TEKSTY = td / "k.jsonl", td / "teksty"
    obrobka.log_cost = lambda *a, **k: None
    c61 = dict(got[0], status="rejected", reject_reason="за ключовими словами")
    done = dict(got[1], status="done")
    obrobka.save({c["id"]: c for c in (c61, done)})
    texts = {"StGH 2026_061.pdf": TEXT, "2026-051.pdf": TEXT, "ohne.pdf": TEXT, "scan 2026_070.pdf": "",
             "2026_071.pdf": "StGH 2026/072\n" + TEXT, "kopf.pdf": "StGH 2026/073\n" + TEXT}
    (td / "pdf").mkdir()
    for n in texts:
        (td / "pdf" / n).write_bytes(b"%PDF-" + n.encode())
    obrobka.pdf_to_text = lambda raw: texts[raw[5:].decode()]
    obrobka.cmd_pdf(Namespace(file=str(td / "pdf")))
    b = obrobka.load()
    assert set(b) == {"LI:StGH 2026/061", "LI:StGH 2026/051", "LI:StGH 2026/073"}   # інші — пропущено
    x = b["LI:StGH 2026/061"]
    assert (x["status"], x["date"]) == ("new", "2026-09-01") and "reject_reason" not in x
    assert "verfassungswidrig" in x["reason"] and "Spruch: 1. Die Wortfolge" in x["text_inline"]
    assert "Sachverhalt" not in x["text_inline"] and "2019/029" not in x["text_inline"]
    assert b["LI:StGH 2026/051"]["status"] == "done"
    # текст із PDF доходить до пакета без мережі
    obrobka.cmd_teksty(Namespace(run="t", courts=[], ids=set()))
    ex = obrobka.excerpt(obrobka.load()["LI:StGH 2026/061"])
    assert "Stichworte: Gestaltungsplan" in ex and "Erwägung" in ex
print("OK")
