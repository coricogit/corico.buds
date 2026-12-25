import json
import os
import sys
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, ROOT)
import budsctl as b


class Frames(unittest.TestCase):
    def test_crc_check_value(self):
        self.assertEqual(b.crc16(b"123456789"), 0x4B37)

    def test_round_trip_split_and_with_noise(self):
        data = b"\x00\x55\xff" + b.encode(0x4007, b"\x01\x02\x32", 7) + b.encode(0x401E, b"\x01\x05\x00", 8)
        buffer, got = bytearray(), []
        for byte in data:
            buffer.append(byte)
            got += b.take_frames(buffer)
        self.assertEqual(got, [(0x4007, 7, b"\x01\x02\x32"), (0x401E, 8, b"\x01\x05\x00")])

    def test_bad_crc_is_dropped(self):
        frame = bytearray(b.encode(0x4007, b"\x01"))
        frame[-1] ^= 0xFF
        self.assertEqual(b.take_frames(frame), [])


class Answers(unittest.TestCase):
    def test_battery(self):
        self.assertEqual(b.parse_battery(bytes.fromhex("0202320 3ad".replace(" ", ""))),
                         {"left": {"level": 50, "charging": False}, "right": {"level": 45, "charging": True}})
        self.assertIsNone(b.parse_battery(b""))
        self.assertIsNone(b.parse_battery(b"\x05\x02"))

    def test_real_answers(self):
        self.assertEqual(b.parse_noise(bytes.fromhex("010400020400")), "adaptive")
        self.assertEqual(b.parse_eq(b"\x04"), "vocals")
        self.assertEqual(b.parse_bass(b"\x01\x02"), {"on": True, "level": 1})
        self.assertTrue(b.parse_in_ear(b"\x01\x01\x01"))

    def test_gestures(self):
        got = b.parse_gestures(bytes.fromhex("0803010202030103090301071603010912020102020201030802010 70b02010913".replace(" ", "")))
        self.assertEqual(got, {
            "right-double": "play-pause", "right-triple": "next",
            "right-hold": "noise-cancel-transparency", "right-double-hold": "volume-up",
            "left-double": "play-pause", "left-triple": "previous",
            "left-hold": "assistant", "left-double-hold": "volume-down"})
        self.assertIsNone(b.parse_gestures(b"\x08\x03"))

    EQ = bytes.fromhex("0300000000" "01000000000000 7544c3f5283f".replace(" ", "")
                       + "020000000000c05a450000803f" + "000000000000000c43cdcc4c3f")

    def test_custom_eq(self):
        self.assertEqual(b.parse_custom_eq(self.EQ), {"mid": 0, "treble": 0, "bass": 0})
        gains = {"mid": -1, "treble": 2, "bass": 5}
        new = b.build_custom_eq(self.EQ, gains)
        self.assertEqual(b.parse_custom_eq(new), gains)
        self.assertEqual(new[10:18], self.EQ[10:18])
        self.assertIsNone(b.parse_custom_eq(self.EQ[:20]))

    def test_devices(self):
        page = bytes.fromhex("020001" "11060504030201") + bytes([9]) + b"<b>PC</b>"
        self.assertEqual(b.parse_devices(page), (2, [
            {"address": "01:02:03:04:05:06", "name": "bPC/b", "connected": True}]))
        self.assertEqual(b.parse_devices(page[:-1]), (2, []))
        self.assertEqual(b.parse_devices(b""), (0, []))

    def test_firmware_rejects_markup(self):
        self.assertEqual(b.parse_firmware(b"1.0.1.54"), "1.0.1.54")
        self.assertIsNone(b.parse_firmware(b"<img src=x>"))

    def test_channel(self):
        self.assertEqual(b.parse_channel(bytes.fromhex("350c350319010035051900 03080f".replace(" ", ""))), 15)
        self.assertIsNone(b.parse_channel(b""))


class Commands(unittest.TestCase):
    def test_changes(self):
        self.assertEqual(b.parse_change(["noise", "high"])[2], b"\x01\x01\x00")
        self.assertEqual(b.parse_change(["latency", "off"])[2], b"\x02\x00")

    def test_gesture(self):
        key, _, payload, expected = b.parse_change(["gesture", "right", "hold", "noise-all"])
        self.assertEqual((key, payload, expected), ("gestures", b"\x01\x03\x01\x07\x0a", {"right-hold": "noise-all"}))

    def test_unknown_is_refused(self):
        for args in (["gesture", "left", "double", "volume-up"], ["gesture", "case", "hold", "none"],
                     ["ring", "case"], ["eq-bands", "7,0,0"], ["eq-bands", "1,2"], [], ["noise", "max"], ["bass", "6"], ["reset", "on"], ["noise", "off", "x"]):
            with self.assertRaises(b.BudsError):
                b.parse_change(args)

    def test_codecs(self):
        def profile(text, available=True):
            return {"description": text, "available": available}
        card = {"name": "bluez_card.AA_BB", "active_profile": "a2dp-sink", "profiles": {
            "off": profile("Off"),
            "a2dp-sink-sbc": profile("High Fidelity Playback (A2DP Sink, codec SBC)"),
            "a2dp-sink-aac": profile("High Fidelity Playback (A2DP Sink, codec AAC)", False),
            "a2dp-sink": profile("High Fidelity Playback (A2DP Sink, codec LDAC)"),
            "headset-head-unit": profile("Headset Head Unit (HSP/HFP, codec MSBC)")}}
        got = b.parse_codecs([card], "AA:BB")
        self.assertEqual((got["current"], got["profiles"]),
                         ("ldac", {"ldac": "a2dp-sink", "sbc": "a2dp-sink-sbc"}))
        card["active_profile"] = "headset-head-unit"
        self.assertIsNone(b.parse_codecs([card], "AA:BB")["current"])
        self.assertIsNone(b.parse_codecs([card], "CC:DD"))

    def test_picks_connected_buds(self):
        def device(name, connected):
            return {"org.bluez.Device1": {k: {"data": v} for k, v in
                    dict(Name=name, Paired=True, Connected=connected, Address="A").items()}}
        tree = {"/a": device(b.NAME, False), "/b": device("Other", True), "/c": device(b.NAME, True)}
        self.assertEqual(b.pick_device(tree)["path"], "/c")
        self.assertIsNone(b.pick_device({}))


class Strings(unittest.TestCase):
    def test_same_keys(self):
        def keys(code):
            with open(os.path.join(ROOT, "i18n", code + ".json")) as f:
                return json.load(f).keys()
        self.assertEqual(keys("en"), keys("es"))


if __name__ == "__main__":
    unittest.main()
