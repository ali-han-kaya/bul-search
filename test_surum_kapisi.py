"""Surum kapisinin esigi, paketin gercek alt sinirindan asagi dusmemeli.

NEDEN VAR:
    `_test_destek.GEREKLI` elle yazilmis bir sabit. Elle yazilan sabit sessizce
    bayatlar: `bul` 3.11 isterken kapi 3.10'da kalirsa, 3.10 makinesinde 39 test
    kosar ve `bul` surum reddiyle duser - yani kapi tam da korumasi gereken
    yerde acik kalir.

    Bu dosya esigi kaynaktan turetir: `bul` ve `icerik.py` hangi surumu
    istiyorsa kapi en az o kadar istemeli. Ikisi de degisirse test kirmizi olur.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).with_name("_test_destek.py").parent))

import _test_destek

_test_destek.surum_kapisi()


class SurumEsigiTests(unittest.TestCase):
    def setUp(self):
        self.dizin = Path(__file__).parent

    def _bul_esigi(self):
        """`bul` kabugundaki `sys.version_info >= (X, Y)` esigini okur."""
        metin = (self.dizin / "bul").read_text(encoding="utf-8")
        eslesme = re.search(
            r"sys\.version_info\s*>=\s*\(\s*(\d+)\s*,\s*(\d+)\s*\)", metin
        )
        self.assertIsNotNone(eslesme, "bul icinde surum esigi bulunamadi")
        return (int(eslesme.group(1)), int(eslesme.group(2)))

    def _icerik_esigi(self):
        """`icerik.py` icindeki `MIN_PYTHON = (X, Y)` degerini okur."""
        metin = (self.dizin / "icerik.py").read_text(encoding="utf-8")
        eslesme = re.search(
            r"^MIN_PYTHON\s*=\s*\(\s*(\d+)\s*,\s*(\d+)\s*\)", metin, re.M
        )
        self.assertIsNotNone(eslesme, "icerik.py icinde MIN_PYTHON bulunamadi")
        return (int(eslesme.group(1)), int(eslesme.group(2)))

    def test_bul_kaynagi_okunuyor(self):
        """Regex gercekten deger buluyor mu - bos eslesme sessiz gecmesin."""
        self.assertEqual(self._bul_esigi(), (3, 11))

    def test_kapi_bul_kabugunun_esiginden_asagi_degil(self):
        istenen = self._bul_esigi()
        self.assertGreaterEqual(
            _test_destek.GEREKLI,
            istenen,
            "bul %s isterken test kapisi %s'de: kapi acik kalir, bul cagiran "
            "testler surum reddiyle duser" % (istenen, _test_destek.GEREKLI),
        )

    def test_kapi_icerik_modulunun_esiginden_asagi_degil(self):
        istenen = self._icerik_esigi()
        self.assertGreaterEqual(
            _test_destek.GEREKLI,
            istenen,
            "icerik.py %s isterken test kapisi %s'de"
            % (istenen, _test_destek.GEREKLI),
        )


if __name__ == "__main__":
    unittest.main()
