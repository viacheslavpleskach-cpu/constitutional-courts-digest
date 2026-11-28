#!/usr/bin/env python3
"""
court_probe2.py — другий тест з домашньої IP: чи відкриваються з NAS сторінки й PDF,
на які веде RSS Румунії та Молдови, і який ланцюжок сертифікатів віддає Uradni list RS.
Автор: В'ячеслав Плескач

Потрібен court_probe.py у тій самій теці. Python 3.13+ (для перегляду ланцюжка сертифікатів).
Запуск у Docker:
  docker run --rm -v /Volume1/public/courtmon:/app -w /app python:3.13-alpine python court_probe2.py
"""
import json
import socket
import ssl
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import court_probe as cp  # noqa: E402

TARGETS = [
    ("RO", "сторінка пресрелізу", "https://www.ccr.ro/comunicat-de-presa-24-noiembrie-2026/"),
    ("RO", "PDF рішення", "https://www.ccr.ro/wp-content/uploads/2026/11/Decizie_973_2026.pdf"),
    ("RO", "PDF пресрелізу (вкладення)", "https://www.ccr.ro/wp-content/uploads/2026/11/Decizie_972_2026.pdf"),
    ("MD", "картка рішення", "https://www.constcourt.md/ccdocview.php?tip=decizii&docid=2050&l=ro"),
    ("MD", "PDF рішення", "https://www.constcourt.md/public/ccdoc/decizii/d_177_2026_38g_2026_rou.pdf"),
    ("LV", "картка справи", "https://www.satversmestiesa.lv/lv/ierosinatas-un-izskatitas-lietas/lieta-nr-2026-10-01"),
]


def cert_chain(host: str) -> dict:
    """Лише діагностика: читає ланцюжок сертифікатів без завантаження вмісту сайту."""
    out = {"host": host}
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE  # тільки щоб прочитати ланцюжок; дані сайту не запитуються
    try:
        with socket.create_connection((host, 443), timeout=20) as s:
            with ctx.wrap_socket(s, server_hostname=host) as ss:
                chain = ss.get_unverified_chain() if hasattr(ss, "get_unverified_chain") else []
                certs = []
                import tempfile, os
                for der in chain:
                    info = {}
                    try:
                        with tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False) as f:
                            f.write(ssl.DER_cert_to_PEM_cert(der))
                        info = ssl._ssl._test_decode_cert(f.name)
                        os.unlink(f.name)
                    except Exception as e:
                        info = {"decode_error": str(e)}
                    flat = lambda t: ", ".join("=".join(x) for rdn in (t or ()) for x in rdn)
                    certs.append({"subject": flat(info.get("subject")), "issuer": flat(info.get("issuer")),
                                  "notAfter": info.get("notAfter")})
                out["chain"] = certs
    except Exception as e:
        out["error"] = f"{type(e).__name__}: {e}"
    return out


def main() -> int:
    started = datetime.now()
    print(f"Тест 2 — {started:%Y-%m-%d %H:%M}\n")
    results = []
    for i, (court, what, url) in enumerate(TARGETS, 1):
        r = cp.probe(url)
        r.update({"court": court, "what": what})
        results.append(r)
        print(f"[{i:02}/{len(TARGETS)}] {court} {what:<28} {r.get('status', 0):>3}  {r['verdict']}  ({r['bytes']} B)")
        time.sleep(cp.PAUSE_SEC)

    print("\nЛанцюжок сертифікатів www.uradni-list.si:")
    chain = cert_chain("www.uradni-list.si")
    for n, c in enumerate(chain.get("chain", [])):
        print(f"  {n}: subject={c['subject']}\n     issuer={c['issuer']}")
    if "error" in chain:
        print("  помилка:", chain["error"])

    out = {"run_at": started.isoformat(timespec="seconds"), "python": sys.version.split()[0],
           "results": results, "uradni_list_chain": chain}
    path = Path(__file__).with_name(f"probe2_result_{started:%Y%m%d_%H%M}.json")
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"\nРезультат збережено: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
