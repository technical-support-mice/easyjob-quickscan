"""Unit-Tests für den Tasten-Decoder des direkten Scanner-Lesens (ohne Hardware).

Simuliert Tastendrücke mit Zeitstempeln und prüft, welcher Barcode dabei
herauskommt: Layouts de/us, AltGr, Ziffernblock, Handeingabe-Filter,
Scanner ohne Enter (Pause), Layout-Wechsel im Betrieb.
Aufruf: python3 -m unittest discover -s tests
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))
from scanner_evdev import KeyDecoder  # noqa: E402


def type_keys(dec, keys, gap=0.005, t0=100.0):
    """Tasten nacheinander "drücken". keys: Liste von evdev-Tastennamen (z. B. KEY_4),
    '+X' = mit Umschalt, '^X' = mit AltGr; gap = Abstand in Sekunden."""
    t, out = t0, None
    for k in keys:
        mod = None
        if k[0] in "+^":
            mod = "KEY_LEFTSHIFT" if k[0] == "+" else "KEY_RIGHTALT"
            k = k[1:]
            dec.feed(mod, 1, t)
        r = dec.feed(k, 1, t)
        dec.feed(k, 0, t)
        if mod:
            dec.feed(mod, 0, t)
        out = r or out
        t += gap
    return out


class DecoderTest(unittest.TestCase):
    """Tests für scanner_evdev.KeyDecoder."""

    def test_digits_enter(self):
        """Ziffern + Enter ergeben den Code; Tempo gilt als Scanner."""
        dec = KeyDecoder(lambda: "de")
        code, gap = type_keys(dec, ["KEY_4", "KEY_0", "KEY_0", "KEY_1", "KEY_ENTER"])
        self.assertEqual(code, "4001")
        self.assertTrue(dec.is_scanner_speed(gap, len(code)))

    def test_at_sign_de_and_us(self):
        """@ je nach Layout: de = AltGr+Q, us = Umschalt+2."""
        de = KeyDecoder(lambda: "de")
        self.assertEqual(type_keys(de, ["^KEY_Q", "KEY_S", "KEY_I", "KEY_1", "KEY_ENTER"])[0], "@si1")
        us = KeyDecoder(lambda: "us")
        self.assertEqual(type_keys(us, ["+KEY_2", "KEY_S", "KEY_I", "KEY_1", "KEY_ENTER"])[0], "@si1")
        # Scanner auf US, Pi auf de -> ergibt '"si1' (Hinweis im Admin-Bereich)
        self.assertEqual(type_keys(de, ["+KEY_2", "KEY_S", "KEY_I", "KEY_1", "KEY_ENTER"])[0], '"si1')

    def test_yz_swap_and_keypad(self):
        """y/z-Tausch bei de und Ziffernblock-Tasten."""
        de = KeyDecoder(lambda: "de")
        self.assertEqual(type_keys(de, ["KEY_Y", "KEY_Z", "KEY_KP7", "KEY_KPENTER"])[0], "zy7")

    def test_human_typing_rejected(self):
        """Langsames Tippen (Mensch an der Tastatur) wird nicht als Scan gewertet."""
        dec = KeyDecoder(lambda: "de", max_gap_ms=60)
        code, gap = type_keys(dec, ["KEY_L", "KEY_S", "KEY_ENTER"], gap=0.15)
        self.assertEqual(code, "ls")
        self.assertFalse(dec.is_scanner_speed(gap, len(code)))

    def test_layout_switch_live(self):
        """Layout-Wechsel im Admin wirkt sofort ohne Neustart."""
        layout = ["de"]
        dec = KeyDecoder(lambda: layout[0])
        self.assertEqual(type_keys(dec, ["KEY_Z", "KEY_ENTER"])[0], "y")
        layout[0] = "us"
        self.assertEqual(type_keys(dec, ["KEY_Z", "KEY_ENTER"])[0], "z")

    def test_no_enter_finished_after_pause(self):
        """Scanner ohne Enter: Code gilt nach der Pause (SCANNER_END_TIMEOUT_MS) als fertig."""
        dec = KeyDecoder(lambda: "de", end_timeout_ms=150)
        self.assertIsNone(type_keys(dec, ["KEY_1", "KEY_2", "KEY_3"], t0=50.0))
        self.assertIsNone(dec.flush_if_idle(50.0 + 0.010 + 0.1))   # noch innerhalb der Pause
        code, gap = dec.flush_if_idle(50.0 + 0.010 + 0.2)
        self.assertEqual(code, "123")
        self.assertTrue(dec.is_scanner_speed(gap, len(code)))
        self.assertIsNone(dec.deadline())

    def test_no_timeout_when_disabled(self):
        """Pause-Erkennung aus (0): ohne Enter wird nichts abgeschlossen."""
        dec = KeyDecoder(lambda: "de", end_timeout_ms=0)
        type_keys(dec, ["KEY_1", "KEY_2"])
        self.assertIsNone(dec.flush_if_idle(10_000))

    def test_empty_enter_ignored(self):
        """Enter ohne Zeichen davor wird ignoriert."""
        dec = KeyDecoder(lambda: "de")
        self.assertIsNone(type_keys(dec, ["KEY_ENTER"]))


if __name__ == "__main__":
    unittest.main()
