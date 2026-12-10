"""USB-Barcodescanner direkt vom Linux-Kernel lesen (SCANNER_MODE=evdev).

Warum: Im Vollbild-Kiosk (cage) kamen die Tastatureingaben des Scanners nicht
zuverlässig bei der Webseite an. Der Dienst liest den Scanner deshalb selbst –
unabhängig davon, welches Fenster aktiv ist und welches Tastaturlayout die
Anzeige benutzt.

So funktioniert es:
  * Alle tastaturähnlichen Eingabegeräte (/dev/input/event*) werden überwacht;
    neu eingesteckte Scanner werden automatisch erkannt (alle 3 s).
  * Kein exklusiver Zugriff (kein "grab"): eine echte Tastatur bleibt nutzbar.
  * Ein Code ist fertig bei Enter/Tab – oder nach einer kurzen Pause
    (SCANNER_END_TIMEOUT_MS), denn viele Scanner (z. B. Symbol/Zebra ab Werk)
    senden kein Enter.
  * Handeingaben werden ignoriert: Scanner tippen einen Code in wenigen
    Millisekunden, Menschen brauchen viel länger (SCANNER_MAX_GAP_MS).
  * Tastencodes werden mit dem eingestellten Layout (de/us) in Zeichen
    übersetzt – das Layout muss zu dem passen, auf das der Scanner
    programmiert ist (sonst wird z. B. aus "@si1" ein '"si1').

Voraussetzung: Paket python3-evdev, Dienst-Benutzer in der Gruppe "input".
Testwerkzeug: tools/scantest.py zeigt die rohen Tasten.
"""
import collections
import logging
import os
import select
import threading
import time

log = logging.getLogger("scanner")

# Taste -> (normal, mit Shift) je Layout. Buchstaben a–z kommen in keymap() dazu.
_LAYOUTS = {
    "de": {"KEY_1": ("1", "!"), "KEY_2": ("2", '"'), "KEY_3": ("3", "§"), "KEY_4": ("4", "$"),
           "KEY_5": ("5", "%"), "KEY_6": ("6", "&"), "KEY_7": ("7", "/"), "KEY_8": ("8", "("),
           "KEY_9": ("9", ")"), "KEY_0": ("0", "="), "KEY_MINUS": ("ß", "?"),
           "KEY_SLASH": ("-", "_"), "KEY_RIGHTBRACE": ("+", "*"), "KEY_BACKSLASH": ("#", "'"),
           "KEY_Y": ("z", "Z"), "KEY_Z": ("y", "Y"), "KEY_DOT": (".", ":"),
           "KEY_COMMA": (",", ";"), "KEY_102ND": ("<", ">")},
    "us": {"KEY_1": ("1", "!"), "KEY_2": ("2", "@"), "KEY_3": ("3", "#"), "KEY_4": ("4", "$"),
           "KEY_5": ("5", "%"), "KEY_6": ("6", "^"), "KEY_7": ("7", "&"), "KEY_8": ("8", "*"),
           "KEY_9": ("9", "("), "KEY_0": ("0", ")"), "KEY_MINUS": ("-", "_"),
           "KEY_EQUAL": ("=", "+"), "KEY_SLASH": ("/", "?"), "KEY_DOT": (".", ">"),
           "KEY_COMMA": (",", "<"), "KEY_SEMICOLON": (";", ":"), "KEY_APOSTROPHE": ("'", '"'),
           "KEY_LEFTBRACE": ("[", "{"), "KEY_RIGHTBRACE": ("]", "}"), "KEY_BACKSLASH": ("\\", "|")},
}
# Deutsches Layout mit AltGr (rechte Alt-Taste), z. B. AltGr+Q = @
_ALTGR_DE = {"KEY_Q": "@", "KEY_7": "{", "KEY_8": "[", "KEY_9": "]", "KEY_0": "}",
             "KEY_MINUS": "\\", "KEY_RIGHTBRACE": "~", "KEY_102ND": "|", "KEY_E": "€"}
# Ziffernblock (manche Scanner senden Ziffern darüber)
_KEYPAD = {f"KEY_KP{i}": str(i) for i in range(10)}
_KEYPAD.update({"KEY_KPMINUS": "-", "KEY_KPPLUS": "+", "KEY_KPDOT": ".",
                "KEY_KPSLASH": "/", "KEY_KPASTERISK": "*"})
_END = ("KEY_ENTER", "KEY_KPENTER", "KEY_TAB")   # Tasten, die einen Code abschließen


def keymap(layout):
    """Vollständige Tabelle Taste -> (normal, Shift) für 'de' oder 'us'."""
    m = {"KEY_SPACE": (" ", " ")}
    for c in "abcdefghijklmnopqrstuvwxyz":
        m[f"KEY_{c.upper()}"] = (c, c.upper())
    m.update(_LAYOUTS.get(layout, _LAYOUTS["de"]))
    return m


def _char_table(layout):
    """Umkehrtabelle Zeichen -> (Taste, Modifikator) mit Modifikator '', 'shift' oder 'altgr'."""
    t = {}
    for key, (lo, up) in keymap(layout).items():
        t.setdefault(lo, (key, ""))
        t.setdefault(up, (key, "shift"))
    if layout == "de":
        for key, ch in _ALTGR_DE.items():
            t.setdefault(ch, (key, "altgr"))
    return t


def translate(code, src, dst):
    """Einen mit Layout ``src`` gelesenen Code so umdeuten, als wären dieselben
    Tasten mit Layout ``dst`` gelesen worden.

    Beispiel: translate('"si1', 'de', 'us') -> '@si1'
    (Scanner steht auf US, der Pi hat Deutsch angenommen). Wird von
    Quickscan._try_other_layout() für die automatische Korrektur benutzt.
    """
    if src == dst:
        return code
    table, target = _char_table(src), keymap(dst)
    out = []
    for ch in code:
        if ch.isdigit():
            out.append(ch)
            continue
        key, mod = table.get(ch, (None, ""))
        if key is None or mod == "altgr" or key not in target:
            out.append(ch)
            continue
        out.append(target[key][1 if mod == "shift" else 0])
    return "".join(out)


class KeyDecoder:
    """Macht aus den Tastenereignissen EINES Geräts fertige Codes.
    Reine Logik ohne Hardware – getestet in tests/test_scanner_decoder.py."""

    def __init__(self, get_layout, max_gap_ms=60, end_timeout_ms=150):
        self.get_layout = get_layout       # Funktion -> 'de'/'us' (live umschaltbar)
        self.max_gap_ms = max_gap_ms       # langsamer = Handeingabe (0 = alles annehmen)
        # Viele Scanner (z. B. Symbol/Zebra) senden ab Werk kein Enter:
        # dann gilt der Code nach dieser Pause als fertig (0 = nur Enter/Tab)
        self.end_timeout_ms = end_timeout_ms
        self.reset()

    def reset(self):
        self.buf, self.times = [], []
        self.shift = self.altgr = False

    def feed(self, key, value, ts):
        """Ein Tastenereignis verarbeiten.
        key: evdev-Name (z. B. 'KEY_A'), value: 1 gedrückt / 0 losgelassen / 2 Wiederholung,
        ts: Zeitstempel in Sekunden. Rückgabe (code, ms_pro_zeichen) bei Enter/Tab, sonst None."""
        if key in ("KEY_LEFTSHIFT", "KEY_RIGHTSHIFT"):
            self.shift = value != 0
            return None
        if key == "KEY_RIGHTALT":
            self.altgr = value != 0
            return None
        if value != 1:
            return None
        if key in _END:
            return self._finish()
        layout = self.get_layout()
        ch = None
        if self.altgr and layout == "de":
            ch = _ALTGR_DE.get(key)
        elif key in _KEYPAD:
            ch = _KEYPAD[key]
        else:
            pair = keymap(layout).get(key)
            if pair:
                ch = pair[1 if self.shift else 0]
        if ch is not None:
            if self.times and ts - self.times[-1] > 2.0:  # alter halber Code -> neu beginnen
                self.buf, self.times = [], []
            self.buf.append(ch)
            self.times.append(ts)
        return None

    def _finish(self):
        """Puffer als fertigen Code zurückgeben (mit mittlerem Tastenabstand in ms)."""
        code, times = "".join(self.buf), self.times
        self.buf, self.times = [], []
        if not code:
            return None
        gaps = [b - a for a, b in zip(times, times[1:])]
        avg = (sum(gaps) / len(gaps) * 1000) if gaps else 0.0
        return code, avg

    def deadline(self):
        """Zeitpunkt, ab dem ein Code ohne Enter als fertig gilt (oder None)."""
        if not self.buf or not self.end_timeout_ms:
            return None
        return self.times[-1] + self.end_timeout_ms / 1000

    def flush_if_idle(self, now):
        """Code ohne Enter abschließen, sobald der Scanner eine Pause macht."""
        d = self.deadline()
        if d is not None and now >= d:
            return self._finish()
        return None

    def is_scanner_speed(self, avg_gap_ms, length):
        """Kam der Code schnell genug für einen Scanner (und ist ≥ 2 Zeichen lang)?"""
        if not self.max_gap_ms:
            return True
        return length >= 2 and avg_gap_ms <= self.max_gap_ms


class ScannerReader:
    """Hintergrund-Thread, der alle Eingabegeräte liest und fertige Codes an
    ``on_scan`` (= Quickscan.scan) weitergibt – aber nur, solange ``is_active()``
    True ist (Modus evdev). Im Browser-Modus werden Codes nur für den
    Admin-Bereich protokolliert (``recent``)."""

    def __init__(self, on_scan, get_layout, is_active, device_path="", max_gap_ms=60,
                 end_timeout_ms=150):
        self.on_scan = on_scan
        self.get_layout = get_layout
        self.is_active = is_active          # nur im Modus evdev weitergeben
        self.device_path = device_path      # fest vorgegebenes Gerät (SCANNER_DEVICE) oder ""
        self.max_gap_ms = max_gap_ms
        self.end_timeout_ms = end_timeout_ms
        self.devices = {}                   # fd -> (InputDevice, KeyDecoder)
        self.recent = collections.deque(maxlen=8)   # letzte Eingaben für den Admin-Bereich
        self.error = None

    def status(self):
        """Erkannte Geräte, letzte Eingaben und ggf. Fehlermeldung (für /api/admin/scanner)."""
        return {
            "devices": sorted({d.name for d, _ in self.devices.values()}),
            "recent": list(self.recent),
            "error": self.error,
        }

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def _scan_devices(self, evdev, ecodes):
        """Neue Eingabegeräte aufnehmen. Als Tastatur gilt, was Enter, 1 und 0 kennt
        (Mäuse u. Ä. werden so ausgeschlossen)."""
        known = {d.path for d, _ in self.devices.values()}
        paths = [self.device_path] if self.device_path else evdev.list_devices()
        for path in paths:
            if path in known:
                continue
            try:
                dev = evdev.InputDevice(path)
                keys = dev.capabilities().get(ecodes.EV_KEY, [])
                if not (ecodes.KEY_ENTER in keys and ecodes.KEY_1 in keys and ecodes.KEY_0 in keys):
                    dev.close()
                    continue
                self.devices[dev.fd] = (dev, KeyDecoder(self.get_layout, self.max_gap_ms,
                                                        self.end_timeout_ms))
                log.info("Eingabegerät überwacht: %s (%s)", dev.name, path)
            except OSError as e:
                if self.device_path:
                    self.error = f"{path}: {e}"

    def _run(self):
        """Hauptschleife: Geräte suchen, auf Ereignisse warten (select), dekodieren."""
        try:
            import evdev
            from evdev import ecodes
        except ImportError:
            self.error = "python3-evdev ist nicht installiert (sudo apt install python3-evdev)"
            log.error(self.error)
            return
        if not os.access("/dev/input", os.R_OK):
            self.error = "kein Zugriff auf /dev/input (Dienst-Benutzer nicht in Gruppe input?)"
        last_rescan = 0.0
        while True:
            if time.monotonic() - last_rescan > 3:
                self._scan_devices(evdev, ecodes)
                last_rescan = time.monotonic()
                if self.devices:
                    self.error = None
                elif not self.error:
                    self.error = "kein Scanner/Tastatur gefunden"
            if not self.devices:
                time.sleep(3)
                continue
            # früher aufwachen, wenn ein Code ohne Enter auf seinen Abschluss wartet
            deadlines = [d for d in (dec.deadline() for _, dec in self.devices.values()) if d]
            timeout = max(0.01, min(deadlines) - time.time()) if deadlines else 3
            try:
                ready, _, _ = select.select(list(self.devices), [], [], min(timeout, 3))
            except (OSError, ValueError):
                ready = []
            for fd in ready:
                dev, dec = self.devices[fd]
                try:
                    for ev in dev.read():
                        if ev.type != ecodes.EV_KEY:
                            continue
                        name = ecodes.KEY.get(ev.code)
                        if isinstance(name, (list, tuple)):
                            name = name[0]
                        res = dec.feed(name, ev.value, ev.timestamp())
                        if res:
                            self._handle(dev.name, dec, *res)
                except OSError:  # Gerät abgezogen
                    log.warning("Eingabegerät getrennt: %s", dev.name)
                    del self.devices[fd]
                    try:
                        dev.close()
                    except OSError:
                        pass
            now = time.time()
            for dev, dec in list(self.devices.values()):
                res = dec.flush_if_idle(now)
                if res:
                    self._handle(dev.name, dec, *res, no_enter=True)

    def _handle(self, devname, dec, code, avg_gap, no_enter=False):
        """Fertigen Code prüfen (Geschwindigkeit, Modus), protokollieren, weitergeben."""
        fast = dec.is_scanner_speed(avg_gap, len(code))
        active = self.is_active()
        entry = {"time": time.strftime("%H:%M:%S"), "code": code, "device": devname,
                 "gap_ms": round(avg_gap, 1),
                 "used": bool(fast and active),
                 "note": "" if fast else "zu langsam getippt – keine Scanner-Eingabe"}
        if not active:
            entry["note"] = "Scanner-Modus „Browser“ aktiv – hier nur angezeigt"
        if no_enter:
            entry["note"] = (entry["note"] + " " if entry["note"] else "") + "(ohne Enter, nach Pause abgeschlossen)"
        self.recent.appendleft(entry)
        if fast and active:
            log.info("Scan %r von %s (%.1f ms/Zeichen%s)", code, devname, avg_gap,
                     ", ohne Enter" if no_enter else "")
            res = self.on_scan(code)
            # Ergebnis für die Spalte „Ergebnis“ im Admin-Bereich merken
            # (added, removed, login, logout, rejected, ignored, cleared …)
            if isinstance(res, dict):
                entry["result"] = res.get("result", "")
                entry["user"] = res.get("user") or ""
        else:
            log.info("Eingabe %r von %s ignoriert (%s)", code, devname, entry["note"])
