# Mitmachen / Contributing

Beiträge sind willkommen – auf Deutsch oder Englisch. / Contributions welcome, German or English.

## Wie
1. Projekt „forken“, Änderung in einem eigenen Zweig machen.
2. Am echten Gerät testen und im Pull Request kurz schreiben: Scanner-Modell, Linux-Version, was gemessen wurde.
3. Pull Request öffnen. Wir prüfen ihn und nehmen ihn auf.

## Andere Scanner
Derzeit fest eingestellt: Canon P-208II (`1083:165f`, SANE-Treiber `canon_dr`).
Für weitere Geräte bitte:
- USB-Kennung in `CANON` (blattscan.py) zu einer Liste machen,
- Treiber-Name und Optionen (`Scanner.einstellen`) je Gerät hinterlegen,
- im Pull Request zeigen, dass ein echter Scan durchläuft.

Treiber-Fehler gehören, wenn möglich, direkt zum SANE-Projekt (https://gitlab.com/sane-project/backends),
damit alle Linux-Nutzer etwas davon haben. Hier nur der Bau und die Einbindung.

## Lizenz der Beiträge
Mit einem Pull Request stimmst du zu, dass dein Beitrag unter GPL-3.0-or-later steht.
