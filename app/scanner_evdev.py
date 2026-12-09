"""Read USB barcode scanners directly from the kernel (SCANNER_MODE=evdev).

Works no matter which window has focus and which keyboard layout the
display (cage/desktop) uses. All keyboard-like input devices are watched;
new or re-plugged scanners are picked up automatically.

Human typing on a real keyboard is ignored: scanners type a whole code in a
few milliseconds, people need much longer (SCANNER_MAX_GAP_MS).

Needs the package python3-evdev and membership in the group "input".
"""
import collections
import logging
import os
import select
import threading
import time

log = logging.getLogger("scanner")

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
_ALTGR_DE = {"KEY_Q": "@", "KEY_7": "{", "KEY_8": "[", "KEY_9": "]", "KEY_0": "}",
             "KEY_MINUS": "\\", "KEY_RIGHTBRACE": "~", "KEY_102ND": "|", "KEY_E": "€"}
_KEYPAD = {f"KEY_KP{i}": str(i) for i in range(10)}
_KEYPAD.update({"KEY_KPMINUS": "-", "KEY_KPPLUS": "+", "KEY_KPDOT": ".",
                "KEY_KPSLASH": "/", "KEY_KPASTERISK": "*"})
_END = ("KEY_ENTER", "KEY_KPENTER", "KEY_TAB")


def keymap(layout):
    m = {"KEY_SPACE": (" ", " ")}
    for c in "abcdefghijklmnopqrstuvwxyz":
        m[f"KEY_{c.upper()}"] = (c, c.upper())
    m.update(_LAYOUTS.get(layout, _LAYOUTS["de"]))
    return m


class KeyDecoder:
    """Turns key events of one device into finished codes. Pure logic, testable."""

    def __init__(self, get_layout, max_gap_ms=60):
        self.get_layout = get_layout
        self.max_gap_ms = max_gap_ms
        self.reset()

    def reset(self):
        self.buf, self.times = [], []
        self.shift = self.altgr = False

    def feed(self, key, value, ts):
        """key: evdev key name, value: 1 down / 0 up / 2 repeat, ts: seconds.
        Returns (code, avg_gap_ms) when a code is complete, else None."""
        if key in ("KEY_LEFTSHIFT", "KEY_RIGHTSHIFT"):
            self.shift = value != 0
            return None
        if key == "KEY_RIGHTALT":
            self.altgr = value != 0
            return None
        if value != 1:
            return None
        if key in _END:
            code, times = "".join(self.buf), self.times
            self.buf, self.times = [], []
            if not code:
                return None
            gaps = [b - a for a, b in zip(times, times[1:])]
            avg = (sum(gaps) / len(gaps) * 1000) if gaps else 0.0
            return code, avg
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
            if self.times and ts - self.times[-1] > 2.0:  # stale half code -> start over
                self.buf, self.times = [], []
            self.buf.append(ch)
            self.times.append(ts)
        return None

    def is_scanner_speed(self, avg_gap_ms, length):
        if not self.max_gap_ms:
            return True
        return length >= 2 and avg_gap_ms <= self.max_gap_ms


class ScannerReader:
    def __init__(self, on_scan, get_layout, is_active, device_path="", max_gap_ms=60):
        self.on_scan = on_scan
        self.get_layout = get_layout
        self.is_active = is_active          # only forward codes while SCANNER_MODE=evdev
        self.device_path = device_path
        self.max_gap_ms = max_gap_ms
        self.devices = {}                   # fd -> (InputDevice, KeyDecoder)
        self.recent = collections.deque(maxlen=8)
        self.error = None

    def status(self):
        return {
            "devices": sorted({d.name for d, _ in self.devices.values()}),
            "recent": list(self.recent),
            "error": self.error,
        }

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def _scan_devices(self, evdev, ecodes):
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
                self.devices[dev.fd] = (dev, KeyDecoder(self.get_layout, self.max_gap_ms))
                log.info("Eingabegerät überwacht: %s (%s)", dev.name, path)
            except OSError as e:
                if self.device_path:
                    self.error = f"{path}: {e}"

    def _run(self):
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
            try:
                ready, _, _ = select.select(list(self.devices), [], [], 3)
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
                except OSError:  # unplugged
                    log.warning("Eingabegerät getrennt: %s", dev.name)
                    del self.devices[fd]
                    try:
                        dev.close()
                    except OSError:
                        pass

    def _handle(self, devname, dec, code, avg_gap):
        fast = dec.is_scanner_speed(avg_gap, len(code))
        active = self.is_active()
        entry = {"time": time.strftime("%H:%M:%S"), "code": code, "device": devname,
                 "gap_ms": round(avg_gap, 1),
                 "used": bool(fast and active),
                 "note": "" if fast else "zu langsam getippt – keine Scanner-Eingabe"}
        if not active:
            entry["note"] = "Scanner-Modus „Browser“ aktiv – hier nur angezeigt"
        self.recent.appendleft(entry)
        if fast and active:
            log.info("Scan %r von %s (%.1f ms/Zeichen)", code, devname, avg_gap)
            self.on_scan(code)
        else:
            log.info("Eingabe %r von %s ignoriert (%s)", code, devname, entry["note"])
