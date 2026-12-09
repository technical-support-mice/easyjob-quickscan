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


def _char_table(layout):
    """char -> (key, modifier) for one layout; modifier: '', 'shift', 'altgr'."""
    t = {}
    for key, (lo, up) in keymap(layout).items():
        t.setdefault(lo, (key, ""))
        t.setdefault(up, (key, "shift"))
    if layout == "de":
        for key, ch in _ALTGR_DE.items():
            t.setdefault(ch, (key, "altgr"))
    return t


def translate(code, src, dst):
    """Re-interpret a code that was decoded with layout `src` as if the keys
    had been decoded with `dst`. Example: translate('"si1', 'de', 'us') -> '@si1'
    (scanner set to US, Pi decoding German)."""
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
    """Turns key events of one device into finished codes. Pure logic, testable."""

    def __init__(self, get_layout, max_gap_ms=60, end_timeout_ms=150):
        self.get_layout = get_layout
        self.max_gap_ms = max_gap_ms
        # many scanners (e.g. Symbol/Zebra) send no Enter by default:
        # a code is then finished after this pause (0 = only Enter/Tab)
        self.end_timeout_ms = end_timeout_ms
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
            if self.times and ts - self.times[-1] > 2.0:  # stale half code -> start over
                self.buf, self.times = [], []
            self.buf.append(ch)
            self.times.append(ts)
        return None

    def _finish(self):
        code, times = "".join(self.buf), self.times
        self.buf, self.times = [], []
        if not code:
            return None
        gaps = [b - a for a, b in zip(times, times[1:])]
        avg = (sum(gaps) / len(gaps) * 1000) if gaps else 0.0
        return code, avg

    def deadline(self):
        """Time at which a code without Enter is considered complete, or None."""
        if not self.buf or not self.end_timeout_ms:
            return None
        return self.times[-1] + self.end_timeout_ms / 1000

    def flush_if_idle(self, now):
        """Finish a code without Enter once the scanner has paused."""
        d = self.deadline()
        if d is not None and now >= d:
            return self._finish()
        return None

    def is_scanner_speed(self, avg_gap_ms, length):
        if not self.max_gap_ms:
            return True
        return length >= 2 and avg_gap_ms <= self.max_gap_ms


class ScannerReader:
    def __init__(self, on_scan, get_layout, is_active, device_path="", max_gap_ms=60,
                 end_timeout_ms=150):
        self.on_scan = on_scan
        self.get_layout = get_layout
        self.is_active = is_active          # only forward codes while SCANNER_MODE=evdev
        self.device_path = device_path
        self.max_gap_ms = max_gap_ms
        self.end_timeout_ms = end_timeout_ms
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
                self.devices[dev.fd] = (dev, KeyDecoder(self.get_layout, self.max_gap_ms,
                                                        self.end_timeout_ms))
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
            # wake up early if a code without Enter is waiting to be finished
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
                except OSError:  # unplugged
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
            self.on_scan(code)
        else:
            log.info("Eingabe %r von %s ignoriert (%s)", code, devname, entry["note"])
