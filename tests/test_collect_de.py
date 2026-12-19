"""Офлайн-перевірка collect_DE з підміненим _de_pm (без мережі). Автор: В'ячеслав Плескач

Запуск: python3 -I tests/test_collect_de.py
"""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import courts  # noqa: E402

courts.DE_NET_RETRIES = (0,)
calls = []


def make(fake):
    def _pm(yy, n):
        calls.append(n)
        return fake(yy, n)
    return _pm


def ok(n, d, az="1 BvL 1/26"):
    return {"status": 200, "url": f"u{n}", "title": f"PM {n}", "text": "Normenkontrolle", "pm_date": d,
            "kind": "Beschluss", "dec_date": d, "az": [az], "dec_url": ""}


since, until = date(2026, 11, 27), date(2026, 12, 18)


# 1) мережа падає постійно → швидка зупинка з попередженням, без «тихого успіху»
courts.WARNINGS.clear(); calls.clear()
courts._de_pm = make(lambda yy, n: {"status": 0, "url": ""})
out = courts.collect_DE(since, until)
print("1:", len(out), courts.WARNINGS.get("DE"), "викликів", len(calls))
assert out == [] and "недоступний" in courts.WARNINGS["DE"]


# 2) пресрелізи 60..70 існують (60 — старий), 71+ — 404; №65 падає першою спробою мережі, далі ок
state = {}
def fake2(yy, n):
    if n == 65 and not state.get(65):
        state[65] = 1
        return {"status": 0, "url": ""}
    if n <= 60:
        return ok(n, date(2026, 11, 1))
    if n <= 70:
        return ok(n, date(2026, 12, 1), az=f"1 BvL {n}/26")
    return {"status": 404, "url": ""}
courts.WARNINGS.clear(); calls.clear()
courts._de_pm = make(fake2)
out = courts.collect_DE(since, until)
print("2:", len(out), courts.WARNINGS.get("DE"))
assert len(out) == 10 and "DE" not in courts.WARNINGS


# 3) №66 не вдається навіть після повторів → знайдене повертається + попередження
def fake3(yy, n):
    if n == 66:
        return {"status": 503, "url": ""}
    return fake2(yy, n)
courts.WARNINGS.clear(); calls.clear(); state.clear()
courts._de_pm = make(fake3)
out = courts.collect_DE(since, until)
print("3:", len(out), courts.WARNINGS.get("DE"))
assert len(out) == 9 and "bvg26-066" in courts.WARNINGS["DE"]

# 4) рішення ухвалено до початку вікна, пресреліз — у вікні (як bvg26-081/082) → береться
def fake4(yy, n):
    if n <= 60:
        return ok(n, date(2026, 11, 1))
    if n == 61:
        r = ok(n, date(2026, 12, 16), az="1 BvR 948/23"); r["dec_date"] = date(2026, 11, 19); return r
    if n == 62:
        r = ok(n, date(2026, 11, 20), az="2 BvR 1/26"); r["dec_date"] = date(2026, 11, 10); return r
    return {"status": 404, "url": ""}
courts.WARNINGS.clear()
courts._de_pm = make(fake4)
out = courts.collect_DE(since, until)
print("4:", [c["number"] for c in out])
assert [c["number"] for c in out] == ["1 BvR 948/23"]

# 5) обриви вперемішку (3 поспіль) не зупиняють перегляд
def fake5(yy, n):
    if n in (63, 64, 65):
        return {"status": 0, "url": ""}
    return fake2(yy, n)
courts.WARNINGS.clear(); state.clear(); state[65] = 1
courts._de_pm = make(fake5)
out = courts.collect_DE(since, until)
print("5:", len(out), courts.WARNINGS.get("DE"))
assert len(out) == 7 and "bvg26-063" in courts.WARNINGS["DE"]
print("OK")
