#!/usr/bin/env python3
"""
court_probe3.py — третій тест з домашньої IP: офіційні джерела рішень Словенії (PISRS — офіційний
вісник Uradni list з 01.03.2026), Литви (сайт суду, TAR, e-seimas, відкриті дані) і пошук на сайті
BVerfG (з хмари закритий, HTTP 403).
Автор: В'ячеслав Плескач

Нічого не обходить: якщо сторінка віддає перевірку браузера чи капчу — це фіксується як «ЗАБЛОКОВАНО».
Потрібен court_probe.py у тій самій теці. Лише стандартна бібліотека Python 3.13.
Результат — у out/probe3/ (синхронізується на Google Диск), щоб його можна було переглянути з хмари.

Запуск у Docker:
  docker run --rm -v /Volume1/public/courtmon:/app -w /app python:3.13-alpine python court_probe3.py
"""
import gzip
import json
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
import zlib
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import court_probe as cp  # noqa: E402

OUT = Path(__file__).resolve().parent / "out" / "probe3"
UA = "Mozilla/5.0 (compatible; CourtMonitor/0.6; personal legal research)"

TARGETS = [
    # Словенія: PISRS (офіційний вісник) — головна, відомі рішення, API
    ("SI", "PISRS головна", "https://pisrs.si/"),
    ("SI", "PISRS: PDF Odločba U-I-61/25 (№1590/2026)", "https://pisrs.si/api/uradni-list/objava/u20261590.pdf"),
    ("SI", "PISRS: метадані випуску без .pdf", "https://pisrs.si/api/uradni-list/objava/u20261590"),
    ("SI", "сайт суду: рішення (контроль)", "https://www.us-rs.si/odlocitve/"),
    # Литва
    ("LT", "сайт суду (контроль)", "https://lrkt.lt/lt"),
    ("LT", "e-seimas: пошук актів", "https://e-seimas.lrs.lt/portal/legalActSearch/lt"),
    ("LT", "TAR: пошук актів", "https://www.e-tar.lt/portal/lt/legalActSearch"),
    ("LT", "відкриті дані: каталог", "https://data.gov.lt/datasets/"),
    ("LT", "відкриті дані: TAR API", "https://get.data.gov.lt/datasets/gov/lrsk/teises_aktai/Dokumentas?limit(3)"),
    # Німеччина: пошук пресрелізів і рішень (з хмари 403)
    ("DE", "BVerfG: пошук пресрелізів",
     "https://www.bundesverfassungsgericht.de/SiteGlobals/Forms/Suche/Pressemitteilungssuche/Pressemitteilungssuche_Formular.html?nn=68086&callerId=148442"),
    ("DE", "BVerfG: пошук рішень",
     "https://www.bundesverfassungsgericht.de/SiteGlobals/Forms/Suche/Entscheidungssuche/Entscheidungssuche_Formular.html?nn=68038&callerId=148438"),
]


def fetch_raw(url: str, limit: int = 8_000_000):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*", "Accept-Encoding": "gzip, deflate"})
    try:
        with urllib.request.urlopen(req, timeout=40, context=ssl.create_default_context()) as r:
            raw = r.read(limit)
            enc = (r.headers.get("Content-Encoding") or "").lower()
            if "gzip" in enc:
                raw = gzip.decompress(raw)
            elif "deflate" in enc:
                raw = zlib.decompress(raw)
            return r.status, r.headers.get("Content-Type", ""), raw
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Content-Type", "") if e.headers else "", b""
    except Exception as e:  # мережа, TLS
        return 0, f"{type(e).__name__}: {e}", b""


def pdf_plain_text(raw: bytes) -> str:
    """Груба перевірка: розпакувати потоки FlateDecode і зібрати рядки в дужках (...)."""
    parts = []
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", raw, re.S):
        try:
            data = zlib.decompress(m.group(1))
        except zlib.error:
            continue
        parts += [x.decode("latin-1", "ignore") for x in re.findall(rb"\(((?:\\.|[^\\)])*)\)", data)]
    return " ".join(parts)


def discover_api(home_html: str, base: str) -> list:
    """Шляхи /api/... у JS-файлах головної сторінки (публічний код сайту, лише читання)."""
    found = set()
    srcs = re.findall(r'<script[^>]+src="([^"]+)"', home_html)[:8]
    for s in srcs:
        url = s if s.startswith("http") else base.rstrip("/") + "/" + s.lstrip("/")
        st, ct, raw = fetch_raw(url, 6_000_000)
        time.sleep(cp.PAUSE_SEC)
        if st != 200:
            continue
        txt = raw.decode("utf-8", "ignore")
        found |= set(re.findall(r"[\"'`](/?api/[A-Za-z0-9_\-/{}$.]+)", txt))
    return sorted(found)[:300]


def main() -> int:
    started = datetime.now()
    OUT.mkdir(parents=True, exist_ok=True)
    print(f"Тест 3 — {started:%Y-%m-%d %H:%M}\n")
    results = []
    for i, (court, what, url) in enumerate(TARGETS, 1):
        r = cp.probe(url)
        r.update({"court": court, "what": what})
        results.append(r)
        print(f"[{i:02}/{len(TARGETS)}] {court} {what:<44} {r.get('status', 0):>3}  {r['verdict']}  ({r['bytes']} B)")
        time.sleep(cp.PAUSE_SEC)

    extra = {}
    # Словенія: чи читається текст PDF без сторонніх бібліотек, і де закінчується нумерація 2026 року
    st, ct, raw = fetch_raw("https://pisrs.si/api/uradni-list/objava/u20261315.pdf")
    if st == 200 and raw[:4] == b"%PDF":
        (OUT / "si_u20261315.pdf").write_bytes(raw)
        txt = pdf_plain_text(raw)
        extra["si_pdf_text_found_U-I-106/26"] = "U-I-106/26" in txt
        extra["si_pdf_text_sample"] = re.sub(r"\s+", " ", txt)[:600]
    else:
        extra["si_pdf"] = f"HTTP {st} {ct}"
    last = None
    for n in (1700, 1750, 1800, 1850, 1900, 1950, 2000):
        st, ct, _ = fetch_raw(f"https://pisrs.si/api/uradni-list/objava/u2026{n:04d}.pdf", 2048)
        extra[f"si_u2026{n:04d}"] = st
        if st == 200:
            last = n
        time.sleep(cp.PAUSE_SEC)
    extra["si_last_seen_number"] = last
    st, ct, raw = fetch_raw("https://pisrs.si/")
    if st == 200:
        extra["si_api_paths"] = discover_api(raw.decode("utf-8", "ignore"), "https://pisrs.si/")
    # Німеччина: якщо пошук пресрелізів відкрився — скільки посилань на пресрелізи 2026 року
    st, ct, raw = fetch_raw(TARGETS[-2][2])
    if st == 200:
        page = raw.decode("utf-8", "ignore")
        extra["de_search_pm_links_2026"] = len(set(re.findall(r"Pressemitteilungen/DE/2026/bvg26-\d+", page)))
        (OUT / "de_pm_search.html").write_text(page, encoding="utf-8")

    out = {"run_at": started.isoformat(timespec="seconds"), "python": sys.version.split()[0],
           "results": results, "extra": extra}
    path = OUT / f"probe3_result_{started:%Y%m%d_%H%M}.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print("\nДодатково:")
    for k, v in extra.items():
        print(f"  {k}: {v if not isinstance(v, list) else f'{len(v)} шляхів'}")
    print(f"\nРезультат збережено: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
