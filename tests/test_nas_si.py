"""Офлайн-перевірка збирача NAS для Словенії (PISRS): перехід року, застій. Автор: В'ячеслав Плескач

Запуск: python3 -I tests/test_nas_si.py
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

sys.modules.setdefault("pypdf", types.ModuleType("pypdf"))
LOG = []
cc.log = LOG.append
cc.time = types.SimpleNamespace(sleep=lambda s: None)
ODLOCBA = "URADNI LIST Z DNE 15. 1. 2027\nOdločba U-I-1/27\nna seji 7. januarja 2027"
TEKSTY = {(2027, 5): ODLOCBA}
ZARAZ = [None]


class Chas(dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return ZARAZ[0].replace(tzinfo=tz)


cc.datetime = Chas
cc._si_text = lambda raw: raw[4:].decode()


def zapusk(zaraz, ostanni, seen, nemaie=500):
    """Один запуск src_si: ostanni — {рік: останній виданий номер}; повертає (запити, записи)."""
    ZARAZ[0], zapyty = Chas(*zaraz), []

    def fetch(url, binary=False):
        rik, n = int(url[-12:-8]), int(url[-8:-4])
        zapyty.append((rik, n))
        if 1 <= n <= ostanni.get(rik, 0):
            return 200, b"%PDF" + TEKSTY.get((rik, n), "").encode(), url
        return nemaie, b"", url
    cc.fetch = fetch
    recs = cc.src_si(seen)
    seen |= {r["id"] for r in recs}
    return zapyty, recs


# 1) перехід року: у січні дочитується 2026 рік, 2027 починається з № 1 і не має пропусків
for nemaie in (500, 404):
    seen = {f"SI:2026:{i}" for i in range(760, 2747)}
    zap, _ = zapusk((2027, 1, 2), {2026: 2750}, seen, nemaie)
    assert zap[0] == (2026, 2747) and (2027, 1) in zap and (2027, 760) not in zap, zap
    assert {f"SI:2026:{i}" for i in range(2747, 2751)} <= seen
    _, recs = zapusk((2027, 1, 20), {2026: 2750, 2027: 90}, seen, nemaie)
    assert [r["id"] for r in recs if r["kind"] != "службовий"] == ["SI:U-I-1/27"], recs
    zap, _ = zapusk((2027, 2, 1), {2026: 2750, 2027: 120}, seen, nemaie)
    assert {r for r, _ in zap} == {2027} and zap[0] == (2027, 91), zap[:3]
    assert {int(x.split(":")[2]) for x in seen if x.startswith("SI:2027:")} == set(range(1, 121))

# 2) порожній стан: 2026 рік — з № 760, 2027 — з № 1, попередній рік не чіпається
assert zapusk((2026, 11, 29), {2026: 765}, set())[0][0] == (2026, 760)
assert zapusk((2027, 1, 5), {}, set())[0] == [(2027, 1)]

# 3) повний запуск: запис SI:stan у feed.json один, попередження — лише після 10 днів без публікацій
with tempfile.TemporaryDirectory() as tmp:
    cc.OUT = Path(tmp)
    cc.STATE_FILE, cc.FEED_FILE = cc.OUT / "state.json", cc.OUT / "feed.json"
    cc.SOURCES = [(k, lambda seen: []) for k in ("RO", "MD", "LV")] + [("SI", cc.src_si)]
    cc.STATE_FILE.write_text(json.dumps({"_schema": cc.SCHEMA, "SI": ["SI:2026:2746"]}), encoding="utf-8")

    def povnyi(zaraz, ostanni):
        LOG.clear()
        zapusk(zaraz, ostanni, set())          # підставляє час і відповіді сервера
        LOG.clear()
        cc.run_once()
        feed = json.loads(cc.FEED_FILE.read_text(encoding="utf-8"))
        stan = [r for r in feed if r["id"] == "SI:stan"]
        assert len(stan) == 1, stan
        return stan[0], any("УВАГА" in x for x in LOG), courts.nas_uvaha(cc.FEED_FILE, dt.date(*zaraz[:3]))

    stan, uvaha, khmara = povnyi((2027, 1, 4), {2026: 2750, 2027: 6})
    assert stan["nomer"] == "6/2027" and stan["nova"].startswith("2027-01-04") and not uvaha and khmara == "", stan
    stan, uvaha, khmara = povnyi((2027, 1, 14), {2026: 2750, 2027: 6})
    assert stan["nova"].startswith("2027-01-04") and not uvaha and khmara == "", (stan, khmara)
    stan, uvaha, khmara = povnyi((2027, 1, 15), {2026: 2750, 2027: 6})
    assert uvaha and "11 дн." in khmara and "6/2027" in khmara, (LOG, khmara)
    stan, uvaha, khmara = povnyi((2027, 1, 16), {2026: 2750, 2027: 7})
    assert stan["nomer"] == "7/2027" and not uvaha and khmara == "", (stan, khmara)

    # службовий запис не стає кандидатом, рішення — стає
    kand = courts.from_nas(cc.FEED_FILE, dt.date(2026, 6, 1), dt.date(2027, 1, 16))
    assert [(c["id"], c["date"]) for c in kand] == [("SI:U-I-1/27", "2027-01-07")], kand

    # 4) стрічка збирача, старішого за 0.10, і нечитана стрічка
    cc.FEED_FILE.write_text("[]", encoding="utf-8")
    assert "старіший за 0.10" in courts.nas_uvaha(cc.FEED_FILE, dt.date(2027, 1, 16))
    assert "не прочитано" in courts.nas_uvaha(cc.OUT / "nemaie.json", dt.date(2027, 1, 16))

print("test_nas_si: OK")
