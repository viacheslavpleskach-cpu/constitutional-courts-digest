"""Офлайн-перевірка збирача LI і приймання PDF (без мережі). Автор: В'ячеслав Плескач

Запуск: python3 -I tests/test_collect_li.py
"""
import sys
import tempfile
from argparse import Namespace
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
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

# 1) ключові слова — лише свого рядка; старі роки не беруться
courts.fetch = lambda url, **k: (200, PAGE)
got = courts.collect_LI(since, until)
print("1:", [(c["number"], c["title_orig"]) for c in got])
assert [(c["number"], c["title_orig"]) for c in got] == [
    ("StGH 2026/061", "Gestaltungsplan; nachträgliche Änderung"), ("StGH 2026/051", "Retrozessionen; Zinsen")]
assert got[0]["url"] == Z + "a_1"

# 2) збій сайту чи нова розмітка — помилка, а не «0 рішень»
for resp in ((503, ""), (200, "<p>neu</p>")):
    courts.fetch = lambda url, resp=resp, **k: resp
    try:
        courts.collect_LI(since, until)
        raise AssertionError("очікувалася помилка")
    except RuntimeError as e:
        print("2:", e)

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
