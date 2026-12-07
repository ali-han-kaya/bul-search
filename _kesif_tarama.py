#!/usr/bin/env python3
"""Kesif tarayicisi: test tasiyan ama kesfin goremeyecegi dosyalari bulur.

`test_saglik.py`'den ayrildi. Sebep olculmus bir boyut sorunu degil, tek
sorumluluk: burada tarama mekanigi var, orada sagligin geri kalani. Adi alt
cizgiyle baslar; `pytest` onu test modulu saymaz ve `unittest discover`
yalniz `test_*.py` topladigi icin kesif de onu toplamaz — ayni gerekce
`_test_destek.py` icin de gecerli.

Tarama **fail-closed**: alt surec sifirdan farkli cikarsa, her aday icin bir
kayit birakmazsa ya da kayit semasi bozuksa sonuc "temiz" sayilmaz.
"""
import json
import subprocess
import sys
from pathlib import Path

import icerik

# `kesif_ihlalleri()` alt süreçte koşar. Süreç yalıtımı şunu sağlar: aday
# modülün fırlattığı istisna, `sys.exit`'i ve import sırasındaki bellek durumu
# ana sürece sızmaz. Şunu SAĞLAMAZ: aday dosya yazabilir, ağa kullanabilir,
# `os._exit()` ile süreci öldürebilir. Son durum ölçüldü — kayıt eksik kalır,
# aşağıdaki "kayıt sayısı = aday sayısı" kontrolü onu yakalar.
TARAMA_ISARETI = "__KESIF__"

# İşaret betiğe `sys.argv[2]` ile geçer: sabit iki yerde tekrarlanmaz. Tekrar
# ederse biri değişip diğeri unutulabilir ve ayrıştırıcı sessizce her şeyi
# atlar — sessiz bir fail-open.
TARAMA_BETIGI = r"""
import importlib, importlib.util, json, os, sys, unittest

kok, isaret = sys.argv[1], sys.argv[2]
# Her aday `[yol, paket_mi]` olarak gelir. "Paket mi" kuralı TEK yerde,
# ebeveynde hesaplanır: iki uygulama ayrışırsa biri `from . import` diyeni
# diğeri demeyeni ihlal sayar ve sessiz tutarsızlık doğar.
adaylar = json.loads(sys.stdin.read())
kayit = sys.stdout


def bildir(*alanlar):
    kayit.write(isaret + "\t" + "\t".join(str(a) for a in alanlar) + "\n")
    kayit.flush()


def noktali(goreli):
    parcalar = goreli.split("/")
    if parcalar[-1] == "__init__.py":
        return ".".join(parcalar[:-1])
    return ".".join(parcalar[:-1] + [parcalar[-1][:-3]])


if kok not in sys.path:
    sys.path.insert(0, kok)

for goreli, paket in adaylar:
    dosya = os.path.join(kok, goreli)
    try:
        if paket:
            # Gerçek noktalı ad: `from . import kardeş` çalışsın diye.
            modul = importlib.import_module(noktali(goreli))
        else:
            ad = "__kesif__" + goreli.replace("/", "_")[:-3]
            spec = importlib.util.spec_from_file_location(ad, dosya)
            if spec is None or spec.loader is None:
                raise ImportError("spec kurulamadi")
            modul = importlib.util.module_from_spec(spec)
            # `sys.modules` kaydı şart. Ölçüldü: kayıt yokken
            # `from __future__ import annotations` kullanan bir modül
            # `AttributeError` veriyor (düz `@dataclass` vermiyor).
            sys.modules[ad] = modul
            spec.loader.exec_module(modul)
        n = unittest.TestLoader().loadTestsFromModule(modul).countTestCases()
        bildir("TEST", goreli, n)
    except BaseException as hata:
        bildir("HATA", goreli, type(hata).__name__)
"""


def paket_mi(kok: Path, goreli: str) -> bool:
    """Dosyanın kökten ebeveynine kadarki her dizini import edilebilir paket mi?

    Kökteki dosya için döngü boş kalır: kök her zaman import edilebilir. Bu
    kural `unittest discover`'ın ölçülmüş davranışıdır: `pkg/test_alt.py`
    `pkg/__init__.py` ile `Ran 1`, onsuz `Ran 0` verir.
    """
    parcalar = Path(goreli).parts[:-1]
    for i in range(1, len(parcalar) + 1):
        if not (kok.joinpath(*parcalar[:i]) / "__init__.py").is_file():
            return False
    return True


def kesif_ihlalleri(kok: Path):
    """Keşfin göremeyeceği testleri taşıyan dosyaları döndürür.

    Kapsam kök ve tüm alt dizinler. `.git`, sanal ortamlar ve önbellekler
    atlanır; gizli adlı dizinler de atlanır — `icerik.is_private_name()` neyi
    gizli sayıyorsa burada da taranmaz.

    Test varlığı AST ad eşleştirmesiyle değil, `unittest` yükleyicisiyle
    ölçülür; böylece import biçimi ne olursa olsun yakalanır.

    Tarama **fail-closed**: alt süreç sıfırdan farklı çıkarsa ya da her aday
    için bir kayıt bırakmazsa sonuç "temiz" sayılmaz. Bu kontrol olmadan
    `os._exit(0)` içeren bir aday taramayı sessizce boşaltıyor ve gerçek
    ihlali gizliyordu (ölçüldü).
    """
    atla = {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        "node_modules",
    }
    adaylar = []
    paketler = {}
    for dosya in sorted(kok.rglob("*.py")):
        goreli = dosya.relative_to(kok)
        if any(
            parca in atla or icerik.is_private_name(parca)
            for parca in goreli.parts[:-1]
        ):
            continue
        yol = goreli.as_posix()
        adaylar.append(yol)
        paketler[yol] = paket_mi(kok, yol)

    if not adaylar:
        return []

    try:
        sonuc = tara(kok, adaylar, paketler)
    except subprocess.TimeoutExpired:
        return ["tarama 300 sn içinde bitmedi — fail-closed"]

    ihlal = []
    if sonuc.returncode != 0:
        ihlal.append(
            "tarama betiği çıktı %d — sonuç eksik, fail-closed" % sonuc.returncode
        )

    return ihlal + ihlalleri_degerlendir(adaylar, paketler, sonuc.stdout)


def kayitlari_ayristir(stdout: str):
    """İşaretli satırları `({yol: (tür, değer)}, [bozuk])` olarak döndürür.

    Tek ayrıştırıcı: hem ihlal değerlendirmesi hem davranış testleri buradan
    geçer. Ölçüldü — ayrıştırma iki yerde yazıldığında biri şema denetimini
    taşıyor, diğeri taşımıyordu ve iki farklı doğruluk tanımı doğuyordu.

    Yalnız işaretli satırlar okunur: adayın `print()` çıktısı ayrıştırmayı
    bozmasın. Ölçüldü: işaretsiz ayrıştırma `IndexError` veriyordu.

    Şema katı: biçimi bozuk satır, tanınmayan tür ve aynı dosya için ikinci
    kayıt sessizce yutulmaz. Ölçüldü: tür denetimi yokken `FOO ... 0` temiz
    sayılıyordu; çift kayıtta sözlük son yazanı tuttuğu için `5` kaydının
    ardından gelen `0` gerçek bir ihlali maskeliyordu.
    """
    kayitlar = {}
    bozuk = []
    for satir in stdout.splitlines():
        if not satir.startswith(TARAMA_ISARETI + "\t"):
            continue
        alanlar = satir[len(TARAMA_ISARETI) + 1 :].split("\t")
        if len(alanlar) != 3:
            bozuk.append("alan sayısı %d: %r" % (len(alanlar), satir))
            continue
        tur, goreli, deger = alanlar
        if tur not in ("TEST", "HATA"):
            bozuk.append("tanınmayan tür %r: %s" % (tur, goreli))
            continue
        if goreli in kayitlar:
            # İlk kayıt tutulur ama sonuç temiz sayılmaz: hangisinin doğru
            # olduğunu bilemeyiz, o yüzden dosya adıyla bildirilir.
            bozuk.append("çift kayıt: %s" % goreli)
            continue
        kayitlar[goreli] = (tur, deger)
    return kayitlar, bozuk


def ihlalleri_degerlendir(adaylar, paketler, stdout: str):
    """Tarama çıktısını ihlal listesine çevirir.

    Ayrı fonksiyon: alt süreç koşturmadan sınanabilir. Böylece bozuk kayıt
    (sayısal olmayan değer, negatif sayı) yolları gerçek çıktıyla ölçülür.
    """
    kayitlar, bozuk = kayitlari_ayristir(stdout)

    ihlal = ["bozuk kayıt: %s — fail-closed" % b for b in bozuk]

    eksik = [a for a in adaylar if a not in kayitlar]
    if eksik:
        ihlal.append("taranamadı: %s — fail-closed" % ", ".join(eksik))

    # Gönderilmemiş dosya için kayıt: şema ihlali. Bu kontrol olmadan aşağıdaki
    # `paketler[goreli]` bir varsayılana muhtaç kalıyordu ve kararı o varsayılan
    # veriyordu — kırılgan. Ölçüldü: varsayılan `True` yapıldığında uydurma kayıt
    # sessizce temiz sayılıyordu.
    fazla = sorted(a for a in kayitlar if a not in adaylar)
    if fazla:
        ihlal.append("beklenmeyen kayıt: %s — fail-closed" % ", ".join(fazla))
        for a in fazla:
            del kayitlar[a]

    for goreli, (tur, deger) in sorted(kayitlar.items()):
        if tur == "HATA":
            ihlal.append("%s (import edilemedi: %s)" % (goreli, deger))
            continue
        try:
            n = int(deger)
        except ValueError:
            # Sayısal olmayan kayıt: sessizce atlanmaz, ihlal sayılır. Ölçüldü:
            # korumasız `int()` burada `ValueError` fırlatıp testi çökertiyordu.
            ihlal.append("%s (bozuk kayıt: %r)" % (goreli, deger))
            continue
        if n < 0:
            # Negatif değer bozuk kayıttır; sessizce `-3 test` diye geçmemeli.
            ihlal.append("%s (bozuk kayıt: %d test)" % (goreli, n))
            continue
        if n == 0:
            # Test taşımıyor: ne ihlal ne sorun.
            continue
        ad_uygun = Path(goreli).name.startswith("test_")
        if not (ad_uygun and paketler[goreli]):
            ihlal.append("%s (%d test)" % (goreli, n))
    return ihlal

def _kos(kok: Path, adaylar):
    """Çocuk betiği verilen `[yol, paket]` çiftleriyle koşturur."""
    return subprocess.run(
        [sys.executable, "-c", TARAMA_BETIGI, str(kok), TARAMA_ISARETI],
        input=json.dumps(adaylar),
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )


def tara(kok: Path, adaylar, paketler):
    """Alt sureci kosturup ham ciktiyi dondurur.

    Sinanabilirlik icin ayri: cagiran taraf ciktiyi `ihlalleri_degerlendir()`
    ile yorumlar, boylece ayristirma yollari surec kosturmadan olculur.
    """
    return _kos(kok, [[yol, paketler[yol]] for yol in adaylar])


def cocuga_sor(kok: Path, adaylar):
    """Cocuk betigi verilen `[yol, paket]` ciftleriyle kosturur, kayitlari dondurur.

    `tara()`'dan farki: paket kararini **cagiran** verir, ebeveynin `paket_mi()`
    kurali kullanilmaz. Davranis testleri bununla bayragin gercekten okundugunu
    olcer; `kesif_ihlalleri()` ise `tara()` ile kendi kararini gonderir.
    """
    return kayitlari_ayristir(_kos(kok, adaylar).stdout)[0]
