"""Optional: read the USB barcode scanner directly (SCANNER_MODE=evdev).

The scanner is grabbed exclusively, so its keystrokes never reach the desktop
and scans work even when the browser window has no focus.
Needs the package python3-evdev and membership in the group "input".
"""
import logging
import threading
import time

log = logging.getLogger("scanner")

# key name -> (normal, shift) for the layout the SCANNER is set to
_COMMON = {
    "KEY_SPACE": (" ", " "), "KEY_DOT": (".", ":"), "KEY_COMMA": (",", ";"),
}
_LAYOUTS = {
    "de": {"KEY_1": ("1", "!"), "KEY_2": ("2", '"'), "KEY_3": ("3", "§"), "KEY_4": ("4", "$"),
           "KEY_5": ("5", "%"), "KEY_6": ("6", "&"), "KEY_7": ("7", "/"), "KEY_8": ("8", "("),
           "KEY_9": ("9", ")"), "KEY_0": ("0", "="), "KEY_MINUS": ("ß", "?"),
           "KEY_SLASH": ("-", "_"), "KEY_RIGHTBRACE": ("+", "*"), "KEY_BACKSLASH": ("#", "'"),
           "KEY_Y": ("z", "Z"), "KEY_Z": ("y", "Y"), "KEY_DOT": (".", ":"),
           "KEY_COMMA": (",", ";")},
    "us": {"KEY_1": ("1", "!"), "KEY_2": ("2", "@"), "KEY_3": ("3", "#"), "KEY_4": ("4", "$"),
           "KEY_5": ("5", "%"), "KEY_6": ("6", "^"), "KEY_7": ("7", "&"), "KEY_8": ("8", "*"),
           "KEY_9": ("9", "("), "KEY_0": ("0", ")"), "KEY_MINUS": ("-", "_"),
           "KEY_EQUAL": ("=", "+"), "KEY_SLASH": ("/", "?"), "KEY_DOT": (".", ">"),
           "KEY_COMMA": (",", "<")},
}
_KP = {f"KEY_KP{i}": (str(i), str(i)) for i in range(10)}
_KP.update({"KEY_KPMINUS": ("-", "-"), "KEY_KPPLUS": ("+", "+"), "KEY_KPDOT": (".", ".")})


def _keymap(layout):
    m = dict(_COMMON)
    m.update(_KP)
    for c in "abcdefghijklmnopqrstuvwxyz":
        m[f"KEY_{c.upper()}"] = (c, c.upper())
    m.update(_LAYOUTS.get(layout, _LAYOUTS["de"]))
    return m


def _find_device(evdev, wanted):
    if wanted:
        return evdev.InputDevice(wanted)
    for path in evdev.list_devices():
        dev = evdev.InputDevice(path)
        if any(w in dev.name.lower() for w in ("barcode", "scanner", "symbol", "honeywell",
                                                "datalogic", "zebra", "newland")):
            return dev
    return None


def _run(on_scan, wanted, layout):
    import evdev
    from evdev import ecodes
    keymap = _keymap(layout)
    while True:
        try:
            dev = _find_device(evdev, wanted)
            if not dev:
                time.sleep(5)
                continue
            log.info("Scanner: %s (%s)", dev.name, dev.path)
            dev.grab()
            buf, shift, altgr = [], False, False
            for ev in dev.read_loop():
                if ev.type != ecodes.EV_KEY:
                    continue
                name = ecodes.KEY.get(ev.code)
                if isinstance(name, list):
                    name = name[0]
                if name in ("KEY_LEFTSHIFT", "KEY_RIGHTSHIFT"):
                    shift = ev.value != 0
                    continue
                if name == "KEY_RIGHTALT":
                    altgr = ev.value != 0
                    continue
                if ev.value != 1:  # key down only
                    continue
                if name in ("KEY_ENTER", "KEY_KPENTER", "KEY_TAB"):
                    if buf:
                        on_scan("".join(buf))
                    buf = []
                elif altgr and layout == "de" and name == "KEY_Q":
                    buf.append("@")
                elif name in keymap:
                    buf.append(keymap[name][1 if shift else 0])
        except OSError as e:  # unplugged
            log.warning("Scanner getrennt (%s), suche erneut ...", e)
            time.sleep(3)


def start_reader(on_scan, device_path="", layout="de"):
    threading.Thread(target=_run, args=(on_scan, device_path, layout), daemon=True).start()
