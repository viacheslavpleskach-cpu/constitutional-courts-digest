"""Офлайн-перевірка постійного з'єднання common.fetch (сайт BVerfG) з підставними з'єднаннями. Автор: В'ячеслав Плескач

Запуск: python3 -I tests/test_ziednannia.py
"""
import email.message
import gzip
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import common  # noqa: E402

common.time.sleep = lambda s: None
HOST = common.ODNE_ZIEDNANNIA[0]
U = f"https://{HOST}/"


class Vidpovid:
    def __init__(self, status, body=b"", will_close=False, **zah):
        self.status, self.body, self.will_close = status, body, will_close
        self.headers = email.message.Message()
        self.headers["Content-Type"] = "text/html; charset=utf-8"
        for k, v in zah.items():
            self.headers[k.replace("_", "-")] = v

    def getheader(self, k):
        return self.headers.get(k)

    def read(self):
        return self.body


class Ziednannia:
    """Відповідає за шляхом; після zhyve запитів рветься."""
    def __init__(self, storinky, zhyve=10 ** 6):
        self.storinky, self.zhyve, self.zakryto = storinky, zhyve, False

    def request(self, metod, shliakh, headers=None):
        if self.zhyve <= 0:
            raise ConnectionResetError(104, "reset")
        self.zhyve -= 1
        self.shliakh = shliakh

    def getresponse(self):
        return self.storinky.get(self.shliakh) or Vidpovid(404, b"nemaie")

    def close(self):
        self.zakryto = True


def stan(podii):
    """podii — по черзі: помилка або з'єднання, які повертає кожна спроба встановлення; останнє повторюється."""
    common._ziednannia.clear(); common._nedostupni.clear(); common._last_hit.clear()
    sprob = []

    def nove(host):
        x = podii[min(len(sprob), len(podii) - 1)]
        sprob.append(host)
        if isinstance(x, BaseException):
            raise x
        return x
    common._nove_ziednannia = nove
    return sprob


RST = ConnectionResetError(104, "Connection reset by peer")
ST = {f"/{n}": Vidpovid(200, f"стор. {n}".encode()) for n in range(20)}

# 1) перші 12 спроб обриваються, далі всі сторінки — одним з'єднанням
s = stan([RST] * 12 + [Ziednannia(ST)])
assert [common.fetch(U + str(n), pause=0) for n in range(20)] == [(200, f"стор. {n}") for n in range(20)]
assert len(s) == 13, len(s)
# 404 — справжня відповідь, з'єднання лишається
assert common.fetch(U + "99", pause=0) == (404, "") and len(s) == 13

# 2) сервер закрив з'єднання посеред роботи (обрив або Connection: close) → нове, сторінки не втрачено
s = stan([Ziednannia(ST, zhyve=3), Ziednannia(ST)])
assert all(common.fetch(U + str(n), pause=0)[0] == 200 for n in range(6)) and len(s) == 2
persha = Ziednannia({"/1": Vidpovid(200, b"a", will_close=True)})
s = stan([persha, Ziednannia(ST)])
assert common.fetch(U + "1", pause=0)[1] == "a" and persha.zakryto
assert common.fetch(U + "2", pause=0)[0] == 200 and len(s) == 2

# 3) сайт недоступний: одна повна серія спроб, далі по одній на запит (збір не зависає), після відпочинку — знову серія
s = stan([RST])
assert common.fetch(U + "1", pause=0) == (0, "") and len(s) == common.ZIEDNANNIA_SPROB
assert common.fetch(U + "2", pause=0) == (0, "") and len(s) == common.ZIEDNANNIA_SPROB + 1
common._nedostupni[HOST] -= common.ZIEDNANNIA_PEREPOCHYNOK + 1
common.fetch(U + "3", pause=0)
assert len(s) == 2 * common.ZIEDNANNIA_SPROB + 1

# 4) відмову проксі за правилами доступу і помилку сертифіката не повторюємо
for e in (OSError("Tunnel connection failed: 403 Forbidden"), common.ssl.SSLCertVerificationError("bad cert")):
    s = stan([e])
    assert common.fetch(U + "1", pause=0) == (0, "") and len(s) == 1

# 5) стиснення, двійкові дані, перенаправлення в межах сайту, тимчасова помилка сервера
s = stan([Ziednannia({"/gz": Vidpovid(200, gzip.compress("ä".encode()), Content_Encoding="gzip"),
                      "/stare": Vidpovid(301, Location="/gz"), "/503": Vidpovid(503, b"x")})])
assert common.fetch(U + "gz", pause=0) == (200, "ä") and common.fetch(U + "stare", pause=0) == (200, "ä")
assert common.fetch(U + "gz", binary=True, pause=0) == (200, "ä".encode())
assert common.fetch(U + "503", pause=0) == (503, "") and len(s) == 1

# 6) інші сайти — колишнім шляхом
s = stan([RST])
common.urllib.request.urlopen = lambda *a, **k: (_ for _ in ()).throw(common.urllib.error.HTTPError("u", 404, "", {}, None))
assert common.fetch("https://example.org/", pause=0) == (404, "") and s == []
print("OK")
