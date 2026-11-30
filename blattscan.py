#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Entwickelt von Claude Code (Anthropic, Modell Claude Opus 5.5) im Auftrag von Werner1303.
"""Blattscan: Einzugsscanner Canon P-208II unter Linux.

Blatt rein -> scannt sofort. PDF-Erstellung läuft nebenher, der Scanner wartet nie.
Treiber: sane-backends 1.4.0 (canon_dr), gebaut mit treiber-bauen.sh.
"""
import ctypes as C
import datetime
import fcntl
import glob
import json
import os
import queue
import shutil
import signal
import subprocess
import sys
import threading
import time

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Pango", "1.0")
from gi.repository import GLib, Gdk, Gtk, GdkPixbuf, Pango  # noqa: E402
import cairo  # noqa: E402
from PIL import Image  # noqa: E402

HIER = os.path.dirname(os.path.abspath(__file__))
TREIBER = os.path.join(HIER, "libsane-canon_dr.so.1")
EINSTELLUNGEN = os.path.expanduser("~/.config/blattscan.json")
ABLAGE = os.path.expanduser("~/Bilder/Scans")   # aus Einstellung "ablage"
ARCHIV = ""                                      # aus Einstellung "archiv", leer = aus
ZWISCHEN = os.path.expanduser("~/.cache/blattscan")
SPERRDATEI = os.path.join(ZWISCHEN, "fenster.lock")
VERLAUF = os.path.join(ZWISCHEN, "verlauf.json")   # heutige Dokumente + was noch ins Archiv muss
CANON = ("1083", "165f")                         # P-208II im Scanner-Betrieb
A4_HOEHE = 297.0

VORGABE = {
    "modus": "knopf",          # knopf | pause | blatt
    "pause_s": 20,
    "beidseitig": True,
    "leer_weg": True,
    "leer_schwelle": 0.3,      # % dunkel im Innenbereich; gemessen leer 0,007-0,074, Text ab 1,2
    "farbe": True,
    "farbe_nur_wo_noetig": True,
    "gerade": True,
    "drehen": True,
    "text": True,              # durchsuchbares PDF
    "dpi": 300,
    "vordergrund": True,
    "auch_eingang": True,      # bei "Fertig" Kopie ins Archiv
    "ablage": "~/Bilder/Scans",
    "archiv": "",              # z. B. ein Ordner, den ein anderes Programm abholt
    "nachfrage": "",           # Adresse mit {name}: fragt nach "Fertig", wohin die Datei einsortiert wurde
    "nachfrage_seite": "",     # Adresse, die der Knopf "Ablage zeigen" im Browser öffnet
    "leiste_offen": True,
    "gross": False,            # große Ansicht mit Seitenleiste, sonst nur Bedienung
}

# ---------------------------------------------------------------- SANE (ctypes)
GOOD, EOF, JAM, NO_DOCS = 0, 5, 6, 7
T_BOOL, T_INT, T_FIXED, T_STRING = 0, 1, 2, 3
CAP_INACTIVE = 32
STATUS = {1: "nicht unterstützt", 2: "abgebrochen", 3: "Scanner belegt", 4: "ungültig",
          6: "Papierstau", 7: "kein Papier", 8: "Deckel offen", 9: "Verbindungsfehler",
          10: "kein Speicher", 11: "kein Zugriff"}


class Geraet(C.Structure):
    _fields_ = [("name", C.c_char_p), ("vendor", C.c_char_p),
                ("model", C.c_char_p), ("type", C.c_char_p)]


class Option(C.Structure):
    _fields_ = [("name", C.c_char_p), ("title", C.c_char_p), ("desc", C.c_char_p),
                ("type", C.c_int), ("unit", C.c_int), ("size", C.c_int), ("cap", C.c_int),
                ("ctype", C.c_int), ("constraint", C.c_void_p)]


class Bereich(C.Structure):
    _fields_ = [("min", C.c_int), ("max", C.c_int), ("quant", C.c_int)]


class Param(C.Structure):
    _fields_ = [("format", C.c_int), ("last_frame", C.c_int), ("bpl", C.c_int),
                ("ppl", C.c_int), ("lines", C.c_int), ("depth", C.c_int)]


class ScanFehler(Exception):
    pass


class Scanner:
    def __init__(self):
        self.lib = C.CDLL(TREIBER)
        L = self.lib
        L.sane_get_option_descriptor.restype = C.POINTER(Option)
        L.sane_control_option.argtypes = [C.c_void_p, C.c_int, C.c_int, C.c_void_p,
                                          C.POINTER(C.c_int)]
        L.sane_start.argtypes = [C.c_void_p]
        L.sane_cancel.argtypes = [C.c_void_p]
        L.sane_close.argtypes = [C.c_void_p]
        L.sane_get_parameters.argtypes = [C.c_void_p, C.POINTER(Param)]
        L.sane_read.argtypes = [C.c_void_p, C.c_void_p, C.c_int, C.POINTER(C.c_int)]
        L.sane_init(None, None)
        self.h = None
        self.lang = False
        self.hoehe = A4_HOEHE

    def oeffnen(self):
        liste = C.POINTER(C.POINTER(Geraet))()
        self.lib.sane_get_devices(C.byref(liste), 1)
        if not liste or not liste[0]:
            raise ScanFehler("Scanner nicht gefunden – eingeschaltet und angesteckt?")
        h = C.c_void_p()
        st = self.lib.sane_open(liste[0].contents.name, C.byref(h))
        if st != GOOD:
            raise ScanFehler("Scanner lässt sich nicht öffnen: " + STATUS.get(st, str(st)))
        self.h = h
        self.optionen = {}
        n = C.c_int()
        self.lib.sane_control_option(h, 0, 0, C.byref(n), None)
        for i in range(1, n.value):
            o = self.lib.sane_get_option_descriptor(h, i).contents
            if o.name:
                self.optionen[o.name.decode()] = i

    def schliessen(self):
        if self.h:
            try:
                self.lib.sane_close(self.h)
            except Exception:
                pass
        self.h = None

    def _opt(self, name):
        i = self.optionen.get(name)
        if i is None:
            return None, None
        return i, self.lib.sane_get_option_descriptor(self.h, i).contents

    def setzen(self, name, wert):
        i, o = self._opt(name)
        if o is None or o.cap & CAP_INACTIVE:
            return
        if o.type == T_STRING:
            buf = C.create_string_buffer(wert.encode(), o.size)
        elif o.type == T_FIXED:
            buf = C.c_int(int(wert * 65536))
        else:
            buf = C.c_int(int(wert))
        self.lib.sane_control_option(self.h, i, 1, C.byref(buf), None)

    def lesen(self, name):
        i, o = self._opt(name)
        if o is None or o.cap & CAP_INACTIVE:
            return None
        buf = C.c_int()
        if self.lib.sane_control_option(self.h, i, 0, C.byref(buf), None) != GOOD:
            return None
        return buf.value

    def groesste_hoehe(self):
        """Längstes Blatt in mm, das der Treiber zulässt."""
        _, o = self._opt("page-height")
        return C.cast(o.constraint, C.POINTER(Bereich)).contents.max / 65536

    def einstellen(self, e, lang=False):
        self.setzen("source", "ADF Duplex" if e["beidseitig"] else "ADF Front")
        self.setzen("mode", "Color" if e["farbe"] else "Gray")
        self.setzen("resolution", e["dpi"])
        # feste A4-Größe: der Zuschnitt im Treiber schnitt am 30.10. Kopf und Fuß ab
        self.setzen("page-width", 216.0)    # volle Breite: seitlich verrutschte Blätter nicht anschneiden
        self.lang = lang
        self.dpi = e["dpi"]
        # Überlänge: der Scanner meldet 14 Zoll = 355,5 mm; 400-3000 mm lehnte er am 03.11. beim Start ab
        self.hoehe = self.groesste_hoehe() if lang else A4_HOEHE
        self.setzen("page-height", self.hoehe)
        self.setzen("swcrop", False)
        # Überlänge: nicht gerade rücken, sonst wäre das leere Ende nicht mehr sauber erkennbar
        self.setzen("swdeskew", e["gerade"] and not lang)
        self.setzen("swskip", 0.0)    # Leerseiten prüft leer() selbst, Treiber hielt sie für voll

    def einzug(self):
        """"blatt", "leer" oder "stau" (Blatt steckt fest)."""
        i, o = self._opt("adf-loaded")
        if o is None or o.cap & CAP_INACTIVE:
            return "leer"
        buf = C.c_int()
        st = self.lib.sane_control_option(self.h, i, 0, C.byref(buf), None)
        if st == JAM:
            return "stau"
        return "blatt" if st == GOOD and buf.value else "leer"

    def seite(self):
        """Eine Seite holen. None = kein Papier mehr."""
        st = self.lib.sane_start(self.h)
        if st == NO_DOCS:
            return None
        if st != GOOD:
            self.lib.sane_cancel(self.h)
            raise ScanFehler(STATUS.get(st, "Fehler %d" % st))
        seite_hinten = self.lesen("side") == 1
        p = Param()
        self.lib.sane_get_parameters(self.h, C.byref(p))
        daten = bytearray()
        buf = C.create_string_buffer(1 << 20)
        n = C.c_int()
        while True:
            st = self.lib.sane_read(self.h, buf, len(buf), C.byref(n))
            if st == EOF:
                break
            if st != GOOD:
                self.lib.sane_cancel(self.h)
                raise ScanFehler(STATUS.get(st, "Lesefehler %d" % st))
            daten += buf.raw[:n.value]
        zeilen = len(daten) // p.bpl
        if self.lang and zeilen:
            zeilen = self.ohne_leeres_ende(daten, p.bpl, zeilen)
        art = "RGB" if p.format == 1 else "L"
        bild = Image.frombytes(art, (p.ppl, zeilen), bytes(daten[:zeilen * p.bpl]), "raw",
                               art, p.bpl)
        return bild, seite_hinten

    def ohne_leeres_ende(self, daten, bpl, zeilen):
        """Der Treiber füllt nach dem Blattende bis zur eingestellten Höhe mit einem festen Wert auf.
        Echte Scanzeilen sind nie ganz gleichförmig: von unten alle gleichförmigen Zeilen weg."""
        fuell = daten[zeilen * bpl - 1]
        ende = zeilen
        while ende > 100 and daten[(ende - 1) * bpl:ende * bpl].count(fuell) == bpl:
            ende -= 1
        log("Überlänge: %d Zeilen gelesen, Blatt %d Zeilen = %.0f mm, Füllwert %d" %
            (zeilen, ende, ende / self.dpi * 25.4, fuell))
        return ende

    def ende(self):
        self.lib.sane_cancel(self.h)


# ---------------------------------------------------------------- Seiten -> PDF
def farbe_noetig(bild):
    klein = bild.convert("RGB").resize((200, 280)).convert("HSV")
    s = klein.getchannel("S").histogram()
    bunt = sum(s[70:])
    return bunt > 200 * 280 * 0.004


def leer(bild, schwelle):
    """Leer, wenn im Innenbereich (Rand mit Lochung/Schatten weg) fast nichts dunkel ist.
    Gemessen 30.10.: leere Rückseiten <= 0,007 %, Textseiten >= 12 %."""
    k = bild.convert("L").resize((bild.width // 4, bild.height // 4))
    w, h = k.size
    k = k.crop((int(w * .08), int(h * .06), int(w * .92), int(h * .94)))
    dunkel = k.point(lambda v: 255 if v < 140 else 0).histogram()[255]
    return dunkel * 100.0 / (k.width * k.height) < schwelle


def log(text):
    print(time.strftime("%H:%M:%S"), text, flush=True)


def lage(pfad):
    """(Drehung, Sicherheit) laut tesseract."""
    try:
        r = subprocess.run(["tesseract", pfad, "-", "--psm", "0", "-l", "osd"],
                           capture_output=True, text=True, timeout=30)
        werte = dict(z.split(":", 1) for z in r.stdout.splitlines() if ":" in z)
        return int(werte.get("Rotate", 0)), float(werte.get("Orientation confidence", 0))
    except Exception:
        return 0, 0.0


def drehung(pfad):
    """Grad, um die die Seite gedreht werden muss. Bei unsicherer Erkennung Gegenprobe
    mit der umgedrehten Seite (30.10.: ein Formular kam nur auf Sicherheit 2,1-3,9)."""
    grad, sicher = lage(pfad)
    if grad == 0 or sicher >= 4:
        return grad
    probe = pfad + ".probe.jpg"
    try:
        Image.open(pfad).convert("L").rotate(180).save(probe, "JPEG", quality=80, dpi=(300, 300))
        grad2, sicher2 = lage(probe)
    finally:
        if os.path.exists(probe):
            os.remove(probe)
    if (grad2 - grad) % 360 == 180 and sicher + sicher2 >= 1.5:
        return grad
    log("Lage unsicher (%d° %.1f / Gegenprobe %d° %.1f), nicht gedreht" % (grad, sicher, grad2, sicher2))
    return 0


def sauber(text):
    erlaubt = "".join(z if z.isalnum() or z in "-_ .,()" else " " for z in text.strip())
    return "-".join(erlaubt.split())[:80]


def naechster_name(beschriftung="", belegt=()):
    """JJJJ-MM-TT-0001[-Beschriftung].pdf, Nummer frei auf Platte und in der Warteschlange."""
    heute = datetime.date.today().isoformat()
    os.makedirs(ABLAGE, exist_ok=True)
    vorhanden = set(os.listdir(ABLAGE)) | {os.path.basename(b) for b in belegt}
    nr = 1
    while any(f.startswith("%s-%04d" % (heute, nr)) for f in vorhanden):
        nr += 1
    zusatz = "-" + sauber(beschriftung) if sauber(beschriftung) else ""
    return os.path.join(ABLAGE, "%s-%04d%s.pdf" % (heute, nr, zusatz))


def pdf_bauen(seiten, ziel, e):
    """seiten: Liste fertiger JPEG-Pfade. Schreibt erst daneben, dann umbenennen."""
    tmp = os.path.join(os.path.dirname(ziel), "." + os.path.basename(ziel) + ".neu")
    if e["text"] and shutil.which("tesseract"):
        liste = tmp + ".txt"
        with open(liste, "w") as f:
            f.write("\n".join(seiten) + "\n")
        subprocess.run(["tesseract", liste, tmp, "-l", "deu+eng", "pdf"],
                       capture_output=True, timeout=600)
        os.remove(liste)
        os.replace(tmp + ".pdf", ziel)
    else:
        bilder = [Image.open(s) for s in seiten]
        bilder[0].save(tmp, "PDF", save_all=True, append_images=bilder[1:],
                       resolution=e["dpi"])
        os.replace(tmp, ziel)


def nachfragen(adresse, name, melden, dauer=480):
    """Nach der Übergabe ans Archiv: abholendes Programm fragen, wo die Datei gelandet ist.
    Erwartet JSON mit "seite" (leer = noch in Arbeit, "-" = nichts Passendes) und wahlweise "titel"."""
    import urllib.request, urllib.parse
    ende = time.time() + dauer
    while time.time() < ende:
        time.sleep(10)
        try:
            a = json.load(urllib.request.urlopen(adresse.replace("{name}", urllib.parse.quote(name)), timeout=5))
        except Exception:
            continue
        seite = a.get("seite", "")
        if seite == "-":
            melden("%s: keine passende Seite gefunden – bitte zuordnen" % name)
            return
        if seite:
            melden("%s → %s (einsortiert: %s)" % (name, a.get("titel") or seite, a.get("wer", "?")))
            return


def ins_archiv(ziel):
    """Fertige Datei in den Archiv-Ordner geben (nur nach "Fertig")."""
    if not ARCHIV or not os.path.exists(ziel):
        return
    os.makedirs(ARCHIV, exist_ok=True)
    ein = os.path.join(ARCHIV, os.path.basename(ziel))
    tmp = os.path.join(ZWISCHEN, os.path.basename(ziel) + ".neu")
    try:
        os.link(ziel, ein)              # sofort vollständig, kein halbes PDF
    except FileExistsError:
        pass
    except OSError:
        shutil.copy2(ziel, tmp)
        os.replace(tmp, ein)


# ---------------------------------------------------------------- Seitenansicht
class Betrachter(Gtk.DrawingArea):
    """Seite groß zeigen. Strg+Mausrad zoomt dorthin, wo der Mauszeiger steht;
    Ziehen mit gedrückter Maustaste verschiebt; Doppelklick = ganze Seite."""

    def __init__(self):
        super().__init__()
        self.pb = None
        self.pfad = None
        self.einpassen = True
        self.s, self.tx, self.ty = 1.0, 0.0, 0.0
        self.griff = None
        self.add_events(Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.BUTTON_PRESS_MASK |
                        Gdk.EventMask.BUTTON_RELEASE_MASK | Gdk.EventMask.POINTER_MOTION_MASK)
        self.connect("draw", self.malen)
        self.connect("scroll-event", self.rad)
        self.connect("button-press-event", self.druecken)
        self.connect("button-release-event", lambda *_: setattr(self, "griff", None))
        self.connect("motion-notify-event", self.ziehen)

    def zeigen(self, pfad, neu_einpassen=True):
        try:
            self.pb = GdkPixbuf.Pixbuf.new_from_file(pfad) if pfad else None
        except GLib.Error:
            self.pb = None
        self.pfad = pfad
        if neu_einpassen:
            self.einpassen = True
        self.queue_draw()

    def _passend(self):
        W, H = self.get_allocated_width(), self.get_allocated_height()
        w, h = self.pb.get_width(), self.pb.get_height()
        self.s = min(W / w, H / h) * 0.98
        self.tx, self.ty = (W - w * self.s) / 2, (H - h * self.s) / 2

    def malen(self, w, cr):
        cr.set_source_rgb(0.35, 0.35, 0.35)      # grauer Grund, Blattkante sichtbar
        cr.paint()
        if not self.pb:
            return
        if self.einpassen:
            self._passend()
        cr.translate(self.tx, self.ty)
        cr.scale(self.s, self.s)
        Gdk.cairo_set_source_pixbuf(cr, self.pb, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_GOOD if self.griff is None else cairo.FILTER_FAST)
        cr.paint()

    def zoomen(self, faktor, px=None, py=None):
        if not self.pb:
            return
        if self.einpassen:
            self._passend()
            self.einpassen = False
        if px is None:
            px, py = self.get_allocated_width() / 2, self.get_allocated_height() / 2
        neu = min(max(self.s * faktor, 0.02), 4.0)
        f = neu / self.s
        self.tx = px - (px - self.tx) * f
        self.ty = py - (py - self.ty) * f
        self.s = neu
        self.queue_draw()

    def ganz(self):
        self.einpassen = True
        self.queue_draw()

    def breite(self):
        """Seitenbreite = Fensterbreite, oben anfangen."""
        if not self.pb:
            return
        W = self.get_allocated_width()
        self.einpassen = False
        self.s = W / self.pb.get_width() * 0.98
        self.tx, self.ty = W * 0.01, 4
        self.queue_draw()

    def rad(self, w, e):
        hoch = e.direction == Gdk.ScrollDirection.UP
        if e.direction not in (Gdk.ScrollDirection.UP, Gdk.ScrollDirection.DOWN):
            return False
        if e.state & Gdk.ModifierType.CONTROL_MASK:
            self.zoomen(1.2 if hoch else 1 / 1.2, e.x, e.y)
        elif not self.einpassen:
            if e.state & Gdk.ModifierType.SHIFT_MASK:
                self.tx += 80 if hoch else -80
            else:
                self.ty += 80 if hoch else -80
            self.queue_draw()
        return True

    def druecken(self, w, e):
        if e.type == Gdk.EventType._2BUTTON_PRESS:
            self.ganz()
        elif e.button in (1, 2) and not self.einpassen:
            self.griff = (e.x - self.tx, e.y - self.ty)
        return True

    def ziehen(self, w, e):
        if self.griff:
            self.tx, self.ty = e.x - self.griff[0], e.y - self.griff[1]
            self.queue_draw()


# ---------------------------------------------------------------- Fenster
def pixbuf(bild):
    bild = bild.convert("RGB")
    return GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(bild.tobytes()),
                                           GdkPixbuf.Colorspace.RGB, False, 8,
                                           bild.width, bild.height, bild.width * 3)


class Fenster(Gtk.Window):
    def __init__(self):
        super().__init__(title="Blattscan")
        self.e = dict(VORGABE)
        try:
            self.e.update(json.load(open(EINSTELLUNGEN)))
        except Exception:
            pass
        global ABLAGE, ARCHIV
        ABLAGE = os.path.expanduser(self.e["ablage"])
        ARCHIV = os.path.expanduser(self.e["archiv"]) if self.e["archiv"] else ""
        self.doc = []                # JPEG-Pfade des offenen Dokuments
        self.beschriftung = ""
        self.daumen = {}             # JPEG-Pfad -> kleines Bild für die Seitenleiste
        self.daumen_pb = {}          # dasselbe fertig fürs Fenster (300+ Seiten: nicht neu umwandeln)
        self.leiste_sperre = False   # beim Neuaufbau keine Reihenfolge übernehmen
        self.dokus = []              # [pdf-pfad, [jpegs]] von heute, ältestes zuerst
        self.archiv_offen = {}       # PDF -> Zeit, gespeichert, aber noch nicht im Archiv
        self.verlauf_laden()
        self.anhaengen = False
        self.lang = False            # Knopf Überlänge: gilt für den nächsten Einzug
        self.letzte_seite_zeit = 0
        self.scannt = False          # solange der Einzug läuft, nicht speichern
        self.scan_zeit = 0           # letzte Antwort vom Scanner während des Einzugs
        self.gruppen = {}            # "offen" oder PDF-Pfad -> (IconView, ListStore)
        self.manuell = threading.Event()
        self.arbeit = queue.Queue()
        self.sperre = threading.Lock()
        os.makedirs(ZWISCHEN, exist_ok=True)

        self.set_default_size(*((1100, 760) if self.e["gross"] else (340, 700)))
        self.connect("window-state-event", self.fensterzustand)
        self.set_keep_above(self.e["vordergrund"])
        self.connect("destroy", self.beenden)
        self.connect("key-press-event", self.taste)
        aussen = Gtk.Box()
        self.add(aussen)

        # Seitenleiste: Seiten ziehen = Reihenfolge, rechte Maustaste = löschen/drehen
        self.leiste = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_RIGHT)
        lbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin=6)
        titel = Gtk.Label(xalign=0)
        titel.set_markup("<b>Verlauf heute</b>")
        lbox.pack_start(titel, False, False, 0)
        self.verlauf = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        rollen = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        rollen.set_size_request(190, -1)
        rollen.add(self.verlauf)
        lbox.pack_start(rollen, True, True, 0)
        lbox.pack_start(Gtk.Label(label="Ziehen = verschieben\nRechte Maustaste = löschen, drehen",
                                  xalign=0), False, False, 0)
        self.leiste.add(lbox)
        aussen.pack_start(self.leiste, False, False, 0)
        self.k_leiste = Gtk.Button(label="◀" if self.e["leiste_offen"] else "▶")
        self.k_leiste.set_tooltip_text("Seiten zeigen / verbergen")
        self.k_leiste.connect("clicked", self.leiste_umschalten)
        aussen.pack_start(self.k_leiste, False, False, 0)

        # Mitte: große Seitenansicht mit Zoom
        mitte = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin=6)
        leiste_oben = Gtk.Box(spacing=4)
        for text, tipp, tun in (("−", "Verkleinern (Taste −)", lambda *_: self.bild.zoomen(1 / 1.25)),
                                ("+", "Vergrößern (Taste +)", lambda *_: self.bild.zoomen(1.25)),
                                ("Ganze Seite", "Doppelklick ins Bild geht auch", lambda *_: self.bild.ganz()),
                                ("Seitenbreite", "Seite so breit wie das Fenster", lambda *_: self.bild.breite())):
            k = Gtk.Button(label=text)
            k.set_tooltip_text(tipp)
            k.connect("clicked", tun)
            leiste_oben.pack_start(k, False, False, 0)
        self.bild_titel = Gtk.Label(xalign=1)
        leiste_oben.pack_end(self.bild_titel, False, False, 0)
        mitte.pack_start(leiste_oben, False, False, 0)
        self.bild = Betrachter()
        self.bild.set_size_request(300, 300)
        mitte.pack_start(self.bild, True, True, 0)
        mitte.pack_start(Gtk.Label(label="Strg + Mausrad = Zoom zum Mauszeiger · Ziehen = verschieben",
                                   xalign=0), False, False, 0)
        aussen.pack_start(mitte, True, True, 0)
        self.mitte = mitte

        # Rechts: Bedienung, feste Breite
        rollen_r = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        rollen_r.set_size_request(320, -1)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin=10)
        rollen_r.add(box)
        aussen.pack_start(rollen_r, False, False, 0)

        self.k_gross = Gtk.Button()
        self.k_gross.connect("clicked", lambda *_: self.ansicht_setzen(not self.e["gross"]))
        box.pack_start(self.k_gross, False, False, 0)
        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        box.pack_start(self.status, False, False, 0)
        self.zaehler = Gtk.Label(xalign=0)
        self.zaehler.set_line_wrap(True)
        box.pack_start(self.zaehler, False, False, 0)
        self.klein = Betrachter()       # kleine Vorschau, nur in der kleinen Ansicht
        self.klein.set_size_request(-1, 260)
        box.pack_start(self.klein, False, False, 0)
        self.rollen_r = rollen_r

        self.k_name = Gtk.Entry(placeholder_text="Beschriftung, z. B. Stromrechnung")
        self.k_name.set_tooltip_text("Kommt hinter das Datum. Enter ohne offenes Dokument "
                                     "= letzte Datei umbenennen")
        self.k_name.connect("changed", lambda w: setattr(self, "beschriftung", w.get_text()))
        self.k_name.connect("activate", self.umbenennen)
        box.pack_start(self.k_name, False, False, 0)

        knoepfe = Gtk.Box(spacing=6)
        self.k_fertig = Gtk.Button(label="Fertig")
        self.k_fertig.set_tooltip_text("Offenes Dokument speichern und alles Neue ins Archiv geben")
        self.k_fertig.connect("clicked", lambda *_: self.fertig())
        self.k_mehr = Gtk.Button(label="Jetzt scannen")
        self.k_mehr.connect("clicked", lambda *_: self.manuell.set())
        knoepfe.pack_start(self.k_fertig, True, True, 0)
        knoepfe.pack_start(self.k_mehr, True, True, 0)
        box.pack_start(knoepfe, False, False, 0)
        if self.e.get("nachfrage_seite"):
            k_ablage = Gtk.Button(label="Ablage zeigen")
            k_ablage.set_tooltip_text("Zeigt im Browser, wohin die Scans einsortiert wurden")
            k_ablage.connect("clicked", lambda *_: subprocess.Popen(["xdg-open", self.e["nachfrage_seite"]]))
            box.pack_start(k_ablage, False, False, 0)
        self.k_lang = Gtk.ToggleButton(label="Mit Überlänge scannen")
        self.k_lang.set_tooltip_text("Erst drücken, dann das lange Blatt einlegen. "
                                     "Gilt für diesen Einzug, danach wieder A4.")
        self.k_lang.connect("toggled", self.lang_umschalten)
        box.pack_start(self.k_lang, False, False, 0)
        self.k_anh = Gtk.ToggleButton(label="Nächste Blätter an letzte Datei anhängen")
        self.k_anh.connect("toggled", self.anhaengen_umschalten)
        box.pack_start(self.k_anh, False, False, 0)

        modus = Gtk.ComboBoxText()
        for k, t in (("knopf", "Ein Dokument bis „Fertig“"),
                     ("pause", "Neue Datei nach %d s ohne Blatt" % self.e["pause_s"]),
                     ("blatt", "Jedes Blatt eine Datei")):
            modus.append(k, t)
        modus.set_active_id(self.e["modus"])
        modus.connect("changed", lambda w: self.merken("modus", w.get_active_id()))
        box.pack_start(modus, False, False, 0)

        dpi = Gtk.ComboBoxText()
        for d in (150, 200, 300, 400, 600):
            dpi.append(str(d), "Auflösung %d dpi%s" % (d, {150: " (klein)", 300: " (Standard)",
                                                         600: " (langsam, groß)"}.get(d, "")))
        dpi.set_active_id(str(self.e["dpi"]))
        dpi.connect("changed", lambda w: self.merken("dpi", int(w.get_active_id())))
        box.pack_start(dpi, False, False, 0)

        for k, t in (("beidseitig", "Beidseitig"), ("leer_weg", "Leere Seiten weglassen"),
                     ("farbe", "Farbe"), ("farbe_nur_wo_noetig", "Farbe nur wo nötig (kleinere Datei)"),
                     ("gerade", "Schiefes Blatt gerade rücken"),
                     ("drehen", "Kopfstehende Seiten drehen"),
                     ("text", "Text durchsuchbar machen"),
                     ("auch_eingang", "Bei „Fertig“ ins Archiv: %s" % self.e["archiv"]),
                     ("vordergrund", "Immer im Vordergrund")):
            if k == "auch_eingang" and not ARCHIV:
                continue
            c = Gtk.CheckButton(label=t)
            c.set_active(self.e[k])
            c.connect("toggled", lambda w, k=k: self.merken(k, w.get_active()))
            box.pack_start(c, False, False, 0)

        ordner = Gtk.Button(label="Ordner öffnen")
        ordner.connect("clicked", lambda *_: subprocess.Popen(["xdg-open", ABLAGE]))
        box.pack_start(ordner, False, False, 0)

        self.zeige("Starte …")
        self.lauf = True
        threading.Thread(target=self.scan_schleife, daemon=True).start()
        threading.Thread(target=self.speicher_schleife, daemon=True).start()
        GLib.timeout_add(1000, self.uhr)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, self.destroy)
        self.leiste.set_reveal_child(self.e["leiste_offen"])
        GLib.idle_add(self.ansicht_setzen, self.e["gross"])

    def ansicht_setzen(self, gross, groesse_aendern=True):
        """Klein: nur Bedienung + kleine Vorschau. Groß: Seitenleiste + große Seite, Bedienung rechts."""
        self.merken("gross", gross)
        for w in (self.leiste, self.k_leiste, self.mitte):
            w.set_visible(gross)
        self.klein.set_visible(not gross)
        self.rollen_r.set_size_request(320 if gross else 300, -1)
        self.k_gross.set_label("◀ Kleine Ansicht" if gross else "Große Ansicht ▶")
        if groesse_aendern:
            if not gross:
                self.unmaximize()
                self.unfullscreen()
            self.resize(*((1100, 760) if gross else (340, 700)))
        return False

    def fensterzustand(self, w, e):
        voll = Gdk.WindowState.MAXIMIZED | Gdk.WindowState.FULLSCREEN
        if e.new_window_state & voll and not self.e["gross"]:
            self.ansicht_setzen(True, False)

    # ----- Hilfen
    def merken(self, k, v):
        self.e[k] = v
        if k == "vordergrund":
            self.set_keep_above(v)
        self.neu_einstellen = True
        os.makedirs(os.path.dirname(EINSTELLUNGEN), exist_ok=True)
        json.dump(self.e, open(EINSTELLUNGEN, "w"), indent=1)

    def zeige(self, text):
        GLib.idle_add(self.status.set_markup, "<big><b>%s</b></big>" % GLib.markup_escape_text(text))

    def zaehlen(self):
        t = "Offenes Dokument: %d Seiten" % len(self.doc)
        if self.anhaengen and self.letzte:
            t += "  → hängt an %s" % os.path.basename(self.letzte[0])
        if self.archiv_offen:
            t += "\n%d Datei(en) warten auf „Fertig“ fürs Archiv" % len(self.archiv_offen)
        self.zaehler.set_text(t)

    def anhaengen_umschalten(self, w):
        self.anhaengen = w.get_active() and self.letzte is not None
        if w.get_active() and not self.letzte:
            w.set_active(False)
            self.zeige("Noch keine Datei zum Anhängen")
        self.zaehlen()

    def lang_umschalten(self, w):
        self.lang = w.get_active()
        self.neu_einstellen = True
        log("Knopf Überlänge: %s" % ("an" if self.lang else "aus"))
        if not self.scannt:
            self.zeige("Überlänge an – langes Blatt einlegen" if self.lang else "Bereit – Blatt einlegen")

    def uhr(self):
        # 30.10. 15:02: Treiber blieb nach dem letzten Blatt hängen (Einzug leer), auch Abstecken
        # half nicht. Der Faden steckt dann im Treiber fest -> Programm neu starten.
        if self.scannt and (time.time() - self.scan_zeit > 120 or not scanner_da()):
            log("Scanner hängt (%.0f s ohne Antwort) – Neustart" % (time.time() - self.scan_zeit))
            self.zeige("Scanner hängt – starte neu …")
            self.neustart = True
            self.destroy()
            return False
        # 600 dpi: ein Blatt braucht ~47 s im Einzug, die Pause zählt erst danach (30.10.)
        if (self.e["modus"] == "pause" and self.doc and not self.scannt and
                time.time() - self.letzte_seite_zeit > self.e["pause_s"]):
            self.speichern()
        return True

    def fertig(self):
        """Knopf „Fertig“: offenes Dokument speichern, danach alles Neue ins Archiv."""
        with self.sperre:
            self.abschliessen()
            if ARCHIV and self.e["auch_eingang"]:
                self.arbeit.put(("archiv",))    # läuft nach den PDF-Aufträgen davor
        self.zeige("Fertig – wird gespeichert …")

    @property
    def letzte(self):
        return tuple(self.dokus[-1]) if self.dokus else None

    def verlauf_laden(self):
        heute = datetime.date.today().isoformat()
        try:
            d = json.load(open(VERLAUF))
        except Exception:
            return
        for ziel, seiten in d.get("dokus", []):
            seiten = [p for p in seiten if os.path.exists(p)]
            if os.path.basename(ziel).startswith(heute) and os.path.exists(ziel) and seiten:
                self.dokus.append([ziel, seiten])
        self.archiv_offen = {z: t for z, t in d.get("archiv_offen", {}).items() if os.path.exists(z)}

    def verlauf_sichern(self):
        """Nur mit gehaltener Sperre aufrufen."""
        tmp = VERLAUF + ".neu"
        json.dump({"dokus": self.dokus, "archiv_offen": self.archiv_offen}, open(tmp, "w"))
        os.replace(tmp, VERLAUF)

    def doku_nr(self, ziel):
        for i, (z, _) in enumerate(self.dokus):
            if z == ziel:
                return i
        return None

    # ----- Scanner-Faden: nur scannen, nie warten
    def scan_schleife(self):
        sc = None
        self.neu_einstellen = True
        stau = False
        warten = False               # nach einem Fehler: Blatt nicht immer wieder neu versuchen
        while self.lauf:
            try:
                if sc is None:
                    sc = Scanner()
                if sc.h is None:
                    sc.oeffnen()
                    self.neu_einstellen = True
                    if not warten:
                        self.zeige("Bereit – Blatt einlegen")
                if self.neu_einstellen:
                    self.neu_einstellen = False
                    sc.einstellen(self.e, self.lang)
                    if sc.lang:
                        log("Überlänge an: Höhe %.0f mm" % sc.hoehe)
                zustand = sc.einzug()
                if zustand == "stau":
                    if not stau:
                        log("Papierstau")
                        self.zeige("Papierstau – Blatt herausziehen")
                    stau = True
                    self.manuell.clear()
                    time.sleep(0.5)
                    continue
                if stau:
                    stau = False
                    log("Papierstau behoben")
                    self.zeige("Überlänge an – langes Blatt einlegen" if self.lang else "Bereit – Blatt einlegen")
                if zustand != "blatt":
                    warten = False
                elif warten and not self.manuell.is_set():
                    time.sleep(0.25)
                    continue
                if not (zustand == "blatt" or self.manuell.is_set()):
                    time.sleep(0.25)
                    continue
                self.manuell.clear()
                n = 0
                self.scannt = True
                while True:
                    self.zeige("Scanne …")
                    t0 = self.scan_zeit = time.time()
                    r = sc.seite()
                    log("Scan %.1f s" % (time.time() - t0))
                    if r is None:
                        break
                    n += 1
                    self.arbeit.put(("seite",) + r)
                sc.ende()
                self.scannt = False
                self.letzte_seite_zeit = time.time()
                self.zeige("Bereit – Blatt einlegen" if n else "Kein Blatt im Einzug")
                if n and sc.lang:       # Überlänge gilt nur für diesen Einzug
                    GLib.idle_add(self.k_lang.set_active, False)
            except ScanFehler as f:
                self.scannt = False
                warten = True
                log("Scanfehler: %s" % f)
                self.zeige("%s – Blatt herausnehmen" % f)
                if sc:
                    sc.schliessen()
                time.sleep(2)
            except Exception as f:
                self.scannt = False
                self.zeige("Fehler: %s" % f)
                if sc:
                    sc.schliessen()
                time.sleep(2)

    # ----- Speicher-Faden: Seiten aufbereiten, PDFs bauen
    def speicher_schleife(self):
        while True:
            auftrag = self.arbeit.get()
            try:
                if auftrag[0] == "seite":
                    self.seite_ablegen(auftrag[1], auftrag[2])
                elif auftrag[0] == "pdf":
                    self.pdf_schreiben(*auftrag[1:])
                elif auftrag[0] == "weg":
                    with self.sperre:
                        self.archiv_offen.pop(auftrag[1], None)
                        self.verlauf_sichern()
                    if os.path.exists(auftrag[1]):
                        os.remove(auftrag[1])
                    self.zeige("Gelöscht: %s" % os.path.basename(auftrag[1]))
                elif auftrag[0] == "umbenennen":
                    alt, neu, e = auftrag[1:]
                    os.rename(alt, neu)
                    with self.sperre:
                        if self.archiv_offen.pop(alt, None):
                            self.archiv_offen[neu] = time.time()
                        self.verlauf_sichern()
                    self.zeige("Umbenannt: %s" % os.path.basename(neu))
                elif auftrag[0] == "archiv":
                    with self.sperre:
                        dateien, self.archiv_offen = list(self.archiv_offen), {}
                        self.verlauf_sichern()
                    for z in dateien:
                        ins_archiv(z)
                        log("ins Archiv: %s" % os.path.basename(z))
                        if ARCHIV and self.e.get("nachfrage"):
                            threading.Thread(target=nachfragen, daemon=True, args=(
                                self.e["nachfrage"], os.path.basename(z), lambda t: (log(t), self.zeige(t)))).start()
                    self.zeige("Fertig – %d Datei(en) im Archiv" % len(dateien) if dateien else "Fertig")
                    GLib.idle_add(self.zaehlen)
            except Exception as f:
                self.zeige("Speicherfehler: %s" % f)
            finally:
                self.arbeit.task_done()

    def seite_ablegen(self, bild, hinten):
        t0 = time.time()
        if self.e["leer_weg"] and leer(bild, self.e["leer_schwelle"]):
            log("leere Seite weggelassen (%s)" % ("hinten" if hinten else "vorne"))
            return
        if self.e["farbe"] and self.e["farbe_nur_wo_noetig"] and not farbe_noetig(bild):
            bild = bild.convert("L")
        pfad = os.path.join(ZWISCHEN, "%d.jpg" % (time.time() * 1000))
        bild.save(pfad, "JPEG", quality=80, dpi=(self.e["dpi"], self.e["dpi"]))
        if self.e["drehen"]:
            grad = drehung(pfad)
            if grad:
                bild = bild.rotate(-grad, expand=True)
                bild.save(pfad, "JPEG", quality=80, dpi=(self.e["dpi"], self.e["dpi"]))
        with self.sperre:
            if self.e["modus"] == "blatt" and not hinten and self.doc:
                self.abschliessen()
            self.doc.append(pfad)
            self.letzte_seite_zeit = time.time()
        GLib.idle_add(self.bild_zeigen, pfad)
        daumen = bild.copy()
        daumen.thumbnail((120, 170))
        self.daumen[pfad] = daumen
        GLib.idle_add(self.leiste_neu)
        log("Seite %s %dx%d aufbereitet in %.1f s" % ("hinten" if hinten else "vorne",
                                                      bild.width, bild.height, time.time() - t0))
        GLib.idle_add(self.zaehlen)

    def wo(self, pfad):
        """(Name der Gruppe, Nummer, Anzahl) für den Seitentitel."""
        if pfad in self.doc:
            return "offen", self.doc.index(pfad) + 1, len(self.doc)
        for z, seiten in self.dokus:
            if pfad in seiten:
                return os.path.basename(z), seiten.index(pfad) + 1, len(seiten)
        return None

    def bild_zeigen(self, pfad, neu_einpassen=True):
        self.bild.zeigen(pfad, neu_einpassen)
        self.klein.zeigen(pfad)
        w = self.wo(pfad)
        self.bild_titel.set_text("%s – Seite %d von %d" % w if w else "")
        return False

    def auswahl(self, w, schluessel):
        gew = w.get_selected_items()
        if gew and not self.leiste_sperre:
            self.leiste_sperre = True
            for iv, _ in self.gruppen.values():
                if iv is not w:
                    iv.unselect_all()
            self.leiste_sperre = False
            self.bild_zeigen(self.gruppen[schluessel][1][gew[0]][1])

    def taste(self, w, e):
        if isinstance(self.get_focus(), Gtk.Entry):
            return False
        if e.keyval in (Gdk.KEY_plus, Gdk.KEY_KP_Add):
            self.bild.zoomen(1.25)
        elif e.keyval in (Gdk.KEY_minus, Gdk.KEY_KP_Subtract):
            self.bild.zoomen(1 / 1.25)
        elif e.keyval in (Gdk.KEY_0, Gdk.KEY_KP_0):
            self.bild.ganz()
        else:
            return False
        return True

    # ----- Seitenleiste
    def leiste_umschalten(self, *_):
        auf = not self.leiste.get_reveal_child()
        self.leiste.set_reveal_child(auf)
        self.k_leiste.set_label("◀" if auf else "▶")
        self.merken("leiste_offen", auf)
        if auf:
            self.leiste_neu()

    def leiste_neu(self):
        """Verlauf links: offenes Dokument oben, darunter alle heutigen Dateien, neueste zuerst."""
        self.leiste_sperre = True
        for k in self.verlauf.get_children():
            k.destroy()
        self.gruppen = {}
        gruppen = [("offen", "Offen – noch nicht gespeichert", list(self.doc))] if self.doc else []
        gruppen += [(z, os.path.basename(z), list(seiten)) for z, seiten in reversed(self.dokus)]
        if not gruppen:
            self.verlauf.pack_start(Gtk.Label(label="Noch keine Seiten", xalign=0), False, False, 0)
        for schluessel, titel, liste in gruppen:
            kopf = Gtk.Label(xalign=0)
            kopf.set_markup("<b>%s</b>\n%d Seite%s" % (GLib.markup_escape_text(titel), len(liste),
                                                        "" if len(liste) == 1 else "n"))
            kopf.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            kopf.set_max_width_chars(24)
            kopf.set_tooltip_text(titel)
            liste_st = Gtk.ListStore(GdkPixbuf.Pixbuf, str, str)
            for i, p in enumerate(liste, 1):
                if p not in self.daumen and os.path.exists(p):
                    d = Image.open(p)
                    d.thumbnail((120, 170))
                    self.daumen[p] = d
                if p in self.daumen:
                    if p not in self.daumen_pb:
                        self.daumen_pb[p] = pixbuf(self.daumen[p])
                    liste_st.append([self.daumen_pb[p], p, "Seite %d" % i])
            iv = Gtk.IconView(model=liste_st, pixbuf_column=0, text_column=2,
                              columns=1, item_width=130)
            iv.set_reorderable(True)
            liste_st.connect("row-deleted", self.reihenfolge_geaendert, schluessel)
            iv.connect("button-press-event", self.rechtsklick, schluessel)
            iv.connect("selection-changed", self.auswahl, schluessel)
            for zeile in liste_st:
                if zeile[1] == self.bild.pfad:
                    iv.select_path(zeile.path)
            self.verlauf.pack_start(kopf, False, False, 0)
            self.verlauf.pack_start(iv, False, False, 0)
            self.verlauf.pack_start(Gtk.Separator(), False, False, 2)
            self.gruppen[schluessel] = (iv, liste_st)
        self.verlauf.show_all()
        self.leiste_sperre = False
        if self.bild.pfad and not self.wo(self.bild.pfad):
            neu = self.doc[-1] if self.doc else self.dokus[-1][1][-1] if self.dokus else None
            self.bild.zeigen(neu)
            self.klein.zeigen(neu)
        w = self.wo(self.bild.pfad)
        self.bild_titel.set_text("%s – Seite %d von %d" % w if w else "")
        return False

    def reihenfolge_geaendert(self, liste_st, pfad, schluessel):
        # nach dem Ziehen löscht die Liste die alte Zeile: dann neue Reihenfolge übernehmen
        if not self.leiste_sperre:
            GLib.idle_add(self.uebernehmen, schluessel)

    def uebernehmen(self, schluessel, geloescht=()):
        if schluessel not in self.gruppen:
            return False
        neu = [r[1] for r in self.gruppen[schluessel][1] if r[1] not in geloescht]
        with self.sperre:
            if schluessel == "offen":
                self.doc = neu + [p for p in self.doc if p not in neu and p not in geloescht]
                self.letzte_seite_zeit = time.time()   # nicht mitten im Sortieren speichern
            else:
                i = self.doku_nr(schluessel)
                if i is not None:
                    if neu:
                        self.dokus[i][1] = neu
                        self.arbeit.put(("pdf", neu, schluessel, dict(self.e)))
                    else:
                        del self.dokus[i]
                        self.arbeit.put(("weg", schluessel))
                    self.verlauf_sichern()
        self.leiste_neu()
        self.zaehlen()
        return False

    def rechtsklick(self, w, ereignis, schluessel):
        if ereignis.button != 3:
            return False
        pfad = w.get_path_at_pos(int(ereignis.x), int(ereignis.y))
        if pfad is None:
            return True
        w.select_path(pfad)
        seite = self.gruppen[schluessel][1][pfad][1]
        menue = Gtk.Menu()
        for text, tun in (("Seite löschen", lambda *_: self.uebernehmen(schluessel, {seite})),
                          ("Nach rechts drehen", lambda *_: self.drehen(seite, -90, schluessel)),
                          ("Nach links drehen", lambda *_: self.drehen(seite, 90, schluessel)),
                          ("Um 180° drehen", lambda *_: self.drehen(seite, 180, schluessel))):
            m = Gtk.MenuItem(label=text)
            m.connect("activate", tun)
            menue.append(m)
        menue.show_all()
        menue.popup_at_pointer(ereignis)
        return True

    def drehen(self, seite, grad, schluessel):
        bild = Image.open(seite)
        dpi = bild.info.get("dpi", (self.e["dpi"], self.e["dpi"]))
        bild.rotate(grad, expand=True).save(seite, "JPEG", quality=80, dpi=dpi)
        self.daumen.pop(seite, None)
        self.daumen_pb.pop(seite, None)
        self.uebernehmen(schluessel)
        if seite in (self.bild.pfad, self.klein.pfad):
            self.bild_zeigen(seite)

    def umbenennen(self, *_):
        """Enter in der Beschriftung: ohne offenes Dokument die letzte Datei umbenennen."""
        with self.sperre:
            if self.doc or not self.dokus or not sauber(self.beschriftung):
                return
            alt = self.dokus[-1][0]
            stamm = os.path.basename(alt)[:15]            # JJJJ-MM-TT-0001
            neu = os.path.join(ABLAGE, "%s-%s.pdf" % (stamm, sauber(self.beschriftung)))
            self.dokus[-1][0] = neu
            self.arbeit.put(("umbenennen", alt, neu, dict(self.e)))
            self.verlauf_sichern()
        self.k_name.set_text("")
        self.leiste_neu()

    def speichern(self):
        with self.sperre:
            self.abschliessen()
        return False

    def abschliessen(self):
        """Offenes Dokument zum Speichern geben. Nur mit gehaltener Sperre aufrufen."""
        if not self.doc:
            return
        seiten, self.doc = self.doc, []
        if self.anhaengen and self.dokus:
            ziel, alt = self.dokus[-1]
            seiten = alt + seiten
            self.dokus[-1][1] = seiten
            self.anhaengen = False
            GLib.idle_add(self.k_anh.set_active, False)
        else:
            belegt = [a[2] for a in list(self.arbeit.queue) if a[0] == "pdf"]
            ziel = naechster_name(self.beschriftung, belegt)
            self.beschriftung = ""
            GLib.idle_add(self.k_name.set_text, "")
            self.dokus.append([ziel, seiten])
        self.verlauf_sichern()
        self.arbeit.put(("pdf", seiten, ziel, dict(self.e)))
        GLib.idle_add(self.zaehlen)
        GLib.idle_add(self.leiste_neu)

    def pdf_schreiben(self, seiten, ziel, e):
        self.zeige("Speichere %s (%d S.) …" % (os.path.basename(ziel), len(seiten)))
        t0 = time.time()
        pdf_bauen(seiten, ziel, e)
        if ARCHIV:
            with self.sperre:
                self.archiv_offen[ziel] = time.time()
                self.verlauf_sichern()
            GLib.idle_add(self.zaehlen)
        log("PDF %s, %d S., %.1f s" % (os.path.basename(ziel), len(seiten), time.time() - t0))
        self.zeige("Gespeichert: %s, %d Seiten" % (os.path.basename(ziel), len(seiten)))
        subprocess.Popen(["canberra-gtk-play", "-i", "complete"], stderr=subprocess.DEVNULL)
        # Zwischenbilder: nur die Seiten im Verlauf und im offenen Dokument behalten
        behalten = set(self.doc).union(*[s for _, s in self.dokus])
        for f in os.listdir(ZWISCHEN):
            p = os.path.join(ZWISCHEN, f)
            if p not in behalten and f.endswith(".jpg") and time.time() - os.path.getmtime(p) > 5:
                os.remove(p)

    def beenden(self, *_):
        self.lauf = False
        self.speichern()
        self.arbeit.join()          # nichts Gescanntes verlieren
        with self.sperre:                # ins Archiv nur mit „Fertig“, sonst beim nächsten Mal
            self.verlauf_sichern()
        Gtk.main_quit()
        if getattr(self, "neustart", False):
            os.execv(sys.executable, [sys.executable, os.path.abspath(__file__)])


def scanner_da():
    for d in glob.glob("/sys/bus/usb/devices/*/idVendor"):
        try:
            if (open(d).read().strip(), open(d[:-8] + "idProduct").read().strip()) == CANON:
                return True
        except OSError:
            pass
    return False


def fenster_offen():
    try:
        with open(SPERRDATEI, "a") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(f, fcntl.LOCK_UN)
        return False
    except OSError:
        return True


def wache():
    """Läuft ab Anmeldung: Scanner angesteckt/eingeschaltet -> Fenster öffnen.
    Wer das Fenster schließt, bekommt es erst beim nächsten Einschalten wieder."""
    vorher = False
    while True:
        da = scanner_da()
        if da and not vorher and not fenster_offen():
            subprocess.Popen([sys.executable, os.path.abspath(__file__)],
                             stdout=open(os.path.join(ZWISCHEN, "blattscan.log"), "a"),
                             stderr=subprocess.STDOUT, start_new_session=True)
        vorher = da
        time.sleep(2)


if __name__ == "__main__":
    os.makedirs(ZWISCHEN, exist_ok=True)
    if "--wache" in sys.argv:
        wache()
    sperre = open(SPERRDATEI, "a")
    try:
        fcntl.flock(sperre, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        sys.exit("Blattscan läuft schon")
    Fenster().show_all()
    Gtk.main()
