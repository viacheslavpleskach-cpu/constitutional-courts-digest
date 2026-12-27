"""Зв'язок карток із précis CODICES. Автор: В'ячеслав Плескач.  python3 -I -m unittest discover -s tests"""
import os, sqlite3, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import codices_zviazky as z


class TestNomer(unittest.TestCase):
    def test_toi_samyi(self):
        for k, p, d, s in (("Sentenza 69/2026", "69", "2026-05-22", "IT"), ("2026-902 DC", "2026-902 DC", "2026-03-19", "FR"),
                           ("Acórdão n.º 313/2026 (Processo n.º 1/2025)", "313/2026", "2026-03-24", "PT"),
                           ("Решение №6 по к.д. №17/2025", "6", "2026-04-07", "BG"), ("Pl. ÚS 8/25", "Pl. ÚS 8/25", "2026-03-25", "CZ"),
                           ("KT2-N1/2026", "KT2-N1/2026 ", "2026-01-15", "LT"), ("StGH 2026/017", "2026/017", "2026-06-31", "LI"),
                           ("ՍԴՈ-1780", "DCC-1780 ", "2025-04-22", "AM"), ("[2026] ZACC 39 (CCT 60/25)", "CCT 60/25", "2026-12-01", "ZA"),
                           ("[2026] ZACC 39 (CCT 60/26)", "CCT 60/26", "2026-12-01", "ZA"), ("5-26-6/38", "5-26-6", "2026-11-01", "EE"),
                           ("G 52/2024", "G52/24", "2025-10-06", "AT")):
            self.assertTrue(z.ti_sami(k, p, d, s), (k, p))

    def test_inshyi(self):
        for k, p, d, s in (("Решение №21 по к.д. №17/2026", "17", "2026-12-01", "BG"), ("Pl. ÚS 9/25", "Pl. ÚS 8/25", "2026-03-25", "CZ"),
                           ("Постанова Пленуму від 23.11.2026", "", "2026-11-23", "AZ"), ("2026 SCC 41", "41090", "2026-03-20", "CA"),
                           ("Hotărârea nr. 16 (sesizarea nr. 5/2026)", "5", "2026-06-01", "MD")):
            self.assertFalse(z.ti_sami(k, p, d, s), (k, p))


class TestZviazky(unittest.TestCase):
    def test_derzhava_data_nomer(self):
        with tempfile.TemporaryDirectory() as td:
            b = os.path.join(td, "c.sqlite")
            c = sqlite3.connect(b)
            c.execute("CREATE TABLE precis(id, kod, data, nomer, url)")
            c.execute("CREATE TABLE tezaurus_precis(precis_id, kod)")
            c.execute("CREATE TABLE tezaurus(kod, nazva_ukr)")
            c.executemany("INSERT INTO precis VALUES(?,?,?,?,?)", [("a", "BiH-2026-2-001", "2026-06-02", "U-5/26", "u1"),
                          ("b", "ITA-2026-2-001", "2026-06-02", "U-5/26", "u2"), ("c", "BIH-2026-2-002", "2026-06-02", "U-9/26", "u3")])
            c.executemany("INSERT INTO tezaurus_precis VALUES(?,?)", [("a", "5.3.28"), ("a", "5.3.6"), ("a", "9.9")])
            c.executemany("INSERT INTO tezaurus VALUES(?,?)", [("5.3.28", "Свобода зібрань"), ("5.3.6", "Свобода пересування"), ("9.9", "")])
            c.commit(); c.close()
            r = [{"id": "BA:1", "court": "BA", "date": "2026-06-02", "number": "U-5/26"}]
            zv, s = z.zviazky(r, b)
        self.assertEqual(zv, {"BA:1": [{"kod": "BiH-2026-2-001", "url": "u1", "rub": [["5.3.6", "Свобода пересування"], ["5.3.28", "Свобода зібрань"]]}]})
        self.assertEqual(len(s), 1)

    def test_rosii_i_bilorusi_nemaie(self):
        self.assertFalse({"RUS", "BLR"} & set(z.JUR.values()))


if __name__ == "__main__":
    unittest.main()
