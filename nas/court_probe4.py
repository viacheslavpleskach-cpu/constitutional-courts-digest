#!/usr/bin/env python3
"""
court_probe4.py — тест з домашньої IP: де взяти повні тексти рішень Конституційного суду Румунії.
RSS ccr.ro з NAS працює, але сторінки й PDF ccr.ro закриває перевірка браузера. Альтернативні офіційні
джерела: Portal legislativ Міністерства юстиції (legislatie.just.ro) і Monitorul Oficial.
Автор: В'ячеслав Плескач

Нічого не обходить: перевірка браузера чи капча фіксується як «ЗАБЛОКОВАНО».
Потрібен court_probe.py у тій самій теці. Результат — у out/probe4/ (синхронізується на Google Диск).

Запуск у Docker:
  docker run --rm -v /Volume1/public/courtmon:/app -w /app python:3.13-alpine python court_probe4.py
"""
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import court_probe as cp  # noqa: E402
from court_probe3 import fetch_raw  # noqa: E402

OUT = Path(__file__).resolve().parent / "out" / "probe4"

TARGETS = [
    ("RO", "ccr.ro: PDF рішення 562/2026", "https://www.ccr.ro/wp-content/uploads/2026/06/Decizie_562_2026.pdf"),
    ("RO", "ccr.ro: сторінка рішення", "https://www.ccr.ro/?p=31060"),
    ("RO", "Portal legislativ: головна", "https://legislatie.just.ro/"),
    ("RO", "Portal legislativ: пошук «Decizia nr. 562/2026»",
     "https://legislatie.just.ro/Public/RezultateCautare?titlu=" + quote("Decizia nr. 562 din 28 mai 2026")),
    ("RO", "Portal legislativ: пошук за емітентом",
     "https://legislatie.just.ro/Public/RezultateCautare?emitent=" + quote("CURTEA CONSTITUTIONALA") + "&an=2026"),
    ("RO", "Monitorul Oficial: головна", "https://www.monitoruloficial.ro/"),
    ("RO", "Monitorul Oficial: e-monitor", "https://monitoruloficial.ro/e-monitor/"),
]


def main() -> int:
    started = datetime.now()
    OUT.mkdir(parents=True, exist_ok=True)
    print(f"Тест 4 — {started:%Y-%m-%d %H:%M}\n")
    results, extra = [], {}
    for i, (court, what, url) in enumerate(TARGETS, 1):
        r = cp.probe(url)
        r.update({"court": court, "what": what})
        results.append(r)
        print(f"[{i:02}/{len(TARGETS)}] {what:<48} {r.get('status', 0):>3}  {r['verdict']}  ({r['bytes']} B)")
        time.sleep(cp.PAUSE_SEC)

    # PDF ccr.ro: чи справді віддається PDF
    st, ct, raw = fetch_raw(TARGETS[0][2])
    extra["ccr_pdf"] = {"status": st, "content_type": ct, "is_pdf": raw[:4] == b"%PDF", "bytes": len(raw)}
    # Portal legislativ: посилання на документи в результатах пошуку і зразок сторінки документа
    for key, (_, _, url) in (("lj_title", TARGETS[3]), ("lj_emitent", TARGETS[4])):
        st, ct, raw = fetch_raw(url)
        page = raw.decode("utf-8", "ignore")
        links = sorted(set(re.findall(r"/Public/DetaliiDocument(?:Afis)?/\d+", page)))
        extra[key] = {"status": st, "links": links[:20], "n_links": len(links),
                      "titles": [re.sub(r"\s+", " ", t).strip()[:160]
                                 for t in re.findall(r"(DECIZI[AE] nr\.[^<]{0,150})", page, re.I)][:15]}
        if st == 200:
            (OUT / f"{key}.html").write_text(page, encoding="utf-8")
        time.sleep(cp.PAUSE_SEC)
    first = (extra.get("lj_title", {}).get("links") or extra.get("lj_emitent", {}).get("links") or [None])[0]
    if first:
        st, ct, raw = fetch_raw("https://legislatie.just.ro" + first)
        page = raw.decode("utf-8", "ignore")
        text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", re.sub(r"<script.*?</script>|<style.*?</style>", "", page, flags=re.S)))
        extra["lj_document"] = {"url": first, "status": st, "chars": len(text),
                                "has_dispozitiv": bool(re.search(r"CURTEA CONSTITU[ŢȚ]IONAL[ĂA]\s*(?:În numele legii)?.{0,200}DECIDE", text, re.I | re.S)),
                                "sample": text[:500]}
        if st == 200:
            (OUT / "lj_document.html").write_text(page, encoding="utf-8")

    out = {"run_at": started.isoformat(timespec="seconds"), "results": results, "extra": extra}
    path = OUT / f"probe4_result_{started:%Y%m%d_%H%M}.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print("\nДодатково:")
    for k, v in extra.items():
        print(f"  {k}: {json.dumps(v, ensure_ascii=False)[:300]}")
    print(f"\nРезультат збережено: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
