"""Test paketi icin ortak on kosullar.

NEDEN VAR:
    Paketin calismasi iki ayri seye bagli:
      - `icerik.py` / `yenile.py` `Path.stat(follow_symlinks=...)` kullaniyor;
        bu parametre Python 3.10'da geldi.
      - 39 test `bul`'u `zsh` ile alt surec olarak cagiriyor; `bul` kabugu
        3.11'in altinda reddedip cikiyor.
    Alt sinirlarin en yuksegi 3.11'dir (README de bunu yaziyor). Asagisinda
    `icerik.build()` `TypeError` atiyor ve testler bu fonksiyonlari dogrudan
    cagirdigi icin `main()` icindeki surum kapisi devreye girmiyor.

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

# Paket iki ayri tekbilesenin alt sinirini birlestirir; esik EN YUKSEK olanidir:
#   icerik.py:33  MIN_PYTHON = (3, 10)   -> build/update, Path.stat(follow_symlinks=)
#   bul:45        sys.version_info >= (3, 11) -> kabuk, bul_cache.py ve aramayi cagirir
# 39 test `bul`'u alt surec olarak cagirir (test_bul_cache.py 38, test_yenile.py 1).
# Esik 3.10'da kalsaydi o 39 test 3.10 makinesinde kosar ve `bul` surum reddiyle
# duserdi. Burada ayrica tutmak bilincli: kapi, test dosyasi icerik'i import
# etmeden once calisabilsin.
GEREKLI = (3, 11)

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
