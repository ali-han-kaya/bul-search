#!/usr/bin/env python3
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import _test_destek

_test_destek.surum_kapisi()

# `surum_kapisi()`'ndan SONRA: `icerik` 3.10+ ister, kapidan once import
# edilirse 3.9'da temiz mesaj yerine traceback cikardi.
import icerik  # noqa: E402  (bilerek kapidan sonra)


SAGLIK = Path(__file__).with_name("saglik")
HOME = Path.home()
COMMAND_DIR = HOME / ".config" / "opencode" / "command"
COMMAND_FILE = COMMAND_DIR / "exocortex.md"
PAKET_FILE = COMMAND_DIR / "exocortex-paket.md"
EXOCORTEX_ROOT = Path(os.environ.get("EXOCORTEX_ROOT") or (HOME / "Exocortex"))
# Komut dosyalarındaki mutlak yollar: gerçek ev dizinine göre.
_HOME_RE = re.compile(re.escape(str(HOME)) + r"/[^\s`\"*]+")


def _live_launchd_services() -> bool:
    """Bu makinede com.exocortex.* launchd görevleri kurulu mu?"""
    try:
        proc = subprocess.run(
            ["launchctl", "list"], capture_output=True, text=True, check=False
        )
    except OSError:
        return False
    return "exocortex" in proc.stdout.lower()


def _live_index_exists() -> bool:
    """Bu makinede içerik indeksi gerçekten kurulu mu?

    `saglik` "çöp dosya" satırını yalnız indeks dosyası varsa yazar; yoksa
    "YOK" yazar. Yani bu satıra bağlı bir test, indeks kurulmamış her makinede
    düşer — yeni bir katkıcının makinesi ya da CI dahil. Testin konusu canlı
    makine olduğu için doğru davranış düşmek değil, açıkça atlamaktır.
    """
    cache = os.environ.get("EXOCORTEX_CACHE") or (
        HOME / "Library" / "Caches" / "Exocortex"
    )
    return (cache / "icerik.sqlite3").is_file()


class SaglikCommandTests(unittest.TestCase):
    def test_reports_missing_components_gracefully(self):
        with tempfile.TemporaryDirectory() as temp:
            env = os.environ.copy()
            env["HOME"] = temp
            proc = subprocess.run(
                ["zsh", str(SAGLIK)],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("== İçerik indeksi ==", proc.stdout)
        self.assertIn("YOK", proc.stdout)

    def test_live_home_reports_all_components(self):
        if not _live_launchd_services():
            self.skipTest("bu makinede com.exocortex.* launchd görevi yok")
        if not _live_index_exists():
            self.skipTest("içerik indeksi kurulu değil (canlı durum testi)")
        proc = subprocess.run(
            ["zsh", str(SAGLIK)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("== İçerik indeksi ==", proc.stdout)
        self.assertIn("çöp dosya", proc.stdout)
        self.assertIn(
            f"com.exocortex.content-refresh → {EXOCORTEX_ROOT}/bin/icerik.py",
            proc.stdout,
        )
        self.assertIn(
            f"com.exocortex.index-refresh → {EXOCORTEX_ROOT}/bin/yenile.py",
            proc.stdout,
        )


class CommandFileGuardTests(unittest.TestCase):
    def test_all_command_files_paths_exist(self):
        if not COMMAND_DIR.is_dir():
            self.skipTest("komut klasörü yok")
        files = sorted(COMMAND_DIR.glob("*.md"))
        self.assertTrue(files, "komut dosyası bulunamadı")
        for command_file in files:
            with self.subTest(command=command_file.name):
                text = command_file.read_text(encoding="utf-8")
                paths = sorted(set(re.findall(_HOME_RE, text)))
                self.assertTrue(paths, "komutta mutlak yol bulunamadı")
                for path in paths:
                    self.assertTrue(
                        Path(path).exists(), f"komutta olmayan yol: {path}"
                    )

    def test_command_paths_exist_and_scripts_executable(self):
        if not COMMAND_FILE.is_file():
            self.skipTest("komut dosyası yok")
        text = COMMAND_FILE.read_text(encoding="utf-8")
        paths = sorted(set(re.findall(_HOME_RE, text)))
        self.assertTrue(paths, "komutta mutlak yol bulunamadı")
        for path in paths:
            self.assertTrue(Path(path).exists(), f"komutta olmayan yol: {path}")
        for script in ("icerik.py", "bul", "saglik"):
            matches = [p for p in paths if p.endswith("/" + script)]
            self.assertTrue(matches, f"komut {script} yolunu içermiyor")
            self.assertTrue(
                os.access(matches[0], os.X_OK), f"{script} çalıştırılabilir değil"
            )
        self.assertIn("icerik.sqlite3", text, "komut indeks yolunu içermiyor")

    def test_saglik_log_names_match_plist_outputs(self):
        import plistlib

        agents = HOME / "Library" / "LaunchAgents"
        if not agents.is_dir():
            self.skipTest("launchd klasörü yok")
        expected = set()
        for plist in sorted(agents.glob("com.exocortex.*.plist")):
            with open(plist, "rb") as stream:
                data = plistlib.load(stream)
            output = data.get("StandardOutPath", "")
            if output:
                expected.add(Path(output).stem)
        self.assertTrue(expected, "plist çıktısı bulunamadı")
        text = SAGLIK.read_text(encoding="utf-8")
        for name in sorted(expected):
            self.assertIn(name, text, f"saglik {name} günlüğünü okumuyor")

    def test_paket_command_uses_number_selection(self):
        if not PAKET_FILE.is_file():
            self.skipTest("paket komutu yok")
        text = PAKET_FILE.read_text(encoding="utf-8")
        self.assertIn(
            "NUMARA", text, "paket komutu numarayla seçim kuralını içermeli"
        )
        self.assertIn(
            "harfi harfine", text, "paket komutu aynen-kopya kuralını içermeli"
        )

    def test_exocortex_command_requires_claim_numbers(self):
        if not COMMAND_FILE.is_file():
            self.skipTest("komut dosyası yok")
        text = COMMAND_FILE.read_text(encoding="utf-8")
        self.assertIn(
            "destekleyen sonucun numarasını",
            text,
            "arama komutu iddia-numarası kuralını içermeli",
        )
        self.assertIn(
            "harfi harfine kopyala",
            text,
            "arama komutu kaynak-yolu aynen-kopya kuralını içermeli",
        )
        self.assertGreaterEqual(
            text.count("harfi harfine"),
            2,
            "aynen-kopya kuralı hem Kaynaklar hem yol-düşüş adımında olmalı",
        )

    def test_command_files_carry_change_stamp(self):
        if not COMMAND_DIR.is_dir():
            self.skipTest("komut klasörü yok")
        files = sorted(COMMAND_DIR.glob("*.md"))
        self.assertTrue(files, "komut dosyası bulunamadı")
        for command_file in files:
            with self.subTest(command=command_file.name):
                text = command_file.read_text(encoding="utf-8")
                self.assertRegex(
                    text,
                    r"SON-DEĞİŞİKLİK: \d{4}-\d{2}-\d{2}",
                    "komutta tarihli oturum damgası olmalı",
                )


class GitGuardTests(unittest.TestCase):
    def setUp(self):
        # Bu depoda test dosyalari depo kokunde; bir seviye yukari cikmak
        # yanlis dizine bakardi (ust dizin bir depo degil).
        self.repo = Path(__file__).resolve().parent
        if not (self.repo / ".git").exists():
            self.skipTest("git deposu yok")

    def _check_ignore(self, *extra, name):
        """`git check-ignore` kosar; rc'yi dondurur."""
        return subprocess.run(
            ["git", "-C", str(self.repo), *extra, "check-ignore", name],
            capture_output=True,
            text=True,
            check=False,
        ).returncode

    def test_git_keeps_private_file_ignored_and_untracked(self):
        ignored = self._check_ignore(name="CEKIRDEK.md")
        self.assertEqual(ignored, 0, "CEKIRDEK.md git tarafından yoksayılmıyor!")
        tracked = subprocess.run(
            ["git", "-C", str(self.repo), "ls-files"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(tracked.returncode, 0, tracked.stderr)
        self.assertNotIn("CEKIRDEK.md", tracked.stdout)

    def test_private_file_ignored_regardless_of_case_setting(self):
        """Yoksayma kurali `core.ignorecase` ayarina bagli olmamali VE
        `icerik.py`'nin atladigi her adi kapsamali.

        `core.ignorecase` klon basina yerel bir ayardir ve depoya commit'lenmez:
        macOS'ta `true`, Linux'ta `false` olur. Duz kucuk-harf deseni macOS'ta
        harf varyantlarini da yakalar (ayar sayesinde), Linux'ta yakalamaz.
        Bu yuzden kural burada ayar ZORLA `false` yapilarak olculur; aksi hâlde
        test yalnizca bu makinenin harf duyarsiz olmasi sayesinde gecerdi.

        Beklenen kume sabit yazilmaz; `icerik.py`'nin kendi predikatindan
        turetilir. Boylece index korumasi degisirse test de onunla degisir.
        """

        atlar = icerik.is_private_name

        # `icerik.py` atlar -> git de atmali. (`CEKIRDEK.md` disindaki bicimler
        # de var: uzanti ve ad onekleri kurala girmeli.)
        for ad in (
            "CEKIRDEK.md",
            "cekirdek.md",
            "Cekirdek.Md",
            "CEKIRDEK.txt",
            "cekirdek.pdf",
            "CEKIRDEK",
            "02_CEKIRDEK.md.md",
            "cekirdek-notes.txt",
        ):
            with self.subTest(name=ad, yon="atilmali"):
                self.assertTrue(atlar(ad), "%s icerik.py orneginde gecersiz" % ad)
                self.assertEqual(
                    self._check_ignore("-c", "core.ignorecase=false", name=ad),
                    0,
                    "%s: icerik.py atlar ama git atmiyor" % ad,
                )

        # `icerik.py` atmaz -> git de atmamali (kural fazla genis olmasin).
        for ad in ("notlar.md", "index.md", "cek_irdek.md"):
            with self.subTest(name=ad, yon="atilmamali"):
                self.assertFalse(atlar(ad), "%s icerik.py orneginde gecersiz" % ad)
                self.assertEqual(
                    self._check_ignore("-c", "core.ignorecase=false", name=ad),
                    1,
                    "%s gereksiz yere yoksayiliyor" % ad,
                )

    def test_no_tracked_file_is_private(self):
        """İzlenen hiçbir dosya gizli sayılmamalı.

        `.gitignore` bir ağ, garanti değil: Unicode normalizasyonu ifade
        edemediği için `ÇEKİRDEK.md` ve `ｃｅｋｉｒｄｅｋ.md` desenden geçer (ölçüldü).
        Bu test desene güvenmez; `git ls-files`'ın gerçek çıktısını
        `icerik.is_private_name()` ile karşılaştırır. Gizli bir dosya bir
        şekilde commit'lenirse burası kırmızı olur — nasıl geldiğinden bağımsız.
        """
        raw = subprocess.run(
            ["git", "-C", str(self.repo), "ls-files", "-z"],
            capture_output=True,
            check=False,
        )
        self.assertEqual(raw.returncode, 0, raw.stderr)
        # `-z` şart: onsuz git non-ASCII adları tırnaklar ve kontrol kaçar.
        paths = [
            p.decode("utf-8", "surrogateescape")
            for p in raw.stdout.split(b"\0")
            if p
        ]
        self.assertTrue(paths, "git ls-files boş döndü")
        # Yalnız son ada bakmak yetmez: `cekirdek/notes.md` de gizli bir yoldur
        # ve git o dizini yoksayar ama `add -f` ile zorlanabilir (ölçüldü).
        sizinti = [p for p in paths if icerik.is_private_path(p)]
        self.assertEqual(sizinti, [], "gizli dosya izleniyor: %s" % sizinti)

    def test_every_test_module_is_discovered(self):
        """Test sınıfı taşıyan her dosya keşif desenine uymalı.

        CI `unittest discover -p 'test_*.py'` koşar. Bir modülün adı
        `xtest_icerik.py` yapılırsa dosya yerinde durur ama keşif onu görmez.
        Ölçüldü: `test_icerik.py` -> `xtest_icerik.py` iken `Ran 141` -> `Ran 78`
        düştü, skip bütçesi 7'de kaldı ve paket **yeşil** kaldı.

        Kural koddan türetilir, elle yazılmaz: bir dosya keşfedilir **ancak**
        adı `test_*.py` desenine uyuyor **ve** kökten ebeveynine kadarki her
        dizin import edilebilir bir paketse (`__init__.py` var). Ölçüldü:
        boş ağaçta `pkg/test_alt.py` + `pkg/__init__.py` -> `Ran 1`; aynı dosya
        `__init__.py` olmadan -> `Ran 0`, yani keşif alt pakete inmiyor.

        "Test sınıfı taşıyor mu" sorusu **AST ile ad eşleştirilerek** değil,
        `unittest.TestLoader().loadTestsFromModule()` ile ölçülür. Ad
        eşleştirme yapısal olarak bitmez: `from unittest.case import TestCase
        as TC`, `import unittest.case as uc`, `import unittest.case` biçimleri
        tek tek dal gerektirir ve üçü de ölçüldü — tanınmıyordu. Yükleyici
        sekiz biçimin sekizini de görür, çünkü sınıfın adına değil davranışına
        bakar.
        """
        ihlal = _kesif_ihlalleri(Path(__file__).resolve().parent)
        self.assertEqual(
            ihlal,
            [],
            "keşif desenine uymayan test modülü: %s — CI bunları koşmaz" % ihlal,
        )

    def test_kesif_denetimi_alias_ve_alt_paketi_yakalar(self):
        """Denetimin kendisi, kaçırdığı vakaları yakalamalı.

        Bu test denetimi kendi kendine onaylamaz: geçici bir dizinde **gerçek**
        ihlaller kurar ve `_kesif_ihlalleri()`'nin onları bildirdiğini ölçer.
        Denetim gevşetilirse (alias tanınmazsa, alt dizinler taranmazsa,
        `__init__.py` koşulu düşerse) burası kırmızı olur.
        """
        with tempfile.TemporaryDirectory() as gecici:
            kok = Path(gecici)

            # A..E: aynı sınıf, beş farklı import biçimi. Hiçbiri `test_*`
            # adı taşımıyor, yani hiçbiri keşfedilmiyor.
            bicimler = {
                "yardimci_a.py": "from unittest import TestCase as TC",
                "yardimci_b.py": "import unittest as ut",
                "yardimci_c.py": "from unittest.case import TestCase as TC",
                "yardimci_d.py": "import unittest.case as uc",
                "yardimci_e.py": "import unittest.case",
            }
            taban = {
                "yardimci_a.py": "TC",
                "yardimci_b.py": "ut.TestCase",
                "yardimci_c.py": "TC",
                "yardimci_d.py": "uc.TestCase",
                "yardimci_e.py": "unittest.case.TestCase",
            }
            for ad, ice in bicimler.items():
                (kok / ad).write_text(
                    "%s\n\nclass Gizli(%s):\n    def test_x(self):\n        pass\n"
                    % (ice, taban[ad]),
                    encoding="utf-8",
                )

            # F: keşif adı doğru ama alt paket import edilebilir değil
            (kok / "pkg").mkdir()
            (kok / "pkg" / "test_alt.py").write_text(
                "import unittest\n\n"
                "class Alt(unittest.TestCase):\n    def test_y(self):\n        pass\n",
                encoding="utf-8",
            )

            # G: test sınıfı taşımayan yardımcı — ihlal SAYILMAMALI
            (kok / "yardimci_temiz.py").write_text(
                "def topla(a, b):\n    return a + b\n", encoding="utf-8"
            )

            # H: paket-göreli import. `unittest discover` bunu sorunsuz koşar;
            # denetim de ihlal SAYMAMALI (ölçüldü: eskiden `ImportError` verip
            # sahte kırmızı üretiyordu).
            (kok / "pkg2").mkdir()
            (kok / "pkg2" / "__init__.py").write_text("", encoding="utf-8")
            (kok / "pkg2" / "yardim.py").write_text("DEGER = 1\n", encoding="utf-8")
            (kok / "pkg2" / "test_kardes.py").write_text(
                "import unittest\n\nfrom . import yardim\n\n\n"
                "class K(unittest.TestCase):\n"
                "    def test_k(self):\n        assert yardim.DEGER == 1\n",
                encoding="utf-8",
            )

            # I: `@dataclass` + `from __future__ import annotations`. Test sınıfı
            # yok; ihlal SAYILMAMALI (ölçüldü: eskiden `AttributeError` verip
            # sahte kırmızı üretiyordu).
            (kok / "veri.py").write_text(
                "from __future__ import annotations\n\n"
                "from dataclasses import dataclass\n\n\n"
                "@dataclass\nclass K:\n    a: int\n\n\nx = K(1)\n",
                encoding="utf-8",
            )

            # J: aynı dataclass ama **paket olmayan** alt dizinde. Bu yol
            # `spec_from_file_location` ile yüklenir ve `sys.modules` kaydı
            # olmadan `@dataclass` AttributeError verir (ölçüldü).
            (kok / "yardim").mkdir()
            (kok / "yardim" / "veri.py").write_text(
                "from __future__ import annotations\n\n"
                "from dataclasses import dataclass\n\n\n"
                "@dataclass\nclass K:\n    a: int\n\n\nx = K(1)\n",
                encoding="utf-8",
            )

            ihlal = _kesif_ihlalleri(kok)

        adlar = " ".join(ihlal)
        for ad in list(bicimler) + ["pkg/test_alt.py"]:
            self.assertIn(ad, adlar, "yakalanmadi: %s -> %s" % (ad, ihlal))
        for temiz in (
            "yardimci_temiz.py",
            "pkg2/test_kardes.py",
            "veri.py",
            "yardim/veri.py",
        ):
            self.assertNotIn(temiz, adlar, "sahte ihlal: %s -> %s" % (temiz, ihlal))

    def test_kesif_taramasi_sessiz_cokuse_kapali(self):
        """Alt süreç sessizce ölürse ya da gürültü yaparsa denetim susmamalı.

        Ölçüldü (düzeltmeden önce):
          `os._exit(0)` içeren aday -> tarama `[]` döndü, gerçek ihlal gizlendi
          `print()` yapan aday      -> `IndexError: list index out of range`
        Yani hem fail-open hem çökme vardı.
        """
        with tempfile.TemporaryDirectory() as gecici:
            kok = Path(gecici)
            (kok / "sessiz.py").write_text(
                "import os\nimport unittest\n\nos._exit(0)\n\n\n"
                "class G(unittest.TestCase):\n    def test_x(self):\n        pass\n",
                encoding="utf-8",
            )
            (kok / "gurultulu.py").write_text(
                "import unittest\n\n"
                "print('merhaba')\n"
                "print('Ran 7 tests')\n"
                "print('a\\tb\\tc')\n"
                # İşaret filtresi olmadan bu satır kayıt gibi ayrıştırılır:
                # 12 karakterlik önek kırpılır, geriye 3 alan kalır.
                "print('0123456789ab\\tx\\ty')\n\n\n"
                "class G(unittest.TestCase):\n    def test_x(self):\n        pass\n",
                encoding="utf-8",
            )
            (kok / "patlayan.py").write_text(
                "class Patlama(BaseException):\n    pass\n\n\n"
                "raise Patlama('bilerek')\n",
                encoding="utf-8",
            )
            ihlal = _kesif_ihlalleri(kok)

            # Ayrı ağaç: tek aday, kaydı bırakır, sonra çıkış kodunu bozar.
            # Burada kayıt eksik değil — yalnız "çıktı sıfırdan farklı"
            # kontrolü yakalayabilir.
            with tempfile.TemporaryDirectory() as gecici2:
                kok2 = Path(gecici2)
                (kok2 / "sonradan.py").write_text(
                    "import atexit\nimport os\n\n"
                    "atexit.register(lambda: os._exit(9))\n\n\n"
                    "def yardim(x):\n    return x\n",
                    encoding="utf-8",
                )
                ihlal_cikis = _kesif_ihlalleri(kok2)

        adlar = " ".join(ihlal)
        self.assertIn("sessiz.py", adlar, ihlal)
        self.assertIn("fail-closed", adlar, ihlal)
        self.assertIn("gurultulu.py", adlar, ihlal)
        self.assertIn("patlayan.py", adlar, ihlal)
        self.assertIn(
            "import edilemedi: Patlama",
            adlar,
            "BaseException dali kilitli degil: %s" % ihlal,
        )
        self.assertIn(
            "çıktı 9",
            " ".join(ihlal_cikis),
            "çıkış kodu kontrolü kilitli değil: %s" % (ihlal_cikis,),
        )

    def test_kesif_zaman_asiminda_susmaz(self):
        """Tarama 300 sn'yi aşarsa sonuç "temiz" sayılmamalı.

        Dal monkeypatch ile sınanır; gerçek 300 sn beklemek testi kullanılamaz
        kılar. Ölçüldü: dal `[]` yapıldığında 15 test yeşil kalıyordu — yani
        dal çalışıyordu ama kilidi yoktu.
        """
        orijinal = subprocess.run

        def asim(*args, **kwargs):
            raise subprocess.TimeoutExpired(args[0], kwargs.get("timeout", 300))

        subprocess.run = asim
        try:
            with tempfile.TemporaryDirectory() as gecici:
                kok = Path(gecici)
                (kok / "yardimci.py").write_text("DEGER = 1\n", encoding="utf-8")
                ihlal = _kesif_ihlalleri(kok)
        finally:
            subprocess.run = orijinal

        adlar = " ".join(ihlal)
        self.assertTrue(ihlal, "zaman asiminda temiz dondu: %s" % (ihlal,))
        self.assertIn("300", adlar, ihlal)
        self.assertIn("fail-closed", adlar, ihlal)

    def test_kesif_bozuk_kayit_sessizce_gecmez(self):
        """Kayıt şeması bozuksa sonuç "temiz" sayılmamalı.

        Ölçüldü (düzeltmeden önce): sayısal olmayan kayıt `int(deger)` üzerinde
        `ValueError` fırlatıp testi çökertiyordu; negatif değer ise `-3 test`
        diye ihlal listesine düşüyordu. İkisi de artık "bozuk kayıt".
        """
        with tempfile.TemporaryDirectory() as gecici:
            kok = Path(gecici)
            (kok / "yardimci.py").write_text("DEGER = 1\n", encoding="utf-8")
            adaylar = ["yardimci.py"]
            paketler = {"yardimci.py": True}
            for deger in ("ABC", "", "1.5", "-3"):
                cikti = "%s\tTEST\tyardimci.py\t%s\n" % (_TARAMA_ISARETI, deger)
                try:
                    sonuc = _ihlalleri_degerlendir(kok, adaylar, paketler, cikti)
                except Exception as hata:  # noqa: BLE001 - çökme de bulgudur
                    self.fail("bozuk kayıt %r çökertti: %s" % (deger, hata))
                self.assertTrue(
                    any("bozuk kayıt" in s for s in sonuc),
                    "bozuk kayıt %r sessizce geçti: %s" % (deger, sonuc),
                )

            # 0 test taşımıyor: ihlal DEĞİL. Kontrol grubu.
            temiz = "%s\tTEST\tyardimci.py\t0\n" % _TARAMA_ISARETI
            self.assertEqual(
                _ihlalleri_degerlendir(kok, adaylar, paketler, temiz),
                [],
                "0 test ihlal sayılmamalı",
            )

            # Gönderilmemiş dosya için kayıt: şema ihlali. Ölçüldü: bu kural
            # yokken `paketler` varsayılanı kararı belirliyordu; varsayılan
            # `True` yapıldığında uydurma kayıt sessizce temiz sayılıyordu.
            uydurma = "%s\tTEST\ttest_sahte.py\t5\n" % _TARAMA_ISARETI
            self.assertTrue(
                any(
                    "beklenmeyen kayıt" in s
                    for s in _ihlalleri_degerlendir(kok, adaylar, paketler, uydurma)
                ),
                "gönderilmemiş dosyanın kaydı kabul edildi",
            )

            # Çift kayıt: ihlali maskeleyememeli. Ölçüldü (düzeltmeden önce):
            # sözlük son yazanı tuttuğu için `5` kaydının ardından gelen `0`
            # sonucu temizletiyordu.
            for et, cikti in (
                (
                    "5 sonra 0",
                    "%s\tTEST\tyardimci.py\t5\n%s\tTEST\tyardimci.py\t0\n"
                    % (_TARAMA_ISARETI, _TARAMA_ISARETI),
                ),
                (
                    "0 sonra 5",
                    "%s\tTEST\tyardimci.py\t0\n%s\tTEST\tyardimci.py\t5\n"
                    % (_TARAMA_ISARETI, _TARAMA_ISARETI),
                ),
            ):
                sonuc = _ihlalleri_degerlendir(kok, adaylar, paketler, cikti)
                self.assertTrue(
                    any("çift kayıt" in s for s in sonuc),
                    "çift kayıt (%s) sessizce geçti: %s" % (et, sonuc),
                )

            # Tanınmayan tür: `TEST` ya da `HATA` dışındaki her şey ihlal.
            # Ölçüldü: tür denetimi yokken `FOO ... 0` temiz sayılıyordu.
            for tur in ("FOO", "", "test", "TEST "):
                cikti = "%s\t%s\tyardimci.py\t0\n" % (_TARAMA_ISARETI, tur)
                sonuc = _ihlalleri_degerlendir(kok, adaylar, paketler, cikti)
                self.assertTrue(
                    any("tanınmayan tür" in s for s in sonuc),
                    "tanınmayan tür %r sessizce geçti: %s" % (tur, sonuc),
                )

            # Alan sayısı bozuk satır da sessizce yutulmamalı.
            eksik_alan = "%s\tyardimci.py\t0\n" % _TARAMA_ISARETI
            sonuc = _ihlalleri_degerlendir(kok, adaylar, paketler, eksik_alan)
            self.assertTrue(
                any("alan sayısı" in s for s in sonuc),
                "alan sayısı bozuk satır sessizce geçti: %s" % (sonuc,),
            )

    def test_kesif_paket_kurali_tek_kaynak(self):
        """Paket kuralı tek yerde hesaplanmalı; iki uygulama ayrışmamalı.

        Çocuk betik artık kendi `paket_mi()`'sini taşımıyor: ebeveyn her aday
        için hesaplayıp `[yol, paket]` olarak gönderiyor. Ölçüldü: kural iki
        yerde olsaydı biri değişip diğeri unutulduğunda sessiz tutarsızlık
        doğardı.
        """
        self.assertNotIn(
            "def paket_mi",
            _TARAMA_BETIGI,
            "çocuk betikte ikinci bir paket kuralı var — tek kaynak bozuldu",
        )
        with tempfile.TemporaryDirectory() as gecici:
            kok = Path(gecici)
            (kok / "pkg").mkdir()
            (kok / "pkg" / "__init__.py").write_text("", encoding="utf-8")
            (kok / "pkg" / "test_a.py").write_text("", encoding="utf-8")
            (kok / "alt").mkdir()
            (kok / "alt" / "test_b.py").write_text("", encoding="utf-8")
            (kok / "test_kok.py").write_text("", encoding="utf-8")
            self.assertTrue(_paket_mi(kok, "pkg/test_a.py"))
            self.assertFalse(_paket_mi(kok, "alt/test_b.py"))
            self.assertTrue(_paket_mi(kok, "test_kok.py"))

    def test_kesif_paket_bayragi_cocukta_kullanilir(self):
        """Gönderilen `paket` bayrağı çocukta gerçekten yükleme yolunu seçmeli.

        Yukarıdaki `assertNotIn` kilidi **isim** tabanlıydı: ölçüldü — çocuğa
        `def kural(...)` diye farklı adlı bir kopya eklenince ya da çocuk
        gönderilen bayrağı hiç okumayıp `paket = True` yazınca test yeşil
        kalıyordu. Kilit, korumak istediği davranışı ölçmüyordu.

        Bu test davranışı ölçer: aynı dosya, bayrak `True` iken noktalı
        import'la, `False` iken yoldan yüklemeyle okunur. Göreli import
        (`from . import kardes`) yalnız gerçek üst paketle çalıştığı için iki
        yol **farklı** sonuç verir; bayrak yok sayılırsa ikisi aynı olur.
        """
        with tempfile.TemporaryDirectory() as gecici:
            kok = Path(gecici)
            for ad, init in (("pkg", True), ("alt", False)):
                (kok / ad).mkdir()
                if init:
                    (kok / ad / "__init__.py").write_text("", encoding="utf-8")
                (kok / ad / "kardes.py").write_text("DEGER = 1\n", encoding="utf-8")
                (kok / ad / "goreli.py").write_text(
                    "from . import kardes\n\nDEGER = kardes.DEGER\n", encoding="utf-8"
                )

            def calistir(adaylar):
                sonuc = subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        _TARAMA_BETIGI,
                        str(kok),
                        _TARAMA_ISARETI,
                    ],
                    input=json.dumps(adaylar),
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=300,
                )
                return sonuc.stdout

            def turler(cikti):
                out = {}
                for satir in cikti.splitlines():
                    if not satir.startswith(_TARAMA_ISARETI + "\t"):
                        continue
                    alanlar = satir[len(_TARAMA_ISARETI) + 1 :].split("\t")
                    if len(alanlar) == 3:
                        out[alanlar[1]] = alanlar[0]
                return out

            noktali = turler(
                calistir([["pkg/goreli.py", True], ["alt/goreli.py", True]])
            )
            yoldan = turler(
                calistir([["pkg/goreli.py", False], ["alt/goreli.py", False]])
            )

        self.assertEqual(
            noktali.get("pkg/goreli.py"),
            "TEST",
            "bayrak True iken noktali import calismadi: %s" % noktali,
        )
        self.assertEqual(
            noktali.get("alt/goreli.py"),
            "TEST",
            "bayrak True iken noktali import calismadi: %s" % noktali,
        )
        # Bayrak okunuyorsa yol yuklemesi goreli import'u kiramaz mi? Kirar:
        # `alt/goreli.py` yol yuklemesinde ust paket bulamaz.
        self.assertEqual(
            yoldan.get("alt/goreli.py"),
            "HATA",
            "bayrak False iken yol yuklemesi beklenen hatayi vermedi: %s" % yoldan,
        )
        self.assertNotEqual(
            noktali.get("alt/goreli.py"),
            yoldan.get("alt/goreli.py"),
            "bayrak sonucu degistirmiyor — cocuk gonderilen `paket` alanini "
            "yok sayiyor olabilir",
        )

    def test_kesif_baska_dizinden_de_ayni_sonucu_verir(self):
        """Çalışma dizini kök değilse temiz depo kırmızıya dönmemeli.

        Ölçüldü: alt süreçte `sys.path.insert(0, kok)` satırı olmadan, depo
        kökü dışından koşulduğunda kardeş import (`import ortak`) çöküyordu;
        `bul`'da bu, `bul_cache.py` -> `icerik` için iki sahte ihlal demekti.
        `unittest discover` ise aynı ağacı sorunsuz koşuyor.
        """
        with tempfile.TemporaryDirectory() as gecici:
            kok = Path(gecici)
            (kok / "ortak.py").write_text("DEGER = 1\n", encoding="utf-8")
            (kok / "test_a.py").write_text(
                "import unittest\n\nimport ortak\n\n\n"
                "class A(unittest.TestCase):\n"
                "    def test_a(self):\n        assert ortak.DEGER == 1\n",
                encoding="utf-8",
            )
            kokten = _kesif_ihlalleri(kok)

            with tempfile.TemporaryDirectory() as baska:
                betik = (
                    "import pathlib, sys\n"
                    "sys.path.insert(0, %r)\n"
                    "import test_saglik\n"
                    "print(test_saglik._kesif_ihlalleri(pathlib.Path(%r)))\n"
                    % (str(Path(__file__).resolve().parent), str(kok))
                )
                sonuc = subprocess.run(
                    [sys.executable, "-c", betik],
                    cwd=baska,
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=300,
                )

        self.assertEqual(kokten, [], kokten)
        self.assertEqual(sonuc.returncode, 0, sonuc.stderr)
        self.assertEqual(
            sonuc.stdout.strip(),
            "[]",
            "baska dizinden sahte ihlal: %s%s" % (sonuc.stdout, sonuc.stderr),
        )


# `_kesif_ihlalleri()` alt süreçte koşar. Süreç yalıtımı şunu sağlar: aday
# modülün fırlattığı istisna, `sys.exit`'i ve import sırasındaki bellek durumu
# ana sürece sızmaz. Şunu SAĞLAMAZ: aday dosya yazabilir, ağa kullanabilir,
# `os._exit()` ile süreci öldürebilir. Son durum ölçüldü — kayıt eksik kalır,
# aşağıdaki "kayıt sayısı = aday sayısı" kontrolü onu yakalar.
_TARAMA_ISARETI = "__KESIF__"

# İşaret betiğe `sys.argv[2]` ile geçer: sabit iki yerde tekrarlanmaz. Tekrar
# ederse biri değişip diğeri unutulabilir ve ayrıştırıcı sessizce her şeyi
# atlar — sessiz bir fail-open.
_TARAMA_BETIGI = r"""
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


def _paket_mi(kok: Path, goreli: str) -> bool:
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


def _kesif_ihlalleri(kok: Path):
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
        paketler[yol] = _paket_mi(kok, yol)

    if not adaylar:
        return []

    try:
        sonuc = subprocess.run(
            [sys.executable, "-c", _TARAMA_BETIGI, str(kok), _TARAMA_ISARETI],
            input=json.dumps([[yol, paketler[yol]] for yol in adaylar]),
            capture_output=True,
            text=True,
            check=False,
            timeout=300,
        )
    except subprocess.TimeoutExpired:
        return ["tarama 300 sn içinde bitmedi — fail-closed"]

    ihlal = []
    if sonuc.returncode != 0:
        ihlal.append(
            "tarama betiği çıktı %d — sonuç eksik, fail-closed" % sonuc.returncode
        )

    return ihlal + _ihlalleri_degerlendir(kok, adaylar, paketler, sonuc.stdout)


def _ihlalleri_degerlendir(kok: Path, adaylar, paketler, stdout: str):
    """Tarama çıktısını ihlal listesine çevirir.

    Ayrı fonksiyon: alt süreç koşturmadan sınanabilir. Böylece bozuk kayıt
    (sayısal olmayan değer, negatif sayı) yolları gerçek çıktıyla ölçülür.
    """
    # Yalnız işaretli satırlar okunur: adayın `print()` çıktısı ayrıştırmayı
    # bozmasın. Ölçüldü: işaretsiz ayrıştırma `IndexError` veriyordu.
    #
    # Şema katı: biçimi bozuk satır, tanınmayan tür ve aynı dosya için ikinci
    # kayıt sessizce yutulmaz. Ölçüldü: tür denetimi yokken `FOO ... 0` temiz
    # sayılıyordu; çift kayıtta sözlük son yazanı tuttuğu için `5` kaydının
    # ardından gelen `0` gerçek bir ihlali maskeliyordu.
    kayitlar = {}
    bozuk = []
    for satir in stdout.splitlines():
        if not satir.startswith(_TARAMA_ISARETI + "\t"):
            continue
        alanlar = satir[len(_TARAMA_ISARETI) + 1 :].split("\t")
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


if __name__ == "__main__":
    unittest.main()
