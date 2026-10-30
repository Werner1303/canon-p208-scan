#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Baut libsane-canon_dr.so.1 aus sane-backends 1.4.0 ohne sudo/autotools (30.10.2026).
# 1.4.0 behebt den Imprinter-Abbruch des P-208II (1.2.1 aus Mint 22 bricht ab).
set -e
H=$(dirname "$(readlink -f "$0")"); W=$(mktemp -d); trap 'rm -rf "$W"' EXIT; cd "$W"
curl -sSL -o sb.tgz https://gitlab.com/sane-project/backends/-/archive/1.4.0/backends-1.4.0.tar.gz
tar xzf sb.tgz; B=$W/backends-1.4.0
apt-get download libusb-1.0-0-dev; dpkg-deb -x libusb-1.0-0-dev*.deb x
cp "$H/treiber-config.h" $B/include/sane/config.h
CF="-O2 -fPIC -I$B/include -I$W/x/usr/include/libusb-1.0"
gcc $CF -DBACKEND_NAME=canon_dr -c $B/backend/canon_dr.c -o canon_dr.o
gcc $CF -DBACKEND_NAME=canon_dr -c $B/backend/stubs.c -o stubs.o
gcc $CF -c $B/backend/sane_strstatus.c -o sane_strstatus.o
for f in sanei_usb sanei_scsi sanei_config sanei_config2 sanei_constrain_value sanei_magic sanei_init_debug; do
  gcc $CF -c $B/sanei/$f.c -o $f.o; done
gcc -shared -Wl,--no-undefined -o "$H/libsane-canon_dr.so.1" *.o -l:libusb-1.0.so.0 -lm
echo "fertig: $H/libsane-canon_dr.so.1"
