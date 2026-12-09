#!/usr/bin/env python3
"""Create an invisible Xcursor theme (1x1 transparent pixel) for the kiosk.
Usage: make_hidden_cursor.py <icons-dir>   -> <icons-dir>/default/cursors/*
The kiosk service sets XCURSOR_PATH to <icons-dir>, so cage and Chromium show no mouse pointer."""
import os
import struct
import sys

NAMES = ["default", "left_ptr", "arrow", "top_left_arrow", "pointer", "hand1", "hand2",
         "text", "xterm", "ibeam", "wait", "watch", "progress", "left_ptr_watch",
         "crosshair", "move", "grab", "grabbing", "not-allowed", "help"]


def xcursor_file(size=24):
    img_type = 0xFFFD0002
    w = h = 1
    header = struct.pack("<4sIII", b"Xcur", 16, 0x10000, 1)
    toc = struct.pack("<III", img_type, size, 16 + 12)
    chunk = struct.pack("<IIIIIIIII", 36, img_type, size, 1, w, h, 0, 0, 0)
    pixels = struct.pack("<I", 0x00000000)  # fully transparent ARGB
    return header + toc + chunk + pixels


def main(base):
    d = os.path.join(base, "default", "cursors")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(base, "default", "index.theme"), "w") as f:
        f.write("[Icon Theme]\nName=default\nComment=Quickscan: unsichtbarer Mauszeiger\n")
    data = xcursor_file()
    for n in NAMES:
        with open(os.path.join(d, n), "wb") as f:
            f.write(data)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "/opt/quickscan/kiosk/icons")
