#!/usr/bin/env python3
"""Зв'язок карток дайджесту з précis бази CODICES Венеційської комісії: посилання й рубрики тезауруса українською.

Автор: В'ячеслав Плескач. Версія 1.0 (27.12.2026; реєстр пропозицій СДІ, № 44).

Картка пов'язується з précis лише за трьома ознаками разом: держава, дата рішення, номер. Збіг держави й дати без збігу
номера — тільки в переліку «перевірити», на сторінку не потрапляє. Нових карток скрипт не створює. З CODICES береться
код précis, адреса його сторінки й коди рубрик; назви рубрик — українські, з довідника codices-indeks. Тексти précis
(headnote, summary) не копіюються: умови Ради Європи.

  python3 -I scripts/codices_zviazky.py --codices <клон codices-indeks> [--baza <codices.sqlite>]
      оновлює індекс (codices.py indeks), записує data/codices.json: {id картки: [{"kod", "url", "rub": [[код, назва], …]}]}
Потім obrobka.py sajt додає ці дані до docs/dani.json (поле codices). Коди: 0 — гаразд; 1 — індекс недоступний, файл не змінено.
"""
import argparse, json, pathlib, re, sqlite3, subprocess, sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
RISHENNIA, VYKHID = ROOT / "data" / "rishennia.jsonl", ROOT / "data" / "codices.json"
# код суду дайджесту → код юрисдикції CODICES (початок коду précis; у базі трапляється «BiH»)
JUR = {"AT": "AUT", "AZ": "AZE", "BA": "BIH", "BG": "BUL", "AM": "ARM", "EE": "EST", "IL": "ISR", "IT": "ITA", "CA": "CAN",
       "LV": "LAT", "LT": "LTU", "LI": "LIE", "MD": "MDA", "DE": "GER", "NO": "NOR", "ZA": "RSA", "PT": "POR", "RO": "ROM",
       "SI": "SLO", "FR": "FRA", "HR": "CRO", "CZ": "CZE"}


def chysla(s, rik):
    """Числа номера без року рішення: «Sentenza 228/2026» → [228]; «Pl. ÚS 15/25» (рік рішення — 2026) → [15, 25]."""
    c = [int(x) for x in re.findall(r"\d+", s or "")]
    bez = [x for x in c if x != rik]
    return bez or c


def ti_sami(kartka, precis, data, sud=""):
    """Чи той самий номер: усі числа номера précis (без року рішення) є серед чисел номера картки, рік — двома чи
    чотирма цифрами. Єдине число précis має бути першим у номері картки («Решение №21 по к.д. №17/2026» — це № 21, а не 17);
    для ПАР — будь-яким, бо номер справи стоїть у дужках. Без числа в номері (Азербайджан) — ні. Дату й державу
    перевірено раніше."""
    rik = int(data[:4])
    skor = lambda c: [x - 2000 if 2000 <= x < 2100 else x for x in c]
    p, k = skor(chysla(precis, rik)), skor(chysla(kartka, rik))
    if not p or not k:
        return False
    if len(p) == 1 and sud != "ZA":
        return p[0] == k[0]
    return all(x in k for x in p)


def zviazky(rish, baza):
    """→ ({id картки: [précis…]}, [перелік «держава й дата збіглися, номер — ні»])."""
    c = sqlite3.connect(f"file:{baza}?mode=ro", uri=True)
    try:
        za_dniamy = {}
        for pid, kod, data, nomer, url in c.execute("SELECT id, kod, data, nomer, url FROM precis"):
            za_dniamy.setdefault((kod[:3].upper(), (data or "")[:10]), []).append((pid, kod, nomer, url))
        out, sumnivni = {}, []
        for r in rish:
            for pid, kod, nomer, url in sorted(za_dniamy.get((JUR.get(r["court"], "?"), r.get("date") or "-"), []), key=lambda x: x[1]):
                if not ti_sami(r.get("number"), nomer, r["date"], r["court"]):
                    sumnivni.append(f"{r['id']} ({r.get('number')}) — {kod} (№ {(nomer or '').strip() or 'не зазначено'})")
                    continue
                rub = c.execute("SELECT t.kod, z.nazva_ukr FROM tezaurus_precis t JOIN tezaurus z ON z.kod = t.kod WHERE t.precis_id = ?", (pid,)).fetchall()
                rub.sort(key=lambda x: [int(q) if q.isdigit() else 999 for q in x[0].split(".")])
                out.setdefault(r["id"], []).append({"kod": kod, "url": url, "rub": [[k, n] for k, n in rub if n]})
    finally:
        c.close()
    return out, sumnivni


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--codices", required=True, help="клон viacheslavpleskach-cpu/codices-indeks")
    ap.add_argument("--baza", default=str(pathlib.Path.home() / ".cache" / "codices" / "codices.sqlite"))
    a = ap.parse_args()
    p = subprocess.run([sys.executable, "-I", str(pathlib.Path(a.codices) / "codices.py"), "indeks"], capture_output=True, text=True)
    print((p.stdout.strip().splitlines() or [""])[0][:200])
    if p.returncode or not pathlib.Path(a.baza).exists():
        print("Індекс CODICES недоступний — data/codices.json не змінено:", (p.stderr or p.stdout).strip()[-300:])
        sys.exit(1)
    rish = [json.loads(l) for l in RISHENNIA.read_text(encoding="utf-8").splitlines() if l.strip()]
    z, s = zviazky(rish, a.baza)
    VYKHID.write_text(json.dumps(z, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"карток {len(rish)}; пов'язано з précis CODICES: {len(z)} ({', '.join(sorted(z)) or '—'}); держава й дата збіглися, номер — ні: {len(s)}")
    for x in s:
        print("  перевірити:", x)


if __name__ == "__main__":
    main()
