"""Офлайн-перевірка самооновлення збирача NAS (без мережі). Автор: В'ячеслав Плескач

Запуск: python3 -I tests/test_nas_onovlennia.py
"""
import datetime as dt
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "nas"), str(ROOT / "scripts")]
import court_collector as cc  # noqa: E402
import courts  # noqa: E402

CHYNNYI = (ROOT / "nas" / "court_collector.py").read_bytes()
NOVYI = CHYNNYI.replace(f'VERSIIA = "{cc.VERSIIA}"'.encode(), b'VERSIIA = "9.9"')
assert NOVYI != CHYNNYI
A, B, C = "a" * 40, "b" * 40, "c" * 40
LOG = []
cc.log = LOG.append


def run(n, sha, **zminy):
    return {"run_number": n, "head_sha": sha, "event": "push", "head_branch": "main", "conclusion": "success",
            "head_repository": {"full_name": cc.REPO}} | zminy


def sproba(runs, faily, api=200):
    """Один виклик onovyty() над тимчасовою копією збирача: (результат, вміст файла, попередня версія, збій)."""
    with tempfile.TemporaryDirectory() as tmp:
        cc.SVII_FAIL = Path(tmp) / "court_collector.py"
        cc.SVII_FAIL.write_bytes(CHYNNYI)
        LOG.clear()

        def fetch(url, binary=False):
            if "api.github.com" in url:
                assert "testy.yml/runs" in url
                return api, json.dumps({"workflow_runs": runs}), url
            sha = url.split(cc.REPO + "/")[1].split("/")[0]
            return (200, faily[sha], url) if sha in faily else (404, b"", url)
        cc.fetch = fetch
        res = cc.onovyty()
        bak = cc.SVII_FAIL.with_name("court_collector.py.bak")
        assert not cc.SVII_FAIL.with_name("court_collector.new.py").exists()
        return res, cc.SVII_FAIL.read_bytes(), bak.read_bytes() if bak.exists() else None, cc.ZBII.get("NAS", "")


# 1) нова версія з успішними тестами: файл замінено, попередній збережено
assert sproba([run(5, A)], {A: NOVYI}) == (True, NOVYI, CHYNNYI, "")
assert "→ 9.9 (коміт aaaaaaa)" in LOG[-1], LOG

# 2) та сама версія: нічого не змінюється, перезапуску немає
assert sproba([run(5, A)], {A: CHYNNYI}) == (False, CHYNNYI, None, "")

# 3) береться найновіший запуск за номером, а не перший у переліку
assert sproba([run(3, B), run(7, A)], {A: NOVYI, B: CHYNNYI})[0] is True

# 4) запуски з чужої копії, не з push, з іншої гілки чи неуспішні не враховуються
chuzhi = [run(9, C, head_repository={"full_name": "khtos/constitutional-courts-digest"}), run(8, C, event="pull_request"),
          run(8, C, event="workflow_dispatch"), run(8, C, head_branch="proba"), run(8, C, conclusion="failure")]
assert sproba(chuzhi + [run(5, A)], {A: CHYNNYI, C: NOVYI}) == (False, CHYNNYI, None, "")
assert sproba(chuzhi, {C: NOVYI}) == (False, CHYNNYI, None, "немає успішних запусків тестів")

# 5) збої: чинний файл лишається, причину записано
for runs, faily, api, slovo in (([], {}, 0, "GitHub API: мережева помилка"), ([], {}, 403, "GitHub API: HTTP 403"),
                                ([run(5, A)], {}, 200, "файл не завантажено"),
                                ([run(5, "../../x")], {}, 200, "неочікуваний номер"),
                                ([{"x": 1}], {}, 200, "KeyError"),
                                ([run(5, A)], {A: b"import nemaie_takoho\n"}, 200, "не пройшла самоперевірку"),
                                ([run(5, A)], {A: NOVYI[:len(NOVYI) // 2]}, 200, "не пройшла самоперевірку"),
                                ([run(5, A)], {A: b""}, 200, "не пройшла самоперевірку")):
    res, fail, bak, zbii = sproba(runs, faily, api)
    assert res is False and fail == CHYNNYI and bak is None and slovo in zbii, (slovo, zbii)

# 6) файл не можна підмінити (окреме монтування) — вміст записується на місці
spravzhnii = cc.os.replace
cc.os.replace = lambda a, b: (_ for _ in ()).throw(OSError("busy"))
assert sproba([run(5, A)], {A: NOVYI}) == (True, NOVYI, CHYNNYI, "")
cc.os.replace = spravzhnii

# 7) самоперевірка справжнього файла
r = subprocess.run([sys.executable, "-I", str(ROOT / "nas" / "court_collector.py"), "--perevirka"], capture_output=True, text=True)
assert r.returncode == 0 and r.stdout.strip() == f"OK {cc.VERSIIA}", r

# 8) цикл: після оновлення — перезапуск з тими самими ключами, без збору; --bez-onovlennia — без звернення до GitHub
class Stop(BaseException):
    pass


def tsykl(*kliuchi, onovleno):
    podii = []

    def stop(*a):
        podii.append(("exec", a[1][1:]) if a else "zbir")
        raise Stop
    with tempfile.TemporaryDirectory() as tmp:
        cc.OUT = Path(tmp) / "out"
        cc.onovyty = lambda: podii.append("onovyty") or onovleno
        cc.os.execv, cc.run_once, sys.argv = stop, stop, ["court_collector.py", *kliuchi]
        try:
            cc.main()
        except Stop:
            pass
    return podii


execv = cc.os.execv
assert tsykl("--loop", "12", onovleno=True) == ["onovyty", ("exec", [str(cc.SVII_FAIL), "--loop", "12"])]
assert tsykl("--loop", "12", onovleno=False) == ["onovyty", "zbir"]
assert tsykl("--loop", "12", "--bez-onovlennia", onovleno=True) == ["zbir"]
assert tsykl(onovleno=True) == ["zbir"]
cc.os.execv = execv

# 9) дайджест попереджає, якщо оновлення не працює понад 3 дні
with tempfile.TemporaryDirectory() as tmp:
    stany = [{"id": f"{k}:stan", "court": k, "zbii": "", "vdalo": "2027-01-01T00:00:00+00:00",
              "nova": "2027-01-09T00:00:00+00:00", "fetched_at": "2027-01-09T00:00:00+00:00"} for k in ("RO", "MD", "LV", "SI")]
    for vdalo, ochik in (("2027-01-07", ""), ("2027-01-04", "не оновлюється 5 дн. (GitHub API: HTTP 403)")):
        nas = stany[0] | {"id": "NAS:stan", "court": "NAS", "zbii": "GitHub API: HTTP 403", "versiia": "0.10",
                          "vdalo": vdalo + "T00:00:00+00:00"}
        p = Path(tmp) / "feed.json"
        p.write_text(json.dumps(stany + [nas]), encoding="utf-8")
        uv = courts.nas_uvaha(p, dt.date(2027, 1, 9))
        assert (ochik in uv) if ochik else uv == "", uv

print("test_nas_onovlennia: OK")
