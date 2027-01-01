#!/usr/bin/env python3
"""
court_collector.py — збирач новин і рішень конституційних судів, недоступних з хмари.
Працює на NAS (домашня IP). Автор: В'ячеслав Плескач

Джерела:
  RO  Curtea Constituțională a României — RSS (рішення + пресрелізи; текст береться з RSS,
      бо сторінки й PDF сайту з NAS закриті перевіркою браузера)
  MD  Curtea Constituțională a Republicii Moldova — RSS + текст сторінки + посилання на PDF
  LV  Satversmes tiesa — новини категорії «Tiesvedības jaunumi» + текст новини
  SI  Ustavno sodišče — офіційний вісник Uradni list RS на PISRS (з 01.03.2026 кожна публікація — окремий
      PDF pisrs.si/api/uradni-list/objava/uРРРРNNNN.pdf); зберігаються лише odločbe U-I. Для читання PDF
      потрібен пакет pypdf (pip install pypdf); без нього джерело SI пропускається з записом у журналі.
      Нумерація щороку починається з 1; у січні спершу дочитується кінець попереднього року. На ще не виданий
      номер PISRS відповідає HTTP 500. Якщо понад SI_ZASTII_DNIV днів немає жодної нової публікації — «УВАГА»
      в журналі; той самий стан (запис «SI:stan» у feed.json) читає хмарна задача.
  RO, MD, LV: якщо джерело не відповідає понад ZBII_DNIV дні — «УВАГА» в журналі; стан — записи «RO:stan»,
      «MD:stan», «LV:stan» у feed.json.

Крім pypdf — лише стандартна бібліотека Python 3.8+. Звичайні HTTP-запити, без обходу захисту.

Результат у теці ./out:
  feed.json              — усі зібрані записи за останні KEEP_DAYS днів (для хмарної задачі)
  new_<дата_час>.json    — лише нові записи цього запуску
  state.json             — службовий: що вже бачили
  collector.log          — журнал

Самооновлення (лише в режимі --loop): перед кожним запуском збирач бере свій файл з main публічного репозиторію
constitutional-courts-digest — з коміту останнього успішного запуску «Тестів дайджесту» після push. Нова версія
спершу проходить самоперевірку (--perevirka), попередня лишається як court_collector.py.bak. Якщо GitHub
недоступний або перевірка не пройшла, працює чинна версія; понад ZBII_DNIV дні поспіль — «УВАГА» (запис «NAS:stan»).
Ручні зміни файла на NAS буде перезаписано; вимкнути оновлення — ключ --bez-onovlennia.

Запуск один раз:   python court_collector.py
Запуск у циклі:    python court_collector.py --loop 12      (кожні 12 годин)
У Docker з pypdf:  sh -c "pip install -q --root-user-action=ignore pypdf && python court_collector.py --loop 12"
"""
import argparse
import gzip
import hashlib
import html
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

VERSIIA = "0.10"
UA = f"Mozilla/5.0 (compatible; CourtMonitor/{VERSIIA}; personal legal research)"
TIMEOUT = 40
PAUSE_SEC = 5            # пауза між запитами до одного сайту
KEEP_DAYS = 120          # скільки днів зберігати у feed.json
MAX_PAGE_FETCH = 40      # максимум нових сторінок на джерело за один запуск
TEXT_LIMIT = 25000       # обрізання тексту сторінки, символів

BASE = Path(__file__).resolve().parent
OUT = BASE / "out"
STATE_FILE = OUT / "state.json"
FEED_FILE = OUT / "feed.json"
LOG_FILE = OUT / "collector.log"
SVII_FAIL = Path(__file__).resolve()
SVII_SHA = hashlib.sha256(SVII_FAIL.read_bytes()).hexdigest()      # версія, яка зараз виконується
REPO = "viacheslavpleskach-cpu/constitutional-courts-digest"

NS = {"content": "http://purl.org/rss/1.0/modules/content/", "dc": "http://purl.org/dc/elements/1.1/"}


# ----------------------------------------------------------------- утиліти
def log(msg: str) -> None:
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    print(line, flush=True)
    try:
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def fetch(url: str, binary: bool = False):
    """Повертає (status, text|bytes, final_url). status=0 — мережева помилка."""
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml,application/rss+xml,*/*;q=0.8",
        "Accept-Language": "ro,lv,uk,en;q=0.7",
        "Accept-Encoding": "gzip, deflate",
    })
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT, context=ssl.create_default_context()) as r:
            raw = r.read(15_000_000)
            enc = (r.headers.get("Content-Encoding") or "").lower()
            if "gzip" in enc:
                raw = gzip.decompress(raw)
            elif "deflate" in enc:
                raw = zlib.decompress(raw)
            if binary:
                return r.status, raw, r.geturl()
            charset = r.headers.get_content_charset() or "utf-8"
            return r.status, raw.decode(charset, errors="ignore"), r.geturl()
    except urllib.error.HTTPError as e:
        return e.code, b"" if binary else "", url
    except (urllib.error.URLError, socket.timeout, ConnectionError, ssl.SSLError) as e:
        log(f"  мережева помилка {url}: {e}")
        return 0, b"" if binary else "", url


BLOCK_RX = re.compile(r"Just a moment|Verifying your browser|One moment, please|challenge-platform|"
                      r"Attention Required|Web Page Blocked", re.I)


def is_blocked(text: str) -> bool:
    return bool(BLOCK_RX.search(text[:20000]))


def html_to_text(fragment: str) -> str:
    s = re.sub(r"<(script|style|noscript|nav|header|footer|form)[^>]*>.*?</\1>", " ", fragment, flags=re.S | re.I)
    s = re.sub(r"<br\s*/?>|</p>|</div>|</li>|</h\d>|</tr>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t\xa0]+", " ", s)
    s = re.sub(r"\n\s*\n+", "\n", s)
    return s.strip()


def main_text(page: str, anchor: str = "") -> str:
    text = ""
    for rx in (r"<main[^>]*>(.*?)</main>", r"<article[^>]*>(.*?)</article>", r"<body[^>]*>(.*?)</body>"):
        m = re.search(rx, page, re.S | re.I)
        if m:
            text = html_to_text(m.group(1))
            break
    text = text or html_to_text(page)
    # якщо на сторінці є заголовок запису — відрізаємо меню перед ним
    key = re.sub(r"\s+", " ", anchor).strip()[:40]
    flat = re.sub(r"\s+", " ", text)
    if key and key in flat:
        text = flat[flat.index(key):]
    return text[:TEXT_LIMIT]


def to_iso(value: str) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    try:
        return parsedate_to_datetime(value).astimezone(timezone.utc).isoformat(timespec="seconds")
    except (TypeError, ValueError):
        pass
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).isoformat(timespec="seconds")
    except ValueError:
        return value


def parse_rss(xml_text: str):
    xml_text = xml_text.lstrip("﻿ \r\n\t")
    root = ET.fromstring(xml_text)
    for it in root.iter("item"):
        g = lambda tag: (it.findtext(tag, default="", namespaces=NS) or "").strip()
        yield {
            "guid": g("guid") or g("link"),
            "title": html.unescape(g("title")),
            "url": g("link").split("#")[0],
            "date": to_iso(g("pubDate") or g("dc:date")),
            "category": ", ".join(c.text.strip() for c in it.findall("category") if c.text),
            "rss_summary": html_to_text(g("description")),
            "rss_fulltext": html_to_text(g("content:encoded"))[:TEXT_LIMIT],
        }


# ----------------------------------------------------------------- джерела
BACKFILL_SINCE = "2026-06-01"   # до якої дати догортати стрічки під час першого запуску
RO_BACKFILL_SINCE = BACKFILL_SINCE
ZBII_DNIV = 3                   # стільки днів джерело RO, MD, LV може не відповідати без попередження
ZBII = {}                       # код джерела → причина збою поточного запуску (заповнюють src_*, читає run_once)


def prychyna(st: int) -> str:
    return {0: "мережева помилка", 200: "перевірка браузера"}.get(st, f"HTTP {st}")


def src_ro(seen: set):
    items, page = [], 1
    while page <= 40:
        url = "https://www.ccr.ro/feed/" + (f"?paged={page}" if page > 1 else "")
        st, txt, _ = fetch(url)
        if st != 200 or is_blocked(txt):
            if page == 1:
                log(f"RO: RSS недоступний (HTTP {st})")
                ZBII["RO"] = prychyna(st)
                return []
            break
        batch = list(parse_rss(txt))
        if not batch:
            if page == 1:
                ZBII["RO"] = "порожня стрічка RSS"
            break
        items += batch
        fresh = [b for b in batch if "RO:" + b["guid"] not in seen]
        oldest = min((b["date"] for b in batch if b["date"]), default="")
        if not fresh or (oldest and oldest[:10] < RO_BACKFILL_SINCE):
            break
        page += 1
        time.sleep(PAUSE_SEC)
    out, local = [], set()
    for it in items:
        rid = "RO:" + it["guid"]
        if rid in seen or rid in local:
            continue
        local.add(rid)
        kind = "рішення" if re.search(r"^DECIZIA|^HOTĂRÂREA|^AVIZ", it["title"], re.I) or "Decizii" in it["category"] \
            else ("пресреліз" if "Comunicat" in it["category"] or "COMUNICAT" in it["title"].upper() else "новина")
        out.append({**it, "id": rid, "court": "RO", "kind": kind,
                    "pdf_links": [it["url"]] if it["url"].lower().endswith(".pdf") else [],
                    "page_text": "",
                    "note": "сторінки й PDF ccr.ro з NAS закриті перевіркою браузера; текст лише з RSS"})
    return out


MD_KEEP = re.compile(r"verificat constituționalitatea|verificat constituţionalitatea|Hotăr|neconstituțional|"
                     r"Curtea a examinat|controlul constituționalității|omisiun", re.I)
MD_SKIP = re.compile(r"Anun[țţ]|Vizit|Seminar|Reuniun|Delega|Ziua|concurs|Opinia Comisiei", re.I)


def _md_page(url, title, rec):
    pst, page, final = fetch(url)
    if pst == 200 and not is_blocked(page):
        rec["page_text"] = main_text(page, title)
        rec["pdf_links"] = sorted({urllib.parse.urljoin(final, h) for h in re.findall(r'href="([^"]+\.pdf)"', page, re.I)})
        rec.pop("note", None)
        return page
    rec["note"] = f"сторінка не відкрилась (HTTP {pst})"
    return ""


def src_md(seen: set):
    url = "https://www.constcourt.md/rss_feed.php?l=ro"
    st, txt, _ = fetch(url)
    if st != 200 or is_blocked(txt):
        log(f"MD: RSS недоступний (HTTP {st})")
        ZBII["MD"] = prychyna(st)
        return []
    out, fetched, ids = [], 0, []
    stritchka = list(parse_rss(txt))
    if not stritchka:
        ZBII["MD"] = "порожня стрічка RSS"
    for it in stritchka:
        m = re.search(r"[?&]id=(\d+)", it["url"])
        if m and "idc=7" in it["url"]:
            ids.append(int(m.group(1)))
        rid = "MD:" + it["guid"]
        if rid in seen:
            continue
        if MD_SKIP.search(it["title"]) or not MD_KEEP.search(it["title"]):
            seen.add(rid)          # службові новини: запам'ятати, але не зберігати
            continue
        rec = {**it, "id": rid, "court": "MD", "kind": "новина/рішення", "pdf_links": [], "page_text": ""}
        if it["url"] and fetched < MAX_PAGE_FETCH:
            time.sleep(PAUSE_SEC)
            _md_page(it["url"], it["title"], rec)
            fetched += 1
        out.append(rec)
    # догортання новин до BACKFILL_SINCE за послідовними номерами сторінок (частинами, з продовженням)
    if ids:
        out += _md_backfill(seen, min(ids) - 1)
    return out


MD_BACKFILL_PER_RUN = 120   # максимум сторінок догортання за один запуск
MD_FAIL_STOP = 5            # зупинитися після стількох невдалих запитів поспіль (сайт перевантажений)


def _md_page_date(text: str, title: str) -> str:
    """Дата публікації новини: формат «27.11 2026» під заголовком (не «Actualizat pe: …» у шапці сайту)."""
    flat = re.sub(r"\s+", " ", text)
    key = re.sub(r"\s+", " ", title).strip()[:40]
    i = flat.find(key) if key else -1
    tail = flat[i:] if i >= 0 else flat
    m = re.search(r"\b(\d{1,2})\.(\d{2}) (\d{4})\b", tail)
    if m:
        return f"{m.group(3)}-{m.group(2)}-{int(m.group(1)):02d}"
    clean = re.sub(r"Actualizat pe:\s*\d{2}\.\d{2}\.\d{4}", "", tail)
    m = re.search(r"\b(\d{2})\.(\d{2})\.(\d{4})\b", clean)
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else ""


def _md_backfill(seen: set, start_id: int) -> list:
    marker = [x for x in seen if x.startswith("MD:backfill:")]
    if "MD:backfill_done" in seen:
        return []
    nid = int(marker[-1].split(":")[-1]) if marker else start_id
    out, fails, done, pages = [], 0, False, 0
    while nid > 0 and pages < MD_BACKFILL_PER_RUN:
        u = f"https://www.constcourt.md/libview.php?l=ro&idc=7&id={nid}"
        time.sleep(PAUSE_SEC)
        pst, page, final = fetch(u)
        pages += 1
        if pst == 0:
            fails += 1
            if fails >= MD_FAIL_STOP:
                log(f"MD: догортання призупинено на id={nid} — {fails} невдалих запитів поспіль; продовжу наступного запуску")
                break
            continue          # той самий id ще раз
        fails = 0
        nid -= 1
        if pst != 200 or is_blocked(page):
            continue
        t = re.search(r"<title>(.*?)</title>", page, re.S)
        title = re.sub(r"\s*//.*$", "", html_to_text(t.group(1)) if t else "")
        text = main_text(page, title)
        d = _md_page_date(text, title)
        if d and d < BACKFILL_SINCE:
            done = True
            break
        rid = "MD:" + u
        if rid in seen or MD_SKIP.search(title) or not MD_KEEP.search(title):
            continue
        rec = {"id": rid, "court": "MD", "kind": "новина/рішення", "guid": u, "title": title, "url": u,
               "date": d, "category": "Noutăți", "rss_summary": "", "rss_fulltext": "", "page_text": text,
               "pdf_links": sorted({urllib.parse.urljoin(final, h) for h in re.findall(r'href="([^"]+\.pdf)"', page, re.I)})}
        out.append(rec)
    for x in marker:
        seen.discard(x)
    if done:
        out.append({"id": "MD:backfill_done", "court": "MD", "kind": "службовий", "title": "", "date": "", "url": ""})
        log(f"MD: догортання завершено (дійшли до {BACKFILL_SINCE})")
    else:
        out.append({"id": f"MD:backfill:{nid}", "court": "MD", "kind": "службовий", "title": "", "date": "", "url": ""})
        log(f"MD: догортання продовжиться з id={nid}")
    return out


LV_SKIP = re.compile(r"Sāk izskatīt|ierosin|izbeidz|apbalvojum|vizīt|konferenc|seminār", re.I)


def src_lv(seen: set):
    base = "https://www.satversmestiesa.lv"
    out, fetched = [], 0
    for pg in range(0, 20):
        url = base + "/lv/jaunumi?category%5B80%5D=80" + (f"&page={pg}" if pg else "")
        st, page, _ = fetch(url)
        if st != 200 or is_blocked(page):
            if pg == 0:
                log(f"LV: список новин недоступний (HTTP {st})")
                ZBII["LV"] = prychyna(st)
            break
        rows = page.split('<div class="views-row">')[1:]
        if not rows:
            if pg == 0:
                ZBII["LV"] = "порожній список новин (змінилася розмітка?)"
            break
        oldest, fresh = "9999", 0
        for row in rows:
            m = re.search(r'<a href="(/lv/jaunums/[^"]+)"[^>]*>(.*?)</a>', row, re.S)
            if not m:
                continue
            d = re.search(r'<time datetime="([^"]+)"', row)
            date_iso = to_iso(d.group(1)) if d else ""
            oldest = min(oldest, date_iso[:10] or oldest)
            link, rid = base + m.group(1), "LV:" + m.group(1)
            title = html_to_text(m.group(2))
            if rid in seen or (date_iso and date_iso[:10] < BACKFILL_SINCE):
                continue
            fresh += 1
            if LV_SKIP.search(title):
                seen.add(rid)
                continue
            teaser = re.search(r'field-article-content">(.*?)</div>', row, re.S)
            rec = {"id": rid, "court": "LV", "kind": "новина про справу", "guid": m.group(1), "title": title,
                   "url": link, "date": date_iso, "category": "Tiesvedības jaunumi",
                   "rss_summary": html_to_text(teaser.group(1)) if teaser else "", "rss_fulltext": "",
                   "pdf_links": [], "page_text": ""}
            if fetched < MAX_PAGE_FETCH:
                time.sleep(PAUSE_SEC)
                _lv_page(rec)
                fetched += 1
            out.append(rec)
        if oldest < BACKFILL_SINCE:
            if "LV:backfill_done" not in seen:
                out.append({"id": "LV:backfill_done", "court": "LV", "kind": "службовий", "title": "", "date": "", "url": ""})
            break
        if not fresh and "LV:backfill_done" in seen:
            break
        time.sleep(PAUSE_SEC)
    return out


def _lv_page(rec):
    pst, art, final = fetch(rec["url"])
    if pst == 200 and not is_blocked(art):
        rec["page_text"] = main_text(art, rec["title"])
        rec["case_links"] = sorted({urllib.parse.urljoin(final, h) for h in
                                    re.findall(r'href="(/lv/ierosinatas-un-izskatitas-lietas/[^"]+)"', art)})
        rec["pdf_links"] = sorted({urllib.parse.urljoin(final, h) for h in
                                   re.findall(r'href="([^"]*(?:/download|\.pdf)[^"]*)"', art, re.I)})
        rec.pop("note", None)


SI_START = {2026: 760}  # рік → перший номер для догортання (760 ≈ середина травня 2026); решта років — з № 1
SI_ZASTII_DNIV = 10     # стільки днів без жодної нової публікації — попередження
SI_PER_RUN = 300        # максимум PDF за запуск
SI_MISS_STOP = 6        # стільки 404 поспіль — кінець опублікованого
SI_MONTHS = {"januarja": 1, "februarja": 2, "marca": 3, "aprila": 4, "maja": 5, "junija": 6, "julija": 7,
             "avgusta": 8, "septembra": 9, "oktobra": 10, "novembra": 11, "decembra": 12}


def _si_text(raw: bytes) -> str:
    import io
    from pypdf import PdfReader  # noqa: потрібен лише для Словенії
    reader = PdfReader(io.BytesIO(raw))
    return "\n".join((pg.extract_text() or "") for pg in reader.pages[:40])


def src_si(seen: set):
    """Поточний рік; у січні спершу — публікації попереднього року, видані після останнього запуску."""
    try:
        import pypdf  # noqa: F401
    except ImportError:
        log("SI: пакет pypdf не встановлено — Словенію пропущено (див. команду запуску в шапці файлу)")
        return []
    now, out = datetime.now(), []
    if now.month == 1 and any(x.startswith(f"SI:{now.year - 1}:") for x in seen):
        out += _si_rik(seen, now.year - 1)
    return out + _si_rik(seen, now.year)


def _si_rik(seen: set, year: int):
    done = [int(x.split(":")[2]) for x in seen if x.startswith(f"SI:{year}:")]
    n = (max(done) + 1) if done else SI_START.get(year, 1)
    out, misses, fetched = [], 0, 0
    while misses < SI_MISS_STOP and fetched < SI_PER_RUN:
        url = f"https://pisrs.si/api/uradni-list/objava/u{year}{n:04d}.pdf"
        time.sleep(2)
        st, raw, _ = fetch(url, binary=True)
        if st == 404:
            misses += 1
            n += 1
            continue
        if st != 200 or raw[:4] != b"%PDF":
            log(f"SI: {url} — HTTP {st}, зупинка до наступного запуску")
            break
        misses, fetched = 0, fetched + 1
        out.append({"id": f"SI:{year}:{n}", "court": "SI", "kind": "службовий", "title": "", "date": "", "url": ""})
        try:
            text = _si_text(raw)
        except Exception as e:
            log(f"SI: не вдалося прочитати {url}: {type(e).__name__}")
            n += 1
            continue
        head = re.sub(r"[ \t]+", " ", text[:1500])
        m = re.search(r"((?:Delna )?[Oo]dločba)\s+(U-I-\d+/\d+(?:[^\n]{0,60}?U-I-\d+/\d+)*)", head)
        if m:
            pub = re.search(r"Z DNE (\d{1,2})\.\s*(\d{1,2})\.\s*(\d{4})", head)
            sej = re.search(r"na seji (\d{1,2})\.\s*([a-zčšž]+)\s+(\d{4})", text[:4000])
            date_pub = f"{pub[3]}-{int(pub[2]):02d}-{int(pub[1]):02d}" if pub else ""
            date_dec = f"{sej[3]}-{SI_MONTHS.get(sej[2], 0):02d}-{int(sej[1]):02d}" if sej and sej[2] in SI_MONTHS else ""
            nums = re.sub(r"\s+", " ", m.group(2)).strip()
            out.append({"id": f"SI:{nums}", "court": "SI", "kind": m.group(1), "title": f"{m.group(1)} {nums}",
                        "url": url, "date": date_dec or date_pub, "published": date_pub, "category": "Uradni list RS",
                        "rss_summary": "", "rss_fulltext": "", "pdf_links": [url], "page_text": text[:TEXT_LIMIT]})
        n += 1
    found = sum(1 for r in out if r["kind"] != "службовий")
    log(f"SI: {year} рік — переглянуто публікацій {fetched} (до № {n - 1}), рішень U-I {found}")
    return [r for r in out if r["kind"] == "службовий" or r.get("date", "") >= BACKFILL_SINCE]


def si_stan(state: dict, recs: list, now: datetime) -> dict:
    """Запис «SI:stan» для feed.json: коли востаннє з'явилася нова публікація і який номер останній."""
    nomery = [tuple(map(int, r["id"].split(":")[1:])) for r in recs if r.get("kind") == "службовий"]
    stan = state.get("_si_stan") or {"nova": now.isoformat(timespec="seconds"), "nomer": ""}
    if nomery:
        stan = {"nova": now.isoformat(timespec="seconds"), "nomer": "{}/{}".format(*max(nomery)[::-1])}
    state["_si_stan"] = stan
    dniv = (now - datetime.fromisoformat(stan["nova"])).days
    if dniv > SI_ZASTII_DNIV:
        log(f"SI: УВАГА — {dniv} дн. немає жодної нової публікації (остання — № {stan['nomer'] or 'невідомо'}); "
            "перевірити номер наступної публікації на pisrs.si")
    return {"id": "SI:stan", "court": "SI", "kind": "службовий", "title": "", "date": "", "url": "", **stan,
            "fetched_at": now.isoformat(timespec="seconds")}


def dzherelo_stan(code: str, state: dict, now: datetime) -> dict:
    """Запис «XX:stan» для feed.json: коли джерело востаннє відповіло і причина збою поточного запуску."""
    zaraz, zbii = now.isoformat(timespec="seconds"), ZBII.get(code, "")
    vdalo = state.get(f"_{code}_vdalo") if zbii else None
    state[f"_{code}_vdalo"] = vdalo = vdalo or zaraz      # перший запис за вже наявного збою — відлік від нього
    mynulo = now - datetime.fromisoformat(vdalo)
    if zbii and mynulo > timedelta(days=ZBII_DNIV):
        log(f"{code}: УВАГА — джерело не відповідає {mynulo.days} дн. ({zbii})")
    return {"id": f"{code}:stan", "court": code, "kind": "службовий", "title": "", "date": "", "url": "",
            "vdalo": vdalo, "zbii": zbii, "fetched_at": zaraz}


def refill(feed: list, limit: int = 25) -> int:
    """Донавантажити тексти сторінок для записів MD/LV, у яких їх немає (ліміт або збій попереднього запуску)."""
    n = 0
    for r in feed:
        if n >= limit:
            break
        if r.get("court") in ("MD", "LV") and not r.get("page_text") and r.get("url") and r.get("kind") != "службовий":
            time.sleep(PAUSE_SEC)
            if r["court"] == "MD":
                _md_page(r["url"], r.get("title", ""), r)
            else:
                _lv_page(r)
            n += 1
    return n


# ----------------------------------------------------------------- самооновлення
def onovyty() -> bool:
    """Замінити свій файл версією, що пройшла «Тести дайджесту». True — файл нової версії на місці, треба перезапуститися."""
    ZBII.pop("NAS", None)
    try:
        st, txt, _ = fetch(f"https://api.github.com/repos/{REPO}/actions/workflows/testy.yml/runs"
                           "?branch=main&event=push&status=success&per_page=20")
        if st != 200:
            raise RuntimeError(f"GitHub API: {prychyna(st)}")
        # лише push у main самого репозиторію: запуски з чужих копій (fork) чи ручні не враховуються
        runs = [r for r in json.loads(txt)["workflow_runs"]
                if r["event"] == "push" and r["head_branch"] == "main" and r["conclusion"] == "success"
                and r["head_repository"]["full_name"] == REPO]
        if not runs:
            raise RuntimeError("немає успішних запусків тестів")
        komit = max(runs, key=lambda r: r["run_number"])["head_sha"]
        if not re.fullmatch(r"[0-9a-f]{40}", komit):
            raise RuntimeError("неочікуваний номер коміту")
        st, raw, _ = fetch(f"https://raw.githubusercontent.com/{REPO}/{komit}/nas/court_collector.py", binary=True)
        if st != 200:
            raise RuntimeError(f"файл не завантажено: {prychyna(st)}")
        if hashlib.sha256(raw).hexdigest() == SVII_SHA:
            return False
        novyi = SVII_FAIL.with_name("court_collector.new.py")
        try:
            novyi.write_bytes(raw)
            r = subprocess.run([sys.executable, "-I", str(novyi), "--perevirka"], capture_output=True, text=True, timeout=60)
            m = re.fullmatch(r"OK (\S+)", r.stdout.strip())
            if r.returncode or not m:
                raise RuntimeError(f"версія {komit[:7]} не пройшла самоперевірку")
            shutil.copy2(SVII_FAIL, SVII_FAIL.with_name("court_collector.py.bak"))
            shutil.copymode(SVII_FAIL, novyi)
            try:
                os.replace(novyi, SVII_FAIL)
            except OSError:                       # файл змонтовано окремо — замінити вміст на місці
                SVII_FAIL.write_bytes(raw)
        finally:
            novyi.unlink(missing_ok=True)
        log(f"Оновлення: {VERSIIA} → {m[1]} (коміт {komit[:7]}), перезапуск")
        return True
    except Exception as e:  # збій оновлення не повинен зупиняти збір
        ZBII["NAS"] = str(e) if type(e) is RuntimeError else f"помилка {type(e).__name__}"
        log(f"Оновлення не вдалося: {ZBII['NAS']}; працює версія {VERSIIA}")
        return False


SOURCES = [("RO", src_ro), ("MD", src_md), ("LV", src_lv), ("SI", src_si)]


# ----------------------------------------------------------------- основний цикл
def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


SCHEMA = 6


def migrate(state: dict, feed: list) -> list:
    """Одноразово: версія 0.4 записала новинам Молдови дату оновлення сайту замість дати публікації."""
    if state.get("_schema", 0) >= SCHEMA:
        return feed
    kept, dropped, fixed = [], 0, 0
    for r in feed:
        if r.get("court") == "MD" and "libview" in r.get("id", "") and r.get("page_text"):
            d = _md_page_date(r["page_text"], r.get("title", ""))
            if not d or d < BACKFILL_SINCE:
                dropped += 1
                continue
            if r.get("date") != d:
                r["date"], fixed = d, fixed + 1
        kept.append(r)
    state["MD"] = [x for x in state.get("MD", []) if not x.startswith("MD:backfill")]
    state["_schema"] = SCHEMA
    log(f"Міграція стрічки: Молдова — виправлено дат {fixed}, вилучено записів поза періодом {dropped}; догортання буде повторено")
    return kept


def run_once() -> int:
    OUT.mkdir(exist_ok=True)
    state = load_json(STATE_FILE, {})
    feed = migrate(state, load_json(FEED_FILE, []))
    now = datetime.now(timezone.utc)
    new_all, stany = [], []
    for code, fn in SOURCES:
        seen = set(state.get(code, []))
        ZBII.pop(code, None)
        try:
            recs = fn(seen)
        except Exception as e:  # одне джерело не повинно зупиняти інші
            log(f"{code}: помилка {type(e).__name__}: {e}")
            ZBII[code] = f"помилка {type(e).__name__}"
            recs = []
        for r in recs:
            r["fetched_at"] = now.isoformat(timespec="seconds")
        new_all += recs
        state[code] = list(dict.fromkeys(list(seen) + [r["id"] for r in recs]))[-5000:]
        log(f"{code}: нових записів {len(recs)}")
        stany.append(si_stan(state, recs, now) if code == "SI" else dzherelo_stan(code, state, now))
        time.sleep(PAUSE_SEC)

    stany.append({**dzherelo_stan("NAS", state, now), "versiia": VERSIIA, "sha": SVII_SHA[:12]})

    service = [r for r in new_all if r.get("kind") == "службовий"]
    new_all = [r for r in new_all if r.get("kind") != "службовий"]
    for r in service:
        if r["id"] not in state.setdefault(r["court"], []):
            state[r["court"]].append(r["id"])
    cutoff = (now - timedelta(days=KEEP_DAYS)).isoformat()
    feed = [r for r in feed if r.get("fetched_at", "") >= cutoff]
    # прибрати з feed службові новини Молдови й Латвії, що потрапили туди до версії 0.4
    feed = [r for r in feed if not (r.get("court") == "MD" and (MD_SKIP.search(r.get("title", "")) or not MD_KEEP.search(r.get("title", ""))))
            and not (r.get("court") == "LV" and LV_SKIP.search(r.get("title", "")))]
    filled = refill(feed)
    if filled:
        log(f"Донавантажено тексти сторінок: {filled}")
    feed = [r for r in feed if not r.get("id", "").endswith(":stan")] + new_all + stany
    FEED_FILE.write_text(json.dumps(feed, ensure_ascii=False, indent=1), encoding="utf-8")
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    if new_all:
        p = OUT / f"new_{datetime.now():%Y%m%d_%H%M}.json"
        p.write_text(json.dumps(new_all, ensure_ascii=False, indent=1), encoding="utf-8")
        log(f"Збережено {len(new_all)} нових записів у {p.name}; у feed.json всього {len(feed)}")
    else:
        log(f"Нових записів немає; у feed.json всього {len(feed)}")
    return len(new_all)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--loop", type=float, default=0, help="повторювати кожні N годин")
    ap.add_argument("--bez-onovlennia", action="store_true", help="не оновлювати збирач з GitHub")
    ap.add_argument("--perevirka", action="store_true", help="лише перевірити, що файл запускається, і вивести версію")
    a = ap.parse_args()
    if a.perevirka:
        print("OK", VERSIIA)
        return 0
    if not a.loop:
        run_once()
        return 0
    while True:
        OUT.mkdir(exist_ok=True)
        if not a.bez_onovlennia and onovyty():
            os.execv(sys.executable, [sys.executable, str(SVII_FAIL)] + sys.argv[1:])
        try:
            run_once()
        except Exception as e:
            log(f"Неочікувана помилка: {type(e).__name__}: {e}")
        log(f"Наступний запуск через {a.loop} год.")
        time.sleep(a.loop * 3600)


if __name__ == "__main__":
    sys.exit(main())
