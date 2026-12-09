"""Unit tests for the direct scanner decoder (no hardware needed)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))
from scanner_evdev import KeyDecoder  # noqa: E402


def type_keys(dec, keys, gap=0.005, t0=100.0):
    """keys: list of key names; '+X' = with shift, '^X' = with AltGr."""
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
    def test_digits_enter(self):
        dec = KeyDecoder(lambda: "de")
        code, gap = type_keys(dec, ["KEY_4", "KEY_0", "KEY_0", "KEY_1", "KEY_ENTER"])
        self.assertEqual(code, "4001")
        self.assertTrue(dec.is_scanner_speed(gap, len(code)))

    def test_at_sign_de_and_us(self):
        de = KeyDecoder(lambda: "de")
        self.assertEqual(type_keys(de, ["^KEY_Q", "KEY_S", "KEY_I", "KEY_1", "KEY_ENTER"])[0], "@si1")
        us = KeyDecoder(lambda: "us")
        self.assertEqual(type_keys(us, ["+KEY_2", "KEY_S", "KEY_I", "KEY_1", "KEY_ENTER"])[0], "@si1")
        # scanner on US layout but Pi set to de -> shows '"si1' (hint in admin area)
        self.assertEqual(type_keys(de, ["+KEY_2", "KEY_S", "KEY_I", "KEY_1", "KEY_ENTER"])[0], '"si1')

    def test_yz_swap_and_keypad(self):
        de = KeyDecoder(lambda: "de")
        self.assertEqual(type_keys(de, ["KEY_Y", "KEY_Z", "KEY_KP7", "KEY_KPENTER"])[0], "zy7")

    def test_human_typing_rejected(self):
        dec = KeyDecoder(lambda: "de", max_gap_ms=60)
        code, gap = type_keys(dec, ["KEY_L", "KEY_S", "KEY_ENTER"], gap=0.15)
        self.assertEqual(code, "ls")
        self.assertFalse(dec.is_scanner_speed(gap, len(code)))

    def test_layout_switch_live(self):
        layout = ["de"]
        dec = KeyDecoder(lambda: layout[0])
        self.assertEqual(type_keys(dec, ["KEY_Z", "KEY_ENTER"])[0], "y")
        layout[0] = "us"
        self.assertEqual(type_keys(dec, ["KEY_Z", "KEY_ENTER"])[0], "z")

    def test_no_enter_finished_after_pause(self):
        dec = KeyDecoder(lambda: "de", end_timeout_ms=150)
        self.assertIsNone(type_keys(dec, ["KEY_1", "KEY_2", "KEY_3"], t0=50.0))
        self.assertIsNone(dec.flush_if_idle(50.0 + 0.010 + 0.1))   # still within the pause
        code, gap = dec.flush_if_idle(50.0 + 0.010 + 0.2)
        self.assertEqual(code, "123")
        self.assertTrue(dec.is_scanner_speed(gap, len(code)))
        self.assertIsNone(dec.deadline())

    def test_no_timeout_when_disabled(self):
        dec = KeyDecoder(lambda: "de", end_timeout_ms=0)
        type_keys(dec, ["KEY_1", "KEY_2"])
        self.assertIsNone(dec.flush_if_idle(10_000))

    def test_empty_enter_ignored(self):
        dec = KeyDecoder(lambda: "de")
        self.assertIsNone(type_keys(dec, ["KEY_ENTER"]))


if __name__ == "__main__":
    unittest.main()
