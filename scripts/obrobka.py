#!/usr/bin/env python3
"""
Обробка кандидатів. Автор: В'ячеслав Плескач

  teksty  — завантажити тексти рішень для кандидатів зі статусом new (cache/teksty/)
  paket   — підготувати пакети уривків для Claude (robota/paket_NN.json), з оцінкою токенів
  zapys   — прийняти результати Claude (robota/rezultaty_*.json) → data/rishennia.jsonl
  sajt    — зібрати docs/dani.json для сторінки
  zvit    — звіт про витрати з data/vytraty.csv
  pdf     — прийняти PDF рішень StGH (Ліхтенштейн), надіслані власником: --file <файл або тека>

Приклад тижневого запуску:
  python3 -I scripts/obrobka.py teksty --run R
  python3 -I scripts/obrobka.py paket --run R --size 12
  (Claude читає robota/paket_*.json і пише robota/rezultaty_*.json)
  python3 -I scripts/obrobka.py zapys --run R
  python3 -I scripts/obrobka.py sajt --run R --since 2026-06-01
"""
import argparse
import csv
import json
import re
import time
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (CACHE, DATA, ROOT, VYTRATY, blocked, est_tokens, fetch, log_cost, now_iso, pdf_to_text,  # noqa: E402
                    read_jsonl, robots_zaborona, safe_name, strip_html, to_date, write_jsonl)
from courts import COURTS  # noqa: E402

KANDYDATY = DATA / "kandydaty.jsonl"
RISHENNIA = DATA / "rishennia.jsonl"
TEKSTY = CACHE / "teksty"
ROBOTA = ROOT / "robota"

COUNTRY = {"AT": "Австрія", "IT": "Італія", "DE": "Німеччина", "CZ": "Чехія", "EE": "Естонія", "BA": "Боснія і Герцеговина",
           "BG": "Болгарія", "FR": "Франція", "CA": "Канада", "ZA": "ПАР", "PT": "Португалія", "HR": "Хорватія",
           "AZ": "Азербайджан", "AM": "Вірменія", "LI": "Ліхтенштейн", "IL": "Ізраїль", "NO": "Норвегія", "LT": "Литва",
           "LV": "Латвія", "MD": "Молдова", "RO": "Румунія", "SI": "Словенія"}
LANG = {"de": "німецька", "it": "італійська", "cs": "чеська", "et": "естонська", "bs": "боснійська", "bg": "болгарська",
        "fr": "французька", "en": "англійська", "pt": "португальська", "hr": "хорватська", "az": "азербайджанська",
        "hy": "вірменська", "he": "іврит", "no": "норвезька", "lt": "литовська", "lv": "латиська", "ro": "румунська",
        "sl": "словенська"}
# скільки символів уривка подавати на обробку (економія токенів); голова + хвіст тексту
BUDGET = {"default": (7000, 5000), "IT": (8000, 6000), "IL": (3000, 2000), "CA": (9000, 2000), "ZA": (6000, 3000),
          "AT": (6000, 5000), "DE": (4000, 3000), "PT": (5000, 6000), "AM": (5000, 5000), "BG": (8000, 0),
          # суди з частими відхиленнями (пробний запуск 29.11.2026): короткий уривок; якщо кандидат по суті —
          # Claude відкриває cache/teksty/<id>.txt, щоб написати резюме
          "NO": (2500, 1500), "LT": (2500, 1000), "LI": (2500, 1500), "BA": (4000, 3000), "MD": (4000, 3000)}


def load():
    return {c["id"]: c for c in read_jsonl(KANDYDATY)}


def save(base):
    write_jsonl(KANDYDATY, sorted(base.values(), key=lambda c: (c["court"], c.get("date") or "", c["id"])))


def get_text(c) -> tuple:
    u = c.get("doc_url") or c.get("url")
    if not u:
        return "", "немає посилання"
    if robots_zaborona(u):
        return "", "не завантажується (заборона robots.txt)"
    st, raw = fetch(u, binary=True, pause=1.5)
    if st != 200 or not raw:
        return "", f"HTTP {st}"
    if raw[:5] == b"%PDF-":
        return pdf_to_text(raw), "pdf"
    t = raw.decode("utf-8", errors="ignore")
    if "charset=iso-8859-1" in t[:3000].lower() or "charset=windows-1252" in t[:3000].lower():
        t = raw.decode("latin-1", errors="ignore")
    if blocked(t):
        return "", "заблоковано"
    m = re.search(r"<main[^>]*>(.*?)</main>|<article[^>]*>(.*?)</article>", t, re.S | re.I)
    text = strip_html(m.group(1) or m.group(2) if m else t)
    # відрізати меню сайту до першої появи назви рішення
    key = re.sub(r"\s+", " ", c.get("title_orig") or "")[:30]
    flat_i = re.sub(r"\s+", " ", text).find(key) if len(key) >= 15 else -1
    if flat_i > 200:
        text = re.sub(r"\s+", " ", text)[flat_i:]
    return text, "html"


def cmd_teksty(a):
    base = load()
    TEKSTY.mkdir(parents=True, exist_ok=True)
    todo = [c for c in base.values() if c.get("status") == "new" and (not a.courts or c["court"] in a.courts)
            and (not a.ids or c["id"] in a.ids)]
    n = 0
    for c in todo:
        p = TEKSTY / (safe_name(c["id"]) + ".txt")
        if p.exists() and p.stat().st_size > 500:
            continue
        if c["court"] == "IT" and c.get("text_inline"):
            p.write_text(c["text_inline"], encoding="utf-8")
            continue
        if c.get("text_pdf"):
            t, how = c["text_pdf"], "pdf власника"
        else:
            t, how = get_text(c)
        if len(t) < 300 and c.get("doc_url") and not robots_zaborona(c["doc_url"]):
            # великі сторінки (напр. повний текст рішення Канади, ~1,5 МБ) інколи віддаються з обривом — ще одна спроба
            time.sleep(8)
            t2, how2 = get_text(c)
            if len(t2) > len(t):
                t, how = t2, how2 + " (2-га спроба)"
        if len(t) < 300 and c.get("text_inline"):
            t, how = c["text_inline"], how + "; використано текст зі збирача"
        p.write_text(t, encoding="utf-8")
        c["text_status"] = f"{how}, {len(t)} симв."
        log_cost(a.run, "tekst", c["court"], c["id"], symvoly=len(t), prymitka=how)
        n += 1
    save(base)
    print(f"Тексти завантажено: {n}; кандидатів на обробку: {len(todo)}")


def excerpt(c) -> str:
    p = TEKSTY / (safe_name(c["id"]) + ".txt")
    t = p.read_text(encoding="utf-8") if p.exists() else ""
    t = re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", t)).strip()
    head, tail = BUDGET.get(c["court"], BUDGET["default"])
    if len(t) > head + tail + 500:
        t = t[:head] + "\n[…пропущено " + str(len(t) - head - tail) + " символів…]\n" + (t[-tail:] if tail else "")
    pre = (c.get("text_inline") or "")[:4000] if c["court"] != "IT" else ""
    return (pre + "\n---\n" + t).strip() if pre and pre not in t else t


def cmd_paket(a):
    base = load()
    ROBOTA.mkdir(exist_ok=True)
    for old in ROBOTA.glob("paket_*.json"):
        old.unlink()
    todo = [c for c in base.values() if c.get("status") == "new" and (not a.courts or c["court"] in a.courts)
            and (not a.ids or c["id"] in a.ids)]
    todo.sort(key=lambda c: (c["court"], c.get("date") or ""))
    packs, cur = [], []
    for c in todo:
        cur.append({k: c.get(k, "") for k in ("id", "court", "number", "date", "kind_orig", "title_orig", "url", "doc_url",
                                               "prefilter", "reason", "lang", "source")} | {"court_name": COURTS[c["court"]],
                                                                                           "excerpt": excerpt(c)})
        if len(cur) >= a.size:
            packs.append(cur)
            cur = []
    if cur:
        packs.append(cur)
    # уже включені рішення тих самих судів — щоб розпізнати серії однакових рішень
    courts_in = {c["court"] for c in todo}
    vidomi = [{k: r.get(k, "") for k in ("id", "court", "number", "date", "act_uk", "result")}
              for r in read_jsonl(RISHENNIA) if r["court"] in courts_in]
    (ROBOTA / "vidomi.json").write_text(json.dumps(vidomi, ensure_ascii=False, indent=1), encoding="utf-8")
    total = 0
    for i, p in enumerate(packs, 1):
        path = ROBOTA / f"paket_{i:02d}.json"
        path.write_text(json.dumps(p, ensure_ascii=False, indent=1), encoding="utf-8")
        for x in p:
            log_cost(a.run, "paket", x["court"], x["id"], text=x["excerpt"], prymitka=f"пакет {i:02d}")
            total += est_tokens(x["excerpt"])
    print(f"Пакетів: {len(packs)}, кандидатів: {len(todo)}, оцінка вхідних токенів уривків: ~{total:,}".replace(",", " "))


# Категорії за предметом регулювання (рішення власника 05.12.2026); перша в списку рішення — головна
KATEGORII = ["Кримінальне право і процес", "Податки, збори, бюджет", "Судоустрій і доступ до правосуддя",
             "Власність, підприємництво, ринки", "Державна влада і законодавчий процес", "Міжнародні договори",
             "Соціальне забезпечення й охорона здоров'я", "Адміністративна відповідальність",
             "Місцеве самоврядування і розподіл компетенції", "Праця і державна служба", "Вибори, референдуми, партії",
             "Сім'я, діти, особистий статус", "Довкілля і просторове планування", "Основні права і свободи"]
# Конституційні принципи — виводяться з ключових слів (keywords_uk) під час побудови сторінки
PRYNTSYPY = [
    ("Рівність і заборона дискримінації", r"рівн|дискримін"),
    ("Пропорційність", r"пропорційн|розумн|необхідн(ість|ості) в демократичн"),
    ("Право власності", r"власност|експропр"),
    ("Правова визначеність і якість закону", r"правов(а|ої) визначеніст|якість закону|визначеність закону|передбачуван|nullum crimen|принцип законності|застереження закону|ясніст"),
    ("Справедливий суд і доступ до суду", r"справедлив(ий|ого) суд|доступ до (суду|правосуддя)|судов(ий|ого) захист|право на оскарження|змагальн|право на захист|рівність сторін|право на суд"),
    ("Презумпція невинуватості і право мовчати", r"презумпці|право мовчати|самообмов"),
    ("Захист довіри і заборона зворотної дії", r"довір|зворотн(ої|а) ді|правомірн(і|их) очікуван|ретроактив"),
    ("Поділ влади", r"поділ влади|стримуван|незалежність суд"),
    ("Верховенство права", r"верховенств|правов(а|ої) держав"),
    ("Приватне життя і персональні дані", r"приватн(ого|е) житт|персональн|таємниц"),
    ("Свобода вираження поглядів", r"свобод(а|и) (вираження|слова|преси|інформац)"),
    ("Місцеве самоврядування і автономія", r"самоврядуван|вільне управління|автономі"),
]


def pryntsypy(keywords) -> list:
    kw = " · ".join(keywords or []).lower()
    return [n for n, rx in PRYNTSYPY if re.search(rx, kw)]


RESULTS = {"неконституційний", "частково неконституційний", "конституційний", "незаконний (скасовано)",
           "неконституційний (законодавча прогалина)", "тлумачення", "інше"}


def cmd_zapys(a):
    base = load()
    rish = {r["id"]: r for r in read_jsonl(RISHENNIA)}
    files = sorted(ROBOTA.glob("rezultaty_*.json"))
    inc = exc = ser = 0
    series = []
    for f in files:
        for r in json.loads(f.read_text(encoding="utf-8")):
            if r.get("decision") == "series":
                series.append(r)
                continue
            c = base.get(r["id"])
            if not c:
                print("  невідомий id:", r["id"])
                continue
            log_cost(a.run, "rezultat", c["court"], r["id"], text=json.dumps(r, ensure_ascii=False))
            if r.get("decision") == "postpone":
                c["postponed"] = r.get("exclude_reason", "")
                continue
            if r.get("decision") != "include":
                c["status"], c["reject_reason"] = "rejected", r.get("exclude_reason", "")
                exc += 1
                continue
            bad = [k for k in (r.get("kategorii") or []) if k not in KATEGORII]
            if bad or not r.get("kategorii"):
                print(f"  {r['id']}: категорія поза переліком або відсутня: {bad or '—'}")
            if r.get("result") not in RESULTS:
                print(f"  {r['id']}: невідомий результат «{r.get('result')}» → «інше»")
                r["result"] = "інше"
            rec = {"id": r["id"], "court": c["court"], "country": COUNTRY[c["court"]], "court_name": COURTS[c["court"]],
                   "date": r.get("date") or c.get("date"), "published": c.get("published", ""),
                   "number": r.get("number") or c["number"], "kind_uk": r.get("kind_uk", ""),
                   "title_uk": r["title_uk"], "act_uk": r.get("act_uk", ""), "result": r["result"],
                   "summary_uk": r["summary_uk"], "operative_uk": r.get("operative_uk", ""),
                   "keywords_uk": r.get("keywords_uk", []),
                   "kategorii": [k for k in (r.get("kategorii") or []) if k in KATEGORII][:2],
                   "url": r.get("url") or c.get("url"),
                   "doc_url": r.get("doc_url") or c.get("doc_url"), "lang": c.get("lang", ""),
                   "lang_name": LANG.get(c.get("lang", ""), ""), "official": not re.search(r"неофіц|LRT|пошук", c.get("source", "")),
                   "note": r.get("note", ""), "added": rish.get(r["id"], {}).get("added") or date.today().isoformat(),
                   "added_run": rish.get(r["id"], {}).get("added_run") or a.run,
                   "words": len(r["summary_uk"].split())}
            if rish.get(r["id"], {}).get("analogichni"):
                rec["analogichni"] = rish[r["id"]]["analogichni"]
            rish[r["id"]] = rec
            c["status"] = "done"
            inc += 1
        f.rename(f.with_suffix(".prijnato"))
    # серії: рішення, однакове з уже включеним (та сама норма, той самий результат) — до картки першого
    for r in series:
        c, lead = base.get(r["id"]), rish.get(r.get("series_of", ""))
        if not c:
            print("  невідомий id:", r["id"])
            continue
        log_cost(a.run, "rezultat", c["court"], r["id"], text=json.dumps(r, ensure_ascii=False))
        if not lead:
            print(f"  {r['id']}: series_of «{r.get('series_of')}» немає серед рішень → відкладено")
            c["postponed"] = "серія: перше рішення не знайдено"
            continue
        an = lead.setdefault("analogichni", [])
        if not any(x["id"] == r["id"] for x in an):
            an.append({"id": r["id"], "number": r.get("number") or c["number"], "date": r.get("date") or c.get("date"),
                       "url": c.get("url", ""), "doc_url": c.get("doc_url", ""), "note": r.get("note", "")})
            an.sort(key=lambda x: x.get("date") or "")
        c["status"], c["series_of"] = "done", lead["id"]
        ser += 1
    write_jsonl(RISHENNIA, sorted(rish.values(), key=lambda r: (r.get("date") or "", r["id"]), reverse=True))
    save(base)
    print(f"Прийнято в дайджест: {inc}; додано до серій: {ser}; відхилено: {exc}; у базі рішень: {len(rish)}")


def cmd_dodaty(a):
    """Додати кандидатів, знайдених вручну (пошуком): JSON-список з полями court, number, date, title_orig, url, doc_url."""
    from courts import cand
    base = load()
    n = 0
    for x in json.loads(Path(a.file).read_text(encoding="utf-8")):
        c = cand(x["court"], x["number"], x.get("date", ""), x.get("title_orig", ""), x.get("url", ""),
                 doc_url=x.get("doc_url", ""), kind=x.get("kind_orig", ""), prefilter="check",
                 reason=x.get("reason", "додано вручну за результатами пошуку"), text=x.get("text_inline", ""),
                 source=x.get("source", "пошук (неофіційно)"), lang=x.get("lang", ""))
        if c["id"] in base:
            continue
        c["collected_at"], c["status"] = now_iso(), "new"
        base[c["id"]] = c
        n += 1
    save(base)
    print(f"Додано вручну: {n}")


LI_NR = re.compile(r"(?<!\d)(20\d\d)[/_. -](\d{1,3})(?!\d)")


def li_rozbir(text: str) -> dict:
    """Дата й резолютивна частина (Spruch) з тексту рішення StGH."""
    m = re.search(r"Sitzung\s+vom\s+(\d{1,2}\.\s*[A-Za-zä]+\s+20\d\d)", text) or \
        re.search(r"Vaduz,\s+den\s+(\d{1,2}\.\s*[A-Za-zä]+\s+20\d\d)", text)
    d = to_date(re.sub(r"\s+", " ", m.group(1))) if m else None
    sachverhalt = r"\s*".join("SACHVERHALT")
    sp = re.search(r"(?:zu\s+Recht\s+erkannt|beschlossen|entschieden)\s*:(.*?)\n\s*(?:" + sachverhalt +
                   r"|Sachverhalt|TATBESTAND|BEGRÜNDUNG)\b", text, re.S)
    return {"date": d.isoformat() if d else "", "spruch": re.sub(r"\s+", " ", sp.group(1)).strip() if sp else ""}


def cmd_pdf(a):
    """PDF рішень StGH, які власник відкрив сам: текст, дата й Spruch — до кандидата (дані зберігаються в kandydaty.jsonl).
    Номер справи — з назви файла (напр. «StGH 2026_034.pdf»), інакше — із заголовка рішення (до «Sitzung vom»)."""
    from courts import cand
    if not a.file or not Path(a.file).exists():
        sys.exit("Вкажіть --file <файл або тека з PDF>")
    src = Path(a.file)
    files = sorted(p for p in src.iterdir() if p.suffix.lower() == ".pdf") if src.is_dir() else [src]
    base, n = load(), 0
    for f in files:
        raw = f.read_bytes()
        text = re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", pdf_to_text(raw))).strip() if raw[:5] == b"%PDF-" else ""
        if len(text) < 1000:
            print(f"  {f.name}: пропущено — не PDF або скан без текстового шару")
            continue
        if "Staatsgerichtshof" not in text[:3000]:
            print(f"  {f.name}: пропущено — не схоже на рішення StGH")
            continue
        head = re.search(r"StGH\s+(20\d\d/\d{1,3})(?!\d)", re.split(r"Sitzung\s+vom", text, maxsplit=1)[0])
        name = LI_NR.search(f.stem)
        in_name = f"{name[1]}/{int(name[2]):03d}" if name else ""
        in_head = "{}/{:03d}".format(head[1][:4], int(head[1][5:])) if head else ""
        if in_name and in_head and in_name != in_head:
            print(f"  {f.name}: пропущено — у назві файла {in_name}, у тексті {in_head}")
            continue
        nr = in_name or in_head
        if not nr:
            print(f"  {f.name}: пропущено — номера справи немає; назвіть файл, напр., «StGH 2026_034.pdf»")
            continue
        r = li_rozbir(text)
        c = base.get(f"LI:StGH {nr}")
        if c and c.get("status") == "done":
            print(f"  {f.name}: StGH {nr} уже в дайджесті — не змінено")
            continue
        if not c:
            c = cand("LI", f"StGH {nr}", "", "", "https://www.gerichtsentscheide.li", kind="Urteil/Beschluss", source="PDF власника", lang="de")
            c["collected_at"] = now_iso()
            base[c["id"]] = c
        for k in ("postponed", "reject_reason"):
            if c.get(k):
                c[k + "_before"] = c.pop(k)
        c["date"] = r["date"] or c.get("date", "")
        c["status"], c["prefilter"], c["text_pdf"], c["text_updated"] = "new", "check", text, now_iso()
        norma = re.search(r"verfassungswidrig|gesetzwidrig|staatsvertragswidrig", r["spruch"])
        c["reason"] = ("у резолютивній частині — «" + norma.group(0) + "»: ймовірно перевірка норми по суті" if norma else
                       "перевірити за текстом: чи оцінював суд конституційність норми (Spruch цього прямо не показує)")
        c["text_inline"] = f"Stichworte: {c.get('title_orig', '')}\nSpruch: {r['spruch'] or '[не розпізнано — див. текст]'}"
        cache = TEKSTY / (safe_name(c["id"]) + ".txt")
        cache.unlink(missing_ok=True)
        n += 1
        print(f"  {f.name}: StGH {nr}, дата {r['date'] or '— не знайдено'}, текст {len(text)} симв., "
              f"Spruch {len(r['spruch'])} симв.")
    save(base)
    print(f"Прийнято PDF: {n} із {len(files)}")


def cmd_sajt(a):
    rish = read_jsonl(RISHENNIA)
    for r in rish:
        r["pryntsypy"] = pryntsypy(r.get("keywords_uk"))
    meta = {"updated": date.today().isoformat(), "since": a.since, "last_run": a.run, "count": len(rish),
            "repo": a.repo, "author": "В'ячеслав Плескач"}
    out = ROOT / "docs" / "dani.json"
    out.write_text(json.dumps({"meta": meta, "rishennia": rish}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"docs/dani.json: {len(rish)} рішень, {out.stat().st_size // 1024} КБ")


def cmd_zvit(a):
    if not VYTRATY.exists():
        print("Немає даних про витрати")
        return
    rows = list(csv.DictReader(VYTRATY.open(encoding="utf-8"), delimiter=";"))
    if a.run:
        rows = [r for r in rows if r["run_id"] == a.run]
    agg = defaultdict(lambda: [0, 0, 0])
    for r in rows:
        k = (r["etap"], r["sud"])
        agg[k][0] += 1
        agg[k][1] += int(r["symvoly"] or 0)
        agg[k][2] += int(r["tokeny_oc"] or 0)
    print(f"{'етап':<10}{'суд':<6}{'записів':>8}{'символів':>12}{'токенів (оц.)':>15}")
    tot = defaultdict(int)
    for (etap, sud), (n, s, t) in sorted(agg.items()):
        print(f"{etap:<10}{sud:<6}{n:>8}{s:>12}{t:>15}")
        tot[etap] += t
    print("Разом за етапами (оцінка токенів):", dict(tot))
    print("Примітка: «paket» ≈ вхідні токени уривків рішень; «rezultat» ≈ вихідні токени Claude; "
          "службові токени сесії (інструкції, команди) не входять — фактичну суму див. у звіті запуску.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["teksty", "paket", "zapys", "sajt", "zvit", "dodaty", "pdf"])
    ap.add_argument("--file", default="")
    ap.add_argument("--ids", default="", help="лише ці id через |")
    ap.add_argument("--run", default=now_iso()[:16].replace(":", ""))
    ap.add_argument("--courts", default="")
    ap.add_argument("--size", type=int, default=12)
    ap.add_argument("--since", default="2026-06-01")
    ap.add_argument("--repo", default="")
    a = ap.parse_args()
    a.courts = [x.strip().upper() for x in a.courts.split(",") if x.strip()]
    a.ids = set(x for x in a.ids.split("|") if x)
    {"teksty": cmd_teksty, "paket": cmd_paket, "zapys": cmd_zapys, "sajt": cmd_sajt, "zvit": cmd_zvit, "dodaty": cmd_dodaty,
     "pdf": cmd_pdf}[a.cmd](a)


if __name__ == "__main__":
    main()
