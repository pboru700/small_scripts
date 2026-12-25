#!/usr/bin/env python3
"""Animacja okładki z warstw pliku XCF (GIMP) -> MP4.

    python3 animuj_okladke.py okładka.xcf [-o wynik.mp4]
    python3 animuj_okladke.py okładka.xcf --klatka 2.5     # podgląd PNG z 2.5 s

Wymaga programów `magick` i `ffmpeg`. Biblioteki numpy i opencv (przypięte
wersje) skrypt instaluje przy pierwszym uruchomieniu we własnym środowisku
~/.cache/animuj_okladke.

Bez losowości: ten sam XCF + te same wersje narzędzi = identyczny plik.

Role warstw (ukryte są pomijane), wg nazw i kolejności w GIMP-ie:
    najniższa warstwa      zdjęcie w tle
    "Tło"                  półprzezroczyste kolorowe panele
    "pasek"                pas pod tytułem
    "logo..."              logo kanału
    wszystko nad logo      tytuł (animowany literami)
    pozostałe              pudełka gier, od spodu do wierzchu
"""
import argparse
import math
import os
import struct
import subprocess
import sys
import tempfile
import unicodedata
from multiprocessing import get_context
from pathlib import Path

WYMAGANIA = ["numpy==2.5.5", "opencv-python-headless==5.1.0.95"]


def srodowisko():
    """Uruchamia skrypt ponownie w środowisku z przypiętymi bibliotekami."""
    venv = Path.home() / ".cache" / "animuj_okladke"
    if Path(sys.prefix).resolve() == venv.resolve():
        return
    py, znacznik = venv / "bin" / "python", venv / "wymagania.txt"
    if not znacznik.exists() or znacznik.read_text() != "\n".join(WYMAGANIA):
        print("Pierwsze uruchomienie: instaluję biblioteki w", venv)
        subprocess.run([sys.executable, "-m", "venv", "--clear", str(venv)], check=True)
        subprocess.run([str(py), "-m", "pip", "-q", "--disable-pip-version-check",
                        "install", *WYMAGANIA], check=True)
        znacznik.write_text("\n".join(WYMAGANIA))
    os.execv(str(py), [str(py), os.path.abspath(__file__), *sys.argv[1:]])


if __name__ == "__main__":
    srodowisko()

import cv2  # noqa: E402
import numpy as np  # noqa: E402

cv2.setNumThreads(1)

# ---------------------------------------------------------------- USTAWIENIA
WYSOKOSC = 1440        # szerokość wynika z proporcji okładki
FPS = 30
PODKLATKI = 8          # rozmycie ruchu: liczba próbek na klatkę
MIGAWKA = 0.5          # część klatki, przez którą "otwarta" jest migawka

# czasy w sekundach
T_PANELE = 0.15
T_PUDELKA = 0.75       # start pierwszego pudełka
PUDELKA_ROZRZUT = 1.05 # tyle mija między startem pierwszego i ostatniego
PUDELKO_CZAS = 0.60
LOGO_CZAS = 0.65
LITERA_CZAS = 0.45
LITERY_ROZRZUT = 0.65
POSTOJ = 2.0           # gotowa okładka na końcu
# ---------------------------------------------------------------------------


# ---- odczyt XCF
def czytaj_xcf(sciezka):
    """Rozmiar obrazu i warstwy od spodu do wierzchu."""
    d = Path(sciezka).read_bytes()
    if d[:9] != b"gimp xcf ":
        sys.exit("To nie jest plik XCF.")
    wersja = int(d[10:13]) if d[9:10] == b"v" else 0
    if wersja < 11:
        sys.exit("Stary format XCF: zapisz plik w GIMP 2.10 lub nowszym.")

    def u32(p):
        return struct.unpack_from(">I", d, p)[0]

    def wlasciwosci(p):
        w = {}
        while True:
            typ, dl = u32(p), u32(p + 4)
            p += 8
            if typ == 0:
                return w, p
            w[typ] = d[p:p + dl]
            p += dl

    szer, wys = u32(14), u32(18)
    _, p = wlasciwosci(30)
    adresy = []
    while (a := struct.unpack_from(">Q", d, p)[0]):
        adresy.append(a)
        p += 8

    warstwy = []
    granice = sorted(adresy) + [len(d)]
    for a in adresy:
        dl = u32(a + 12)
        nazwa = d[a + 16:a + 16 + dl - 1].decode("utf-8")
        w, _ = wlasciwosci(a + 16 + dl)
        x, y = struct.unpack(">ii", w[15]) if 15 in w else (0, 0)
        koniec = granice[granice.index(a) + 1]
        warstwy.append(dict(nazwa=nazwa, x=x, y=y,
                            widoczna=struct.unpack(">I", w[8])[0] != 0 if 8 in w else True,
                            cien=czytaj_cien(d[a:koniec])))
    return szer, wys, warstwy[::-1]


def czytaj_cien(blok):
    """Parametry efektu gegl:dropshadow warstwy albo None."""
    i = blok.find(b"gegl:dropshadow\0")
    if i < 0:
        return None
    c = dict(x=20.0, y=20.0, radius=10.0, opacity=0.5)
    for k in c:
        klucz = struct.pack(">I", len(k) + 1) + k.encode() + b"\0"
        j = blok.find(klucz, i, i + 1000)
        if j >= 0:
            c[k] = struct.unpack_from(">f", blok, j + len(klucz) + 4)[0]
    return c


# ---- piksele: float, światło liniowe (tak miesza GIMP), alfa premultiplied
def do_liniowego(s):
    return np.where(s <= .04045, s / 12.92, ((s + .055) / 1.055) ** 2.4)


def do_srgb(v):
    return np.where(v <= .0031308, v * 12.92, 1.055 * np.maximum(v, 1e-9) ** (1 / 2.4) - .055)


def czytaj_piksele(xcf, liczba):
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["magick", str(xcf), "-depth", "8", f"PNG32:{tmp}/%03d.png"], check=True)
        pliki = sorted(Path(tmp).glob("*.png"))
        if len(pliki) != liczba:
            sys.exit(f"magick odczytał {len(pliki)} warstw, a XCF ma ich {liczba} "
                     "(grupy warstw nie są obsługiwane).")
        return [cv2.imread(str(p), cv2.IMREAD_UNCHANGED) for p in pliki]


def premult(bgra):
    m = bgra.astype(np.float32) / 255
    return np.dstack([do_liniowego(m[..., :3]) * m[..., 3:], m[..., 3:]]).astype(np.float32)


def rozdziel_cien(m, x, y, c):
    """(cień, warstwa, x, y), obie bitmapy z marginesem na cień."""
    if c is None:
        return None, m, x, y
    r = int(max(abs(c["x"]), abs(c["y"])) + 4 * c["radius"]) + 2
    m = cv2.copyMakeBorder(m, r, r, r, r, cv2.BORDER_CONSTANT, value=(0, 0, 0, 0))
    a = cv2.warpAffine(m[..., 3], np.float32([[1, 0, c["x"]], [0, 1, c["y"]]]), m.shape[1::-1])
    s = np.zeros_like(m)
    s[..., 3] = cv2.GaussianBlur(a, (0, 0), max(c["radius"], .01)) * c["opacity"]
    return s, m, x - r, y - r


# ---- krzywe ruchu
def postep(t, start, czas):
    return min(1.0, max(0.0, (t - start) / czas))


def hamowanie(p):
    return 1 - (1 - p) ** 4


def sprezyna(p, c):
    """Dojazd z lekkim przestrzeleniem celu."""
    return 1 + (c + 1) * (p - 1) ** 3 + c * (p - 1) ** 2


# ---- scena: lista (bitmapa, x, y, oś, ruch); ruch(t) -> dx, dy, skala, obrót, alfa
def panele(bgra):
    """Dzieli warstwę "Tło" na dwa panele według dwóch dominujących kolorów."""
    m = premult(bgra)
    kol, ile = np.unique(bgra[bgra[..., 3] > 0][:, :3], axis=0, return_counts=True)
    kol = kol[np.argsort(-ile, kind="stable")].astype(np.float32)
    if len(kol) < 2:
        return [m]
    os_ = kol[1] - kol[0]
    f = ((bgra[..., :3] - kol[0]) @ os_ / (os_ @ os_)).clip(0, 1)[..., None].astype(np.float32)
    return [m * (1 - f), m * f]


def srodek_x(m):
    a = m[..., 3].sum(0)
    return float((a * np.arange(len(a))).sum() / max(a.sum(), 1e-9))


def skad(x0, y0, x1, y1, W, H):
    """Najkrótsza droga poza kadr (góra/dół/prawo/lewo) z zapasem."""
    z = 120
    drogi = [(y1, (0, -y1 - z)), (H - y0, (0, H - y0 + z)),
             (W - x0, (W - x0 + z, 0)), (x1, (-x1 - z, 0))]
    return min(drogi, key=lambda v: v[0])[1]


def zbuduj(xcf):
    W, H, opis = czytaj_xcf(xcf)
    for o, px in zip(opis, czytaj_piksele(xcf, len(opis))):
        o["px"] = px
    opis = [o for o in opis if o["widoczna"]]
    norm = [unicodedata.normalize("NFC", o["nazwa"]).casefold().strip() for o in opis]
    i_logo = next((i for i, n in enumerate(norm) if n.startswith("logo")), None)
    if i_logo is None:
        sys.exit('Brak widocznej warstwy o nazwie zaczynającej się od "logo".')

    role = []
    for i, n in enumerate(norm):
        role.append("zdjecie" if i == 0 else "tlo" if n == "tło" else "pasek" if n == "pasek"
                    else "logo" if i == i_logo else "tytul" if i > i_logo else "pudelko")
    for o, r in zip(opis, role):
        print(f"  {r:8} {o['nazwa']}")

    scena, litery = [], []
    n_pud = role.count("pudelko")
    t_logo = T_PUDELKA + (PUDELKA_ROZRZUT + PUDELKO_CZAS - .05 if n_pud else 0)
    t_tytul = t_logo + LOGO_CZAS - .05
    nr = 0

    for o, rola in zip(opis, role):
        x, y = o["x"], o["y"]
        if rola == "zdjecie":
            scena.append((premult(o["px"]), x, y, (W / 2, H / 2), lambda t:
                          (0, 0, 1 + .10 * (1 - hamowanie(postep(t, 0, t_tytul))), 0, 1)))
        elif rola == "tlo":
            for k, m in enumerate(panele(o["px"])):
                znak = 1 if srodek_x(m) + x > W / 2 else -1
                scena.append((m, x, y, (0, 0), lambda t, z=znak, s=T_PANELE + .1 * k:
                              (z * W * 1.02 * (1 - hamowanie(postep(t, s, .7))), 0, 1, 0, 1)))
        elif rola == "pasek":
            wiersze = np.flatnonzero(o["px"][..., 3].max(1))
            dy = H - (y + int(wiersze[0])) + 10
            scena.append((premult(o["px"]), x, y, (0, 0), lambda t, dy=dy:
                          (0, dy * (1 - hamowanie(postep(t, T_PANELE + .2, .55))), 1, 0, 1)))
        elif rola == "pudelko":
            ys, xs = np.nonzero(o["px"][..., 3] > 8)
            x0, x1, y0, y1 = x + xs.min(), x + xs.max(), y + ys.min(), y + ys.max()
            dx, dy = map(float, skad(x0, y0, x1, y1, W, H))
            start = T_PUDELKA + PUDELKA_ROZRZUT * nr / max(1, n_pud - 1)
            obrot = 9 if nr % 2 == 0 else -9
            nr += 1

            def ruch(t, s=start, dx=dx, dy=dy, r=obrot):
                p = postep(t, s, PUDELKO_CZAS)
                e = sprezyna(p, 1.1)
                return dx * (1 - e), dy * (1 - e), 1 - .12 * (1 - e), r * (1 - e), float(p > 0)
            cien, m, mx, my = rozdziel_cien(premult(o["px"]), x, y, o["cien"])
            for b in (cien, m):
                if b is not None:
                    scena.append((b, mx, my, ((x0 + x1) / 2, (y0 + y1) / 2), ruch))
        elif rola == "logo":
            ys, xs = np.nonzero(o["px"][..., 3] > 200)   # bez miękkiego cienia
            os_logo = (x + (xs.min() + xs.max()) / 2, y + (ys.min() + ys.max()) / 2)

            def ruch(t):
                p = postep(t, t_logo, LOGO_CZAS)
                e = sprezyna(p, 2.0)
                return 0, 0, max(.001, e), -50 * (1 - e), min(1.0, p * 6)
            cien, m, mx, my = rozdziel_cien(premult(o["px"]), x, y, o["cien"])
            for b in (cien, m):
                if b is not None:
                    scena.append((b, mx, my, os_logo, ruch))
        else:
            # litery = fragmenty rozdzielone pustymi kolumnami
            pelne = o["px"][..., 3].max(0) > 5
            zm = np.flatnonzero(np.diff(np.r_[0, pelne.astype(int), 0]))
            m = premult(o["px"])
            gora = y + int(np.flatnonzero(o["px"][..., 3].max(1))[0])
            for a, b in zip(zm[::2], zm[1::2]):
                litery.append((m[:, a:b], x + int(a), y, o["cien"], H - gora + 60))

    cienie, znaki = [], []
    for k, (m, x, y, c, dy) in enumerate(litery):
        def ruch(t, s=t_tytul + LITERY_ROZRZUT * k / max(1, len(litery) - 1), dy=dy):
            p = postep(t, s, LITERA_CZAS)
            return 0, dy * (1 - sprezyna(p, 1.7)), 1, 0, float(p > 0)
        cien, m, x, y = rozdziel_cien(m, x, y, c)
        if cien is not None:
            cienie.append((cien, x, y, (0, 0), ruch))
        znaki.append((m, x, y, (0, 0), ruch))
    koniec_ruchu = t_tytul + (LITERY_ROZRZUT + LITERA_CZAS if litery else 0)
    return W, H, scena + cienie + znaki, koniec_ruchu


# ---- render
class Render:
    def __init__(self, xcf):
        w, h, self.scena, self.koniec_ruchu = zbuduj(xcf)
        self.k = WYSOKOSC / h
        self.pamiec = {}       # ostatnie przekształcenie każdej bitmapy
        self.W, self.H = round(w * self.k / 2) * 2, WYSOKOSC
        self.klatek = math.ceil((self.koniec_ruchu + POSTOJ) * FPS)

    def chwila(self, t):
        c = np.zeros((self.H, self.W, 3), np.float32)
        for nr, (m, x, y, (px, py), ruch) in enumerate(self.scena):
            stan = dx, dy, skala, obrot, alfa = ruch(t)
            if alfa <= 0:
                continue
            if nr in self.pamiec and self.pamiec[nr][0] == stan:
                self.naloz(c, *self.pamiec[nr][1:])
                continue
            h, w = m.shape[:2]
            a = self.k * skala * math.cos(math.radians(obrot))
            b = self.k * skala * math.sin(math.radians(obrot))
            ox, oy = x + .5 - px, y + .5 - py
            M = np.array([[a, -b, a * ox - b * oy + self.k * (px + dx) - .5],
                          [b, a, b * ox + a * oy + self.k * (py + dy) - .5]])
            rogi = M @ np.array([[0, w, 0, w], [0, 0, h, h], [1, 1, 1, 1]])
            x0, y0 = np.maximum(np.floor(rogi.min(1)).astype(int) - 2, 0)
            x1, y1 = np.minimum(np.ceil(rogi.max(1)).astype(int) + 2, [self.W, self.H])
            if x1 <= x0 or y1 <= y0:
                continue
            M[:, 2] -= [x0, y0]
            s = cv2.warpAffine(m, M, (int(x1 - x0), int(y1 - y0)), flags=cv2.INTER_CUBIC)
            s = s.clip(0, 1) * np.float32(alfa)
            self.pamiec[nr] = (stan, s, x0, y0)
            self.naloz(c, s, x0, y0)
        return c

    @staticmethod
    def naloz(c, s, x0, y0):
        cel = c[y0:y0 + s.shape[0], x0:x0 + s.shape[1]]
        cel *= 1 - s[..., 3:]
        cel += s[..., :3]

    def klatka(self, i):
        t = i / FPS
        n = 1 if t > self.koniec_ruchu else PODKLATKI
        c = sum(self.chwila(t + j / n * MIGAWKA / FPS) for j in range(n)) / n
        return (do_srgb(c.clip(0, 1)) * 255 + .5).astype(np.uint8)


R = None


def _klatka(i):
    return R.klatka(i).tobytes()


def film(wyjscie):
    # najpierw plik tymczasowy, żeby przerwany render nie zniszczył starego wyniku
    tmp = wyjscie.with_name(wyjscie.stem + ".czesc.mp4")
    ruchome = min(R.klatek, math.floor(R.koniec_ruchu * FPS) + 1)
    enc = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24",
         "-s", f"{R.W}x{R.H}", "-r", str(FPS), "-i", "-", "-vf",
         "scale=out_color_matrix=bt709:out_range=tv:flags=bicubic+accurate_rnd+full_chroma_int,"
         "format=yuv420p",
         "-c:v", "libx264", "-preset", "slow", "-crf", "14", "-threads", "4",
         "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
         "-map_metadata", "-1", "-fflags", "+bitexact", "-flags:v", "+bitexact",
         "-movflags", "+faststart", str(tmp)], stdin=subprocess.PIPE)
    # fork: procesy potomne dziedziczą wczytane warstwy bez kopiowania
    with get_context("fork").Pool(min(6, os.cpu_count() or 1)) as pula:
        for i, b in enumerate(pula.imap(_klatka, range(ruchome))):
            enc.stdin.write(b)
            print(f"\r  klatka {i + 1}/{R.klatek}", end="", flush=True)
    if ruchome < R.klatek:
        b = _klatka(R.klatek - 1)
        for _ in range(ruchome, R.klatek):
            enc.stdin.write(b)
    enc.stdin.close()
    if enc.wait():
        sys.exit("\nffmpeg zakończył się błędem.")
    tmp.replace(wyjscie)
    print(f"\nGotowe: {wyjscie} ({R.klatek / FPS:.2f} s, {R.W}x{R.H}, {FPS} kl./s)")


def main():
    global R
    ap = argparse.ArgumentParser(description="Animacja okładki z warstw XCF -> MP4")
    ap.add_argument("xcf", type=Path)
    ap.add_argument("-o", "--wyjscie", type=Path)
    ap.add_argument("--klatka", type=float, nargs="+", metavar="SEK",
                    help="zamiast filmu zapisz PNG z podanych sekund")
    a = ap.parse_args()
    wyj = a.wyjscie or a.xcf.with_name(a.xcf.stem + "_animacja.mp4")
    R = Render(a.xcf)
    if a.klatka:
        for s in a.klatka:
            p = wyj.with_name(f"{wyj.stem}_{s:.2f}s.png")
            p.write_bytes(cv2.imencode(".png", R.klatka(round(s * FPS)))[1].tobytes())
            print("Zapisano", p)
    else:
        film(wyj)


if __name__ == "__main__":
    main()
