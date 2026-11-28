#!/usr/bin/env python3
"""
court_probe.py — тест доступності сайтів конституційних судів з домашньої IP.
Автор: В'ячеслав Плескач

Тільки стандартна бібліотека Python 3.8+, без сторонніх пакетів.
Кожну адресу запитує ОДИН раз звичайним HTTP-запитом (без емуляції браузера
і без обходу захисту від ботів), з паузою між запитами.

Результат:
  * таблиця в консолі;
  * файл probe_result_<дата>.json поруч зі скриптом (його потрібно надіслати мені).

Запуск:  python3 court_probe.py
"""
import gzip
import json
import re
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request
import zlib
from datetime import datetime
from pathlib import Path

UA = "Mozilla/5.0 (compatible; CourtMonitor/0.1; personal legal research)"
PAUSE_SEC = 3
TIMEOUT = 30

# (код суду, що перевіряємо, адреса)
TARGETS = [
    # --- Литва
    ("LT", "головна", "https://lrkt.lt/lt"),
    ("LT", "список актів", "https://lrkt.lt/lt/teismo-aktai/nutarimai-isvados-ir-sprendimai/138"),
    ("LT", "новини: підсумкові акти", "https://lrkt.lt/lt/apie-teisma/naujienos/baigiamieji-aktai/1334"),
    ("LT", "TAR (реєстр актів)", "https://www.e-tar.lt/portal/lt/"),
    ("LT", "TAR відкриті дані", "https://get.data.gov.lt/datasets/gov/lrsk/teises_aktai/:ns"),
    # --- Румунія
    ("RO", "RSS сайту", "https://www.ccr.ro/feed/"),
    ("RO", "пресрелізи", "https://www.ccr.ro/comunicate/"),
    ("RO", "Portal Legislativ API (WSDL)", "https://legislatie.just.ro/apiws/FreeWebService.svc?wsdl"),
    # --- Словенія
    ("SI", "головна", "https://www.us-rs.si/"),
    ("SI", "список рішень", "https://www.us-rs.si/sl/zadeve-in-odlocitve/odlocitve"),
    ("SI", "Uradni list RS", "https://www.uradni-list.si/"),
    # --- Ізраїль
    ("IL", "сайт Верховного суду", "https://supreme.court.gov.il/"),
    ("IL", "SharePoint REST (списки)", "https://supreme.court.gov.il/_api/web/lists?$select=Title,ItemCount&$top=100"),
    ("IL", "пошук рішень", "https://supremedecisions.court.gov.il/"),
    ("IL", "gov.il: Судова влада", "https://www.gov.il/he/Departments/the_judicial_authority"),
    # --- Ті, що з хмари працюють з перебоями
    ("MD", "RSS", "https://www.constcourt.md/rss_feed.php?l=ro"),
    ("LV", "новини", "https://www.satversmestiesa.lv/lv/jaunumi"),
    ("ZA", "SAFLII (дзеркало рішень)", "https://www.saflii.org/za/cases/ZACC/"),
    # --- Контроль: має працювати завжди
    ("AT", "контроль: RSS VfGH", "https://www.vfgh.gv.at/rss/rss_Feed.de.xml"),
]

CHALLENGE_MARKERS = [
    ("Cloudflare: Just a moment", r"<title>\s*Just a moment"),
    ("Cloudflare: Attention Required", r"Attention Required! \| Cloudflare"),
    ("Cloudflare challenge", r"challenge-platform|cf-chl-|cf_chl_"),
    ("Antibot: One moment", r"<title>\s*One moment, please"),
    ("WAF: Web Page Blocked", r"Web Page Blocked|The URL you requested has been blocked|Request Rejected"),
    ("Radware captcha", r"radware|perfdrive|validate\.perfdrive"),
    ("WAF: запит відхилено", r"The requested URL was rejected|חסימת בקשה|זוהתה פעילות בלתי מורשת|Client IP:\s*\d"),
    ("Потрібен JavaScript", r"JavaScript required|enable JavaScript|JavaScript אינו זמין|<title>\s*\{\{"),
]


def decode_body(raw: bytes, enc: str) -> bytes:
    enc = (enc or "").lower()
    try:
        if "gzip" in enc:
            return gzip.decompress(raw)
        if "deflate" in enc:
            return zlib.decompress(raw)
    except Exception:
        pass
    return raw


def probe(url: str) -> dict:
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml,application/json;q=0.9,*/*;q=0.8",
        "Accept-Language": "uk,en;q=0.8",
        "Accept-Encoding": "gzip, deflate",
    })
    t0 = time.time()
    res = {"url": url}
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT, context=ssl.create_default_context()) as r:
            raw = r.read(3_000_000)
            res["status"] = r.status
            res["final_url"] = r.geturl()
            res["server"] = r.headers.get("Server", "")
            body = decode_body(raw, r.headers.get("Content-Encoding", ""))
    except urllib.error.HTTPError as e:
        res["status"] = e.code
        res["server"] = e.headers.get("Server", "") if e.headers else ""
        try:
            body = decode_body(e.read(500_000), e.headers.get("Content-Encoding", "") if e.headers else "")
        except Exception:
            body = b""
    except (urllib.error.URLError, socket.timeout, ConnectionError, ssl.SSLError) as e:
        res["status"] = 0
        res["error"] = f"{type(e).__name__}: {getattr(e, 'reason', e)}"
        body = b""
    res["seconds"] = round(time.time() - t0, 1)
    text = body.decode("utf-8", errors="ignore")
    res["bytes"] = len(body)
    m = re.search(r"<title[^>]*>(.*?)</title>", text, re.S | re.I)
    res["title"] = re.sub(r"\s+", " ", m.group(1)).strip()[:90] if m else ""
    res["challenge"] = [name for name, rx in CHALLENGE_MARKERS if re.search(rx, text, re.I)]
    items = re.findall(r"<item[\s>]|<entry[\s>]", text)
    res["feed_items"] = len(items)
    if items:
        first = re.search(r"<item[\s>].*?<title[^>]*>(.*?)</title>.*?(?:<pubDate>(.*?)</pubDate>)?", text, re.S)
        if first:
            res["feed_first"] = re.sub(r"<!\[CDATA\[|\]\]>|\s+", " ", first.group(1)).strip()[:90]
    res["verdict"] = verdict(res)
    return res


def verdict(r: dict) -> str:
    if r.get("status") == 0:
        return "НЕДОСТУПНО (мережа)"
    if r["challenge"]:
        return "ЗАБЛОКОВАНО (" + r["challenge"][0] + ")"
    if r.get("status", 0) >= 400:
        return f"ПОМИЛКА HTTP {r['status']}"
    if r["bytes"] < 1500:
        return "ПІДОЗРІЛО: майже порожня відповідь"
    return "OK"


def main() -> int:
    started = datetime.now()
    print(f"Тест доступності з цієї мережі — {started:%Y-%m-%d %H:%M}\n")
    results = []
    for i, (court, what, url) in enumerate(TARGETS, 1):
        r = probe(url)
        r.update({"court": court, "what": what})
        results.append(r)
        extra = f" | RSS: {r['feed_items']} записів" if r["feed_items"] else ""
        print(f"[{i:02}/{len(TARGETS)}] {court} {what:<30} {r.get('status', 0):>3}  {r['verdict']}{extra}")
        if i < len(TARGETS):
            time.sleep(PAUSE_SEC)

    try:
        ext_ip = urllib.request.urlopen(
            urllib.request.Request("https://api.ipify.org", headers={"User-Agent": UA}), timeout=10
        ).read().decode()
    except Exception:
        ext_ip = "невідомо"

    out = {
        "run_at": started.isoformat(timespec="seconds"),
        "python": sys.version.split()[0],
        "public_ip_prefix": ".".join(ext_ip.split(".")[:2]) + ".x.x" if ext_ip.count(".") == 3 else ext_ip,
        "results": results,
    }
    path = Path(__file__).with_name(f"probe_result_{started:%Y%m%d_%H%M}.json")
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    ok = sum(1 for r in results if r["verdict"] == "OK")
    print(f"\nДоступно: {ok} з {len(results)}. Результат збережено: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
