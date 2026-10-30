#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Installiert Blattscan für den aktuellen Benutzer (kein sudo nötig).
set -e
QUELLE=$(dirname "$(readlink -f "$0")")
Z="$HOME/.local/share/blattscan"
mkdir -p "$Z" "$HOME/.local/bin" "$HOME/.local/share/applications" "$HOME/.config/autostart"
cp "$QUELLE/blattscan.py" "$QUELLE/treiber-bauen.sh" "$QUELLE/treiber-config.h" "$Z/"
[ -f "$Z/libsane-canon_dr.so.1" ] || sh "$Z/treiber-bauen.sh"

printf '#!/bin/sh\nexec python3 "%s/blattscan.py" "$@"\n' "$Z" > "$HOME/.local/bin/blattscan"
chmod +x "$HOME/.local/bin/blattscan"

cat > "$HOME/.local/share/applications/blattscan.desktop" <<EOD
[Desktop Entry]
Type=Application
Name=Blattscan
Comment=Dokumente scannen (Canon P-208II): Blatt rein, scannt sofort
Exec=$HOME/.local/bin/blattscan
Icon=scanner
Terminal=false
Categories=Office;Scanning;
EOD

cat > "$HOME/.config/autostart/blattscan-wache.desktop" <<EOD
[Desktop Entry]
Type=Application
Name=Blattscan-Wache
Comment=Öffnet Blattscan, sobald der Scanner angesteckt oder eingeschaltet wird
Exec=python3 $Z/blattscan.py --wache
Terminal=false
NoDisplay=true
EOD

echo "Fertig. Start: Menü Büro > Blattscan. Ab der nächsten Anmeldung öffnet es sich beim Einschalten des Scanners."
