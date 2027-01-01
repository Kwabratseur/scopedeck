# ScopeDeck

A clear front panel for the Rigol DS1054Z and its DS1000Z/MSO1000Z relatives. It reads the scope's full memory to zoom,
measure and decode, and runs test sequences that set up the scope, guide you, record and judge the result.

![The scope view](docs/images/scope.png)

> **Status: early version.** On a real DS1054Z the live view, the settings, reading the memory, other trigger types and the
> test that calibrates a current probe have been tried. The other tests have been checked on a simulated scope, with signals whose
> answer is known. Please report what does and does not work on your hardware.

## Why

The DS1054Z can do a lot, but its functions are spread over menus. ScopeDeck puts them in view:

- Every channel, the time base, the trigger and the acquisition have a card with their current value. One click
  shows all settings of that part. There are no menus below that.
- **Find a setting** (Ctrl K) goes straight to a function. Type `noise`, `20 MHz` or `inrush`.
- Drag a trace, the trigger level or the background. Scroll to change the time per division.
- Choose a probe by name, and the scope reads in volts or amperes.

## Recordings

![A recording with a maths channel and its spectrum](docs/images/recording.png)

The live screen shows 1200 points. **Read memory** fetches every sample, up to 24 million, and opens them in the recording
view. There you scroll to zoom, drag to move, and save the part you see as a table. A saved recording can be opened later,
also without a scope.

## Analysis

These functions work on the live screen and on a recording, on channels, maths channels and references:

- **Measure**: 35 measurements, such as RMS over whole periods, rise time, duty cycle, jitter and phase. Each shows its lowest,
  highest and mean value and a trend. You can limit them to the part between the cursors.
- **Spectrum**: with a list of the highest lines, four windows, averaging, and a linear or logarithmic axis.
- **Maths**: four formulas, such as `ch1 * ch2` or `rms(ch1, 20m)`, with units worked out for you.
- **References**: keep a trace to compare with. They are still there after a restart.
- **Decode**: UART (finds the bit rate itself), I²C and SPI, as hex, text, decimal or binary, and as a table.

All 15 trigger types of the scope can be set, from pulse width to an I²C address.

The layout idea of cards with live values comes from [OOS](https://github.com/dekajoule/oos), the open firmware for
Rigol's newer DHO scopes. How to read the scope's memory and convert it to volts was learned from
[ds1054z](https://github.com/pklaus/ds1054z) by Philipp Klaus.

## Test sequences

![A leakage test](docs/images/leakage.png)

| Scope and probes | What it answers |
|---|---|
| Adjust a 10× probe | Is the trimmer of my probe set right for this scope? |
| Calibrate a current probe | How far off is my clamp? The correction is used in later tests. |
| Calibrate a current probe with AC | The same for clamps that only see alternating current, and for use on mains. |
| Check the scope itself | What is the smallest signal I can trust? |

| Mains and leakage | What it answers |
|---|---|
| Earth leakage at switch-on | Can this appliance trip my RCD, and is there direct current in the leakage? |
| Earth leakage in normal use | How much of the RCD rating does a running circuit use? |
| Inrush current | How high is the switch-on peak, and what is its I²t? |
| Power and power factor | How many watts and volt-amperes does it use? |
| Distortion of a mains current | How strong are the harmonics of this charger or LED lamp? |

| Power supplies | What it answers |
|---|---|
| Power supply start-up | What are the rise time, overshoot and settling time? |
| Power supply ripple | How much mains hum and switching noise is on the output? |
| Power supply with a sudden load | How far does the output dip, and how fast does it recover? |
| Voltage dip when a load starts | Does my microcontroller restart because its supply drops? |
| Battery use per cycle | How much charge does one wake-up take, and how long does the battery last? |

| Switches and digital signals | What it answers |
|---|---|
| Contact bounce | How long must my software wait after a button press? |
| Switching delay | How long after the control signal does the relay or MOSFET switch? |
| PWM signal | Are the frequency, duty cycle and levels right? |
| Clock signal | Is the frequency right, and is it stable? |
| Edge quality of a digital signal | How fast are the edges, and do they ring? |
| Serial line (UART) | What is the real bit rate, and which bytes are sent? |
| I²C bus | Which addresses answer, and are the pull-up resistors right? |
| Find hum and noise | Is it mains hum, rectifier hum or something else? |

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

- Network only. USB is not supported and not planned.
- For the timeout, delay, duration and setup/hold triggers you set the level on the scope, because Rigol's programming guide
  lists no command for it. The digital channels of an MSO are not shown.
- The live screen comes over the network, so it is slower than the screen of the scope itself.
- Decoders need about three points per bit. The live screen often has fewer; a recording has enough.
- The stated uncertainty adds the data sheet errors of probe and scope. It leaves out noise, temperature drift and
  the position of the wire in the clamp.

## Development

```
python -m pip install -e ".[dev,build]"
python -m pytest
python packaging/build.py
```

`scopedeck/ds1000z.py` describes every control in one table, from which the interface and the search are built.
Another scope needs a class with the same methods. `scopedeck/sim.py` is the simulated scope. The measurements in `meters.py`,
the formulas in `maths.py` and the decoders in `decode.py` are tables too: add a function, and it appears in the app.

Pushing a tag such as `v0.2.0` builds all packages and puts them in a draft release.

## AI assistance

AI tools assisted with the development of parts of this project. ScopeDeck itself does not include AI functionality.
This acknowledgement is voluntary.

## Licence

GNU General Public License, version 3 or later; see [LICENSE](LICENSE). Parts made by others are listed in
[THIRD-PARTY.md](THIRD-PARTY.md).
ScopeDeck is not made or endorsed by Rigol.
