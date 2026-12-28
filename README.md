# loopedit

Munta vídeos a partir d'un guió en JSON. El visor-editor web previsualitza el muntatge en directe, i ffmpeg exporta l'MP4 final.

Cal tenir `python3`, `ffmpeg` i `ffprobe`. No té cap altra dependència.

## Ús

```bash
# Obre el visor-editor. Si la carpeta encara no té guió, el crea amb un títol inicial
# i tots els vídeos (en ordre de nom); el projecte es diu com la carpeta.
python3 muntatge.py veure ~/Videos/vacances

# (opcional) crear només el guió, amb el nom del projecte
python3 muntatge.py nou ~/Videos/vacances --titol "Estiu 2026"

# una sola pista de música per a tot el muntatge (al visor se'n poden posar tantes com calgui)
python3 muntatge.py musica ~/Videos/vacances canco.mp3 --volum 0.3 --volum-clips 0.8
python3 muntatge.py musica ~/Videos/vacances --treu

# exporta l'MP4 sense obrir el visor
python3 muntatge.py render ~/Videos/vacances
```

Tot el que genera va a `CARPETA/muntatge/`:

| Fitxer | Què és |
|---|---|
| `muntatge.json` | el guió: és el que s'edita |
| `<nom del projecte>.mp4` | el vídeo exportat |
| `previs/` | còpies lleugeres dels clips per a la previsualització (es fan un cop) |
| `cau/` | blocs ja exportats (només es refà el que canvia) |
| `miniatures/`, `linia.json` | miniatures i dades de l'última exportació |

`nou` no sobreescriu un guió que ja existeixi (només en canvia el nom); per començar de zero cal afegir `--forca`. Els guions fets amb versions anteriors (amb `titol`/`cartell` o una sola `musica`) es converteixen sols en obrir-los.

## El guió

```json
{
  "nom": "Estiu 2026",
  "format": { "amplada": 1920, "alcada": 1080, "fps": 30 },
  "fos": 0.3,
  "volum_clips": 0.8,
  "musiques": [
    { "fitxer": "canco.mp3", "inici": 0, "desde": 12, "durada": 45, "volum": 0.3, "fos": 2 },
    { "fitxer": "altra.mp3", "inici": 60, "desde": 0, "durada": 30, "volum": 0.4, "fos": 1 }
  ],
  "textos": [
    { "inici": 4, "fi": 8.5, "text": "Arribem a la platja" },
    { "inici": 20, "fi": 23, "text": "Tres dies després", "posicio": "centre" }
  ],
  "segments": [
    { "tipus": "titol", "titol": "Estiu 2026", "subtitol": "Granollers", "durada": 3 },
    { "clip": "IMG_001.mov", "inici": 2.5, "fi": 9 },
    { "tipus": "titol", "titol": "Segona part", "durada": 2 },
    { "clip": "IMG_002.mov", "inici": 0, "fi": 4, "velocitat": 2, "volum": 0 }
  ]
}
```

- **nom**: el nom del projecte i del fitxer exportat.
- **format**: la resolució de sortida. Els clips amb una altra proporció s'encaixen amb franges negres (per a vertical: `1080 × 1920`).
- **fos**: el fos a negre (imatge i so) en segons a l'entrada i la sortida de cada clip. Es pot canviar per clip amb `fos_entrada` i `fos_sortida`.
- **volum_clips**: el volum del so original de tots els clips (1 = normal). Va bé per abaixar-lo quan hi ha música.
- **musiques**: trossos de música, tants com calgui. `inici` és on comença dins el muntatge, `desde` és el segon de la cançó des d'on sona, `durada` és quant dura, `volum` és el volum i `fos` és el fos final. El fitxer pot ser relatiu a la carpeta dels vídeos o una ruta absoluta.
- **textos**: textos sobreposats, amb `posicio` `"baix"` (per defecte: a baix a l'esquerra, amb fons) o `"centre"` (gran i centrat al mig, amb ombra), i `inici` i `fi` en segons **del muntatge**. Poden travessar diversos blocs, fan un fos curt d'entrada i de sortida, i les línies llargues es parteixen soles. Si després escurces un clip d'abans, el text no es mou: cal revisar-lo.
- **segments**: els blocs, en ordre. N'hi ha de dos tipus:
  - **títol** (`"tipus": "titol"`): fons negre amb `titol` (pot tenir diverses línies) i `subtitol` opcional, centrats, durant `durada` segons
  - **clip**: `clip` és el fitxer dins la carpeta (un mateix clip pot sortir diverses vegades), `inici` i `fi` són el tall en segons dins el clip, `velocitat` (2 = el doble de ràpid, 0.5 = càmera lenta), `gir` (90, 180 o 270 graus en el sentit del rellotge), `volum` (0 = sense so) i `nom` és l'etiqueta al visor

## Visor-editor

S'obre a http://127.0.0.1:8777 (es pot canviar amb `--port`; si el port està ocupat, prova el següent). Tot el que s'hi canvia es desa al guió.

**La previsualització és en directe**: el navegador reprodueix els blocs amb els talls, els títols, els fosos, els textos i la música tal com quedaran, sense esperar cap render. Els fosos a negre només es veuen mentre es reprodueix. La primera vegada que s'obre una carpeta, el visor prepara en segon pla una còpia lleugera de cada clip (H.264, 960 px) perquè la reproducció i els salts siguin fluids; mentrestant ho indica a dalt i fa servir els originals.

**L'MP4 només es genera amb «Exporta MP4»** (o `muntatge.py render`). Mentre es crea, una barra a dalt mostra el percentatge fet. A dalt es veu si l'MP4 exportat està al dia o si hi ha canvis posteriors, i «Obre l'MP4» l'obre en una pestanya nova. Si s'edita el `muntatge.json` a mà mentre el visor és obert, el visor el torna a carregar sol.

- **A l'esquerra**, de dalt a baix:
  - la previsualització
  - la línia de temps: clica o arrossega per saltar; en clicar un bloc, també se selecciona per editar-lo
  - la pista de textos: blocs blaus (a baix) o liles (al centre), que es poden arrossegar per moure'ls
  - la pista de música: trossos verds que es poden arrossegar per moure'ls i escurçar per les dues vores
  - la llista de blocs, que es reordena arrossegant les files per la nansa ⋮⋮. A sota, «+ Afegeix clip» i «+ Afegeix títol» (s'afegeixen després del bloc seleccionat)
- **A la dreta**:
  - **Projecte**: el nom (que és el del fitxer exportat), el format i el fos entre clips
  - **Bloc**: en triar un clip, hi surt el clip original sencer amb una barra de tall (arrossega les nanses grogues per escurçar-lo per l'inici o pel final, o usa «Inici aquí» i «Fi aquí»), la velocitat, el gir (↺ ↻, de 90 en 90 graus) i el volum. En triar un títol, el text, el subtítol i la durada. Tots dos tenen ↑ ↓, Duplica i Esborra (que no esborra cap fitxer).
  - **Textos**: atura la previsualització on vulguis, prem «+ Text al punt actual» (3 s) i escriu. Tria la posició i ajusta l'inici i el final amb els números o amb «← ara». ▶ en mostra el tros. El panell només mostra els textos del bloc on tens el capçal; amb «Tots» es veuen tots els del muntatge.
  - **Música**: tria una cançó de la carpeta i prem «+ Afegeix al punt actual». En clicar un tros de música a la pista, en pots ajustar els números (on comença, des de quin segon de la cançó, la durada, el volum i el fos), escoltar-lo o treure'l. També hi ha el volum del so dels clips.

Teclat: `espai` reprodueix o pausa, `←` `→` salten 1 s, `,` `.` salten un fotograma.

La part de dalt (previsualització, línia de temps i pistes) sempre queda a la vista: només es desplacen la llista de blocs i la columna dreta.

## Rendiment i qualitat

En un Mac, els clips es llegeixen i es codifiquen amb el xip de vídeo (VideoToolbox), que gasta molta menys CPU que fer-ho per programari. Si no està disponible, es fa servir `libx264`. Les feines pesades es fan d'una en una i amb prioritat baixa.

La qualitat de l'exportació és bona per compartir (uns 12 Mbps a 1080p). Es pot canviar a la funció `codif` de `muntatge.py`.
