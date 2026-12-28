#!/usr/bin/env python3
"""Eina senzilla de muntatge de vídeo amb ffmpeg.

  python3 muntatge.py veure  CARPETA [--port 8777]     # visor-editor (crea el guió si no n'hi ha)
  python3 muntatge.py nou    CARPETA [--titol "Títol"] # només crea el guió (muntatge.json)
  python3 muntatge.py render CARPETA                   # renderitza sense visor

Tot el que genera va a CARPETA/muntatge/.
"""

import argparse
import functools
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
import threading
import time
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote

EINA = Path(__file__).resolve().parent
EXTENSIONS = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm", ".mts", ".mpg", ".mpeg"}
EXT_AUDIO = {".mp3", ".m4a", ".aac", ".wav", ".aif", ".aiff", ".flac", ".ogg", ".opus"}
FONT = "/System/Library/Fonts/Helvetica.ttc"


def _lletra(ruta):
    return ruta if Path(ruta).exists() else FONT


# ffmpeg només pot fer servir la primera lletra de cada .ttc: Avenir Next Bold i Avenir Book.
# Si es canvien, cal canviar també el CSS del visor (.t1, .t2 i .centre) i VERSIO_TITOL.
FONT_TITOL = _lletra("/System/Library/Fonts/Avenir Next.ttc")
FONT_SUBTITOL = _lletra("/System/Library/Fonts/Avenir.ttc")
VERSIO_TITOL = "3"
VERSIO_RENDER = "2"  # canvia-ho per invalidar la memòria cau


# ---------------------------------------------------------------- utilitats

def ordre_natural(nom):
    nom = re.sub(r"[\s_\-]+", "", nom.lower())
    return [(0, int(t), "") if t.isdigit() else (1, 0, t) for t in re.split(r"(\d+)", nom) if t]


def sonda(fitxer):
    """Durada i si té àudio."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type",
         "-of", "json", str(fitxer)],
        capture_output=True, text=True, check=True).stdout
    dades = json.loads(out)
    durada = float(dades.get("format", {}).get("duration", 0) or 0)
    te_audio = any(s.get("codec_type") == "audio" for s in dades.get("streams", []))
    return durada, te_audio


def ffmpeg(args, cwd, avis=None):
    """Executa ffmpeg. «avis», si n'hi ha, rep els segons de vídeo que ja ha fet."""
    # «nice»: si l'ordinador va just, les altres aplicacions passen davant
    proc = subprocess.Popen(["nice", "-n", "10", "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
                             *(["-progress", "pipe:1"] if avis else []), "-y", *args],
                            cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    sortida = []
    with proc:
        for linia in proc.stdout:
            m = re.match(r"out_time_ms=(\d+)", linia)  # malgrat el nom, són microsegons
            if m and avis:
                avis(int(m.group(1)) / 1e6)
            elif not re.match(r"\w+=\s*\S*\s*$", linia):
                sortida.append(linia)
    if proc.returncode != 0:
        raise RuntimeError("ffmpeg ha fallat:\n" + "".join(sortida).strip()[-2000:])


# Les feines pesades (còpies de previsualització i exportació) es fan d'una en una.
FEINA_PESADA = threading.Lock()


@functools.cache
def te_maquinari():
    """Si el xip de vídeo del Mac (VideoToolbox) pot codificar H.264. Gasta unes 10 vegades
    menys CPU que fer-ho per programari; si no hi és, es fa servir libx264."""
    res = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                          "-i", "color=black:s=640x360:r=30:d=0.2", "-c:v", "h264_videotoolbox",
                          "-b:v", "1M", "-f", "null", "-"], capture_output=True)
    return res.returncode == 0


def ffmpeg_video(entrada, resta, cwd, avis=None):
    """ffmpeg sobre un clip original, descodificant-lo per maquinari si es pot."""
    with FEINA_PESADA:
        if te_maquinari():
            try:
                return ffmpeg(["-hwaccel", "videotoolbox", *entrada, *resta], cwd, avis)
            except RuntimeError:
                pass  # algun format que el maquinari no admet: per programari
        ffmpeg([*entrada, *resta], cwd, avis)


def dir_projecte(carpeta):
    return Path(carpeta).resolve() / "muntatge"


def ruta_musica(carpeta, fitxer):
    """La música pot ser dins la carpeta (ruta relativa) o a qualsevol lloc (ruta absoluta)."""
    return (Path(carpeta) / Path(fitxer).expanduser()).resolve()


def audios_de(carpeta):
    carpeta = Path(carpeta)
    return sorted((f.name for f in carpeta.iterdir()
                   if f.is_file() and f.suffix.lower() in EXT_AUDIO and not f.name.startswith(".")),
                  key=ordre_natural)


def posa_musica(carpeta, fitxer, volum=None, volum_clips=None, inici=None):
    """Des de la línia d'ordres: posa una sola pista de música per a tot el muntatge
    (fitxer=""/None la treu), o canvia el volum de les que hi ha."""
    carpeta = Path(carpeta).resolve()
    guio = dir_projecte(carpeta) / "muntatge.json"
    dades = llegeix_guio(carpeta)
    if fitxer:
        ruta = ruta_musica(carpeta, fitxer)
        if not ruta.is_file():
            raise RuntimeError(f"No trobo la música: {fitxer}")
        try:  # si és dins la carpeta, la desem relativa
            fitxer = str(ruta.relative_to(carpeta))
        except ValueError:
            fitxer = str(ruta)
        dades["musiques"] = [{"fitxer": fitxer, "inici": 0, "desde": float(inici or 0), "durada": None,
                              "volum": 0.3 if volum is None else float(volum), "fos": 2}]
    elif fitxer is not None:
        dades["musiques"] = []
    else:
        for m in dades["musiques"]:
            if volum is not None:
                m["volum"] = round(float(volum), 3)
            if inici is not None:
                m["desde"] = round(float(inici), 3)
    if volum_clips is not None:
        dades["volum_clips"] = round(float(volum_clips), 3)
    guio.write_text(json.dumps(dades, ensure_ascii=False, indent=2) + "\n")
    return dades


_durades = {}


def durada_de(f):
    clau = (str(f), f.stat().st_mtime)
    if clau not in _durades:
        _durades[clau] = sonda(f)[0]
    return _durades[clau]


def audios_info(carpeta):
    return [{"nom": n, "durada": round(durada_de(Path(carpeta) / n), 3)} for n in audios_de(carpeta)]


def clips_de(carpeta):
    """Vídeos de la carpeta amb la durada (amb memòria per mtime)."""
    res = []
    for f in sorted((f for f in Path(carpeta).iterdir()
                     if f.is_file() and f.suffix.lower() in EXTENSIONS and not f.name.startswith(".")),
                    key=lambda f: ordre_natural(f.name)):
        clau = (str(f), f.stat().st_mtime)
        if clau not in _durades:
            _durades[clau] = sonda(f)[0]
        res.append({"clip": f.name, "durada": round(_durades[clau], 3)})
    return res


def normalitza(dades):
    """Porta un guió antic al format actual: «nom» del projecte i títols com a blocs."""
    if "nom" not in dades:
        titol = (dades.get("titol") or "").strip()
        dades["nom"] = titol or "Muntatge"
        dur = float((dades.get("cartell") or {}).get("durada", 0) or 0)
        if titol and dur > 0:
            dades.setdefault("segments", []).insert(0, {
                "tipus": "titol", "titol": titol, "subtitol": dades.get("subtitol") or "", "durada": dur})
    for k in ("titol", "subtitol", "cartell"):
        dades.pop(k, None)
    if "musica" in dades:
        m = dades.pop("musica") or {}
        if m.get("fitxer") and not dades.get("musiques"):
            dades["musiques"] = [{"fitxer": m["fitxer"], "inici": 0, "desde": float(m.get("inici") or 0),
                                  "durada": None, "volum": float(m.get("volum", 0.3)),
                                  "fos": float(m.get("fos", 2))}]
    dades.setdefault("musiques", [])
    dades.setdefault("textos", [])
    dades.setdefault("segments", [])
    return dades


def llegeix_guio(carpeta):
    guio = dir_projecte(carpeta) / "muntatge.json"
    if not guio.exists():
        raise RuntimeError(f"No hi ha guió a {guio.parent}. Obre la carpeta amb: muntatge.py veure {carpeta}")
    return normalitza(json.loads(guio.read_text()))


def nom_fitxer(dades):
    """Nom de l'MP4 exportat, a partir del nom del projecte."""
    nom = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "-", (dades.get("nom") or "").strip()).strip(" .-")
    return (nom or "muntatge")[:120] + ".mp4"


def es_titol(seg):
    return seg.get("tipus") == "titol"


def desa_guio(carpeta, dades):
    """Valida i desa el guió de manera atòmica."""
    carpeta = Path(carpeta).resolve()
    if not isinstance(dades, dict) or not isinstance(dades.get("segments"), list):
        raise ValueError("El guió ha de tenir una llista 'segments'.")
    for i, seg in enumerate(dades["segments"], 1):
        if isinstance(seg, dict) and es_titol(seg):
            if float(seg.get("durada") or 0) <= 0:
                raise ValueError(f"Bloc {i}: el títol ha de durar més de 0 s.")
            continue
        if not isinstance(seg, dict) or not seg.get("clip"):
            raise ValueError(f"Segment {i} sense clip.")
        ruta = (carpeta / seg["clip"]).resolve()
        if ruta.parent != carpeta or not ruta.is_file():
            raise ValueError(f"Segment {i}: no trobo el clip {seg['clip']}")
        if float(seg.get("fi") or 1e9) <= float(seg.get("inici") or 0):
            raise ValueError(f"Segment {i}: l'inici ha de ser abans del final.")
        filtre_gir(seg.get("gir"))
    guio = dir_projecte(carpeta) / "muntatge.json"
    tmp = guio.with_suffix(".tmp")
    tmp.write_text(json.dumps(dades, ensure_ascii=False, indent=2) + "\n")
    tmp.replace(guio)


def fmt_temps(s):
    m, s = divmod(max(0.0, s), 60)
    return f"{int(m)}:{s:05.2f}"


# ---------------------------------------------------------------- nou

def nou(carpeta, titol, forca=False, musica=None):
    carpeta = Path(carpeta).resolve()
    if not carpeta.is_dir():
        sys.exit(f"No existeix la carpeta: {carpeta}")
    proj = dir_projecte(carpeta)
    guio = proj / "muntatge.json"
    if guio.exists() and not forca:
        original = guio.read_text()
        dades = normalitza(json.loads(original))
        if titol:
            dades["nom"] = titol
        if dades != json.loads(original):  # si no canvia res, l'MP4 exportat continua al dia
            guio.write_text(json.dumps(dades, ensure_ascii=False, indent=2) + "\n")
        print(f"El guió ja existia{'; he canviat el nom del projecte' if titol else ''}: {guio}")
        return guio

    clips = sorted((f for f in carpeta.iterdir()
                    if f.is_file() and f.suffix.lower() in EXTENSIONS and not f.name.startswith(".")),
                   key=lambda f: ordre_natural(f.name))
    if not clips:
        sys.exit(f"No he trobat cap vídeo a {carpeta}")

    segments = []
    for c in clips:
        durada, _ = sonda(c)
        segments.append({"clip": c.name, "inici": 0, "fi": round(durada, 2)})
        print(f"  {c.name}  {fmt_temps(durada)}")

    nom = titol or carpeta.name
    segments.insert(0, {"tipus": "titol", "titol": nom, "subtitol": "", "durada": 3})
    dades = {
        "nom": nom,
        "format": {"amplada": 1920, "alcada": 1080, "fps": 30},
        "fos": 0.3,
        "volum_clips": 1,
        "musiques": [],
        "textos": [],
        "segments": segments,
    }
    proj.mkdir(exist_ok=True)
    guio.write_text(json.dumps(dades, ensure_ascii=False, indent=2) + "\n")
    print(f"Guió creat amb {len(segments)} clips: {guio}")
    if musica:
        posa_musica(carpeta, musica)
        print(f"Música: {musica}")
    return guio


# ---------------------------------------------------------------- render

def _clau(*parts):
    return hashlib.sha1(json.dumps(parts, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def mida_text(fmt):
    return max(18, min(fmt["amplada"], fmt["alcada"]) // 20)


def mida_text_centre(fmt):
    return max(28, fmt["alcada"] // 9)


def amplada_text(text):
    """Amplada aproximada en Avenir Next Bold, en múltiples de la mida de lletra."""
    return sum(0.92 if c in "mwMW" else 0.31 if c in " iljtfrI.,:;·'’!|()-" else 0.72 if c.isupper() else 0.59
               for c in text)


def parteix(text, maxim):
    """Parteix el text en línies equilibrades de com a molt «maxim» múltiples de la mida de lletra.
    El visor fa el mateix càlcul (parteix, a visor.html): si es canvia, cal canviar-lo als dos llocs."""
    def talla(para, m):
        linies, actual = [], ""
        for paraula in para.split():
            prova = f"{actual} {paraula}".strip()
            if actual and amplada_text(prova) > m:
                linies.append(actual)
                prova = paraula
            actual = prova
        return [*linies, actual]

    res = []
    for para in text.strip().splitlines():
        linies, m = talla(para, maxim), maxim
        # estreny mentre no calguin més línies: així no queda una paraula sola al final
        while len(linies) > 1 and m > 1:
            m -= 0.5
            prova = talla(para, m)
            if len(prova) > len(linies) or max(map(amplada_text, prova)) > maxim:
                break
            linies = prova
        res += linies
    return res


def linies_text(text, fmt, posicio="baix"):
    """Parteix el text en línies que càpiguen a l'amplada disponible."""
    if posicio == "centre":
        return parteix(text, fmt["amplada"] * 0.84 / mida_text_centre(fmt))
    else:
        max_car = max(10, int(fmt["amplada"] * 0.62 / (mida_text(fmt) * 0.52)))
    linies = []
    for para in text.strip().splitlines():
        linies += textwrap.wrap(para, max_car) or [""]
    return linies


def textos_de(dades):
    """Textos del guió: [(text, inici, fi, posició)] en temps del muntatge."""
    res = []
    for j, t in enumerate(dades.get("textos") or [], 1):
        text = (t.get("text") or "").strip()
        if not text:
            continue
        a, b = float(t.get("inici", 0)), float(t.get("fi", 0))
        if b <= a:
            raise RuntimeError(f"Text {j} («{text[:30]}»): l'inici ha de ser abans del final.")
        posicio = "centre" if t.get("posicio") == "centre" else "baix"
        res.append((text, a, b, posicio))
    return res


def textos_peca(textos, desde, durada):
    """Els textos que toquen una peça, en temps local de la peça."""
    return [(text, a - desde, b - desde, pos) for text, a, b, pos in textos
            if a < desde + durada and b > desde]


def filtres_textos(textos_locals, fmt, cache, clau):
    """drawtext per a cada línia, amb fos d'entrada i sortida.
    posició «baix»: a baix a l'esquerra amb fons; «centre»: gran i centrat al mig."""
    W, H = fmt["amplada"], fmt["alcada"]
    res = []
    for n, (text, a, b, posicio) in enumerate(textos_locals):
        linies = linies_text(text, fmt, posicio)
        fos = min(0.3, (b - a) / 4)
        alpha = (f"if(lt(t,{a + fos:.3f}),(t-{a:.3f})/{fos:.3f},"
                 f"if(gt(t,{b - fos:.3f}),({b:.3f}-t)/{fos:.3f},1))")
        if posicio == "centre":
            fs = mida_text_centre(fmt)
            alt = int(fs * 1.25)
            estil = (f":fontsize={fs}:shadowcolor=black@0.7:shadowx={max(2, fs // 30)}:shadowy={max(2, fs // 30)}"
                     f":x=(w-text_w)/2")
            ys = [f"{(H - len(linies) * alt) // 2 + k * alt + int(fs * 0.94)}-ascent" for k in range(len(linies))]
        else:
            fs = mida_text(fmt)
            alt = int(fs * 1.5)
            estil = f":fontsize={fs}:box=1:boxcolor=black@0.55:boxborderw={fs // 3}:x={W // 24}"
            ys = [f"h-{H // 14}-{(len(linies) - k) * alt}" for k in range(len(linies))]
        for k, (linia, y) in enumerate(zip(linies, ys)):
            nom_f = f"text{n}-{k}_{clau}.txt"
            (cache / nom_f).write_text(linia)
            lletra = FONT_TITOL if posicio == "centre" else FONT
            res.append(f"drawtext=fontfile={lletra}:textfile={nom_f}:fontcolor=white{estil}"
                       f":y={y}:enable='between(t,{a:.3f},{b:.3f})':alpha='{alpha}'")
    return res


def filtre_gir(graus):
    """Filtre per girar la imatge en passos de 90° en el sentit del rellotge."""
    graus = int(graus or 0) % 360
    if graus % 90:
        raise ValueError("El gir ha de ser 0, 90, 180 o 270.")
    return {0: "", 90: "transpose=clock,", 180: "hflip,vflip,", 270: "transpose=cclock,"}[graus]


def _filtres_video(fmt, durada, fos_in, fos_out, extres=()):
    W, H, F = fmt["amplada"], fmt["alcada"], fmt["fps"]
    f = [f"scale={W}:{H}:force_original_aspect_ratio=decrease",
         f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black", "setsar=1", f"fps={F}", *extres]
    if fos_in > 0:
        f.append(f"fade=t=in:st=0:d={fos_in}")
    if fos_out > 0:
        f.append(f"fade=t=out:st={max(0, durada - fos_out):.3f}:d={fos_out}")
    f.append("format=yuv420p")
    return ",".join(f)


def _filtres_audio(durada, fos_in, fos_out):
    f = ["aresample=48000", "aformat=sample_fmts=fltp:channel_layouts=stereo"]
    if fos_in > 0:
        f.append(f"afade=t=in:st=0:d={fos_in}")
    if fos_out > 0:
        f.append(f"afade=t=out:st={max(0, durada - fos_out):.3f}:d={fos_out}")
    return ",".join(f)


def codif(fmt):
    """Opcions de codificació de l'exportació. Tots els blocs han de fer servir les mateixes,
    perquè després s'uneixen sense recodificar."""
    if te_maquinari():
        punts = fmt["amplada"] * fmt["alcada"] * fmt["fps"] / (1920 * 1080 * 30)
        video = ["-c:v", "h264_videotoolbox", "-profile:v", "high", "-b:v", f"{int(12000 * punts ** 0.75)}k"]
    else:
        video = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]
    return [*video, "-pix_fmt", "yuv420p",
            "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]


def render_titol(seg, fmt, cache, tl, registre):
    """Bloc de títol: fons negre amb el títol (i subtítol) centrats."""
    W, H, F = fmt["amplada"], fmt["alcada"], fmt["fps"]
    titol = (seg.get("titol") or "").strip()
    sub = (seg.get("subtitol") or "").strip()
    durada = float(seg.get("durada") or 3)
    clau = _clau(VERSIO_RENDER, codif(fmt), "titol", VERSIO_TITOL, titol, sub, fmt, durada, tl)
    sortida = cache / f"titol_{clau}.mp4"
    if sortida.exists():
        return sortida, durada
    registre(f"Títol «{titol[:40]}»…")
    fs1, fs2 = H // 11, H // 26
    alt1, alt2 = int(fs1 * 1.15), int(fs2 * 1.35)
    l1 = parteix(titol, W * 0.84 / fs1)
    l2 = parteix(sub, W * 0.84 / fs2)
    alt_total = len(l1) * alt1 + (int(fs2 * 0.8) + len(l2) * alt2 if l2 else 0)
    y = (H - alt_total) // 2
    dt = []
    for k, linia in enumerate(l1):
        (cache / f"t1-{k}_{clau}.txt").write_text(linia)
        dt.append(f"drawtext=fontfile={FONT_TITOL}:textfile=t1-{k}_{clau}.txt:fontcolor=white"
                  f":fontsize={fs1}:x=(w-text_w)/2:y={y + k * alt1 + int(fs1 * 0.89)}-ascent")
    # «-ascent» alinea per la línia de base: si no, les majúscules accentuades mouen la línia
    y += len(l1) * alt1 + int(fs2 * 0.8)
    for k, linia in enumerate(l2):
        (cache / f"t2-{k}_{clau}.txt").write_text(linia)
        dt.append(f"drawtext=fontfile={FONT_SUBTITOL}:textfile=t2-{k}_{clau}.txt:fontcolor=0xbbbbbb"
                  f":fontsize={fs2}:x=(w-text_w)/2:y={y + k * alt2 + int(fs2 * 0.99)}-ascent")
    fos = min(0.6, durada / 4)
    vf = ",".join(dt + filtres_textos(tl, fmt, cache, clau) + [
        f"fade=t=in:st=0:d={fos}", f"fade=t=out:st={durada - fos:.3f}:d={fos}", "format=yuv420p"])
    ffmpeg(["-f", "lavfi", "-i", f"color=black:s={W}x{H}:r={F}:d={durada}",
            "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
            "-vf", vf, "-t", str(durada), *codif(fmt), f"tmp_{sortida.name}"], cwd=cache)
    (cache / f"tmp_{sortida.name}").rename(sortida)
    return sortida, durada


def durada_bloc(carpeta, seg):
    if es_titol(seg):
        return float(seg.get("durada") or 3)
    fi = float(seg.get("fi") or durada_de(Path(carpeta) / seg["clip"]))
    return max(0.0, fi - float(seg.get("inici") or 0)) / float(seg.get("velocitat") or 1)


def render(carpeta, registre=print, progres=lambda p: None):
    """Exporta l'MP4. «progres» rep la part feta, de 0 a 1."""
    carpeta = Path(carpeta).resolve()
    proj = dir_projecte(carpeta)
    dades = llegeix_guio(carpeta)
    fmt = {"amplada": 1920, "alcada": 1080, "fps": 30, **(dades.get("format") or {})}
    fos_def = float(dades.get("fos", 0) or 0)
    cache = proj / "cau"
    minis = proj / "miniatures"
    cache.mkdir(exist_ok=True)
    minis.mkdir(exist_ok=True)

    peces = []  # (fitxer, etiqueta, detall, durada, índex al guió o None)
    t0 = time.time()
    textos = textos_de(dades)
    F = fmt["fps"]
    desde = 0.0  # on comença cada peça dins el muntatge

    # Segments: són el 95 % del progrés; la resta és unir-los i afegir la música
    blocs = dades.get("segments") or []
    previst = sum(durada_bloc(carpeta, b) for b in blocs if es_titol(b) or (carpeta / b["clip"]).exists()) or 1

    def avisa(fet):
        progres(min(0.95, 0.95 * (desde + fet) / previst))

    for i, seg in enumerate(blocs, 1):
        avisa(0)
        if es_titol(seg):
            dur_t = float(seg.get("durada") or 3)
            sortida, dur_t = render_titol(seg, fmt, cache, textos_peca(textos, desde, dur_t), registre)
            etiqueta = (seg.get("titol") or "").strip().splitlines()[0:1] or ["(títol buit)"]
            peces.append((sortida, etiqueta[0], "títol", dur_t, i - 1))
            desde += round(dur_t * F) / F
            continue
        font = (carpeta / seg["clip"]).resolve()
        if not font.exists():
            raise RuntimeError(f"Segment {i}: no trobo el clip {seg['clip']}")
        dur_clip, te_audio = sonda(font)
        inici = float(seg.get("inici", 0) or 0)
        fi = float(seg.get("fi") or dur_clip)
        fi = min(fi, dur_clip)
        durada = fi - inici
        if durada <= 0.05:
            raise RuntimeError(f"Segment {i} ({seg['clip']}): inici {inici} ≥ fi {fi}")
        fos_in = float(seg.get("fos_entrada", fos_def) or 0)
        fos_out = float(seg.get("fos_sortida", fos_def) or 0)
        velocitat = float(seg.get("velocitat", 1) or 1)
        volum = float(seg.get("volum", 1) if seg.get("volum") is not None else 1)
        st = font.stat()
        dur_final = durada / velocitat
        tl = textos_peca(textos, desde, dur_final)
        clau = _clau(VERSIO_RENDER, codif(fmt), seg, fmt, fos_in, fos_out, str(font), st.st_mtime, st.st_size, tl,
                     *([VERSIO_TITOL] if any(x[3] == "centre" for x in tl) else []))
        sortida = cache / f"seg_{clau}.mp4"
        if not sortida.exists():
            registre(f"Bloc {i} de {len(blocs)}: {seg['clip']}")
            vf = (f"setpts=PTS/{velocitat}," if velocitat != 1 else "") + \
                filtre_gir(seg.get("gir")) + \
                _filtres_video(fmt, dur_final, fos_in, fos_out, filtres_textos(tl, fmt, cache, clau))
            entrades = ["-ss", f"{inici:.3f}", "-t", f"{durada:.3f}", "-i", str(font)]
            if te_audio and volum > 0:
                af = []
                if velocitat != 1:
                    v = velocitat
                    while v > 2:
                        af.append("atempo=2"); v /= 2
                    while v < 0.5:
                        af.append("atempo=0.5"); v /= 0.5
                    af.append(f"atempo={v}")
                if volum != 1:
                    af.append(f"volume={volum}")
                af.append(_filtres_audio(dur_final, fos_in, fos_out))
                mapa = ["-filter_complex", f"[0:v]{vf}[v];[0:a]{','.join(af)}[a]",
                        "-map", "[v]", "-map", "[a]"]
            else:
                entrades += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
                mapa = ["-filter_complex", f"[0:v]{vf}[v]", "-map", "[v]", "-map", "1:a"]
            ffmpeg_video(entrades, [*mapa, "-t", f"{dur_final:.3f}", *codif(fmt), f"tmp_{sortida.name}"],
                         cwd=cache, avis=avisa)
            (cache / f"tmp_{sortida.name}").rename(sortida)
        detall = f"{fmt_temps(inici)}–{fmt_temps(fi)}" + (f" ×{velocitat:g}" if velocitat != 1 else "")
        peces.append((sortida, seg.get("nom") or seg["clip"], detall, sonda(sortida)[0], i - 1))
        desde += round(dur_final * F) / F

    if not peces:
        raise RuntimeError("El guió no té cap segment.")

    # Concatenació
    progres(0.95)
    registre("Unint els blocs…")
    (cache / "llista.txt").write_text("".join(f"file '{p[0].name}'\n" for p in peces))
    ffmpeg(["-f", "concat", "-safe", "0", "-i", "llista.txt", "-c", "copy", "unit.mp4"], cwd=cache)
    total = sonda(cache / "unit.mp4")[0]

    progres(0.97)

    # Música
    vol_clips = float(dades.get("volum_clips", 1) if dades.get("volum_clips") is not None else 1)
    tmp_final = proj / "tmp_sortida.mp4"
    sortida_audio = ["-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                     "-movflags", "+faststart", str(tmp_final)]
    entrades, filtres, noms = [], [f"[0:a]volume={vol_clips}[c]"], ["[c]"]
    for j, m in enumerate(dades.get("musiques") or [], 1):
        if not m.get("fitxer"):
            continue
        fm = ruta_musica(carpeta, m["fitxer"])
        if not fm.exists():
            raise RuntimeError(f"No trobo la música: {m['fitxer']}")
        desde = float(m.get("desde") or 0)
        inici = float(m.get("inici") or 0)
        durada = float(m["durada"]) if m.get("durada") else 1e9
        durada = min(durada, durada_de(fm) - desde, total - inici)
        if durada <= 0.05:
            continue
        vol = float(m.get("volum", 0.3))
        f_in = min(0.5, durada / 4)
        f_out = min(float(m.get("fos", 1) or 0), durada / 2)
        ms = int(round(inici * 1000))
        entrades += ["-ss", f"{desde:.3f}", "-t", f"{durada:.3f}", "-i", str(fm)]
        k = len(noms)
        cadena = (f"[{k}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume={vol},"
                  f"afade=t=in:st=0:d={f_in:.3f}")
        if f_out > 0:
            cadena += f",afade=t=out:st={durada - f_out:.3f}:d={f_out:.3f}"
        filtres.append(cadena + f",adelay={ms}|{ms},apad=whole_dur={total:.3f}[m{k}]")
        noms.append(f"[m{k}]")
    if len(noms) > 1:
        registre(f"Afegint música ({len(noms) - 1} tros{'sos' if len(noms) > 2 else ''})…")
        n = len(noms)
        filtres.append("".join(noms) + f"amix=inputs={n}:duration=first:dropout_transition=0,volume={n}[a]")
        ffmpeg(["-i", "unit.mp4", *entrades, "-filter_complex", ";".join(filtres), *sortida_audio], cwd=cache)
    elif vol_clips != 1:
        ffmpeg(["-i", "unit.mp4", "-filter_complex", f"[0:a]volume={vol_clips}[a]", *sortida_audio], cwd=cache)
    else:
        ffmpeg(["-i", "unit.mp4", "-c", "copy", "-movflags", "+faststart", str(tmp_final)], cwd=cache)
    fitxer_final = proj / nom_fitxer(dades)
    tmp_final.replace(fitxer_final)

    # Línia de temps
    linia, t = [], 0.0
    for idx, (fitxer, etiqueta, detall, durada, seg_i) in enumerate(peces):
        linia.append({"index": idx, "seg": seg_i, "etiqueta": etiqueta, "detall": detall,
                      "inici": round(t, 3), "durada": round(durada, 3)})
        t += durada

    # Neteja de la memòria cau
    claus = {p[0].stem.split("_")[-1] for p in peces}
    for f in list(cache.iterdir()) + list(minis.iterdir()):
        m = re.search(r"_([0-9a-f]{16})\.(mp4|jpg|txt)$", f.name)
        if m and m.group(1) not in claus:
            f.unlink(missing_ok=True)

    versio = str(int(time.time() * 1000))
    (proj / "linia.json").write_text(json.dumps({
        "nom": dades.get("nom"), "fitxer": fitxer_final.name, "versio": versio,
        "total": round(total, 3), "segments": linia, "format": fmt}, ensure_ascii=False, indent=2))
    registre(f"Fet en {time.time() - t0:.1f} s → {fitxer_final} ({fmt_temps(total)})")
    return fitxer_final


# ---------------------------------------------------------------- visor

def ruta_proxy(proj, clip):
    """Còpia lleugera d'un clip per a la previsualització en directe."""
    st = clip.stat()
    h = hashlib.sha1(f"{clip}|{st.st_mtime}|{st.st_size}|p1".encode()).hexdigest()[:12]
    return proj / "previs" / f"{clip.stem}-{h}.mp4"


def fes_proxy(proj, clip):
    sortida = ruta_proxy(proj, clip)
    if sortida.exists():
        return sortida
    sortida.parent.mkdir(exist_ok=True)
    tmp = sortida.with_name("tmp-" + sortida.name)
    _, te_audio = sonda(clip)
    if te_maquinari():
        video = ["-c:v", "h264_videotoolbox", "-b:v", "2500k", "-g", "15"]
    else:
        video = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "27", "-g", "15"]
    ffmpeg_video(["-i", str(clip)], ["-map", "0:v:0", *(["-map", "0:a:0"] if te_audio else []),
            "-vf", "scale='min(960,iw)':'min(960,ih)':force_original_aspect_ratio=decrease,"
                   "scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p",
            *video, "-c:a", "aac", "-b:a", "128k", "-ac", "2", "-movflags", "+faststart", str(tmp)],
            cwd=proj)
    tmp.replace(sortida)
    return sortida


class Estat:
    def __init__(self, carpeta):
        self.carpeta = Path(carpeta).resolve()
        self.proj = dir_projecte(carpeta)
        self.lock = threading.Lock()
        self.torn_fotogrames = threading.Semaphore(2)
        self.renderitzant = False
        self.progres = 0.0
        self.error = None
        self.missatges = []
        self.pendent = False
        self.proxies = {"fets": 0, "total": 0, "actual": None}

    def fitxer_exportat(self):
        """L'MP4 de l'última exportació (el nom surt del nom del projecte)."""
        linia = self.proj / "linia.json"
        if not linia.exists():
            return None
        nom = json.loads(linia.read_text()).get("fitxer") or "sortida.mp4"
        ruta = self.proj / nom
        return ruta if ruta.exists() else None

    def prepara_proxies(self):
        clips = [self.carpeta / c["clip"] for c in clips_de(self.carpeta)]
        self.proxies.update(total=len(clips), fets=0)
        for c in clips:
            self.proxies["actual"] = c.name
            try:
                fes_proxy(self.proj, c)
            except RuntimeError as e:
                self.registre(f"No he pogut preparar la previsualització de {c.name}: {e}")
            self.proxies["fets"] += 1
        self.proxies["actual"] = None

    def registre(self, msg):
        print(msg, flush=True)
        self.missatges = (self.missatges + [msg])[-30:]

    def _avanca(self, p):
        self.progres = p

    def demana_render(self):
        with self.lock:
            if self.renderitzant:
                self.pendent = True
                return
            self.renderitzant = True
        threading.Thread(target=self._fes_render, daemon=True).start()

    def _fes_render(self):
        while True:
            try:
                self.error = None
                self.progres = 0.0
                render(self.carpeta, self.registre, self._avanca)
            except Exception as e:  # noqa: BLE001
                self.error = str(e)
                self.registre("ERROR: " + str(e))
            with self.lock:
                if self.pendent:
                    self.pendent = False
                    continue
                self.renderitzant = False
                return


def fes_handler(estat):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, obj, codi=200):
            cos = json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(codi)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(cos)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(cos)

        def _fitxer(self, ruta, tipus, cau="no-store"):
            if not ruta.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            mida = ruta.stat().st_size
            inici, fi = 0, mida - 1
            rang = self.headers.get("Range")
            m = re.match(r"bytes=(\d*)-(\d*)", rang or "")
            if m:
                if m.group(1):
                    inici = int(m.group(1))
                    if m.group(2):
                        fi = min(int(m.group(2)), mida - 1)
                elif m.group(2):
                    inici = max(0, mida - int(m.group(2)))
                if inici > fi:
                    self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    self.send_header("Content-Range", f"bytes */{mida}")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.PARTIAL_CONTENT)
                self.send_header("Content-Range", f"bytes {inici}-{fi}/{mida}")
            else:
                self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", tipus)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(fi - inici + 1))
            self.send_header("Cache-Control", cau)
            self.end_headers()
            try:
                with open(ruta, "rb") as f:
                    f.seek(inici)
                    queda = fi - inici + 1
                    while queda > 0:
                        tros = f.read(min(1 << 20, queda))
                        if not tros:
                            break
                        self.wfile.write(tros)
                        queda -= len(tros)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_GET(self):
            cami = self.path.split("?")[0]
            if cami in ("/", "/index.html"):
                return self._fitxer(EINA / "visor.html", "text/html; charset=utf-8")
            if cami == "/api/estat":
                linia = estat.proj / "linia.json"
                guio = estat.proj / "muntatge.json"
                final = estat.fitxer_exportat()
                exportat = linia.exists() and final is not None
                return self._json({
                    "renderitzant": estat.renderitzant, "progres": round(estat.progres, 4), "error": estat.error,
                    "missatges": estat.missatges[-8:], "guio": str(guio),
                    "guio_mtime": guio.stat().st_mtime_ns,
                    "exportacio": ("cap" if not exportat else
                                   "al_dia" if linia.stat().st_mtime >= guio.stat().st_mtime
                                   else "desactualitzada"),
                    "proxies": estat.proxies,
                    "fitxer": str(final) if final else None})
            if cami == "/api/guio":
                guio = estat.proj / "muntatge.json"
                return self._json({"guio": llegeix_guio(estat.carpeta), "guio_mtime": guio.stat().st_mtime_ns,
                                   "clips": clips_de(estat.carpeta), "audios": audios_info(estat.carpeta)})
            m = re.fullmatch(r"/clip/(.+)", cami)
            if m:
                nom = unquote(m.group(1))
                ruta = (estat.carpeta / nom).resolve()
                if ruta.parent != estat.carpeta or ruta.suffix.lower() not in EXTENSIONS \
                        or not ruta.is_file():
                    return self.send_error(HTTPStatus.NOT_FOUND)
                proxy = ruta_proxy(estat.proj, ruta)
                return self._fitxer(proxy if proxy.exists() else ruta, "video/mp4")
            if cami == "/api/musica-fitxer":
                f = parse_qs(self.path.partition("?")[2]).get("f", [""])[0]
                dades = llegeix_guio(estat.carpeta)
                permesos = set(audios_de(estat.carpeta)) | {m.get("fitxer") for m in dades["musiques"]}
                if not f or f not in permesos:
                    return self.send_error(HTTPStatus.NOT_FOUND)
                ruta = ruta_musica(estat.carpeta, f)
                if ruta.suffix.lower() not in EXT_AUDIO:
                    return self.send_error(HTTPStatus.NOT_FOUND)
                tipus = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".ogg": "audio/ogg",
                         ".opus": "audio/ogg", ".flac": "audio/flac"}.get(ruta.suffix.lower(), "audio/mp4")
                return self._fitxer(ruta, tipus)
            if cami == "/api/fotograma":
                q = parse_qs(self.path.partition("?")[2])
                nom, t = q.get("clip", [""])[0], float(q.get("t", ["0"])[0])
                try:
                    gir = filtre_gir(q.get("gir", ["0"])[0])
                except ValueError:
                    return self.send_error(HTTPStatus.BAD_REQUEST)
                ruta = (estat.carpeta / nom).resolve()
                if ruta.parent != estat.carpeta or not ruta.is_file():
                    return self.send_error(HTTPStatus.NOT_FOUND)
                st = ruta.stat()
                # la clau és la de l'original: no s'ha de refer quan acaba la còpia lleugera
                h = hashlib.sha1(f"{ruta}|{st.st_mtime}|{t:.2f}{gir}".encode()).hexdigest()[:12]
                mini = estat.proj / "miniatures" / f"fot-{h}.jpg"
                with estat.torn_fotogrames:  # poques alhora: el navegador les demana totes de cop
                    if not mini.exists():
                        mini.parent.mkdir(exist_ok=True)
                        proxy = ruta_proxy(estat.proj, ruta)
                        tmp = mini.with_name(f"tmp-{threading.get_ident()}-{mini.name}")
                        try:
                            ffmpeg(["-ss", f"{t:.3f}", "-i", str(proxy if proxy.exists() else ruta),
                                    "-frames:v", "1", "-vf", gir + "scale=320:-2", str(tmp)], cwd=estat.proj)
                            tmp.replace(mini)
                        except (RuntimeError, OSError):
                            return self.send_error(HTTPStatus.INTERNAL_SERVER_ERROR)
                return self._fitxer(mini, "image/jpeg", "max-age=86400")
            if cami == "/sortida.mp4":
                final = estat.fitxer_exportat()
                if final is None:
                    return self.send_error(HTTPStatus.NOT_FOUND)
                return self._fitxer(final, "video/mp4")
            m = re.fullmatch(r"/miniatures/([\w.-]+\.jpg)", cami)
            if m:
                return self._fitxer(estat.proj / "miniatures" / m.group(1), "image/jpeg")
            self.send_error(HTTPStatus.NOT_FOUND)

        def do_POST(self):
            if self.path == "/api/guio":
                try:
                    cos = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                    desa_guio(estat.carpeta, cos)
                except (ValueError, TypeError) as e:
                    return self._json({"ok": False, "error": str(e)}, 400)
                return self._json({"ok": True,
                                   "guio_mtime": (estat.proj / "muntatge.json").stat().st_mtime_ns})
            if self.path == "/api/render":
                estat.demana_render()
                return self._json({"ok": True})
            self.send_error(HTTPStatus.NOT_FOUND)

    return H


def veure(carpeta, port, obre=True):
    estat = Estat(carpeta)
    if not (estat.proj / "muntatge.json").exists():
        nou(carpeta, None)  # el nom es pot canviar després des del visor
    else:
        nou(carpeta, None)  # converteix un guió antic al format actual
    srv = None
    for p in range(port, port + 20):
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", p), fes_handler(estat))
            break
        except OSError:
            print(f"El port {p} està ocupat, provo el següent…", flush=True)
    if srv is None:
        sys.exit(f"No he trobat cap port lliure entre {port} i {port + 19}.")
    port = srv.server_address[1]
    # la previsualització és en directe al navegador; l'MP4 només s'exporta quan es demana
    threading.Thread(target=estat.prepara_proxies, daemon=True).start()
    url = f"http://127.0.0.1:{port}/"
    print(f"Visor a {url}  (Ctrl+C per sortir)\nGuió: {estat.proj / 'muntatge.json'}", flush=True)
    if obre:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


# ---------------------------------------------------------------- main

def main():
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        sys.exit("Cal tenir ffmpeg i ffprobe instal·lats.")
    p = argparse.ArgumentParser(description="Muntatge de vídeo senzill amb ffmpeg.")
    sub = p.add_subparsers(dest="ordre", required=True)
    a = sub.add_parser("nou", help="crea el guió a partir dels vídeos de la carpeta")
    a.add_argument("carpeta")
    a.add_argument("--titol", "-t", default=None)
    a.add_argument("--forca", action="store_true", help="sobreescriu el guió si ja existeix")
    a.add_argument("--musica", "-m", default=None, help="fitxer de música de fons")
    m = sub.add_parser("musica", help="posa, canvia o treu la música de fons")
    m.add_argument("carpeta")
    m.add_argument("fitxer", nargs="?", help="fitxer d'àudio (omet-lo amb --treu)")
    m.add_argument("--volum", type=float, default=None, help="volum de la música (0–1, per defecte 0.3)")
    m.add_argument("--volum-clips", type=float, default=None, help="volum del so dels clips (0–1)")
    m.add_argument("--inici", type=float, default=None, help="segon de la cançó on comença")
    m.add_argument("--treu", action="store_true", help="treu la música")
    b = sub.add_parser("render", help="renderitza el muntatge")
    b.add_argument("carpeta")
    c = sub.add_parser("veure", help="obre el visor-editor (crea el guió si cal)")
    c.add_argument("carpeta")
    c.add_argument("--port", type=int, default=8777)
    c.add_argument("--no-obris", action="store_true", help="no obris el navegador")
    args = p.parse_args()

    if args.ordre == "nou":
        nou(args.carpeta, args.titol, args.forca, args.musica)
    elif args.ordre == "musica":
        if not args.fitxer and not args.treu and args.volum is None and args.volum_clips is None \
                and args.inici is None:
            sys.exit("Indica un fitxer, --treu o algun volum.")
        try:
            d = posa_musica(args.carpeta, "" if args.treu else args.fitxer, args.volum,
                            args.volum_clips, args.inici)
        except RuntimeError as e:
            sys.exit(str(e))
        print("Música:", json.dumps(d.get("musiques"), ensure_ascii=False), "· volum clips:",
              d.get("volum_clips", 1))
    elif args.ordre == "render":
        try:
            render(args.carpeta)
        except RuntimeError as e:
            sys.exit(str(e))
    else:
        veure(args.carpeta, args.port, not args.no_obris)


if __name__ == "__main__":
    main()
