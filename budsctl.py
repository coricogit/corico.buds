#!/usr/bin/python3
"""Talk to CMF Buds 2 Plus over their RFCOMM control channel.

    budsctl.py state                          everything the panel shows, as JSON
    budsctl.py noise off|transparency|low|mid|high|adaptive
    budsctl.py eq pop|rock|electronic|vocals|classical|custom
    budsctl.py bass off|1..5
    budsctl.py eq-bands BASS,MID,TREBLE       the custom equalizer, -6 to 6 dB each
    budsctl.py latency|in-ear|spatial|dual on|off
    budsctl.py codec ldac|aac|sbc-xq|sbc      how this computer sends the music
    budsctl.py device ADDRESS connect|disconnect   another device of dual connection
    budsctl.py gesture left|right double|triple|hold|double-hold ACTION
    budsctl.py touch lock|unlock              every gesture to none, and back to yours
    budsctl.py ring left|right|both           loud! stops after a minute or on Ctrl+C
    budsctl.py connect|disconnect
    budsctl.py dump                           raw answers to the read-only requests

Standard library only. Firmware, reset and pairing commands are never sent.
"""
import fcntl
import json
import os
import re
import signal
import socket
import struct
import subprocess
import sys
import time

NAME = "CMF Buds 2 Plus"
CONTROL_UUID = "aeac4a03-dff5-498f-843a-34487cf133eb"

NOISE = {"off": 5, "transparency": 7, "low": 3, "mid": 2, "high": 1, "adaptive": 4}
EQ = {"pop": 3, "rock": 1, "electronic": 2, "vocals": 4, "classical": 5, "custom": 6}
BASS_MAX = 5
SIDES = {2: "left", 3: "right", 4: "case"}

# Gestures travel as (earbud, button, gesture, action).
GESTURES = {"double": 2, "triple": 3, "hold": 7, "double-hold": 9}
ACTIONS = {"none": 1, "play-pause": 2, "previous": 8, "next": 9, "assistant": 11,
           "volume-up": 18, "volume-down": 19,
           # Noise control, by the modes it goes through.
           "noise-all": 10, "noise-cancel-off": 20, "noise-transparency-off": 21,
           "noise-cancel-transparency": 22}
NOISE_ACTIONS = tuple(a for a in ACTIONS if a.startswith("noise-"))
GESTURE_ACTIONS = {
    "double": ("play-pause", "previous", "next", "assistant", "none"),
    "triple": ("previous", "next", "assistant", "none"),
    "hold": NOISE_ACTIONS + ("assistant", "none"),
    "double-hold": ("volume-up", "volume-down", "assistant", "none"),
}
RING_SECONDS = 60
STATE_DIR = os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "corico.buds")
GESTURES_FILE = os.path.join(STATE_DIR, "gestures.json")
# The custom equalizer's bands in the order they travel.
BANDS = ("mid", "treble", "bass")
BAND_MAX = 6
DEVICES_MAX = 10
CODECS = ("ldac", "aac", "sbc-xq", "sbc")

# Requests are 0xC0xx and answered as 0x40xx; writes are 0xF0xx.
GET = {
    "battery": 0xC007, "noise": 0xC01E, "eq": 0xC01F, "listening": 0xC050,
    "bass": 0xC04E, "latency": 0xC041, "inEar": 0xC00E, "spatial": 0xC04F,
    "firmware": 0xC042, "gestures": 0xC018,
    "customEq": 0xC044, "dual": 0xC027,
}
SET = {"noise": 0xF00F, "eq": 0xF01D, "bass": 0xF051, "latency": 0xF040,
       "inEar": 0xF004, "spatial": 0xF052, "gestures": 0xF003, "ring": 0xF002,
       "customEq": 0xF041, "dual": 0xF01A, "device": 0xF01B}
GET_DEVICES = 0xC028


class BudsError(Exception):
    def __init__(self, status, text=""):
        super().__init__(text or status)
        self.status = status


# ---------- Frames ----------

def crc16(data):
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def encode(command, payload=b"", seq=1):
    frame = b"\x55\x60\x01" + struct.pack("<HHB", command, len(payload), seq) + bytes(payload)
    return frame + struct.pack("<H", crc16(frame))


def take_frames(buffer):
    """Cut whole frames off the front of a bytearray: [(command, seq, payload)]."""
    frames = []
    while True:
        start = buffer.find(0x55)
        if start < 0:
            buffer.clear()
            return frames
        del buffer[:start]
        if len(buffer) < 8:
            return frames
        control, command, length, seq = struct.unpack_from("<HHHB", buffer, 1)
        has_crc = bool(control & 0x20)
        total = 8 + length + (2 if has_crc else 0)
        if length > 1024:
            del buffer[0]
            continue
        if len(buffer) < total:
            return frames
        if has_crc and struct.unpack_from("<H", buffer, total - 2)[0] != crc16(buffer[:total - 2]):
            del buffer[0]
            continue
        frames.append((command, seq, bytes(buffer[8:8 + length])))
        del buffer[:total]


# ---------- Answers ----------

def name_of(table, value):
    return next((k for k, v in table.items() if v == value), None)


def parse_battery(p):
    out = {}
    for i in range(p[0] if p else 0):
        pair = p[1 + i * 2:3 + i * 2]
        if len(pair) == 2 and pair[0] in SIDES and pair[1] & 0x7F <= 100:
            out[SIDES[pair[0]]] = {"level": pair[1] & 0x7F, "charging": bool(pair[1] & 0x80)}
    return out or None


def parse_noise(p):
    return name_of(NOISE, p[1]) if len(p) >= 2 else None


def parse_eq(p):
    return name_of(EQ, p[0]) if p else None


def parse_bass(p):
    if len(p) < 2 or p[0] > 1:
        return None
    return {"on": p[0] == 1, "level": max(1, min(BASS_MAX, p[1] // 2))}


def parse_flag(p):
    return p[0] == 1 if p else None


def parse_in_ear(p):
    return p[2] == 1 if len(p) >= 3 and p[2] <= 1 else None


def parse_firmware(p):
    text = p.decode("ascii", "ignore")
    return text if re.fullmatch(r"[\w.\-]{1,32}", text) else None


def parse_gestures(p):
    """{"left-double": "play-pause", ...}; None for an action not known here."""
    out = {}
    for i in range(p[0] if p else 0):
        slot = p[1 + i * 4:5 + i * 4]
        if len(slot) < 4:
            break
        gesture = name_of(GESTURES, slot[2])
        if slot[0] in (2, 3) and slot[1] == 1 and gesture:
            out[f"{SIDES[slot[0]]}-{gesture}"] = name_of(ACTIONS, slot[3])
    return out or None


def gesture_slots(p):
    """{(earbud, button, gesture): action} as numbers, so an action not known
    here can be put back too. Only the gestures known here."""
    out = {}
    for i in range(p[0] if p else 0):
        slot = p[1 + i * 4:5 + i * 4]
        if len(slot) < 4:
            break
        if slot[0] in (2, 3) and slot[1] == 1 and slot[2] in GESTURES.values():
            out[tuple(slot[:3])] = slot[3]
    return out


def to_keep(current, saved):
    """Your gestures, to put back later. One that is none now while there is
    something saved was turned off by an earlier lock: the saved one is yours."""
    return {k: saved.get(k, v) if v == ACTIONS["none"] else v for k, v in current.items()}


def parse_custom_eq(p):
    """Three bands of (type, gain, frequency, Q) after a count and a total gain."""
    if len(p) < 44 or p[0] != 3:
        return None
    gains = [struct.unpack_from("<f", p, 6 + i * 13)[0] for i in range(3)]
    if not all(abs(g) <= 24 for g in gains):  # false for NaN too
        return None
    return {band: round(g) for band, g in zip(BANDS, gains)}


def build_custom_eq(p, gains):
    """The buds' own answer with new gains, so frequencies and Q stay theirs."""
    out = bytearray(p[:44])
    struct.pack_into("<f", out, 1, -float(max(abs(g) for g in gains.values())))
    for i, band in enumerate(BANDS):
        struct.pack_into("<f", out, 6 + i * 13, float(gains[band]))
    return bytes(out) + bytes(9)


def clean_name(raw):
    """A name another device chose: no control characters, no markup."""
    text = raw.decode("utf-8", "ignore")
    return "".join(c for c in text if c.isprintable() and c not in "<>&").strip()[:40]


def parse_devices(p):
    """(how many there are, [device]) from one page of the list."""
    if len(p) < 3:
        return 0, []
    out, at = [], 3
    for _ in range(p[2]):
        if at + 8 > len(p):
            break
        size = 0x1F if p[at + 7] & 0x80 else p[at + 7]
        name = p[at + 8:at + 8 + size]
        if len(name) < size:
            break
        address = ":".join(f"{b:02X}" for b in reversed(p[at + 1:at + 7]))
        out.append({"address": address, "name": clean_name(name) or address,
                    "connected": p[at] & 0x0F == 1})
        at += 8 + size
    return p[0], out


PARSE = {"battery": parse_battery, "noise": parse_noise, "eq": parse_eq,
         "listening": parse_eq, "bass": parse_bass, "latency": parse_flag,
         "inEar": parse_in_ear, "spatial": parse_flag, "firmware": parse_firmware,
         "gestures": parse_gestures, "customEq": parse_custom_eq, "dual": parse_flag}


# ---------- Bluetooth ----------

def pick_device(objects):
    """The paired buds from BlueZ's object tree, a connected pair first."""
    found = []
    for path, interfaces in objects.items():
        adapter = objects.get(path.rsplit("/", 1)[0], {}).get("org.bluez.Adapter1", {})
        props = {k: v.get("data") for k, v in interfaces.get("org.bluez.Device1", {}).items()}
        if props.get("Paired") and str(props.get("Name", "")).strip() == NAME:
            battery = interfaces.get("org.bluez.Battery1", {}).get("Percentage", {}).get("data")
            found.append({"path": path, "address": props["Address"],
                          "connected": bool(props.get("Connected")), "battery": battery,
                          "host": adapter.get("Address", {}).get("data")})
    return max(found, key=lambda d: d["connected"], default=None)


def find_device():
    try:
        run = subprocess.run(
            ["busctl", "--json=short", "call", "org.bluez", "/",
             "org.freedesktop.DBus.ObjectManager", "GetManagedObjects"],
            capture_output=True, text=True, timeout=5)
        objects = json.loads(run.stdout)["data"][0]
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, IndexError):
        raise BudsError("no-bluetooth")
    device = pick_device(objects)
    if not device:
        raise BudsError("no-device")
    return device


def parse_channel(answer):
    """RFCOMM channel in an SDP answer: UUID 0x0003 followed by a uint8."""
    match = re.search(rb"\x19\x00\x03\x08([\x01-\x1e])", answer, re.S)
    return match.group(1)[0] if match else None


def find_channel(address):
    uuid = bytes.fromhex(CONTROL_UUID.replace("-", ""))
    body = b"\x35\x11\x1c" + uuid + b"\x02\x00" + b"\x35\x03\x09\x00\x04" + b"\x00"
    with socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_L2CAP) as s:
        s.settimeout(4)
        s.connect((address, 1))
        s.send(struct.pack(">BHH", 6, 1, len(body)) + body)
        channel = parse_channel(s.recv(1024))
    if not channel:
        raise BudsError("error", "control channel not found")
    return channel


class Buds:
    def __init__(self, address):
        self.seq = 0
        self.buffer = bytearray()
        self.sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
        self.sock.settimeout(4)
        try:
            self.sock.connect((address, find_channel(address)))
        except BaseException:
            self.sock.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.sock.close()

    def ask(self, command, payload=b"", timeout=0.8):
        """Send one request; its answer's payload, or None if none comes."""
        self.seq = self.seq % 250 + 1
        self.sock.sendall(encode(command, payload, self.seq))
        wanted = command & 0x7FFF
        deadline = time.monotonic() + timeout
        while (left := deadline - time.monotonic()) > 0:
            self.sock.settimeout(left)
            try:
                data = self.sock.recv(1024)
            except TimeoutError:
                return None
            if not data:
                raise BudsError("error", "connection closed")
            self.buffer += data
            for got, _, answer in take_frames(self.buffer):
                if got == wanted:
                    return answer
        return None

    def read(self, key):
        answer = self.ask(GET[key])
        return None if answer is None else PARSE[key](answer)

    def devices(self, host):
        """The devices of dual connection; "self" marks this computer."""
        found = {}
        for _ in range(DEVICES_MAX):
            total, page = parse_devices(self.ask(GET_DEVICES, bytes([len(found)])) or b"")
            new = [d for d in page if d["address"] not in found]
            for d in new:
                found[d["address"]] = {**d, "self": d["address"] == host}
            if not new or len(found) >= total:
                break
        return list(found.values())


def parse_codecs(cards, address):
    """{"current": codec or None in a call, "profiles": {codec: profile}} of the buds' card."""
    name = "bluez_card." + address.replace(":", "_")
    card = next((c for c in cards if c.get("name") == name), None)
    if not card:
        return None
    profiles = {}
    for profile, info in card.get("profiles", {}).items():
        match = re.search(r"A2DP Sink, codec ([\w-]+)\)", info.get("description", ""))
        if match and info.get("available") and match.group(1).lower() in CODECS:
            profiles[match.group(1).lower()] = profile
    if not profiles:
        return None
    return {"card": name, "current": name_of(profiles, card.get("active_profile")),
            "profiles": {c: profiles[c] for c in CODECS if c in profiles}}


def read_codecs(address):
    """From PipeWire, not the buds; None if it can't tell."""
    try:
        run = subprocess.run(["pactl", "-f", "json", "list", "cards"], capture_output=True,
                             text=True, timeout=5, env={**os.environ, "LC_ALL": "C.UTF-8"})
        return parse_codecs(json.loads(run.stdout), address)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None


def set_codec(codec):
    device = find_device()
    if not device["connected"]:
        raise BudsError("disconnected")
    found = read_codecs(device["address"])
    if not found or codec not in found["profiles"]:
        raise BudsError("error", "codec not available")
    # WirePlumber remembers the profile for the next connection.
    run = subprocess.run(["pactl", "set-card-profile", found["card"], found["profiles"][codec]],
                         capture_output=True, text=True, timeout=10)
    if run.returncode:
        raise BudsError("error", run.stderr.strip()[:160])
    for _ in range(15):
        if (read_codecs(device["address"]) or {}).get("current") == codec:
            return
        time.sleep(0.2)
    raise BudsError("error", "the codec did not change")


def lock():
    """One conversation at a time: the buds take a single control client."""
    base = os.environ.get("XDG_RUNTIME_DIR") or os.path.expanduser("~/.cache")
    handle = open(os.path.join(base, "corico.buds.lock"), "w")
    deadline = time.monotonic() + 15
    while True:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return handle
        except BlockingIOError:
            if time.monotonic() > deadline:
                raise BudsError("error", "busy")
            time.sleep(0.1)


def read_state():
    device = find_device()
    state = {"status": "ok" if device["connected"] else "disconnected",
             "address": device["address"], "battery": None}
    if not device["connected"]:
        return state
    with lock(), Buds(device["address"]) as buds:
        for key in ("battery", "noise", "listening", "bass", "latency", "inEar", "spatial", "firmware", "gestures",
                    "customEq", "dual"):
            state["eq" if key == "listening" else key] = buds.read(key)
        state["touchLock"] = touch_locked(state["gestures"], load_gestures(device["address"]))
        state["devices"] = buds.devices(device["host"]) if state["dual"] else []
    codecs = read_codecs(device["address"])
    state["codec"] = codecs and {"current": codecs["current"], "available": list(codecs["profiles"])}
    if all(state[k] is None for k in ("battery", "noise", "eq")):
        raise BudsError("error", "no answer")
    return state


def parse_change(args):
    """Command-line words to (key to read back, command, payload, expected value)."""
    if len(args) == 4 and args[0] == "gesture":
        _, side, gesture, action = args
        if side in ("left", "right") and action in GESTURE_ACTIONS.get(gesture, ()):
            slot = [2 if side == "left" else 3, 1, GESTURES[gesture], ACTIONS[action]]
            return "gestures", SET["gestures"], bytes([1, *slot]), {f"{side}-{gesture}": action}
    what, value = args if len(args) == 2 else ("", "")
    if what == "noise" and value in NOISE:
        return "noise", SET["noise"], bytes([1, NOISE[value], 0]), value
    if what == "eq" and value in EQ:
        return "listening", SET["eq"], bytes([EQ[value], 0]), value
    if what == "bass" and value in ("off", *map(str, range(1, BASS_MAX + 1))):
        return "bass", SET["bass"], None, value
    if what == "eq-bands" and re.fullmatch(r"-?\d,-?\d,-?\d", value):
        bass, mid, treble = map(int, value.split(","))
        if max(map(abs, (bass, mid, treble))) <= BAND_MAX:
            return "customEq", SET["customEq"], None, {"mid": mid, "treble": treble, "bass": bass}
    if value in ("on", "off"):
        on = value == "on"
        if what == "latency":
            return "latency", SET["latency"], bytes([1 if on else 2, 0]), on
        if what == "in-ear":
            return "inEar", SET["inEar"], bytes([1, 1, int(on)]), on
        if what == "dual":
            return "dual", SET["dual"], bytes([int(on)]), on
        if what == "spatial":
            return "spatial", SET["spatial"], bytes([int(on)]), on
    raise BudsError("usage", "unknown command")


def change(args):
    key, command, payload, expected = parse_change(args)
    device = find_device()
    if not device["connected"]:
        raise BudsError("disconnected")
    with lock(), Buds(device["address"]) as buds:
        if key == "bass":
            # Turning it off keeps the level for the next time.
            level = (buds.read("bass") or {}).get("level", 1) if expected == "off" else int(expected)
            expected = {"on": expected != "off", "level": level}
            payload = bytes([int(expected["on"]), level * 2])
        if key == "customEq":
            stored = buds.ask(GET["customEq"])
            if stored is None or parse_custom_eq(stored) is None:
                raise BudsError("error", "no custom equalizer")
            payload = build_custom_eq(stored, expected)
        buds.ask(command, payload)
        for _ in range(4):
            got = buds.read(key)
            if got == expected or key == "gestures" and got and expected.items() <= got.items():
                return
            time.sleep(0.2)
    raise BudsError("error", "the buds kept their old setting")


def load_gestures(address):
    """What lock_touch() saved for these buds, or None."""
    try:
        with open(GESTURES_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if data["address"] != address:
            return None
        slots = [tuple(s) for s in data["slots"]]
        if not slots or not all(len(s) == 4 and all(type(n) is int and 0 <= n <= 255 for n in s)
                                and s[0] in (2, 3) and s[1] == 1 and s[2] in GESTURES.values() for s in slots):
            return None
        return {s[:3]: s[3] for s in slots}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def save_gestures(address, slots):
    os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
    with open(GESTURES_FILE + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"address": address, "slots": [[*k, v] for k, v in slots.items()]}, f)
    os.replace(GESTURES_FILE + ".tmp", GESTURES_FILE)


def touch_locked(gestures, saved):
    """Whether the touch controls are off because lock_touch() turned them off."""
    return bool(saved and gestures and all(a == "none" for a in gestures.values()))


def write_gestures(buds, wanted):
    """Write the ones that differ, one at a time, and read them all back."""
    for _ in range(3):
        now = gesture_slots(buds.ask(GET["gestures"]) or b"")
        wrong = {k: v for k, v in wanted.items() if now.get(k) != v}
        if now and not wrong:
            return
        for slot, action in wrong.items():
            buds.ask(SET["gestures"], bytes([1, *slot, action]))
        time.sleep(0.2)
    now = gesture_slots(buds.ask(GET["gestures"]) or b"")
    if not now or any(now.get(k) != v for k, v in wanted.items()):
        raise BudsError("error", "the buds kept some of their gestures")


def lock_touch(on):
    device = find_device()
    if not device["connected"]:
        raise BudsError("disconnected")
    address = device["address"]
    with lock(), Buds(address) as buds:
        saved = load_gestures(address)
        if on:
            current = gesture_slots(buds.ask(GET["gestures"]) or b"")
            if not current:
                raise BudsError("error", "no answer")
            # Saved first: whatever fails after this, yours can be put back.
            save_gestures(address, to_keep(current, saved or {}))
            write_gestures(buds, dict.fromkeys(current, ACTIONS["none"]))
        else:
            if not saved:
                raise BudsError("error", "no gestures saved")
            write_gestures(buds, saved)
            os.remove(GESTURES_FILE)


def link(address, on):
    """Have the buds connect or leave another of their paired devices."""
    device = find_device()
    if not device["connected"]:
        raise BudsError("disconnected")
    with lock(), Buds(device["address"]) as buds:
        # Without dual connection, connecting another would drop this computer.
        if not buds.read("dual"):
            raise BudsError("error", "dual connection is off")
        known = {d["address"]: d for d in buds.devices(device["host"])}
        if address not in known or known[address]["self"]:
            raise BudsError("error", "not another device of the buds")
        mac = bytes(reversed(bytes.fromhex(address.replace(":", ""))))
        buds.ask(SET["device"], bytes([int(on)]) + mac)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if any(d["address"] == address and d["connected"] == on for d in buds.devices(device["host"])):
                return
            time.sleep(0.5)
    raise BudsError("error", "the other device did not answer")


def ring(side):
    """Ring until told to stop (SIGTERM, Ctrl+C) or for RING_SECONDS."""
    sides = {"left": (2,), "right": (3,), "both": (2, 3)}[side]
    stopping = []
    for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(number, lambda *_: stopping.append(True))
    device = find_device()
    if not device["connected"]:
        raise BudsError("disconnected")
    with lock(), Buds(device["address"]) as buds:
        try:
            for bud in sides:
                if not stopping and buds.ask(SET["ring"], bytes([bud, 1])) is None:
                    raise BudsError("error", "the buds did not answer")
            deadline = time.monotonic() + RING_SECONDS
            while not stopping and time.monotonic() < deadline:
                time.sleep(0.1)
        finally:
            for bud in sides:
                # Ask again if the stop goes unanswered: it must not keep ringing.
                for _ in range(3):
                    if buds.ask(SET["ring"], bytes([bud, 0])) is not None:
                        break


def connect(on):
    device = find_device()
    try:
        run = subprocess.run(["busctl", "call", "org.bluez", device["path"], "org.bluez.Device1",
                              "Connect" if on else "Disconnect"],
                             capture_output=True, text=True, timeout=25)
    except subprocess.TimeoutExpired:
        raise BudsError("error", "timed out")
    if run.returncode:
        raise BudsError("error", run.stderr.strip()[:160])


def dump():
    device = find_device()
    with lock(), Buds(device["address"]) as buds:
        for key, command in GET.items():
            answer = buds.ask(command)
            print(f"{key:10} {command:04x}", "-" if answer is None else answer.hex(" "),
                  "" if answer is None else PARSE[key](answer))


def main(args):
    try:
        if args == ["state"]:
            try:
                state = read_state()
            except BudsError as e:
                state = {"status": e.status, "error": str(e)}
            except OSError as e:
                state = {"status": "error", "error": e.strerror or str(e)}
            print(json.dumps(state))
        elif args == ["dump"]:
            dump()
        elif len(args) == 2 and args[0] == "ring" and args[1] in ("left", "right", "both"):
            ring(args[1])
        elif len(args) == 2 and args[0] == "codec" and args[1] in CODECS:
            set_codec(args[1])
        elif (len(args) == 3 and args[0] == "device" and args[2] in ("connect", "disconnect")
              and re.fullmatch(r"([0-9A-F]{2}:){5}[0-9A-F]{2}", args[1])):
            link(args[1], args[2] == "connect")
        elif args in (["touch", "lock"], ["touch", "unlock"]):
            lock_touch(args[1] == "lock")
        elif args in (["connect"], ["disconnect"]):
            connect(args == ["connect"])
        else:
            change(args)
    except BudsError as e:
        print(e, file=sys.stderr)
        return 2 if e.status == "usage" else 1
    except OSError as e:
        print(e.strerror or e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
