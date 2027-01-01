"""
Збирачі кандидатів по судах. Автор: В'ячеслав Плескач

Кожна функція collect_XX(since, until) повертає список кандидатів:
  id, court, date, number, kind_orig, title_orig, url, doc_url, prefilter, reason, text_inline, source
prefilter:  merits — за формальними ознаками це рішення по суті щодо конституційності акта;
            check  — потрібна перевірка змісту (Claude вирішує, чи це контроль конституційності акта по суті);
            excluded — відсіяно (зберігається для журналу, на обробку не йде).
Правила відбору описано в Довіднику (Довідник.md).
"""
import html
import io
import json
import re
import time
import urllib.parse
import zipfile
from datetime import date, datetime, timedelta

from common import blocked, fetch, iso, one_line, strip_html, to_date

COURTS = {
    "AT": "Конституційний суд Австрії (VfGH)",
    "IT": "Конституційний суд Італії",
    "DE": "Федеральний конституційний суд Німеччини",
    "CZ": "Конституційний суд Чехії",
    "EE": "Державний суд Естонії (колегія конституційного нагляду)",
    "BA": "Конституційний суд Боснії і Герцеговини",
    "BG": "Конституційний суд Болгарії",
    "FR": "Конституційна рада Франції",
    "CA": "Верховний суд Канади",
    "ZA": "Конституційний суд ПАР",
    "PT": "Конституційний суд Португалії",
    "HR": "Конституційний суд Хорватії",
    "AZ": "Конституційний суд Азербайджану",
    "AM": "Конституційний суд Вірменії",
    "LI": "Державний суд Ліхтенштейну",
    "IL": "Верховний суд Ізраїлю (Вищий суд справедливості)",
    "NO": "Верховний суд Норвегії",
    "LT": "Конституційний суд Литви",
    "LV": "Конституційний суд Латвії",
    "MD": "Конституційний суд Молдови",
    "RO": "Конституційний суд Румунії",
    "SI": "Конституційний суд Словенії",
}


def cand(court, number, d, title, url, doc_url="", kind="", prefilter="check", reason="", text="", source="", lang=""):
    rid = f"{court}:{re.sub(r'\s+', ' ', number).strip()}"
    return {"id": rid, "court": court, "date": iso(d) if not isinstance(d, str) else d, "number": number.strip(),
            "kind_orig": kind, "title_orig": one_line(title)[:600], "url": url, "doc_url": doc_url or url,
            "prefilter": prefilter, "reason": reason, "text_inline": text, "source": source, "lang": lang}


POCHATOK = date(2026, 6, 1)    # з цієї дати рішення потрапляють до дайджесту


def in_range(d, since, until):
    return d is not None and since <= d <= until


# ---------------------------------------------------------------- Австрія: API RIS
def collect_AT(since, until):
    out, page, seen = [], 1, {}
    while True:
        url = ("https://data.bka.gv.at/ris/api/v2.6/Judikatur?Applikation=Vfgh"
               f"&EntscheidungsdatumVon={since}&EntscheidungsdatumBis={until}"
               f"&Entscheidungsart=Erkenntnis&DokumenteProSeite=OneHundred&Seitennummer={page}")
        st, txt = fetch(url, headers={"Accept": "application/json"})
        if st != 200:
            raise RuntimeError(f"RIS HTTP {st}")
        res = json.loads(txt)["OgdSearchResult"]["OgdDocumentResults"]
        refs = res.get("OgdDocumentReference") or []
        refs = refs if isinstance(refs, list) else [refs]
        for r in refs:
            j = r["Data"]["Metadaten"]["Judikatur"]
            gz = j.get("Geschaeftszahl", {}).get("item")
            gz = gz if isinstance(gz, str) else (gz[0] if gz else "")
            gz = gz.rstrip(",").strip()
            v = j.get("Vfgh", {})
            e = seen.setdefault(gz, {"leits": [], "url": "", "date": j.get("Entscheidungsdatum"),
                                     "normen": j.get("Normen", {}).get("item"), "schlag": j.get("Schlagworte", "")})
            if v.get("Leitsatz"):
                e["leits"].append(v["Leitsatz"].strip())
            et = (v.get("Entscheidungstexte") or {}).get("item")
            if isinstance(et, dict) and et.get("DokumentUrl"):
                e["url"] = et["DokumentUrl"]
            elif isinstance(et, list) and et:
                e["url"] = et[0].get("DokumentUrl", "")
        hits = int(res.get("Hits", {}).get("#text", 0))
        if page * 100 >= hits or not refs:
            break
        page += 1
    for gz, e in seen.items():
        m = re.match(r"([A-Z]+)\s*\d", gz)
        pref = m.group(1) if m else ""
        normen = e["normen"] if isinstance(e["normen"], list) else [e["normen"] or ""]
        text = "Leitsätze: " + " | ".join(dict.fromkeys(e["leits"])) + "\nNormen: " + "; ".join(normen) + \
               "\nSchlagworte: " + e["schlag"]
        if pref in ("G", "SV", "StV") or (pref == "V" and re.search(r"\bG\s*\d", gz)):
            pf, rs = "merits", f"Erkenntnis у справі {pref} (перевірка закону/договору)"
        elif pref == "V":
            pf, rs = "excluded", "V — перевірка законності постанови (ст. 139 B-VG), поза обсягом дайджесту"
        else:
            pf, rs = "excluded", f"Erkenntnis у справі {pref or '?'} — індивідуальна скарга чи інше провадження"
        out.append(cand("AT", gz, to_date(e["date"]), e["leits"][0] if e["leits"] else gz,
                        f"https://www.ris.bka.gv.at/Dokument.wxe?Abfrage=Vfgh&Dokumentnummer={e['url'].split('Dokumentnummer=')[-1]}"
                        if e["url"] else "", doc_url=_at_doc(e["url"]), kind="Erkenntnis", prefilter=pf, reason=rs,
                        text=text, source="RIS API", lang="de"))
    return out


def _at_doc(url):
    nr = url.split("Dokumentnummer=")[-1] if url else ""
    return f"https://ogd.ris.bka.gv.at/Dokumente/Vfgh/{nr}/{nr}.html" if nr else ""


def refilter(c: dict):
    """Правила обсягу дайджесту для вже зібраних кандидатів (повертає причину виключення або None)."""
    court, num, kind, title = c["court"], c.get("number", ""), c.get("kind_orig", ""), c.get("title_orig", "")
    if court == "AT" and num.startswith("V") and not re.search(r"\bG\s*\d", num):
        return "V — перевірка законності постанови (ст. 139 B-VG), поза обсягом дайджесту"
    if court == "CZ" and "ústavní stížnost" in kind:
        return "пленарний нález за конституційною скаргою, не контроль норм"
    if court == "EE" and re.search(r"toimingu peale|otsuse peale|[Vv]alimis", title):
        return "виборча скарга, не перевірка акта"
    if court == "HR" and "usud.hr" in c.get("source", ""):
        return "пресреліз usud.hr — замінено рішеннями з Narodne novine"
    if court == "FR" and kind == "LOM":
        return "LOM — розмежування компетенції заморських громад, поза обсягом"
    return None


# ---------------------------------------------------------------- Італія: відкриті дані
def collect_IT(since, until):
    st, raw = fetch("https://dati.cortecostituzionale.it/opendata/distribuzione/pronunce/P_json2001_oggi.zip",
                    binary=True, pause=0)
    if st != 200:
        raise RuntimeError(f"open data HTTP {st}")
    z = zipfile.ZipFile(io.BytesIO(raw))
    out = []
    for year in range(since.year, until.year + 1):
        names = [n for n in z.namelist() if f"_{year}_json" in n]
        if not names:
            continue
        inner = zipfile.ZipFile(io.BytesIO(z.read(names[0])))
        blob = inner.read(inner.namelist()[0])
        try:
            recs = json.loads(blob.decode("utf-8-sig"))
        except UnicodeDecodeError:
            recs = json.loads(blob.decode("cp1252"))
        recs = recs if isinstance(recs, list) else next(v for v in recs.values() if isinstance(v, list))
        for r in recs:
            dep = to_date(r.get("data_deposito", ""))
            if not in_range(dep, since, until):
                continue
            num = f"{r['numero_pronuncia']}/{r['anno_pronuncia']}"
            tip = r.get("tipologia_pronuncia")
            ep, dv = (r.get("epigrafe") or "").lower(), (r.get("dispositivo") or "").lower()
            if tip != "S":
                pf, rs = "excluded", "ordinanza"
            elif "legittimit" not in ep:
                pf, rs = "excluded", "інший вид провадження (конфлікт повноважень, референдум тощо)"
            elif re.search(r"illegittimit|non fondat", dv):
                pf, rs = "merits", "sentenza: illegittimità / non fondatezza"
            else:
                pf, rs = "excluded", "лише inammissibilità / restituzione atti"
            testo = r.get("testo") or ""
            i = testo.find("Considerato in diritto")
            text = "EPIGRAFE: " + html.unescape(r.get("epigrafe", "")) + "\nDISPOSITIVO: " + r.get("dispositivo", "") + \
                   "\nCONSIDERATO IN DIRITTO: " + (testo[i:] if i >= 0 else testo)
            url = f"https://www.cortecostituzionale.it/scheda-pronuncia/{r.get('ecli', '').replace(':', '%3A')}"
            out.append(cand("IT", "Sentenza " + num if tip == "S" else "Ordinanza " + num, to_date(r.get("data_decisione")),
                            r.get("epigrafe", "")[:400], url, kind="sentenza" if tip == "S" else "ordinanza",
                            prefilter=pf, reason=rs, text=text, source="dati.cortecostituzionale.it", lang="it")
                       | {"published": iso(dep), "ecli": r.get("ecli", "")})
    return out


# ---------------------------------------------------------------- Німеччина: пресрелізи BVerfG (bvgYY-NNN)
DE_MONTHS = {"januar": 1, "februar": 2, "märz": 3, "april": 4, "mai": 5, "juni": 6, "juli": 7, "august": 8,
             "september": 9, "oktober": 10, "november": 11, "dezember": 12}
DE_AZ = re.compile(r"(\d)\s*(Bv[A-Z])\s*(\d+)/(\d{2})")


def _de_date(s):
    m = re.search(r"(\d{1,2})\.\s*([A-Za-zä]+)\s+(\d{4})", s or "")
    if m and m.group(2).lower() in DE_MONTHS:
        return date(int(m.group(3)), DE_MONTHS[m.group(2).lower()], int(m.group(1)))
    return None


def _de_pm(yy, n):
    """Пресреліз BVerfG № n за рік 20yy → dict або None (404)."""
    url = f"https://www.bundesverfassungsgericht.de/SharedDocs/Pressemitteilungen/DE/20{yy}/bvg{yy}-{n:03d}.html"
    st, page = fetch(url, pause=1.0)
    if st != 200:
        return {"status": st, "url": url}
    h1 = one_line(strip_html((re.search(r"<h1[^>]*>(.*?)</h1>", page, re.S) or [0, ""])[1]))
    body = re.sub(r"<script.*?</script>|<style.*?</style>", "", page, flags=re.S)
    i = body.find("</h1>")
    text = one_line(strip_html(body[i:i + 40000])) if i > 0 else ""
    text = text.split("Zum Seitenanfang")[0]
    pm_date = _de_date((re.search(r"Datum:\s*vom\s*([^,|]+?\d{4})", text) or [0, ""])[1])
    dec = re.search(r"(Beschluss|Urteil)\s+vom\s+(\d{1,2}\.\s*[A-Za-zä]+\s+\d{4})\s*-\s*([^A-Z]*?\d\s*Bv[A-Z][^A-Za-z]{2,80})", text)
    links = [h for h in re.findall(r'href="([^"]+)"', page) if "/SharedDocs/Entscheidungen/" in h]
    return {"status": 200, "url": url, "title": h1, "text": text, "pm_date": pm_date,
            "kind": dec.group(1) if dec else "", "dec_date": _de_date(dec.group(2)) if dec else None,
            "az": [f"{a} {b} {c}/{d}" for a, b, c, d in DE_AZ.findall(dec.group(3))] if dec else [],
            "dec_url": links[0].split("?")[0] if links else ""}


WARNINGS = {}                  # код суду → опис збою, за якого збирач повернув лише частину знайденого (читає collect.py)
DE_NET_RETRIES = (20,)         # пауза (с) перед повтором пресрелізу після мережевої помилки чи 429/5xx
                               # (fetch уже сам повторює запит і пробує curl, тож один повтор достатній)
DE_NET_STOP = 6                # стільки пресрелізів поспіль з мережевими збоями — сайт недоступний, зупинка


def _de_pm_retry(yy, n):
    """_de_pm з повторами: мережева помилка (status 0), 429 і 5xx — тимчасові, 404 та інші 4xx — ні."""
    r = _de_pm(yy, n)
    for wait in DE_NET_RETRIES:
        if r["status"] == 0 or r["status"] == 429 or r["status"] >= 500:
            time.sleep(wait)
            r = _de_pm(yy, n)
        else:
            break
    return r


def _de_net_fail(r):
    return r["status"] == 0 or r["status"] == 429 or r["status"] >= 500


def collect_DE(since, until):
    out, failed = [], []
    for year in range(since.year, until.year + 1):
        yy = year % 100
        lo = since if since.year == year else date(year, 1, 1)
        # стартовий номер: оцінка за днем року, далі назад, доки пресреліз не старший за початок періоду
        n = max(1, int(lo.timetuple().tm_yday * 80 / 365) - 5)
        back_net = 0
        while n > 1:
            r = _de_pm_retry(yy, n)
            if _de_net_fail(r):
                back_net += 1
                if back_net >= DE_NET_STOP:
                    WARNINGS["DE"] = (f"bundesverfassungsgericht.de недоступний: {back_net} пресрелізів поспіль "
                                      f"не завантажено (останній bvg{yy}-{n:03d}, статус {r['status'] or 'мережа'})")
                    return out
            else:
                back_net = 0
            if r["status"] == 200 and r["pm_date"] and r["pm_date"] < lo:
                break
            n = max(1, n - 8)
        misses = net_run = 0
        while misses < 4 and n < 400:
            r = _de_pm_retry(yy, n)
            n += 1
            if _de_net_fail(r):
                # мережевий збій — не «пресрелізу немає»: не рахуємо як пропуск, але запам'ятовуємо
                failed.append(f"bvg{yy}-{n - 1:03d} ({r['status'] or 'мережа'})")
                net_run += 1
                if net_run >= DE_NET_STOP:
                    break
                continue
            net_run = 0
            if r["status"] != 200:
                misses += 1
                continue
            misses = 0
            d = r["dec_date"] or r["pm_date"]
            # BVerfG оприлюднює рішення через тижні після ухвалення: період перевіряємо і за датою рішення,
            # і за датою пресрелізу, інакше рішення, ухвалене до початку вікна, не потрапить у жоден запуск
            if not r["az"] or not (in_range(d, since, until) or in_range(r["pm_date"], since, until)):
                continue
            types = {a.split()[1] for a in r["az"]}
            low = (r["title"] + " " + r["text"][:1500]).lower()
            if "einstweilige anordnung" in low or "eilantrag" in low or types <= {"BvQ"}:
                pf, rs = "excluded", "тимчасовий захід (einstweilige Anordnung)"
            elif types & {"BvL", "BvF"}:
                pf, rs = "merits", "контроль норм (BvL — конкретний, BvF — абстрактний)"
            elif "BvR" in types:
                pf, rs = "check", "конституційна скарга — перевірити, чи оцінено конституційність закону"
            else:
                pf, rs = "excluded", f"{', '.join(sorted(types))} — спір органів, вибори тощо"
            number = r["az"][0] + (f" u. a." if len(r["az"]) > 1 else "")
            out.append(cand("DE", number, d, r["title"], r["dec_url"] or r["url"], doc_url=r["dec_url"] or r["url"],
                            kind=f"{r['kind']} ({', '.join(r['az'])})", prefilter=pf, reason=rs,
                            text="PRESSEMITTEILUNG: " + r["text"][:6000], source="bundesverfassungsgericht.de (пресрелізи)",
                            lang="de") | {"published": iso(r["pm_date"]) if r["pm_date"] else ""})
    if failed:
        # знайдене повертаємо, а збій показуємо в підсумку collect.py як помилку суду (привід для повтору --courts DE)
        WARNINGS["DE"] = (f"мережеві збої bundesverfassungsgericht.de: {len(failed)} пресрелізів не завантажено "
                          f"({', '.join(failed[:6])}{' …' if len(failed) > 6 else ''})")
    return out


# ---------------------------------------------------------------- Німеччина: RSS rechtsprechung-im-internet
def collect_DE_rii(since, until):
    st, txt = fetch("https://www.rechtsprechung-im-internet.de/jportal/docs/feed/bsjrs-bverfg.xml")
    if st != 200:
        raise RuntimeError(f"rii HTTP {st}")
    out = []
    for it in re.findall(r"<item>(.*?)</item>", txt, re.S):
        g = lambda k: html.unescape(re.sub(r"<!\[CDATA\[|\]\]>", "", (re.search(f"<{k}[^>]*>(.*?)</{k}>", it, re.S) or [0, ""])[1])).strip()
        title, desc, link = one_line(g("title")), one_line(g("description")), g("link")
        m = re.search(r"BVerfG (.+?), (\w[\w-]*) vom (\d\d\.\d\d\.\d{4}), (.+)$", title)
        if not m:
            continue
        body, kind, d, az = m.group(1), m.group(2), to_date(m.group(3)), m.group(4)
        if not in_range(d, since, until):
            continue
        if "Kammer" in body:
            pf, rs = "excluded", "рішення палати (Kammer) — неприйняття / тимчасовий захід"
        elif re.search(r"BvC|BvQ", az) or "Einstweilige" in kind:
            pf, rs = "excluded", "виборча скарга / тимчасовий захід"
        elif re.search(r"BvL|BvF", az):
            pf, rs = "merits", "сенат, конкретний/абстрактний контроль норм"
        else:
            pf, rs = "check", "сенат, конституційна скарга чи інше — перевірити, чи оцінювався закон"
        out.append(cand("DE", az.split(",")[0].strip(), d, desc or title, link, kind=f"{body}, {kind}",
                        prefilter=pf, reason=rs, text=desc, source="rechtsprechung-im-internet.de RSS", lang="de")
                   | {"az_all": az})
    return out


# ---------------------------------------------------------------- Чехія: тижневі зведення нálezів
def collect_CZ(since, until):
    out, urls = [], set()
    st, rss = fetch("https://www.usoud.cz/rss")
    if st == 200:
        urls |= set(re.findall(r"<link>(https://www\.usoud\.cz/aktualne/souhrn-nalezu[^<]+)</link>", rss))
    # тижні між since і until (і пари тижнів «45-a-46»)
    d = since
    while d <= until + timedelta(days=14):
        y, w, _ = d.isocalendar()
        urls.add(f"https://www.usoud.cz/aktualne/souhrn-nalezu-vyhlasenych-v-{w}-tydnu-roku-{y}")
        urls.add(f"https://www.usoud.cz/aktualne/souhrn-nalezu-vyhlasenych-v-{w}-a-{w + 1}-tydnu-roku-{y}")
        d += timedelta(days=7)
    seen = set()
    for u in sorted(urls):
        st, page = fetch(u, pause=1.0)
        if st != 200:
            continue
        pdate = to_date((re.search(r"(\d{1,2}\.\s*\w+\s+20\d\d)|(\d{1,2}\. \d{1,2}\. 20\d\d)", strip_html(page)) or [""])[0])
        text = strip_html(re.sub(r"<script.*?</script>|<style.*?</style>", "", page, flags=re.S))
        for blk in re.split(r"(?=Spisová značka:)", text)[1:]:
            m = re.match(r"Spisová značka:\s*([^\n]+?)\s+Soudce", blk.replace("\n", " "))
            if not m:
                continue
            sz = m.group(1).strip()
            if sz in seen:
                continue
            seen.add(sz)
            typ = (re.search(r"Typ řízení:\s*([^\n]+?)\s+(?:Rozhodnutí|Právní věta)", blk.replace("\n", " ")) or [0, ""])[1]
            veta = one_line(blk.split("Právní věta:", 1)[-1])[:2500] if "Právní věta:" in blk else ""
            if sz.startswith("Pl. ÚS") and "-st" not in sz and "ústavní stížnost" not in typ:
                pf, rs = "merits", "пленарний нález (контроль норм)"
            else:
                pf, rs = "excluded", "нález сенату за конституційною скаргою / становисько"
            sznal = sz.replace("Pl. ÚS ", "Pl-").replace(". ÚS ", "-").replace("/", "-").replace(" ", "")
            nal = f"https://nalus.usoud.cz/Search/GetText.aspx?sz={sznal}_1"
            out.append(cand("CZ", sz, pdate, veta[:400] or typ, u, doc_url=nal, kind=f"nález; {typ}",
                            prefilter=pf, reason=rs, text=f"Typ řízení: {typ}\nPrávní věta: {veta}",
                            source="usoud.cz souhrn nálezů", lang="cs") | {"date_note": "дата зведення, не рішення"})
    return [c for c in out if c["date"] and since <= to_date(c["date"]) <= until + timedelta(days=14)]


# ---------------------------------------------------------------- Естонія: пошук RIK
def collect_EE(since, until):
    url = (f"https://rikos.rik.ee/?asjaNr=5-&otsuseKpalgus={since:%d.%m.%Y}&otsuseKpLopp={until:%d.%m.%Y}"
           "&pageSize=100&sortVaartus=LahendiKuulutamiseAeg")
    st, page = fetch(url)
    if st != 200:
        raise RuntimeError(f"RIK HTTP {st}")
    out = []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", page, re.S):
        cells = [one_line(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
        if len(cells) < 3 or not re.match(r"\d\d\.\d\d\.\d{4}", cells[0]):
            continue
        d, nr, sisu = to_date(cells[0]), cells[1], cells[2]
        kind = sisu.split("|")[0].strip()
        if kind.lower().startswith("kohtuotsus") and re.search(r"toimingu peale|otsuse peale|[Vv]alimis", sisu):
            pf, rs = "excluded", "виборча скарга, не перевірка акта"
        elif kind.lower().startswith("kohtuotsus"):
            pf, rs = "merits", "kohtuotsus (рішення по суті)"
        else:
            pf, rs = "excluded", f"{kind} (ухвала)"
        q = urllib.parse.quote(nr, safe="")
        out.append(cand("EE", nr, d, sisu, f"https://www.riigikohus.ee/et/lahendid/?asjaNr={q}",
                        doc_url=f"https://rikos.rik.ee/?asjaNr={q}", kind=kind, prefilter=pf, reason=rs,
                        source="rikos.rik.ee", lang="et"))
    return out


# ---------------------------------------------------------------- Боснія і Герцеговина: API сайту
def collect_BA(since, until):
    st, txt = fetch(f"https://www.ustavnisud.ba/bs/api/odluke?dos={since:%m.%d.%Y}.&doe={until:%m.%d.%Y}.&sp=DatumDesc&submit=1",
                    headers={"Accept": "application/json"})
    if st != 200:
        raise RuntimeError(f"API HTTP {st}")
    out = []
    for x in json.loads(txt).get("items", []):
        d = to_date(x.get("date", ""))
        if not in_range(d, since, until):
            continue
        if x.get("item_type") != "U":
            continue  # AP — апеляції на рішення судів; не потрапляють навіть у журнал (сотні на місяць)
        meritum = x.get("decision_type") == "Odluka o meritumu"
        kw = "; ".join(k["title"] for k in x.get("keywords", []))
        inf = "; ".join(k["title"] for k in x.get("infringement", []))
        ninf = "; ".join(k["title"] for k in x.get("not_infringement", []))
        out.append(cand("BA", x["case_number"], d, f"{x.get('title', '')} — {kw}",
                        "https://www.ustavnisud.ba/bs/odluke?bp=" + urllib.parse.quote(x["case_number"]),
                        doc_url="https://www.ustavnisud.ba" + x.get("url", ""), kind=x.get("decision_type", ""),
                        prefilter="merits" if meritum else "excluded",
                        reason="U-справа, odluka o meritumu" if meritum else x.get("decision_type", ""),
                        text=f"Ključne riječi: {kw}\nPovreda: {inf}\nNema povrede: {ninf}", source="ustavnisud.ba API",
                        lang="bs"))
    return out


# ---------------------------------------------------------------- Болгарія: повідомлення у справах
def collect_BG(since, until, start_id=1380):
    st, lst = fetch("https://www.constcourt.bg/bg/messages")
    ids = [int(i) for i in re.findall(r"messages-(\d+)", lst)]
    top = max(ids) if ids else start_id
    out = []
    for n in range(start_id, top + 1):
        st, page = fetch(f"https://www.constcourt.bg/bg/messages-{n}", pause=1.0)
        if st != 200:
            continue
        text = strip_html(re.sub(r"<script.*?</script>|<style.*?</style>", "", page, flags=re.S))
        m = re.search(r"Конституционният съд се произнесе с решение по конституционно дело №\s*(\d+)/(\d{4})", text)
        if not m:
            continue
        d = to_date((re.search(r"(\d{2}-\d{2}-\d{4})", text) or [""])[0])
        if not in_range(d, since, until):
            continue
        act = re.findall(r'href="\.\./bg/(act-\d+)"', page)
        i = text.find(m.group(0))
        body = text[i:i + 6000]
        out.append(cand("BG", f"к.д. №{m.group(1)}/{m.group(2)}", d, body[:400], f"https://www.constcourt.bg/bg/messages-{n}",
                        doc_url=f"https://www.constcourt.bg/bg/{act[0]}" if act else "", kind="решение",
                        prefilter="check", reason="рішення у конституційній справі — перевірити, чи це контроль акта (а не тлумачення)",
                        text=body, source="constcourt.bg messages", lang="bg"))
    return out


# ---------------------------------------------------------------- Франція: перелік рішень за рік
FR_TYPES = {"QPC", "DC", "LP"}  # LOM — розмежування компетенції заморських громад, поза обсягом


def collect_FR(since, until):
    out, seen = [], set()
    for year in range(since.year, until.year + 1):
        for p in range(0, 15):
            st, page = fetch(f"https://www.conseil-constitutionnel.fr/les-decisions/annee/{year}?page={p}", pause=1.0)
            if st != 200:
                break
            found = re.findall(r'href="(/decision/\d{4}/(\d{4})([\d_]+)([A-Z]+)\.htm)"[^>]*>(.*?)</a>', page, re.S)
            if not found:
                break
            new = 0
            for href, y, num, typ, label in found:
                if href in seen:
                    continue
                seen.add(href)
                new += 1
                lab = one_line(label)
                d = to_date(re.sub(r"(\d)(er)\b", r"\1", lab))
                if not in_range(d, since, until):
                    continue
                number = f"{y}-{num.replace('_', '/')} {typ}"
                if typ in FR_TYPES:
                    pf, rs = "merits", f"{typ} — контроль конституційності"
                else:
                    pf, rs = "excluded", f"{typ} — вибори, делегалізація чи інше"
                out.append(cand("FR", number, d, lab, "https://www.conseil-constitutionnel.fr" + href, kind=typ,
                                prefilter=pf, reason=rs, source="conseil-constitutionnel.fr", lang="fr"))
            if not new:
                break
    return out


# ---------------------------------------------------------------- Канада: RSS Lexum
def collect_CA(since, until):
    st, txt = fetch("https://decisions.scc-csc.ca/scc-csc/scc-csc/en/rss.do")
    if st != 200:
        raise RuntimeError(f"Lexum HTTP {st}")
    out = []
    for it in re.findall(r"<item>(.*?)</item>", txt, re.S):
        g = lambda k: html.unescape(re.sub(r"<!\[CDATA\[|\]\]>", "", (re.search(f"<{k}[^>]*>(.*?)</{k}>", it, re.S) or [0, ""])[1])).strip()
        title, desc, link = one_line(g("title")), one_line(g("description")), g("link")
        m = re.search(r"^(.*) - (\d{4} SCC \d+)(?: - .*)? - (\d{4}-\d\d-\d\d)$", title)
        if not m or "New document published" not in desc:
            continue
        d = to_date(m.group(3))
        if not in_range(d, since, until):
            continue
        if "Constitutional law" in desc:
            pf, rs = "check", "Constitutional law — перевірити, чи оцінювалась конституційність закону"
        else:
            pf, rs = "excluded", desc.split("New document")[0].strip() or "без позначки галузі"
        # повний текст рішення Lexum віддає лише у вбудованому фреймі (?iframe=true); сторінка item — оболонка
        out.append(cand("CA", m.group(2), d, m.group(1), link, doc_url=link.split("?")[0] + "?iframe=true",
                        kind="judgment", prefilter=pf, reason=rs, text=desc, source="decisions.scc-csc.ca RSS", lang="en"))
    return out


# ---------------------------------------------------------------- ПАР: сайт + архів DSpace
ZA_KW = re.compile(r"constitutional (in)?validity|unconstitutional|constitutionally invalid|confirmation of (an |the )?order"
                   r"|declaration of (constitutional )?invalidity|inconsistent with the Constitution|section 172", re.I)


def _za_item(handle_url):
    if "/items/" in handle_url:  # нові сторінки «recent judgments» посилаються на запис архіву за UUID
        uuid = handle_url.rstrip("/").rsplit("/", 1)[-1]
        st, txt = fetch(f"https://collections.concourt.org.za/server/api/core/items/{uuid}", headers={"Accept": "application/json"})
    else:
        pid = handle_url.split("hdl.handle.net/")[-1]
        st, txt = fetch(f"https://collections.concourt.org.za/server/api/pid/find?id={pid}", headers={"Accept": "application/json"})
    if st != 200:
        return None
    item = json.loads(txt)
    md = item.get("metadata", {})
    g = lambda k: (md.get(k) or [{"value": ""}])[0]["value"]
    doc = g("dc.link.judgment") or _za_bitstream(item.get("uuid") or item.get("id", ""))
    return {"title": g("dc.title"), "date": g("dc.date.judgment"), "cit": g("dc.identifier.citation"),
            "case": g("dc.identifier.casenumber"), "syn": g("dc.concourt.synopsis"), "pdf": doc,
            "judge": g("dc.contributor.judge"), "handle": handle_url}


def _za_bitstream(uuid):
    """Повний текст рішення в архіві DSpace: спершу витягнутий текст (пакет TEXT), інакше PDF (ORIGINAL)."""
    if not uuid:
        return ""
    st, txt = fetch(f"https://collections.concourt.org.za/server/api/core/items/{uuid}/bundles",
                    headers={"Accept": "application/json"})
    if st != 200:
        return ""
    bundles = {b["name"]: b["_links"]["bitstreams"]["href"] for b in json.loads(txt).get("_embedded", {}).get("bundles", [])}
    for name in ("TEXT", "ORIGINAL"):
        if name in bundles:
            st, txt = fetch(bundles[name], headers={"Accept": "application/json"})
            if st == 200:
                bs = json.loads(txt).get("_embedded", {}).get("bitstreams", [])
                if bs:
                    return f"https://collections.concourt.org.za/server/api/core/bitstreams/{bs[0]['id']}/content"
    return ""


def collect_ZA(since, until):
    handles, za_summaries = set(), {}
    st, page = fetch("https://www.concourt.org.za/index.php/decisions-and-case-flow/recent-judgments?limit=0")
    for href in set(re.findall(r'href="(/index.php/decisions-and-case-flow/recent-judgments/[^"]+)"', page)):
        st2, p2 = fetch("https://www.concourt.org.za" + href, pause=1.0)
        handles |= set(re.findall(r'(https?://hdl\.handle\.net/[\d.]+/\d+)', p2))
        handles |= set(re.findall(r'(https://collections\.concourt\.org\.za/items/[0-9a-f-]{36})', p2))
        # пояснювальна записка для ЗМІ (Media Summary) на сторінці — у текст кандидата
        ms = re.search(r'itemprop="articleBody"(.*?)</div>\s*</div>', p2, re.S)
        if ms:
            za_summaries[href] = one_line(strip_html(ms.group(1)))[:6000]
    q = urllib.parse.quote(f'"{since.year}] ZACC"')
    st, txt = fetch("https://collections.concourt.org.za/server/api/discover/search/objects?scope=e988cf96-24bb-429b-82c4-446ac5679822"
                    f"&dsoType=ITEM&query={q}&size=100", headers={"Accept": "application/json"})
    if st == 200:
        for o in json.loads(txt)["_embedded"]["searchResult"]["_embedded"]["objects"]:
            md = o["_embedded"]["indexableObject"]["metadata"]
            for v in md.get("dc.identifier.uri", []):
                handles.add(v["value"])
    out = []
    for h in sorted(handles):
        it = _za_item(h)
        if not it:
            continue
        d = to_date(it["date"])
        if not in_range(d, since, until):
            continue
        syn = it["syn"]
        media = next((v for v in za_summaries.values() if it["cit"] and it["cit"] in v), "")
        # рішень ≈30 на рік, тож відсіює Claude за записою для ЗМІ: позначка лише підказує
        pf, rs = ("check", "у синопсисі чи записці для ЗМІ — конституційна (не)дійсність акта") if ZA_KW.search(syn + " " + media) else \
                 ("check", "явних ознак перевірки конституційності акта немає — ймовірно exclude, перевірити за записою для ЗМІ")
        out.append(cand("ZA", it["cit"] or it["case"], d, it["title"], h, doc_url=it["pdf"], kind="judgment",
                        prefilter=pf, reason=rs, text=f"Synopsis: {syn}\nJudge: {it['judge']}\nCase: {it['case']}"
                        + (f"\nMedia summary: {media}" if media else ""),
                        source="concourt.org.za / collections", lang="en"))
    return out


# ---------------------------------------------------------------- Португалія: переліки acórdãos
PT_KINDS = re.compile(r"Recurso|Preventiv|Sucessiv|Fiscaliza|Omiss", re.I)
PT_MERITS = re.compile(r"julgar inconstitucional|julga inconstitucional|não julgar inconstitucional|declarar,? com força "
                       r"obrigatória geral|pronunciar-se pela (não )?inconstitucionalidade|não declarar a inconstitucionalidade"
                       r"|julgar (organicamente |materialmente |formalmente )?inconstitucional", re.I)


def collect_PT(since, until):
    out = []
    for year in range(since.year, until.year + 1):
        for start in range(1, 2001, 100):
            u = f"https://www.tribunalconstitucional.pt/tc/acordaos/{year}{start:04d}-{start + 99:04d}.html"
            st, raw = fetch(u, binary=True, pause=1.0)
            if st != 200:
                break
            page = raw.decode("latin-1", errors="ignore") if b"charset=iso" in raw[:3000].lower() else raw.decode("utf-8", "ignore")
            rows = re.findall(r"<tr[^>]*>(.*?)</tr>", page, re.S)
            n_rows = 0
            for r in rows:
                c = [one_line(x) for x in re.findall(r"<td[^>]*>(.*?)</td>", r, re.S)]
                if len(c) < 5 or not re.match(r"\d+/\d\d", c[0]):
                    continue
                n_rows += 1
                d = to_date(c[4])
                if not in_range(d, since, until):
                    continue
                num, proc, form, esp = c[0], c[1], c[2], c[3]
                link = re.search(r'href="([^"]*acordaos/\d+\.html)"', r)
                href = urllib.parse.urljoin(u, link.group(1)) if link else \
                    f"https://www.tribunalconstitucional.pt/tc/acordaos/{year}{int(num.split('/')[0]):04d}.html"
                if form.startswith("Conf") or not PT_KINDS.search(esp):
                    continue  # конференції, рекламації, партії, фінансування — не журналюємо (сотні)
                st2, raw2 = fetch(href, binary=True, pause=1.0)
                t2 = strip_html(raw2.decode("latin-1", "ignore") if b"charset=iso" in raw2[:3000].lower() else raw2.decode("utf-8", "ignore"))
                flat = re.sub(r"\s+", " ", t2)
                k = max(flat.rfind("Decisão"), flat.rfind("DECISÃO"), flat.rfind("Pelo exposto"))
                dec = flat[k:k + 2500] if k > 0 else ""
                if PT_MERITS.search(dec):
                    pf, rs = "merits", "рішення про (не)конституційність норми"
                else:
                    pf, rs = "excluded", "не conhecer / інше процесуальне рішення"
                out.append(cand("PT", f"Acórdão {num}", d, f"{esp}; {form}; processo {proc}", href, kind=f"{esp} ({form})",
                                prefilter=pf, reason=rs, text="DECISÃO: " + dec, source="tribunalconstitucional.pt", lang="pt"))
            if n_rows == 0:
                break
    return out


# ---------------------------------------------------------------- Хорватія: Narodne novine (офіційний вісник)
HR_TITLE = re.compile(r"Odluka(?: i Rje[šs]enje)? Ustavnog suda Republike Hrvatske broj:?\s*(.+?)\s+od\s+(\d{1,2}\.\s*\w+\s+\d{4})")


def _nn_issue(year, n):
    url = (f"https://narodne-novine.nn.hr/search.aspx?sortiraj=4&kategorija=1&godina={year}&broj={n}"
           "&rpp=200&qtype=1&pretraga=da")
    st, page = fetch(url, pause=1.0)
    items = []
    for blk in page.split('<div class="searchListItem">')[1:]:
        a = re.search(r'<a href="(/clanci/sluzbeni/[\d_]+\.html)"[^>]*>(.*?)</a>', blk, re.S)
        nd = re.search(r'official-number-and-date">([^<]+)<', blk)
        if a:
            items.append({"href": "https://narodne-novine.nn.hr" + a.group(1),
                          "title": one_line(strip_html(re.sub(r'<span class="score".*?</span>', "", a.group(2), flags=re.S))), "nd": one_line(nd.group(1)) if nd else ""})
    d = to_date(items[0]["nd"]) if items else None
    return st, items, d


def collect_HR(since, until):
    out = []
    for year in range(since.year, until.year + 1):
        lo = since if since.year == year else date(year, 1, 1)
        n = max(1, int(lo.timetuple().tm_yday * 140 / 365) - 6)
        while n > 1:
            st, items, d = _nn_issue(year, n)
            if d and d < lo:
                break
            n = max(1, n - 8)
        empty = 0
        while empty < 3 and n < 400:
            st, items, d = _nn_issue(year, n)
            n += 1
            if not items:
                empty += 1
                continue
            empty = 0
            for it in items:
                m = HR_TITLE.search(it["title"])
                if not m:
                    continue
                nums, dec = m.group(1), _hr_date(m.group(2))
                if not re.search(r"\bU-I-\d", nums):
                    continue  # U-II (підзаконні акти), U-III (конституційні скарги) тощо — поза обсягом
                if not in_range(dec, since, until):
                    continue
                first = re.search(r"U-I-\d+/\d{4}", nums).group(0)
                number = first + (" i dr." if "," in nums or " i dr" in nums else "")
                out.append(cand("HR", number, dec, it["title"], it["href"], doc_url=it["href"],
                                kind="Odluka" + (" i Rješenje" if "Rje" in it["title"] else ""), prefilter="merits",
                                reason="odluka Ustavnog suda у справі U-I (контроль закону)",
                                text=f"{it['title']}\n{it['nd']}", source="narodne-novine.nn.hr", lang="hr")
                           | {"published": iso(d) if d else ""})
    return out


# ---------------------------------------------------------------- Хорватія: пресрелізи на головній
def collect_HR_usud(since, until):
    st, page = fetch("https://www.usud.hr/")
    out = []
    for href, label in re.findall(r'href="([^"]*Priop[^"]*\.pdf)"[^>]*>(.*?)</a>', page, re.S):
        lab = one_line(label)
        d = to_date(re.sub(r"(\d+)\.\s*(\d+)\.\s*(\d{4})", r"\1.\2.\3", lab)) or _hr_date(lab)
        if not in_range(d, since, until):
            continue
        url = urllib.parse.urljoin("https://www.usud.hr/", href)
        out.append(cand("HR", "Priopćenje " + iso(d) + (" " + str(len(out) + 1) if out else ""), d, lab, url, kind="priopćenje",
                        prefilter="check", reason="пресреліз — перевірити, чи йдеться про рішення U-I по суті",
                        source="usud.hr (пресрелізи)", lang="hr"))
    return out


HR_MONTHS = {"siječnja": 1, "veljače": 2, "ožujka": 3, "travnja": 4, "svibnja": 5, "lipnja": 6, "srpnja": 7,
             "kolovoza": 8, "rujna": 9, "listopada": 10, "studenoga": 11, "studenog": 11, "prosinca": 12}


def _hr_date(s):
    m = re.search(r"(\d{1,2})\.\s*(\w+)\s+(\d{4})", s)
    if m and m.group(2).lower() in HR_MONTHS:
        return date(int(m.group(3)), HR_MONTHS[m.group(2).lower()], int(m.group(1)))
    return None


# ---------------------------------------------------------------- Азербайджан
def collect_AZ(since, until):
    out = []
    for p in range(1, 6):
        st, page = fetch(f"https://www.constcourt.gov.az/az/decisions?page={p}" if p > 1 else
                         "https://www.constcourt.gov.az/az/decisions", pause=1.0)
        L = re.findall(r'href="https://www\.constcourt\.gov\.az/az/decision/(\d+)"[^>]*>(.*?)</a>', page, re.S)
        if not L:
            break
        oldest = None
        for i, tx in L:
            lab = one_line(tx)
            d = to_date(lab[:10].rstrip("."))
            oldest = d if (oldest is None or (d and d < oldest)) else oldest
            if not in_range(d, since, until):
                continue
            pf = "excluded" if "QƏRARDAD" in lab.upper() else "merits"
            out.append(cand("AZ", f"decision/{i}", d, lab, f"https://www.constcourt.gov.az/az/decision/{i}",
                            kind="Qərardad" if pf == "excluded" else "Qərar", prefilter=pf,
                            reason="ухвала за скаргою" if pf == "excluded" else "постанова Пленуму по суті",
                            source="constcourt.gov.az", lang="az"))
        if oldest and oldest < since:
            break
    return out


# ---------------------------------------------------------------- Вірменія
AM_MONTHS = {"հունվարի": 1, "փետրվարի": 2, "մարտի": 3, "ապրիլի": 4, "մայիսի": 5, "հունիսի": 6, "հուլիսի": 7,
             "օգոստոսի": 8, "սեպտեմբերի": 9, "հոկտեմբերի": 10, "նոյեմբերի": 11, "դեկտեմբերի": 12}


def collect_AM(since, until):
    out = []
    for p in range(1, 8):
        st, page = fetch("https://www.concourt.am/decisions/cc-decision/" + (f"?page={p}" if p > 1 else ""), pause=1.0)
        if st != 200:
            break
        s = re.sub(r"<script.*?</script>|<style.*?</style>", "", page, flags=re.S)
        chunks = re.split(r'(?=href="/decision/decisions/[^"]+\.pdf")', s)[1:]
        if not chunks:
            break
        oldest = None
        for ch in chunks:
            pdf = re.match(r'href="([^"]+)"', ch).group(1)
            prev = s[:s.find(pdf)][-1500:]
            dates = re.findall(r"(\d{1,2}) (\w+) (\d{4})թ", strip_html(prev))
            d = None
            if dates:
                dd, mm, yy = dates[-1]
                if mm in AM_MONTHS:
                    d = date(int(yy), AM_MONTHS[mm], int(dd))
            num = re.search(r"(?i)sdv-(\d+)", pdf)
            title_m = re.search(r"ՍԴՈ\s*-\s*\d+\s*(.{20,600}?)(?:\d{1,2} \w+ \d{4}թ|$)", strip_html(ch[:4000]).replace("\n", " "))
            oldest = d if (oldest is None or (d and d < oldest)) else oldest
            if not in_range(d, since, until):
                continue
            out.append(cand("AM", f"ՍԴՈ-{num.group(1) if num else pdf}", d, title_m.group(1) if title_m else "",
                            "https://www.concourt.am/decisions/cc-decision/", doc_url="https://www.concourt.am" + pdf,
                            kind="որոշում", prefilter="merits", reason="рішення Конституційного суду по суті",
                            source="concourt.am", lang="hy"))
        if oldest and oldest < since:
            break
    return out


# ---------------------------------------------------------------- Ліхтенштейн
LGBL = "https://www.gesetze.li/chrono"


def _li_nr(s):
    """Номери справ StGH у єдиному вигляді: «StGH 2024/82» → 2024/082."""
    return [f"{y}/{int(n):03d}" for y, n in re.findall(r"(?<!\d)((?:19|20)\d\d)/(\d{1,3})(?!\d)", s)]


def _li_visnyk(since, until):
    """Урядовий вісник (Landesgesetzblatt): повідомлення уряду про скасування норм рішеннями StGH (ст. 19 абз. 3 StGHG).
    Період — за датою випуску: повідомлення виходить через 1–3 місяці після рішення."""
    # пошук за назвою охоплює всі роки (перелік «Neueste» — лише ≈5 тижнів); порожні поля форми обов'язкові — інакше HTTP 500
    st, page = fetch(LGBL + "/suche?search_text=Staatsgerichtshof&search_loc=titel&lrnr=&lgblid_von=&lgblid_bis=", pause=2.0)
    if st != 200:
        raise RuntimeError(f"gesetze.li HTTP {st}")
    out, hits = {}, re.findall(r'<a\s+href="/chrono/(\d{10})[^"]*"[^>]*>(.*?)</a>', page, re.S)
    if not hits:
        raise RuntimeError("gesetze.li: пошук не дав жодного повідомлення — змінилася форма чи розмітка")
    for lid, title in sorted(hits):
        if not since.year <= int(lid[:4]) <= until.year:
            continue
        title = one_line(title)
        dec = re.search(r"Staatsgerichtshof\w*\s+vom\s+(\d{1,2}\.\s*\S+\s+\d{4})\s*\((StGH[^)]*)\)", title)
        if not dec or not _li_nr(dec.group(2)):
            if "Staatsgerichtshof" in title and title.startswith("Kundmachung"):
                WARNINGS["LI"] = f"повідомлення LGBl {lid[:4]}.{lid[4:7]} про StGH не розібрано — переглянути вручну"
            continue
        nrs = _li_nr(dec.group(2))
        st, doc = fetch(f"{LGBL}/html/{lid}", pause=2.0)
        text = one_line(strip_html(doc)) if st == 200 else ""
        iss = re.search(r"ausgegeben am\s+(\d{1,2}\.\s*\S+\s+\d{4})", text)
        issued = to_date(iss.group(1)) if iss else None
        if not issued:
            WARNINGS["LI"] = f"повідомлення LGBl {lid[:4]}.{lid[4:7]} не прочитано (HTTP {st}) — переглянути вручну"
            continue
        if not in_range(issued, since, until):
            continue
        text = f"LGBl. {lid[:4]} Nr. {int(lid[4:7])}: {text}"
        if nrs[0] in out:                      # кілька повідомлень про одне рішення — один кандидат
            out[nrs[0]]["text_inline"] += "\n" + text
            continue
        pf = "merits" if re.search(r"verfassungswidrig", text, re.I) else "check"
        c = cand("LI", f"StGH {nrs[0]}", to_date(dec.group(1)), title, f"{LGBL}/{lid}", doc_url=f"{LGBL}/html/{lid}",
                 kind="Urteil", prefilter=pf, reason="урядовий вісник: норму скасовано чи визнано неконституційною рішенням StGH; "
                 "мотивів у віснику немає", text=text, source="Landesgesetzblatt (gesetze.li)", lang="de")
        c["published"], c["visnyk"] = iso(issued), True
        if len(nrs) > 1:
            c["number"] = "StGH " + ", ".join(nrs)
        out[nrs[0]] = c
    return out


CODICES = "https://codices.coe.int/api"


def _li_codices(since, until):
    """CODICES Венеційської комісії: повні німецькі тексти вибраних рішень StGH. Précis з'являються із запізненням на
    місяці, тому період — за датою рішення від початку дайджесту, а не від since. Самих précis не зберігаємо.
    Лише доповнення рішень, відомих з вісника чи stgh.li: якщо такого id у базі немає, collect.py його пропускає."""
    h = {"Accept": "application/json"}
    body = {"Text": "", "Type": "PRECIS", "Country": "lie", "ReferenceCode": "", "StartDate": str(min(since, POCHATOK)),
            "EndDate": str(until), "Page": 0, "Size": 100, "CountryFilterList": [], "ThesaurusFilterList": [], "TreePathList": []}
    st, txt = fetch(CODICES + "/search", data=body, headers=h, pause=1.2)
    if st != 200:
        raise RuntimeError(f"codices.coe.int HTTP {st}")
    out = {}
    for r in json.loads(txt).get("searchResult") or []:
        m = re.match(r"\s*(LIE[- ]\S+)\s+(\d{2}\.\d{2}\.\d{4})\s+(.*)", r.get("title") or "")
        d, nrs = (to_date(m.group(2)), _li_nr(m.group(3))) if m else (None, [])
        if r.get("type") != "PRECIS" or not nrs or not in_range(d, min(since, POCHATOK), until):
            continue
        st, txt = fetch(f"{CODICES}/precis/{r['id']}", headers=h, pause=1.2)
        paths = re.findall(r'"(ger[/\\]+lie[/\\]+[^"]+\.html?)"', txt, re.I) if st == 200 else []
        if not paths:
            continue                           # précis без німецького тексту дайджесту нічого не додає
        url = f"{CODICES}/staticFiles/" + re.sub(r"[/\\]+", "/", paths[0]).lower()
        st, doc = fetch(url, pause=1.2)
        if st != 200:
            WARNINGS["LI"] = f"повний текст {m.group(1)} з CODICES не завантажено (HTTP {st})"
            continue
        spruch = li_rozbir(strip_html(doc))["spruch"]
        c = cand("LI", f"StGH {nrs[0]}", d, f"StGH {nrs[0]}", f"https://codices.coe.int/codices/documents/precis/{r['id']}",
                 doc_url=url, kind="Urteil/Beschluss", prefilter="check",
                 reason="є повний текст (CODICES): перевірити, чи оцінював суд конституційність норми",
                 text=f"Spruch: {spruch or '[не розпізнано — див. текст]'}", source="CODICES (codices.coe.int)", lang="de")
        # нових карток з CODICES не додаємо (рішення власника, реєстр пропозицій № 44) — лише доповнюємо відомі рішення
        c["codices"], c["lyshe_dopovnyty"] = m.group(1), True
        out[nrs[0]] = c
    return out


def li_rozbir(text):
    """Дата й резолютивна частина (Spruch) з тексту рішення StGH."""
    m = re.search(r"Sitzung\s+vom\s+(\d{1,2}\.\s*[A-Za-zä]+\s+20\d\d)", text) or \
        re.search(r"Vaduz,\s+den\s+(\d{1,2}\.\s*[A-Za-zä]+\s+20\d\d)", text)
    d = to_date(re.sub(r"\s+", " ", m.group(1))) if m else None
    sachverhalt = r"\s*".join("SACHVERHALT")
    sp = re.search(r"(?:zu\s+Recht\s+erkannt|beschlossen|entschieden)\s*:(.*?)\n\s*(?:" + sachverhalt +
                   r"|Sachverhalt|TATBESTAND|BEGRÜNDUNG)\b", text, re.S)
    return {"date": iso(d), "spruch": re.sub(r"\s+", " ", sp.group(1)).strip() if sp else ""}


def _li_urteile(since):
    """Перелік важливих рішень на stgh.li: номер, ключові слова і посилання — з одного рядка таблиці.
    Самих рішень (gerichtsentscheide.li) не завантажуємо — заборона robots.txt; PDF від власника приймає obrobka.py pdf."""
    st, page = fetch("https://www.stgh.li/urteile")
    if st != 200:
        raise RuntimeError(f"stgh.li HTTP {st}")
    out, rows = {}, 0
    for tr in re.findall(r"<tr\b.*?</tr>", page, re.S | re.I):
        m = re.search(r'href="(https://(?:www\.)?gerichtsentscheide\.li/default\.aspx\?z=[^"]+)"[^>]*>\s*(\d{4}/\d+)\s*<', tr)
        if not m:
            continue
        rows += 1
        href, nr = m.groups()
        if int(nr[:4]) < since.year:
            continue
        cells = re.findall(r"<td\b[^>]*>(.*?)</td>", tr[m.end():], re.S | re.I)
        kw = one_line(cells[0]) if cells else ""
        out[nr] = cand("LI", f"StGH {nr}", "", kw, href, kind="Urteil/Beschluss", prefilter="check",
                       reason="перевірити: Normenkontrolle чи індивідуальна скарга; є лише ключові слова (текст — obrobka.py pdf)",
                       text=f"Stichworte: {kw}", source="stgh.li", lang="de")
    if not rows:
        raise RuntimeError("stgh.li: рядків з рішеннями не знайдено — змінилася розмітка сторінки")
    return out


def collect_LI(since, until):
    """Урядовий вісник (скасовані норми, з текстом скасування) + перелік stgh.li (лише ключові слова) + CODICES (тексти)."""
    WARNINGS.pop("LI", None)
    found, errors = {}, []
    for part in (lambda: _li_urteile(since), lambda: _li_visnyk(since, until), lambda: _li_codices(since, until)):
        try:
            got = part()
        except RuntimeError as e:
            errors.append(str(e))
            continue
        for nr, c in got.items():
            if nr in found and c.get("codices"):   # повний текст доповнює те, що дали вісник чи stgh.li
                f = found[nr]
                f["text_inline"] += "\n" + c["text_inline"]
                f.update(doc_url=c["doc_url"], codices=c["codices"], date=f["date"] or c["date"], reason=c["reason"])
                continue
            if nr in found:                    # рішення є в обох джерелах: основа — вісник, ключові слова — зі stgh.li
                c["text_inline"] = found[nr]["text_inline"] + "\n" + c["text_inline"]
            found[nr] = c
    if len(errors) == 3:
        raise RuntimeError("; ".join(errors))
    if errors:
        WARNINGS["LI"] = "; ".join(errors + [WARNINGS["LI"]] if "LI" in WARNINGS else errors)
    return list(found.values())


# ---------------------------------------------------------------- Ізраїль: API пошуку рішень
def collect_IL(since, until):
    out, d = [], since
    while d <= until:
        e = min(d + timedelta(days=2), until)
        body = {"document": {"Year": None, "Counsel": [], "Judges": [], "Parties": [], "dateType": 2, "publishDate": 8,
                             "PublishFrom": f"{d}T00:00:00.000Z", "PublishTo": f"{e}T23:59:59.000Z",
                             "Technical": None, "Type": [], "SearchText": []}, "lan": "1"}
        st, txt = fetch("https://supremedecisions.court.gov.il/Home/SearchVerdicts", data=body,
                        headers={"Accept": "application/json"}, pause=2.0)
        if st == 200 and txt.strip().startswith("{"):
            for x in json.loads(txt).get("data", []):
                desc, typ, name = x.get("CaseDesc", ""), x.get("Type", ""), x.get("CaseName", "")
                if not desc.startswith('בג"ץ') or typ != "פסק-דין":
                    continue
                if "הכנסת" not in name:
                    continue  # оскарження законів подаються проти Кнесету; решта — адміністративні справи
                vd = to_date(x.get("VerdictsDtString", ""))
                pdf = ("https://supremedecisions.court.gov.il/Home/Download?path=" + x.get("PathForWeb", "") +
                       "&fileName=" + x.get("FileName", "") + "&type=4")
                out.append(cand("IL", desc, vd, name, pdf, doc_url=pdf, kind=typ, prefilter="check",
                                reason="бґ\"ц проти Кнесету — перевірити, чи оцінювалась конституційність закону",
                                text=f"Pages: {x.get('Pages')}", source="supremedecisions.court.gov.il API", lang="he"))
        d = e + timedelta(days=1)
    uniq = {}
    for c in out:
        uniq.setdefault(c["id"], c)
    return list(uniq.values())


# ---------------------------------------------------------------- Норвегія: Lovdata
def collect_NO(since, until):
    links = set()
    st, rss = fetch("https://lovdata.no/feed?data=newJudgements&type=RSS")
    links |= set(re.findall(r"https://lovdata\.no/dokument/HR\w+/avgjorelse/hr-\d{4}-\d+-[asp]", rss))
    for year in range(since.year, until.year + 1):
        for off in range(0, 600, 20):
            st, page = fetch(f"https://lovdata.no/register/avgj%C3%B8relser?court=HR&year={year}&offset={off}", pause=1.5)
            found = re.findall(r'/dokument/(HR\w+)/avgjorelse/(hr-\d{4}-\d+-\w)', page)
            if not found:
                break
            for base, nr in found:
                if nr[-2:] in ("-a", "-s", "-p"):  # avdeling, storkammer, plenum (ухвали -u не беремо)
                    links.add(f"https://lovdata.no/dokument/{base}/avgjorelse/{nr}")
    out = []
    for u in sorted(links):
        st, page = fetch(u, pause=1.5)
        if st != 200:
            continue
        t = strip_html(page)
        flat = re.sub(r"\s+", " ", t)
        d = to_date((re.search(r"Dato\s*(\d{4}-\d\d-\d\d)", flat) or [""])[0]) or \
            to_date((re.search(r"(\d{4}-\d\d-\d\d)", flat) or [""])[0])
        if not in_range(d, since, until):
            continue
        k = flat.find("Sammendrag")
        sam = flat[k:k + 3000] if k >= 0 else ""
        nr = u.rsplit("/", 1)[-1].upper()
        kind = {"S": "dom (storkammer)", "P": "dom (plenum)"}.get(nr[-1], "dom (avdeling)")
        # Верховний суд Норвегії перевіряє конституційність закону рідко (пробний запуск 29.11.2026: 6 з 6 відхилено):
        # storkammer і plenum — завжди на перевірку; avdeling — лише якщо в резюме йдеться про відповідність закону Конституції
        grl = bool(re.search(r"Grunnlov", sam)) and bool(re.search(
            r"i strid med Grunnloven|strider mot Grunnloven|grunnlovsstrid|grunnlovsmessig|forenlig med Grunnloven|"
            r"Grunnloven § \d+[^.]{0,120}(?:lov|forskrift)", sam, re.I))
        if nr[-1] in "SP":
            pf, rs = "check", f"{kind} — перевірити, чи оцінювалась конституційність закону"
        elif grl:
            pf, rs = "check", "у резюме — відповідність закону чи постанови Конституції"
        else:
            pf, rs = "excluded", "avdeling без питання відповідності акта Конституції"
        out.append(cand("NO", nr, d, sam[11:400], u, kind=kind, prefilter=pf, reason=rs,
                        text=sam, source="lovdata.no", lang="no"))
    return out


# ---------------------------------------------------------------- Литва: пресрелізи суду (teise.pro), запасне — LRT
# lrkt.lt, TAR і e-seimas закриті Cloudflare і з хмари, і з NAS. Портал юрфаку Вільнюського університету teise.pro
# передруковує пресрелізи суду (підпис «Konstitucinio Teismo informacija») з посиланням на офіційний текст рішення.
# Береться саме пошукова стрічка: у стрічці за тегом бракує рішення 21.05.2025 (за 2025 рік — 14 з 15).
LT_FEED = "https://www.teise.pro/index.php/feed/?s=%22Konstitucinio+Teismo+informacija%22"
LT_PAUSE = 10.5   # robots.txt teise.pro: Crawl-delay 10
LT_PAGES = 6      # по 10 дописів на сторінці — приблизно пів року кожна
LT_SIGN = re.compile(r"Konstitucinio Teismo informacija\s*$", re.I)
LT_ACT = re.compile(r"https?://(?:www\.)?lrkt\.lt/lt/teismo-aktai/paieska/135/(ta\d+)/content", re.I)
LT_KW = re.compile(r"prieštarauja Konstitucijai|neprieštarauja Konstitucijai|prieštaravo Konstitucijai|KT:|"
                   r"Konstitucinis Teismas:|Konstitucinis Teismas (nusprendė|pripažino|konstatavo|paskelbė)|"
                   r"konstatavo Konstitucinis Teismas|nepažeid\w+ (pagrindinio šalies įstatymo|Konstitucijos)", re.I)


def _rss_items(rss):
    for it in re.findall(r"<item>(.*?)</item>", rss, re.S):
        def g(k):
            m = re.search(f"<{k}(?:\\s[^>]*)?>(.*?)</{k}>", it, re.S)
            return re.sub(r"<!\[CDATA\[|\]\]>", "", m[1]).strip() if m else ""
        yield g


def _lt_teise(since, until):
    """Пресрелізи суду з teise.pro → (кандидати, опис збою)."""
    out = []
    for page in range(1, LT_PAGES + 1):
        st, rss = fetch(LT_FEED + (f"&paged={page}" if page > 1 else ""), pause=LT_PAUSE)
        if st == 404 and page > 1:
            return out, ""          # стрічка закінчилася
        if st != 200 or "<rss" not in rss[:2000]:
            return out, f"teise.pro, сторінка {page}: HTTP {st}"
        dates = []
        for g in _rss_items(rss):
            d, body = to_date(g("pubDate")), g("content:encoded")
            if d:
                dates.append(d)
            text = strip_html(body)
            if not in_range(d, since, until) or not LT_SIGN.search(text):
                continue            # коментарі науковців мають посилання на рішення, але не мають підпису суду
            title, link = one_line(html.unescape(g("title"))), html.unescape(g("link"))
            act = LT_ACT.search(html.unescape(body))
            if re.search(r"^Nutraukta byla|nutraukti (bylą|teiseną)", title, re.I):
                pf, rs = "excluded", "провадження закрито, рішення по суті немає"
            elif re.search(r"nutarim(e|u|as)\b", text, re.I) and re.search(r"prieštarau?[jv]", text, re.I):
                pf, rs = "merits", "пресреліз суду про nutarimas щодо відповідності акта Конституції"
            elif act:
                pf, rs = "check", "пресреліз суду з посиланням на акт — перевірити, чи це рішення по суті"
            else:
                pf, rs = "excluded", "повідомлення суду, не рішення"
            if pf != "excluded":
                rs += "; дата — за дописом teise.pro (може бути на день пізнішою за рішення), номер знайти пошуком"
            out.append(cand("LT", act[1] if act else "teise.pro " + link.rstrip("/").rsplit("/", 1)[-1][:60], d, title, link,
                            doc_url=act[0] if act else link, kind="пресреліз суду", prefilter=pf, reason=rs,
                            text=text, source="пресреліз суду через teise.pro (неофіційно)", lang="lt"))
        if not dates or min(dates) < since:
            return out, ""
    return out, f"teise.pro: переглянуто {LT_PAGES} сторінок, до {since} не дійшли"


def collect_LT(since, until):
    out, err = _lt_teise(since, until)
    rulings = [date.fromisoformat(c["date"]) for c in out if c["prefilter"] == "merits"]
    # LRT — контроль: новина про рішення, якого на teise.pro (ще) немає
    st, rss = fetch("https://www.lrt.lt/tema/konstitucinis-teismas?rss")
    if st != 200:
        err = "; ".join(x for x in (err, f"LRT (запасне джерело): HTTP {st}") if x)
    for g in _rss_items(rss):
        title, desc = one_line(html.unescape(g("title"))), one_line(html.unescape(g("description")))
        link, d = html.unescape(g("link")), to_date(g("pubDate"))
        if not in_range(d, since, until) or not LT_KW.search(title + " " + desc):
            continue
        if any(abs((d - r).days) <= 1 for r in rulings):
            continue                # те саме рішення вже є як пресреліз суду
        out.append(cand("LT", "LRT " + link.rsplit("/", 2)[-2] if "/" in link else title[:40], d, title, link,
                        kind="новина ЗМІ", prefilter="check",
                        reason="неофіційне джерело, на teise.pro пресрелізу немає: якщо це рішення — знайти його пошуком",
                        text=desc, source="LRT (неофіційно)", lang="lt"))
    if err:
        WARNINGS["LT"] = err
    return out


# ---------------------------------------------------------------- NAS: Румунія, Молдова, Латвія
def from_nas(feed_path, since, until):
    """Перетворює записи збирача з NAS (out/feed.json) на кандидатів."""
    try:
        recs = json.loads(open(feed_path, encoding="utf-8").read())
    except (OSError, ValueError):
        return []
    out = []
    for r in recs:
        d = to_date(r.get("date", ""))
        if r.get("court") == "MD" and r.get("page_text"):
            # захист від стрічок версії 0.4: там дата оновлення сайту замість дати публікації
            pm = re.search(r"(\d{1,2})\.(\d{2}) (\d{4})", r["page_text"][:3000])
            if pm:
                d = to_date(f"{int(pm[1]):02d}.{pm[2]}.{pm[3]}") or d
        if not in_range(d, since, until):
            continue
        court, title = r["court"], r.get("title", "")
        text = (r.get("rss_fulltext") or "") + "\n" + (r.get("page_text") or "") or r.get("rss_summary", "")
        if court == "RO":
            if not re.search(r"DECIZIA|COMUNICAT", title, re.I):
                continue
            num = (re.search(r"DECIZIA nr\.\s*(\d+)\s*din\s*([\d\w ]+\d{4})", title) or [None])
            number = f"Decizia nr.{num[1]}" if num and num[0] else title[:60]
        elif court == "MD":
            if not re.search(r"verificat constitu|Hotăr|neconstitu|Curtea a examinat|omisiun", title, re.I) or \
                    re.search(r"Anun[țţ]|Vizit|Seminar|Examinarea unor sesiz", title, re.I):
                continue
            number = title[:80]
        elif court == "LV":
            if not re.search(r"(ne)?atbilst|spriedum|atzīst", title, re.I) or \
                    re.search(r"Sāk izskatīt|ierosin|izbeidz", title, re.I):
                continue
            case = (r.get("case_links") or [""])[0]
            number = (re.search(r"lieta-nr-([\d-]+)", case) or [None, title[:60]])[1]
        elif court == "SI":
            # офіційний вісник Uradni list RS (PISRS): NAS зберігає лише odločbe U-I з повним текстом PDF
            pdf = r.get("url", "")
            out.append(cand("SI", r["id"].split(":", 1)[1], d, title, pdf, doc_url=pdf, kind=r.get("kind", ""),
                            prefilter="merits", reason="odločba U-I з офіційного вісника (PISRS)",
                            text=(r.get("page_text") or "")[:30000], source="pisrs.si (Uradni list RS) через NAS", lang="sl")
                       | {"published": r.get("published", "")})
            continue
        else:
            continue
        pdf = (r.get("pdf_links") or [""])[0]
        out.append(cand(court, number, d, title, r.get("url", ""), doc_url=pdf or r.get("url", ""),
                        kind=r.get("kind", ""), prefilter="check",
                        reason="з NAS — перевірити, чи це рішення по суті щодо конституційності акта",
                        text=text.strip()[:30000], source="NAS: " + r.get("id", ""),
                        lang={"RO": "ro", "MD": "ro", "LV": "lv"}[court]))
    return out


SI_ZASTII_DNIV, NAS_ZBII_DNIV = 10, 3


def nas_uvaha(feed_path, sogodni):
    """Стан джерел NAS за записами «XX:stan» стрічки: текст попередження або порожній рядок.
    SI — немає нових публікацій (збій і «ще не видано» PISRS не розрізняє); RO, MD, LV — джерело не відповідає."""
    try:
        recs = json.loads(open(feed_path, encoding="utf-8").read())
    except (OSError, ValueError):
        return "УВАГА: стрічку NAS не прочитано"
    stany = {r["court"]: r for r in recs if r.get("id", "").endswith(":stan")}
    uvahy = []
    if not {"RO", "MD", "LV", "SI", "NAS"} <= set(stany):
        uvahy.append("збирач на NAS старіший за 0.10 — оновити court_collector.py вручну")
    if "SI" in stany:
        dniv = (sogodni - date.fromisoformat(stany["SI"]["nova"][:10])).days
        if dniv > SI_ZASTII_DNIV:
            uvahy.append(f"SI — {dniv} дн. немає жодної нової публікації PISRS "
                         f"(остання — № {stany['SI'].get('nomer') or 'невідомо'}), перевірити збирач NAS")
    for code in ("RO", "MD", "LV"):
        r = stany.get(code)
        if r and r["zbii"]:
            mynulo = datetime.fromisoformat(r["fetched_at"]) - datetime.fromisoformat(r["vdalo"])
            if mynulo > timedelta(days=NAS_ZBII_DNIV):
                uvahy.append(f"{code} — джерело не відповідає {mynulo.days} дн. ({r['zbii']}), нові рішення не надходять")
    r = stany.get("NAS")
    if r and r["zbii"]:
        mynulo = datetime.fromisoformat(r["fetched_at"]) - datetime.fromisoformat(r["vdalo"])
        if mynulo > timedelta(days=NAS_ZBII_DNIV):
            uvahy.append(f"збирач NAS (версія {r.get('versiia', '?')}) не оновлюється {mynulo.days} дн. ({r['zbii']})")
    return "УВАГА: " + "; ".join(uvahy) if uvahy else ""


COLLECTORS = {k: globals()[f"collect_{k}"] for k in
              ["AT", "IT", "DE", "CZ", "EE", "BA", "BG", "FR", "CA", "ZA", "PT", "HR", "AZ", "AM", "LI", "IL", "NO", "LT"]}
