"""Спільні функції: HTTP, текст, дати, облік обсягів. Автор: В'ячеслав Плескач"""
import csv
import gzip
import html
import json
import re
import socket
import ssl
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
CACHE = ROOT / "cache"
UA = "Mozilla/5.0 (compatible; CourtMonitor/0.3; constitutional-courts-digest; personal legal research)"
TIMEOUT = 60
_last_hit: dict = {}


# Сайти, robots.txt яких забороняє автоматичне завантаження (Disallow: / для всіх; перевірено 26.12.2026):
# посилання на них показуємо, але сторінок і файлів скриптами не беремо
ROBOTS_ZABORONA = ("gerichtsentscheide.li", "gerichtsentscheidungen.li")


def robots_zaborona(url: str) -> bool:
    host = (urllib.parse.urlsplit(url or "").hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in ROBOTS_ZABORONA)


def polite(host: str, pause: float) -> None:
    t = _last_hit.get(host)
    if t is not None:
        wait = pause - (time.time() - t)
        if wait > 0:
            time.sleep(wait)
    _last_hit[host] = time.time()


def fetch(url: str, binary: bool = False, data=None, headers=None, pause: float = 1.5, retries: int = 1):
    """GET/POST. Повертає (status, body). status 0 — мережева помилка."""
    host = urllib.parse.urlsplit(url).netloc
    h = {"User-Agent": UA, "Accept": "*/*", "Accept-Encoding": "gzip, deflate"}
    if headers:
        h.update(headers)
    body = None
    if data is not None:
        body = data if isinstance(data, bytes) else json.dumps(data).encode("utf-8")
        h.setdefault("Content-Type", "application/json;charset=UTF-8")
    for attempt in range(retries + 1):
        polite(host, pause)
        try:
            req = urllib.request.Request(url, data=body, headers=h)
            with urllib.request.urlopen(req, timeout=TIMEOUT, context=ssl.create_default_context()) as r:
                raw = r.read(80_000_000)
                enc = (r.headers.get("Content-Encoding") or "").lower()
                if "gzip" in enc:
                    raw = gzip.decompress(raw)
                elif "deflate" in enc:
                    raw = zlib.decompress(raw)
                if binary:
                    return r.status, raw
                cs = r.headers.get_content_charset() or "utf-8"
                return r.status, raw.decode(cs, errors="ignore")
        except urllib.error.HTTPError as e:
            if e.code in (429, 502, 503, 504) and attempt < retries:
                time.sleep(10)
                continue
            return e.code, (b"" if binary else "")
        except (urllib.error.URLError, socket.timeout, ConnectionError, ssl.SSLError):
            if attempt < retries:
                time.sleep(5)
                continue
            return _curl(url, binary, body, h)
    return 0, (b"" if binary else "")


def _curl(url, binary, body, headers):
    """Запасний шлях через curl (деякі сервери скидають з'єднання з Python urllib)."""
    cmd = ["curl", "-sL", "--compressed", "-m", str(TIMEOUT), "-w", "\n%{http_code}"]
    for k, v in headers.items():
        if k.lower() != "accept-encoding":
            cmd += ["-H", f"{k}: {v}"]
    if body is not None:
        cmd += ["--data-binary", "@-"]
    cmd.append(url)
    try:
        r = subprocess.run(cmd, input=body, capture_output=True, timeout=TIMEOUT + 10)
    except (OSError, subprocess.TimeoutExpired):
        return 0, (b"" if binary else "")
    raw, _, code = r.stdout.rpartition(b"\n")
    status = int(code) if code.strip().isdigit() else 0
    return status, (raw if binary else raw.decode("utf-8", errors="ignore"))


BLOCK_RX = re.compile(r"<title>\s*Just a moment|Verifying your browser|One moment, please|challenge-platform|"
                      r"Attention Required! \| Cloudflare|Web Page Blocked|חסימת בקשה", re.I)


def blocked(text: str) -> bool:
    return bool(BLOCK_RX.search(text[:30000]))


def strip_html(fragment: str) -> str:
    s = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", fragment, flags=re.S | re.I)
    s = re.sub(r"<br\s*/?>|</p>|</div>|</li>|</h\d>|</tr>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t\xa0]+", " ", s)
    s = re.sub(r"\n\s*\n+", "\n", s)
    return s.strip()


def one_line(s: str) -> str:
    return re.sub(r"\s+", " ", strip_html(s or "")).strip()


def pdf_to_text(raw: bytes) -> str:
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
        f.write(raw)
        name = f.name
    try:
        out = subprocess.run(["pdftotext", "-layout", "-enc", "UTF-8", name, "-"], capture_output=True, timeout=180)
        txt = out.stdout.decode("utf-8", errors="ignore")
        if txt.strip():
            return txt
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        from pypdf import PdfReader
        return "\n".join((p.extract_text() or "") for p in PdfReader(name).pages)
    except Exception:
        return ""
    finally:
        Path(name).unlink(missing_ok=True)


MONTHS = {
    # fr, de, pt, ro, en, it
    "janvier": 1, "février": 2, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6, "juillet": 7, "août": 8,
    "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11, "décembre": 12, "decembre": 12,
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12,
    "ianuarie": 1, "februarie": 2, "martie": 3, "aprilie": 4, "iunie": 6, "iulie": 7, "septembrie": 9,
    "octombrie": 10, "noiembrie": 11, "decembrie": 12,
    # cs
    "ledna": 1, "února": 2, "března": 3, "dubna": 4, "května": 5, "června": 6, "července": 7, "srpna": 8,
    "září": 9, "října": 10, "listopadu": 11, "prosince": 12,
    # pt, it, de
    "janeiro": 1, "fevereiro": 2, "março": 3, "maio": 5, "junho": 6, "julho": 7, "agosto": 8, "setembro": 9,
    "outubro": 10, "dezembro": 12, "gennaio": 1, "febbraio": 2, "marzo": 3, "aprile": 4, "maggio": 5, "giugno": 6,
    "luglio": 7, "settembre": 9, "ottobre": 10, "dicembre": 12, "januar": 1, "februar": 2, "märz": 3, "juni": 6,
    "juli": 7, "oktober": 10, "dezember": 12,
}


def to_date(s: str):
    """Розпізнає типові формати дат → date або None."""
    s = (s or "").strip()
    if not s:
        return None
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return date(int(m[1]), int(m[2]), int(m[3]))
    m = re.search(r"(\d{1,2})[./-](\d{1,2})[./-](\d{4}|\d{2})\b", s)
    if m:
        y = int(m[3]) + (2000 if len(m[3]) == 2 else 0)
        try:
            return date(y, int(m[2]), int(m[1]))
        except ValueError:
            return None
    m = re.search(r"(\d{1,2})(?:er|\.)?\s+([A-Za-zÀ-ÿăâîșțÎȘȚčřžšěůúýáíéäöü]+)\s+(\d{4})", s)
    if m and m[2].lower() in MONTHS:
        return date(int(m[3]), MONTHS[m[2].lower()], int(m[1]))
    try:
        return parsedate_to_datetime(s).date()
    except (TypeError, ValueError):
        return None


def iso(d) -> str:
    return d.isoformat() if d else ""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ------------------------------------------------------------ облік обсягів і токенів
def est_tokens(text: str) -> int:
    """Груба оцінка токенів за символами з урахуванням письма."""
    if not text:
        return 0
    n = len(text)
    cyr = len(re.findall(r"[Ѐ-ӿ]", text))
    other = len(re.findall(r"[԰-֏֐-׿Ⴀ-ჿ]", text))  # вірменська, іврит, грузинська
    lat = n - cyr - other
    return int(lat / 3.6 + cyr / 2.6 + other / 1.8)


VYTRATY = DATA / "vytraty.csv"
VYTRATY_FIELDS = ["run_id", "chas", "etap", "sud", "id", "symvoly", "tokeny_oc", "prymitka"]


def log_cost(run_id: str, etap: str, sud: str = "", rid: str = "", text: str = "", symvoly=None, prymitka: str = "") -> None:
    DATA.mkdir(exist_ok=True)
    new = not VYTRATY.exists()
    with VYTRATY.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=VYTRATY_FIELDS, delimiter=";")
        if new:
            w.writeheader()
        n = len(text) if symvoly is None else symvoly
        w.writerow({"run_id": run_id, "chas": now_iso(), "etap": etap, "sud": sud, "id": rid,
                    "symvoly": n, "tokeny_oc": est_tokens(text) if symvoly is None else int(n / 3.4),
                    "prymitka": prymitka})


# ------------------------------------------------------------ JSONL
def read_jsonl(path: Path) -> list:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def write_jsonl(path: Path, rows: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    tmp.replace(path)


def safe_name(rid: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", rid)[:150]
