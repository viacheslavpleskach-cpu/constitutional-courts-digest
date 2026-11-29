#!/usr/bin/env python3
"""
Збір кандидатів з усіх судів за період → data/kandydaty.jsonl
Автор: В'ячеслав Плескач

  python3 -I scripts/collect.py --since 2026-06-01 --until 2026-11-28 [--courts AT,IT] [--nas шлях/feed.json] --run RUN_ID

Кандидат, що вже є в базі, не перезаписується (статус обробки зберігається); оновлюються лише
службові поля, якщо збирач повернув новіші дані. Підсумок — у консолі та у data/vytraty.csv (етап «zbir»).
"""
import argparse
import sys
import time
import traceback
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA, log_cost, now_iso, read_jsonl, write_jsonl  # noqa: E402
import courts  # noqa: E402

KANDYDATY = DATA / "kandydaty.jsonl"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", required=True)
    ap.add_argument("--until", default=date.today().isoformat())
    ap.add_argument("--courts", default="")
    ap.add_argument("--nas", default="", help="шлях до feed.json зі збирача NAS (RO, MD, LV)")
    ap.add_argument("--run", default=now_iso()[:16].replace(":", ""))
    a = ap.parse_args()
    since, until = date.fromisoformat(a.since), date.fromisoformat(a.until)
    wanted = [c.strip().upper() for c in a.courts.split(",") if c.strip()] or list(courts.COLLECTORS)

    base = {c["id"]: c for c in read_jsonl(KANDYDATY)}
    report = []
    for code in wanted:
        if code not in courts.COLLECTORS:
            continue
        t0 = time.time()
        try:
            got = courts.COLLECTORS[code](since, until)
            err = ""
        except Exception as e:  # один суд не зупиняє інші
            got, err = [], f"{type(e).__name__}: {e}"
            traceback.print_exc(limit=2)
        added = 0
        for c in got:
            c["collected_at"] = now_iso()
            if c["id"] in base:
                old = base[c["id"]]
                for k in ("doc_url", "url", "text_inline", "title_orig"):
                    if c.get(k) and not old.get(k):
                        old[k] = c[k]
                continue
            c["status"] = "new" if c["prefilter"] != "excluded" else "excluded"
            base[c["id"]] = c
            added += 1
        by = {p: sum(1 for c in got if c["prefilter"] == p) for p in ("merits", "check", "excluded")}
        report.append((code, len(got), added, by, round(time.time() - t0), err))
        log_cost(a.run, "zbir", code, "", symvoly=sum(len(c.get("text_inline") or "") for c in got),
                 prymitka=f"знайдено {len(got)}, нових {added}, merits {by['merits']}, check {by['check']}, "
                          f"excluded {by['excluded']}{', ПОМИЛКА ' + err if err else ''}")

    refiltered = 0
    for c in base.values():
        if c.get("status") == "new":
            why = courts.refilter(c)
            if why:
                c["status"], c["prefilter"], c["reason"] = "excluded", "excluded", why
                refiltered += 1
    if refiltered:
        print(f"Виключено за правилами обсягу (refilter): {refiltered}")

    if a.nas and Path(a.nas).exists():
        got = courts.from_nas(a.nas, since, until)
        added = 0
        for c in got:
            if c["id"] not in base:
                c["collected_at"], c["status"] = now_iso(), "new"
                base[c["id"]] = c
                added += 1
        report.append(("NAS", len(got), added, {"merits": 0, "check": len(got), "excluded": 0}, 0, ""))
        log_cost(a.run, "zbir", "NAS", "", symvoly=sum(len(c.get("text_inline") or "") for c in got),
                 prymitka=f"знайдено {len(got)}, нових {added}")

    write_jsonl(KANDYDATY, sorted(base.values(), key=lambda c: (c["court"], c.get("date") or "", c["id"])))
    print(f"\nПеріод {since} — {until}")
    print(f"{'суд':<5}{'знайдено':>9}{'нових':>7}{'по суті':>9}{'перев.':>8}{'відсіяно':>10}{'сек':>6}  помилка")
    for code, n, added, by, sec, err in report:
        print(f"{code:<5}{n:>9}{added:>7}{by['merits']:>9}{by['check']:>8}{by['excluded']:>10}{sec:>6}  {err}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
