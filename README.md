# canon-p208-scan – Blattscan

Scanprogramm für den **Canon imageFORMULA P-208II** unter Linux (getestet: Linux Mint 22).
Blatt in den Einzug legen → scannt sofort. Kein Klick, kein Warten.

*English summary below.*

## Warum
- Die Linux-Pakete von SANE (1.2.1 in Ubuntu 24.04 / Mint 22) brechen beim P-208II mit
  `sane_start: Invalid argument` ab (Fehler beim Prüfen eines nicht vorhandenen Druckwerks).
  **SANE 1.4.0 behebt das.** `treiber-bauen.sh` baut nur den Canon-Treiber daraus,
  ohne Systemdateien anzufassen.
- Kaufprogramme ließen den Einzug warten, bis jede Seite verarbeitet war.

## Was es kann
- Papier im Einzug wird erkannt → Scan startet von selbst.
- Scannen und Verarbeiten laufen getrennt: der Einzug wartet nie.
- Beidseitig, leere Seiten weglassen, schiefe Blätter gerade rücken, kopfstehende Seiten drehen.
- Durchsuchbares PDF (Texterkennung mit tesseract, Deutsch + Englisch).
- Farbe nur wo nötig (Seiten ohne Farbe werden grau gespeichert, kleinere Dateien).
- Auflösung 150–600 dpi, Vorgabe 300.
- Knopf „Mit Überlänge scannen“: für Blätter bis 355 mm (Grenze des Scanners, längere lehnt er ab). Erst drücken, dann einlegen; gilt für einen Einzug.
- Ein Dokument bis „Fertig“ / neue Datei nach Pause / jedes Blatt eine Datei.
- Verlauf aller heutigen Dateien: Seiten verschieben (ziehen), löschen und drehen (rechte Maustaste).
- Große Seitenansicht mit Zoom (Strg + Mausrad zum Mauszeiger, Seitenbreite, ganze Seite).
- Beschriftung wird an den Dateinamen gehängt: `JJJJ-MM-TT-0001-Beschriftung.pdf`.
- Öffnet sich von selbst, wenn der Scanner eingeschaltet wird.
- Hängt der Scanner > 120 s, startet das Programm sich neu, nichts geht verloren.

## Installation
```sh
sudo apt install python3-gi python3-pil tesseract-ocr tesseract-ocr-deu libsane1 gcc curl
git clone https://github.com/Werner1303/canon-p208-scan
cd canon-p208-scan && ./install.sh
```
Start: Menü **Büro → Blattscan**, oder `blattscan`.

Einstellungen: `~/.config/blattscan.json`
- `ablage`: wohin die PDFs gehen (Vorgabe `~/Bilder/Scans`)
- `archiv`: optionaler Ordner, in den bei „Fertig“ eine Kopie gelegt wird (z. B. für ein Ablage-Programm)

### Scanner wird nicht gefunden?
Der P-208II meldet sich manchmal zuerst als USB-Speicher (`lsusb` zeigt `1083:1660` statt `1083:165f`).
Abhilfe: `usb_storage.quirks=1083:1660:i` an die Kernel-Startzeile hängen.

## Messwerte (Canon P-208II, beidseitig)
| Auflösung | Einzug je Blatt | PDF |
|---|---|---|
| 200 dpi grau | ~7 s | 80 Seiten in 142 s |
| 300 dpi | 9–12 s | ~5 s je Farbseite |
| 600 dpi Farbe | 45–50 s | 6–16 s je Seite, ~5,8 MB |

## Mitmachen
Siehe [CONTRIBUTING.md](CONTRIBUTING.md). Andere Scanner, Übersetzungen, Fehlerberichte sind willkommen.

## Lizenz
GPL-3.0-or-later. Der Treiber stammt unverändert aus [SANE](https://gitlab.com/sane-project/backends)
(GPL-2.0-or-later mit SANE-Ausnahme) und wird beim Installieren aus der offiziellen Quelle gebaut.

## Herkunft
Entwickelt von **Claude Code** (Anthropic), Modell **Claude Opus 5.5**, im Auftrag und nach den
Vorgaben und Tests von [Werner1303](https://github.com/Werner1303) am echten Gerät.

---

## English summary
Scanning app for the **Canon imageFORMULA P-208II** on Linux. Insert a sheet → it scans immediately;
processing runs in the background so the feeder never waits. Duplex, blank page removal, deskew,
auto-rotation, searchable PDF (tesseract), page history with drag & drop reordering, zoomable preview,
auto-start when the scanner is switched on.
Distribution SANE 1.2.1 fails on this scanner (`sane_start: Invalid argument`); **SANE 1.4.0 fixes it** –
`treiber-bauen.sh` builds just the `canon_dr` backend from upstream without touching system files.
Install: `./install.sh` (see above). License: GPL-3.0-or-later.
Developed by **Claude Code** (Anthropic, Claude Opus 5.5) for and tested by Werner1303.
The UI and code comments are in German; contributions in English are welcome.

## Anbindung an ein Ablage-Programm (optional)
In `~/.config/blattscan.json`: `"nachfrage"` = Adresse mit `{name}`; Blattscan fragt sie nach „Fertig“ ab und zeigt, wohin die Datei einsortiert wurde (JSON-Antwort mit `seite`, wahlweise `titel`, `wer`). `"nachfrage_seite"` = Adresse für den Knopf „Ablage zeigen“. Beides leer = aus.
