#!/usr/bin/env python3
"""
Czyści nagranie mowy w trzech krokach:

  1. Pisk: wąskie filtry notch na KAŻDEJ harmonicznej tonu f0 (domyślnie 1 kHz,
     typowe zakłócenie USB) od --min-freq do końca pasma. Wycinane są wszystkie
     harmoniczne, także te, które pojawiają się tylko chwilami. Tam, gdzie
     resztka pisku 1-2 kHz przebija się przez głos, pasmo ±50 Hz jest chwilowo
     ściszane (--przytnij).
  2. Przydźwięk sieciowy: bardzo wąskie notche (domyślnie 2 Hz) na 50 Hz
     i harmonicznych do 1 kHz, tylko tam, gdzie brum faktycznie jest.
     Bas głosu poza tymi kilkoma hercami zostaje nietknięty.
  3. Szum szerokopasmowy: redukcja widmowa z profilem szumu pobranym
     automatycznie z najcichszych fragmentów (jak Noise Reduction w Audacity).
     Tłumienie jest ograniczone (--redukcja), żeby nie robić „bulgotania” w głosie.

Filtry notch działają bez przesunięcia fazy. Wynik trafia obok pliku wejściowego
jako <nazwa>_wyczyszczone.<rozszerzenie>, w tym samym formacie próbek.

Użycie:
    python3 usun_pisk.py nagranie.wav
    python3 usun_pisk.py nagranie.wav --redukcja 18      # mocniejsze odszumianie
    python3 usun_pisk.py nagranie.wav --redukcja 0       # bez odszumiania
    python3 usun_pisk.py nagranie.wav --siec 60          # USA: brum 60 Hz
    python3 usun_pisk.py nagranie.wav --tylko-analiza

Wymaga: pip install numpy scipy soundfile

Do zaimportowania: waveform_argparse.py używa `wyczysc_plik()` dla opcji --audio-repair.
"""
import argparse
import sys
from dataclasses import dataclass, fields
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.ndimage import median_filter, uniform_filter
from scipy.signal import istft, iirnotch, sosfiltfilt, stft, tf2sos

NFFT = 65536


# ---------------------------------------------------------------- analiza ---

def widmo(x, fs, percentyl):
    """Percentyl widma po czasie. 50 = tony stałe, 90 = także tony chwilowe."""
    mono = x.mean(axis=1)
    n = len(mono) // NFFT * NFFT
    if n == 0:
        sys.exit("Plik za krótki do analizy (min. ~1.5 s).")
    segs = mono[:n].reshape(-1, NFFT) * np.hanning(NFFT)
    p = np.percentile(np.abs(np.fft.rfft(segs, axis=1)) ** 2, percentyl, axis=0)
    db = 10 * np.log10(p + 1e-20)
    tlo = median_filter(db, size=401, mode="nearest")
    return np.fft.rfftfreq(NFFT, 1 / fs), db, tlo


def szczyt(f, db, tlo, cel, zakres_hz):
    """Dokładna częstotliwość i wysokość szczytu w okolicy `cel`."""
    df = f[1]
    c = int(round(cel / df))
    r = max(2, int(zakres_hz / df))
    lo, hi = max(1, c - r), min(len(db) - 2, c + r)
    j = lo + int(np.argmax(db[lo:hi + 1]))
    a, b, g = db[j - 1], db[j], db[j + 1]
    mian = a - 2 * b + g
    d = 0.5 * (a - g) / mian if mian != 0 else 0.0
    return (j + d) * df, b - tlo[j]


def harmoniczne(widm, fs, f0, od_hz, do_hz, zakres_hz):
    f, db, tlo = widm
    k = max(1, int(np.ceil(od_hz / f0 - 1e-9)))
    out = []
    while k * f0 <= min(do_hz, fs / 2 - 50):
        fp, w = szczyt(f, db, tlo, k * f0, zakres_hz)
        out.append((k, fp, w))
        k += 1
    return out


def tony_pisku(x, fs, f0, min_freq, prog):
    """Wszystkie harmoniczne f0. Dokładne f0 dopasowane do wyraźnych szczytów."""
    widm = widmo(x, fs, 90)
    h = harmoniczne(widm, fs, f0, min_freq, fs / 2, 0.005 * f0)
    mocne = [(k, fp, w) for k, fp, w in h if w >= prog]
    if not mocne:
        return [], h
    k = np.array([m[0] for m in mocne], float)
    fp = np.array([m[1] for m in mocne])
    w = np.array([m[2] for m in mocne])
    f0_dok = np.sum(w * fp * k) / np.sum(w * k * k)  # ważone LSQ fp ≈ k·f0
    tony = []
    for kk, fpk, wk in h:
        # wyraźny szczyt: bierz zmierzony; słaby/brak: przewidziany z f0
        tony.append(fpk if wk >= prog else kk * f0_dok)
    return tony, h


def tony_brumu(x, fs, siec, prog):
    """Brum szukany tylko w pauzach: w mowie linia ~100 Hz to zwykle wysokość głosu."""
    mono = x.mean(axis=1)
    n = fs  # okna 1 s -> rozdzielczość 1 Hz
    ramki = mono[: len(mono) // n * n].reshape(-1, n)
    if len(ramki) < 4:
        return []
    rms = ramki.std(axis=1)
    cisza = ramki[rms <= np.percentile(rms, 10)]
    p = np.mean(np.abs(np.fft.rfft(cisza * np.hanning(n), axis=1)) ** 2, axis=0)
    db = 10 * np.log10(p + 1e-20)
    tlo = median_filter(db, size=21, mode="nearest")  # ±10 Hz
    f = np.fft.rfftfreq(n, 1 / fs)
    h = harmoniczne((f, db, tlo), fs, siec, siec, 1000, 1.5)
    return [(fp, w) for _, fp, w in h if w >= prog]


# --------------------------------------------------------------- obróbka ---

def notche(x, fs, czestotliwosci, bw):
    if not czestotliwosci:
        return x
    sos = np.vstack([tf2sos(*iirnotch(fq, fq / bw, fs)) for fq in czestotliwosci])
    return sosfiltfilt(sos, x, axis=0)


def impulsy_pisku(x, fs, tony, szer_hz, prog_db, okno_s=0.085, ref_pct=75, wygladz=3):
    """Pisk impulsowy (włącza się np. podczas mowy) ma szerokie wstęgi boczne,
    których wąski notch nie łapie. W paśmie ±szer_hz wokół każdej harmonicznej
    tniemy tylko te chwile i prążki, które wystają ponad sąsiedztwo o prog_db,
    sprowadzając je do poziomu sąsiedztwa. Poza tym pasmo zostaje nietknięte."""
    if not tony or szer_hz <= 0:
        return x
    n = int(2 ** round(np.log2(okno_s * fs)))
    hop = n // 4
    f, _, Z = stft(x.T, fs, nperseg=n, noverlap=n - hop, axis=-1)
    P = uniform_filter(np.mean(np.abs(Z) ** 2, axis=0), size=(1, wygladz), mode="nearest")
    G = np.ones_like(P)
    prog = 10 ** (prog_db / 10)
    for fq in tony:
        d = np.abs(f - fq)
        pasmo = d <= szer_hz
        sasiedzi = (d > szer_hz + 30) & (d <= szer_hz + 350)
        if not pasmo.any() or sasiedzi.sum() < 4:
            continue
        ref = np.percentile(P[sasiedzi], ref_pct, axis=0)[None]   # (1, t)
        Pb = P[pasmo]
        G[pasmo] = np.where(Pb > prog * ref, np.sqrt(ref / (Pb + 1e-20)), 1.0)
    G = np.minimum(G, uniform_filter(G, size=(1, 3), mode="nearest"))  # bez „cykania” na brzegach
    _, y = istft(Z * G[None], fs, nperseg=n, noverlap=n - hop, time_axis=-1, freq_axis=-2)
    y = y.T[: len(x)]
    if len(y) < len(x):
        y = np.pad(y, ((0, len(x) - len(y)), (0, 0)))
    return y


def przytnij_glos(y, fs, tony, glebokosc_db, szer_hz, prog_db, okno_s=0.085):
    """Pisk na 1-2 kHz leży w środku pasma głosu, więc filtr nie zdejmie go do zera.
    W chwilach, gdy w oczyszczonym sygnale pasmo ±40 Hz wokół harmonicznej wciąż
    wystaje ponad sąsiedztwo (120-400 Hz dalej) o prog_db, ściszamy pasmo ±szer_hz
    maks. o glebokosc_db. Głos traci tam trochę, ale resztka pisku ginie."""
    if not tony or glebokosc_db <= 0:
        return y, 0.0
    from scipy.ndimage import maximum_filter1d
    n = int(2 ** round(np.log2(okno_s * fs)))
    hop = n // 4
    f, _, Z = stft(y.T, fs, nperseg=n, noverlap=n - hop, axis=-1)
    P = np.mean(np.abs(Z) ** 2, axis=0)
    tlum_db = np.zeros(P.shape)
    for fq in tony:
        d = np.abs(f - fq)
        pasmo, sasiedzi = d <= 40, (d > 120) & (d <= 400)
        if not pasmo.any() or sasiedzi.sum() < 4:
            continue
        wystaje = 10 * np.log10((P[pasmo].mean(axis=0) + 1e-20) / (np.median(P[sasiedzi], axis=0) + 1e-20))
        g = np.clip((wystaje - prog_db) / 4.0 + 0.5, 0, 1)    # płynnie wokół progu
        g = maximum_filter1d(g, 3)                            # łapie brzegi impulsu
        g = uniform_filter(g, 3, mode="nearest")              # bez „pompowania”
        ksztalt = np.where(d <= szer_hz, 0.5 + 0.5 * np.cos(np.pi * d / szer_hz), 0.0)
        tlum_db = np.maximum(tlum_db, glebokosc_db * ksztalt[:, None] * g[None, :])
    G = 10 ** (-tlum_db / 20)
    _, out = istft(Z * G[None], fs, nperseg=n, noverlap=n - hop, time_axis=-1, freq_axis=-2)
    out = out.T[: len(y)]
    if len(out) < len(y):
        out = np.pad(out, ((0, len(y) - len(out)), (0, 0)))
    return out, float(np.mean(tlum_db.max(axis=0) > 1.0))


def odszum(x, fs, redukcja_db, sila):
    """Redukcja widmowa. Jedno wzmocnienie dla wszystkich kanałów (stereo bez zmian)."""
    if redukcja_db <= 0:
        return x
    n = 2048 if fs <= 48000 else 4096
    hop = n // 4
    _, _, Z = stft(x.T, fs, nperseg=n, noverlap=n - hop, axis=-1)  # (kan, f, t)
    P = np.mean(np.abs(Z) ** 2, axis=0)                              # (f, t)

    # profil szumu: w każdym paśmie osobno 10. percentyl mocy w czasie
    # (nie wymaga długich pauz i nie łapie końcówek słów jako „szumu”)
    Ps = uniform_filter(P, size=(3, 5), mode="nearest")
    N = np.percentile(Ps, 10, axis=1, keepdims=True)
    G = np.clip(1 - sila * N / (Ps + 1e-20), 0, 1)
    podloga = 10 ** (-redukcja_db / 20)
    G = np.maximum(G, podloga)
    G = uniform_filter(G, size=(5, 3), mode="nearest")  # wygładza, bez „muzycznego szumu”

    _, y = istft(Z * G[None], fs, nperseg=n, noverlap=n - hop, time_axis=-1, freq_axis=-2)
    y = y.T[: len(x)]
    if len(y) < len(x):
        y = np.pad(y, ((0, len(x) - len(y)), (0, 0)))
    return y


def przywroc_cisze(x, y, fs, prog_dbfs=-80.0, min_s=0.01, przejscie_s=0.005):
    """W miejscach cyfrowej ciszy (cięcia, wyciszenia) filtry „dzwonią” resztką
    pisku sprzed cięcia. Tam przywracamy oryginał z krótkim przenikaniem."""
    from scipy.ndimage import label, maximum_filter1d
    env = maximum_filter1d(np.abs(x).max(axis=1), max(1, int(0.002 * fs)))
    lab, n = label(env < 10 ** (prog_dbfs / 20))
    if n == 0:
        return y, 0
    dl = np.bincount(lab)
    maska = (dl[lab] >= int(min_s * fs)) & (lab > 0)
    w = uniform_filter(maska.astype(float), size=max(1, int(przejscie_s * fs)), mode="nearest")
    ile = int(np.count_nonzero(dl[1:] >= int(min_s * fs)))
    return y * (1 - w[:, None]) + x * w[:, None], ile


# --------------------------------------------------------------- raport ---

def poziomy(x, fs):
    """Szum w pauzach i poziom mowy [dBFS]."""
    m = x.mean(axis=1)
    fr = int(0.05 * fs)
    r = 20 * np.log10(m[: len(m) // fr * fr].reshape(-1, fr).std(axis=1) + 1e-12)
    return np.percentile(r, 2), np.percentile(r, 90)


@dataclass
class Opcje:
    f0: float = 1000.0
    min_freq: float = 1000.0
    bw: float = 10.0
    bw_niskie: float = 30.0
    prog: float = 6.0
    impulsy: float = 40.0
    impulsy_prog: float = 8.0
    przytnij: float = 9.0
    przytnij_szer: float = 50.0
    przytnij_prog: float = 5.0
    siec: float = 50.0
    bw_siec: float = 2.0
    redukcja: float = 12.0
    sila: float = 2.0


def analizuj(x, fs, o: Opcje, verbose=True):
    """Wykrywa pisk i brum. Zwraca (tony pisku, częstotliwości brumu)."""
    pisk, h = tony_pisku(x, fs, o.f0, o.min_freq, o.prog)
    brum = tony_brumu(x, fs, o.siec, o.prog) if o.siec > 0 else []
    if verbose:
        print(f"\nPisk ({o.f0:g} Hz + harmoniczne), notch na {len(pisk)} częstotliwościach:")
        print("  " + ", ".join(f"{fp:.0f}{'*' if w >= o.prog else ''}" for (_, fp, w) in h))
        print("  (* = wyraźnie słyszalny co najmniej przez 10% czasu)")
        print(f"\nPrzydźwięk sieciowy: {', '.join(f'{fp:.1f} Hz (+{w:.0f} dB)' for fp, w in brum) or 'brak'}")
        s0, m0 = poziomy(x, fs)
        print(f"\nSzum w pauzach: {s0:.1f} dBFS, mowa: {m0:.1f} dBFS")
    return pisk, [fp for fp, _ in brum]


def wyczysc(x, fs, o: Opcje, verbose=True):
    """Pełna obróbka tablicy próbek (n, kanały) float64. Zwraca oczyszczoną tablicę."""
    pisk, brum = analizuj(x, fs, o, verbose)
    y = notche(x, fs, pisk, o.bw)
    niskie = [fq for fq in pisk if fq < 2.5 * o.f0]
    if o.bw_niskie > o.bw:
        y = notche(y, fs, niskie, o.bw_niskie)
    y = notche(y, fs, brum, o.bw_siec)
    y = impulsy_pisku(y, fs, pisk, o.impulsy, o.impulsy_prog)
    y = odszum(y, fs, o.redukcja, o.sila)
    y, aktywne = przytnij_glos(y, fs, niskie, o.przytnij, o.przytnij_szer, o.przytnij_prog)
    y, ile_cisz = przywroc_cisze(x, y, fs)
    if verbose:
        if o.przytnij > 0:
            print(f"Przycięcie głosu przy pisku (do -{o.przytnij:g} dB, ±{o.przytnij_szer:g} Hz): "
                  f"{100 * aktywne:.0f}% czasu")
        if ile_cisz:
            print(f"Przywrócono cyfrową ciszę (cięcia/wyciszenia), liczba miejsc: {ile_cisz}")
        s0, m0 = poziomy(x, fs)
        s1, m1 = poziomy(y, fs)
        print(f"Po obróbce:     {s1:.1f} dBFS, mowa: {m1:.1f} dBFS  "
              f"(szum {s1 - s0:+.1f} dB, mowa {m1 - m0:+.1f} dB)")
    return y


def wczytaj(sciezka):
    x, fs = sf.read(sciezka, dtype="float64", always_2d=True)
    info = sf.info(sciezka)
    print(f"{sciezka}: {fs} Hz, {x.shape[1]} kan., {len(x) / fs:.1f} s, {info.subtype}")
    return x, fs, info


def wyczysc_plik(wejscie, wyjscie, o: Opcje, subtype="FLOAT", verbose=True):
    """Plik -> plik. Domyślnie zapis 32-bit float (bez ryzyka przesterowania),
    wygodny jako etap pośredni przed dalszą obróbką (np. enhance_audio)."""
    x, fs, _ = wczytaj(wejscie)
    y = wyczysc(x, fs, o, verbose)
    sf.write(wyjscie, y, fs, subtype=subtype)


def add_cli_options(ap, prefix=""):
    """Rejestruje opcje obróbki (z prefiksem, gdy osadzone w innym CLI)."""
    d = Opcje()
    ap.add_argument(f"--{prefix}f0", type=float, default=d.f0, help="podstawa pisku [Hz] (domyślnie 1000)")
    ap.add_argument(f"--{prefix}min-freq", type=float, default=d.min_freq, help="pisk wycinany od tej częstotliwości [Hz]")
    ap.add_argument(f"--{prefix}bw", type=float, default=d.bw, help="szerokość notchy pisku [Hz] (domyślnie 10)")
    ap.add_argument(f"--{prefix}bw-niskie", type=float, default=d.bw_niskie,
                    help="szerokość notchy na 1. i 2. harmonicznej pisku [Hz] (domyślnie 30): tam pisk "
                         "nakłada się na głos i rozmywa impulsami; 30 Hz przy 1 kHz to ~1/30 oktawy")
    ap.add_argument(f"--{prefix}prog", type=float, default=d.prog, help="próg wykrycia tonu nad tłem [dB]")
    ap.add_argument(f"--{prefix}impulsy", type=float, default=d.impulsy,
                    help="szerokość [±Hz] adaptacyjnego tłumienia pisku impulsowego (domyślnie 40, 0 = wyłącz)")
    ap.add_argument(f"--{prefix}impulsy-prog", type=float, default=d.impulsy_prog,
                    help="o ile dB pisk impulsowy musi wystawać ponad sąsiedztwo (domyślnie 8)")
    ap.add_argument(f"--{prefix}przytnij", type=float, default=d.przytnij,
                    help="o ile dB ściszyć głos wokół 1 i 2 kHz w chwilach z piskiem (domyślnie 9, 0 = wyłącz)")
    ap.add_argument(f"--{prefix}przytnij-szer", type=float, default=d.przytnij_szer,
                    help="szerokość [±Hz] ściszanego pasma (domyślnie 50)")
    ap.add_argument(f"--{prefix}przytnij-prog", type=float, default=d.przytnij_prog,
                    help="od ilu dB ponad sąsiedztwo resztka pisku uruchamia przycięcie (domyślnie 5; mniej = częściej)")
    ap.add_argument(f"--{prefix}siec", type=float, default=d.siec, help="częstotliwość sieci [Hz], 0 = nie usuwaj brumu")
    ap.add_argument(f"--{prefix}bw-siec", type=float, default=d.bw_siec, help="szerokość notchy brumu [Hz] (domyślnie 2)")
    ap.add_argument(f"--{prefix}redukcja", type=float, default=d.redukcja,
                    help="maks. tłumienie szumu [dB] (domyślnie 12, 0 = wyłącz)")
    ap.add_argument(f"--{prefix}sila", type=float, default=d.sila, help="agresywność odszumiania (domyślnie 2.0)")


def opcje_z_args(args, prefix=""):
    a = prefix.replace("-", "_")
    return Opcje(**{f.name: getattr(args, a + f.name) for f in fields(Opcje)})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("wejscie")
    add_cli_options(ap)
    ap.add_argument("--tylko-analiza", action="store_true", help="tylko wypisz, co zostało wykryte")
    a = ap.parse_args()
    o = opcje_z_args(a)

    x, fs, info = wczytaj(a.wejscie)
    if a.tylko_analiza:
        analizuj(x, fs, o)
        return
    y = wyczysc(x, fs, o)

    peak = np.abs(y).max()
    if peak > 1.0 and info.subtype not in ("FLOAT", "DOUBLE"):
        print(f"Uwaga: szczyt {peak:.3f} > 1.0, normalizuję, żeby nie przesterować.")
        y /= peak

    we = Path(a.wejscie)
    wyjscie = we.with_name(f"{we.stem}_wyczyszczone{we.suffix}")
    sf.write(wyjscie, y, fs, subtype=info.subtype)
    print(f"Zapisano: {wyjscie}")


if __name__ == "__main__":
    main()
