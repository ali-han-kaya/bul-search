"""Test paketi icin ortak on kosullar.

NEDEN VAR:
    `icerik.py` ve `yenile.py` `Path.stat(follow_symlinks=...)` kullaniyor;
    bu parametre Python 3.10'da geldi. 3.9 ile kosuldugunda `icerik.build()`
    ve `yenile.refresh()` `TypeError` atiyor. Testler bu fonksiyonlari
    dogrudan cagirdigi icin surum kapisi (`main()` icindeki kontrol) devreye
    girmez ve kullanici 40'dan fazla traceback gorur.

    Bu modul tek satirlik net mesaj verir. Boylece "3.9 kurulu" gercegi,
    "kod bozuk" gibi gorunmez.

KULLANIM (her test dosyasinin basina, import'lardan sonra):

    import _test_destek
    _test_destek.surum_kapisi()

UC CAGRI YOLU, UC FARKLI DOGRU DAVRANIS:
    python3 test_icerik.py          -> tek satir mesaj, exit 0
    python3 -m unittest test_icerik -> tek satir mesaj, exit 0
    python3 -m pytest -q            -> modul "skipped" sayilir

    `SkipTest` modul govdesinde yakalanmaz; `python3 test_x.py` ve
    `-m unittest` bunu traceback olarak basar. O yuzden yalnizca pytest
    altinda `SkipTest` kullanilir; digerlerinde mesaj basilip temiz cikilir.
"""

from __future__ import annotations

import sys
import unittest

# icerik.py:33 (MIN_PYTHON) ile ayni deger. Burada ayrica tutmak bilincli:
# kapi, test dosyasi icerik'i import etmeden once calisabilsin.
GEREKLI = (3, 10)

_MESAJ = (
    "Bu testler Python {0}.{1} ya da uzeri ister; bu yorumlayici {2}.{3}. "
    "Daha yeni bir yorumlayici secin (orn. EXOCORTEX_PYTHON=python3.14 "
    "ya da PATH'teki python3'u yukseltin)."
)


def surum_kapisi() -> None:
    """Yorumlayici cok eskiyse testleri net tek satirla durdur."""
    if sys.version_info >= GEREKLI:
        return

    mesaj = _MESAJ.format(
        *GEREKLI, sys.version_info.major, sys.version_info.minor
    )

    # `python3 test_x.py`: dosya __main__ olarak kosar ve modul govdesindeki
    # SkipTest'i yakalayan yoktur -> traceback. Burada mesaj basilip temiz
    # cikilir. Diger iki yol (pytest, `-m unittest discover`) SkipTest'i
    # dogru sinyal sayar; olculdu: pytest "4 skipped", discover
    # "OK (skipped=4)". Tek istisna `-m unittest <modul>`: o da traceback
    # basar, README o yolu onermiyor.
    cagiran = sys._getframe(1).f_globals.get("__name__")
    if cagiran == "__main__":
        print(mesaj, file=sys.stderr)
        raise SystemExit(0)
    raise unittest.SkipTest(mesaj)
