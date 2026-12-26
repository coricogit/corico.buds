# Earbuds panel for Omarchy

An Omarchy shell bar panel for CMF Buds 2 Plus:

- Battery of each earbud, and of the case when the earbuds report it
- Noise control: cancelling (low, medium, high, adaptive), transparency, off
- Equalizer presets and bass boost
- Custom equalizer: bass, mid and treble, from -6 to +6 dB
- Audio codec (LDAC, AAC, SBC-XQ or SBC), through PipeWire; it needs `pactl`
- Dual connection, and which other device is connected
- A notice when the battery drops to 15 %
- Low latency, spatial audio and in-ear detection
- Touch controls: what each gesture does on each earbud
- Lock the touch controls: one switch turns every gesture off, and brings yours back
- Find my earbuds: rings one or both, for a minute at most
- Connect and disconnect

![The Earbuds panel: battery, noise control, equalizer and bass boost](preview.png)

The settings are stored in the earbuds. Every write is read back to confirm it,
and firmware, reset and pairing commands are never sent.

The bar icon follows BlueZ. The earbuds are only queried while the panel is
open, every 5 seconds.

## Requirements

Omarchy, Python 3 and a pair of CMF Buds 2 Plus paired over Bluetooth. Other
Nothing and CMF models use other values and are ignored.

## Install

```bash
git clone https://github.com/coricogit/corico.buds.git ~/.config/omarchy/plugins/corico.buds
omarchy bar put corico.buds --section right
omarchy restart shell
```

## Remove

```bash
omarchy plugin remove corico.buds
```

## Command line

```bash
python3 budsctl.py state
python3 budsctl.py noise adaptive
```

## Tests

```bash
python3 -B -m unittest discover -s tests
```

## Credits

The protocol was documented by [ear-web](https://github.com/radiance-project/ear-web),
[earctl](https://github.com/DaanHessen/earctl) and
[BudsLink](https://github.com/maniacx/BudsLink). No code from them is included.

## License

[MIT](LICENSE).
