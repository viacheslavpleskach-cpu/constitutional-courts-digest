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
from common import DATA, log_cost, now_iso, read_jsonl, safe_name, write_jsonl  # noqa: E402
ROOT = DATA.parent
import courts  # noqa: E402

KANDYDATY = DATA / "kandydaty.jsonl"


def update_existing(old: dict, c: dict) -> bool:
    """Доповнити наявного кандидата. Якщо з'явився кращий текст чи посилання на текст, а кандидат був
    відкладений (postponed), — зняти позначку й видалити кеш тексту, щоб obrobka.py teksty завантажив його знову."""
    better = False
    if c.get("visnyk") and not old.get("visnyk") and old.get("status") in ("new", "rejected"):
        # LI: про рішення, відоме лише за ключовими словами, вийшло повідомлення у віснику — норму скасовано
        for k in ("date", "title_orig", "url", "doc_url", "prefilter", "reason", "text_inline", "source", "published", "visnyk"):
            old[k] = c[k]
        for k in ("postponed", "reject_reason"):
            if old.get(k):
                old[k + "_before"] = old.pop(k)
        old["status"], old["text_updated"] = "new", now_iso()
        (ROOT / "cache" / "teksty" / (safe_name(old["id"]) + ".txt")).unlink(missing_ok=True)
        return True
    if c.get("codices") and not old.get("codices") and not old.get("text_pdf"):
        # LI: у CODICES з'явився повний текст — повернути на розгляд; наявну картку доповнити мотивами
        spruch = c["text_inline"][c["text_inline"].rfind("Spruch: "):]
        old["text_inline"] = ((old.get("text_inline") or "") + "\n" + spruch).strip()
        old["doc_url"], old["codices"], old["date"] = c["doc_url"], c["codices"], old.get("date") or c["date"]
        old["reason"] = c["reason"]
        if old.get("status") == "done":
            old["reason"] = "картка за вісником уже в дайджесті: доповнити її мотивами з повного тексту (include з тим самим id)"
        for k in ("postponed", "reject_reason"):
            if old.get(k):
                old[k + "_before"] = old.pop(k)
        old["status"], old["text_updated"] = "new", now_iso()
        (ROOT / "cache" / "teksty" / (safe_name(old["id"]) + ".txt")).unlink(missing_ok=True)
        return True
    for k in ("url", "title_orig"):
        if c.get(k) and not old.get(k):
            old[k] = c[k]
    if c.get("doc_url") and c["doc_url"] != old.get("doc_url"):
        old["doc_url"], better = c["doc_url"], True
    if len(c.get("text_inline") or "") > len(old.get("text_inline") or "") + 500:
        old["text_inline"], better = c["text_inline"], True
    if better and old.get("status") == "new" and old.get("postponed"):
        old["postponed_before"] = old.pop("postponed")
        old["text_updated"] = now_iso()
        cache = ROOT / "cache" / "teksty" / (safe_name(old["id"]) + ".txt")
        if cache.exists():
            cache.unlink()
        return True
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", required=True)
    ap.add_argument("--until", default=date.today().isoformat())
    ap.add_argument("--courts", default="")
    ap.add_argument("--nas", default="", help="шлях до feed.json зі збирача NAS (RO, MD, LV, SI)")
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
        # частковий збір (знайдене збережено, але частину джерела не завантажено) — теж помилка суду в підсумку
        if not err and getattr(courts, "WARNINGS", {}).get(code):
            err = "ЧАСТКОВО: " + courts.WARNINGS.pop(code)
        added = refreshed = 0
        for c in got:
            c["collected_at"] = now_iso()
            if c["id"] in base:
                if update_existing(base[c["id"]], c):
                    refreshed += 1
                continue
            if c.get("lyshe_dopovnyty"):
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
        # уся стрічка NAS від початку наповнення: наявних кандидатів доповнюємо текстом незалежно від періоду,
        # нових додаємо лише з дат періоду
        got = courts.from_nas(a.nas, min(since, courts.POCHATOK), until)
        added = 0
        for c in got:
            if c["id"] in base:
                update_existing(base[c["id"]], c)
            elif not c.get("date") or c["date"] < since.isoformat():
                continue
            else:
                c["collected_at"], c["status"] = now_iso(), "new"
                base[c["id"]] = c
                added += 1
        report.append(("NAS", len(got), added, {"merits": 0, "check": len(got), "excluded": 0}, 0,
                       courts.nas_uvaha(a.nas, date.today())))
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
