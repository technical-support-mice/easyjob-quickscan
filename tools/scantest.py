#!/usr/bin/env python3
"""Scanner-Test: zeigt 15 Sekunden lang jede Taste, die Scanner/Tastaturen senden.
Aufruf: sudo python3 /opt/quickscan/tools/scantest.py   (dann einen Barcode scannen)"""
import select
import sys
import time

try:
    import evdev
    from evdev import ecodes
except ImportError:
    sys.exit("python3-evdev fehlt: sudo apt install python3-evdev")

devs = []
for p in evdev.list_devices():
    d = evdev.InputDevice(p)
    if ecodes.KEY_ENTER in d.capabilities().get(ecodes.EV_KEY, []):
        devs.append(d)
        print(f"überwache {d.path}: {d.name}")
if not devs:
    sys.exit("Kein Scanner/keine Tastatur gefunden.")
print("\nJetzt einen Barcode scannen (15 Sekunden) ...\n")
end, last = time.time() + 15, None
fds = {d.fd: d for d in devs}
while time.time() < end:
    r, _, _ = select.select(list(fds), [], [], 0.5)
    for fd in r:
        for ev in fds[fd].read():
            if ev.type == ecodes.EV_KEY and ev.value == 1:
                name = ecodes.KEY.get(ev.code, ev.code)
                name = name[0] if isinstance(name, (list, tuple)) else name
                gap = "" if last is None else f"+{(ev.timestamp() - last) * 1000:.0f} ms"
                last = ev.timestamp()
                print(f"{fds[fd].name[:30]:30}  {name:16} {gap}")
print("\nFertig. Endet die Folge mit KEY_ENTER, sendet der Scanner Enter; sonst nicht (wird seit dieser Version trotzdem erkannt).")
