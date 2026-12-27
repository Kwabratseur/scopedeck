# ScopeDeck

A clear front panel for the Rigol DS1054Z and its DS1000Z/MSO1000Z relatives, plus test sequences that set up
the scope, guide you, record and judge the result.

![The scope view](docs/images/scope.png)

> **Status: early version.** Connecting, the live view and the settings have been tried on a real DS1054Z. Test sequences
> have so far only been run on a simulated scope. Please report what does and does not work on your hardware.

## Why

The DS1054Z can do a lot, but its functions are spread over menus. ScopeDeck puts them in view:

- Every channel, the time base, the trigger and the acquisition have a card with their current value. One click
  shows all settings of that part. There are no menus below that.
- **Find a setting** (Ctrl K) goes straight to a function. Type `noise`, `20 MHz` or `inrush`.
- Drag a trace, the trigger level or the background. Scroll to change the time per division.
- Choose a probe by name, and the scope reads in volts or amperes.

The layout idea of cards with live values comes from [OOS](https://github.com/dekajoule/oos), the open firmware for
Rigol's newer DHO scopes. How to read the scope's memory and convert it to volts was learned from
[ds1054z](https://github.com/pklaus/ds1054z) by Philipp Klaus.

## Test sequences

![A leakage test](docs/images/leakage.png)

| Sequence | What it answers |
|---|---|
| Earth leakage at switch-on | Can this appliance trip my RCD, and is there direct current in the leakage? |
| Earth leakage in normal use | How much of the RCD rating does a running circuit use? |
| Inrush current | How high is the switch-on peak, and what is its I²t? |
| Power supply ripple | How much mains hum and switching noise is on the output? |
| Power supply start-up | What are the rise time, overshoot and settling time? |
| Calibrate a current probe | How far off is my clamp? The correction is used in later tests. |

A sequence is one readable YAML file. Copy one in the app with **Edit a copy**, or start from
[Writing sequences](docs/writing-sequences.md). Probes are separate, so a sequence keeps working when you buy
another clamp. You can change limits and filters after recording, without measuring again.

Results can be saved as a report, a table, or a recording that contains the raw samples, the sequence and the probe data.

## Install

Download a file from the [releases page](https://github.com/Kwabratseur/scopedeck/releases):

| System | File |
|---|---|
| Any Linux | `.AppImage`: make it executable and start it |
| Debian, Ubuntu, Mint | `.deb`: `sudo apt install ./scopedeck_*.deb` |
| Fedora | `.rpm`: `sudo dnf install ./scopedeck-*.rpm` |
| Windows | `.exe`: start it. Windows warns about an unknown publisher, because the file is not signed |
| macOS | `.dmg`: drag to Applications. The first time, allow it under System Settings, Privacy & Security |

Or with Python 3.9 or newer: `pip install .` and then `scopedeck`.

ScopeDeck opens in its own window when Chrome, Edge, Brave or Chromium is installed, and in a browser tab otherwise.
It stops by itself after you close the window. It only listens on your own computer.

## Connect

1. Connect the scope to your network with a cable.
2. Find its address on the scope under **Utility, IO Setting, LAN Conf.**
3. Enter it in ScopeDeck, or choose **Find scopes on my network**.

Without a scope you can choose **Try the simulated scope**.

## Command line

```
scopedeck list
scopedeck run leakage-switch-on --host 192.168.1.23 --probe leak=hantek-cc65-20a --set range=0.2 --out results
scopedeck run my-test.yaml --demo --yes --json
scopedeck check my-test.yaml
```

The exit code is 0 when the test passes or needs attention, 1 when it fails and 2 when it could not run.

## Safety

- The scope's ground is connected to mains earth. Never clip a ground lead to a mains conductor.
- Measure mains currents with a clamp around insulated wire. Do not interrupt a protective earth conductor.
- The verdicts help with fault finding. They do not replace an inspection with a calibrated installation tester.

## Limits

- Network only; USB is not supported yet.
- Trigger types other than edge can be selected, but their details must be set on the scope.
- Protocol decoding and maths channels stay on the scope itself.
- The stated uncertainty adds the data sheet errors of probe and scope. It leaves out noise, temperature drift and
  the position of the wire in the clamp.

## Development

```
python -m pip install -e ".[dev,build]"
python -m pytest
python packaging/build.py
```

`scopedeck/ds1000z.py` describes every control in one table, from which the interface and the search are built.
Another scope needs a class with the same methods. `scopedeck/sim.py` is the simulated scope.

Pushing a tag such as `v0.1.0` builds all packages and puts them in a draft release.

## Licence

GNU General Public License, version 3 or later; see [LICENSE](LICENSE). Parts made by others are listed in
[THIRD-PARTY.md](THIRD-PARTY.md).
ScopeDeck is not made or endorsed by Rigol.
