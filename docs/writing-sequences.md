# Writing sequences

A sequence is a YAML file with a fixed structure. It contains no program code, so you can safely open one made by
someone else. Values that start with `=` are small calculations, such as `"=limit * 2"`.

Put your file in the `sequences` folder of your ScopeDeck folder, or use **Edit a copy** in the app. Check it with
`scopedeck check file.yaml`; mistakes are reported with their place in the file.

## A complete example

```yaml
schema: 1
id: relay-coil
name: Relay coil current
about: Measures the holding current of a relay and how fast it builds up.

inputs:
  coil: {label: Coil current, quantity: current, range: "=limit * 2", probe: pico-ta189}

params:
  limit: {label: Highest allowed current, unit: A, default: 0.1}

record:
  span: 0.05
  before: 0.005
  points: 120000
  trigger: {on: coil, level: "=limit / 5", edge: rising}

steps:
  - {id: main, do: Clamp around the coil wire., armed: Switch the relay on.}

signals:
  clean: {op: lowpass, of: coil, cutoff: 5000}

measure:
  hold: {op: step_level, of: clean, label: Holding current}
  rise: {op: rise_time, of: clean, label: Rise time}

verdict:
  - {if: hold > limit, status: fail, say: "{hold} is more than {limit}."}
  - {status: pass, otherwise: true, say: "The coil takes {hold}."}

plots:
  - {title: Coil current, show: clean, behind: coil, lines: [{at: "=limit", label: limit}]}
```

## The parts

**inputs** (1 to 4) are the signals you connect. `quantity` is `current` or `voltage`. `range` is the largest value you
expect, in A or V; ScopeDeck works out the volts per division from it and the probe. Optional: `coupling` (DC or AC),
`bandwidth` (20M or OFF), `channel`, `probe` (the default choice) and `needs_dc: true`, which warns when the probe
cannot see direct current.

**params** are the settings a user can change. Give a `label` and `default`, and optionally `unit`, `choices`, `low`,
`high` and `hint`. Settings that are only used from `signals` onwards can also be changed after recording.

**record** describes the recording: `span` in seconds, `before` (how much of it lies before the trigger), `points`
(ScopeDeck picks the nearest larger memory depth), and `trigger` with `on`, `level` and `edge` (rising, falling, either).
The scope only offers steps of 1-2-5, so the real recording is often a little longer than `span`.

**steps** are separate recordings. `do` is shown before the step and waits for the user. `armed` is shown while the
scope waits. `when: now` records at once, `when: trigger` waits. A step may have its own `range`, `span` and `before`.
`demo` names a signal of the simulated scope, listed in `scopedeck/sim.py`.

**signals** and **measure** are chains of blocks. With one step you refer to an input by its name (`coil`). With more
steps, put the step in front (`empty.coil`).

**verdict** is a list of rules. Every rule whose `if` is true is shown; one with `otherwise: true` only appears when no
earlier rule matched. `status` is `pass`, `info`, `warn` or `fail`. The worst one decides the result.
`{name}` in the text becomes the value with its unit.

**plots** show one or more signals, with an optional grey signal `behind` them and limit `lines`.

**save** is for calibrations: `{input: probe, probe_gain: gain}` offers to store a measured correction with the probe.

## Blocks that make a signal

| op | Settings | Result |
|---|---|---|
| `zero` | `method` (before, mean, none), `until` | Removes the constant part |
| `subtract_mean_of` | `reference` (a signal) | Removes the average of another recording |
| `lowpass`, `highpass` | `cutoff` in Hz | Filters without shifting in time |
| `rolling_rms`, `rolling_mean` | `window` in s | RMS or average over a sliding window |
| `absolute` | | Distance from zero |
| `scale` | `factor`, `unit` | Multiplies |
| `multiply` | `by` (a signal) | For example voltage times current |
| `subtract` | `minus` (a signal) | Difference |

Any signal can have a `label`, which is used in the legend.

## Blocks that make a number

| op | Settings | Result |
|---|---|---|
| `highest`, `lowest`, `peak`, `peak_to_peak` | | Extremes; `peak` ignores the sign |
| `mean`, `rms`, `ripple_rms` | | `ripple_rms` leaves out the constant part |
| `longest_above`, `first_above` | `level` | Duration, or moment |
| `squared_integral` | | I²t for a current |
| `frequency` | | From zero crossings |
| `harmonic` | `base`, `order` | RMS of one harmonic |
| `distortion` | `base`, `orders` | THD in % |
| `rise_time`, `overshoot`, `step_level` | | For a single step |
| `settling_time` | `band` (0.02 is ±2 %) | For a single step |

Use `from` and `to` to measure only part of the recording; the trigger is at 0. With `optional: true` a measurement that
is impossible shows a dash instead of stopping the test. A number can also be calculated: `{value: 100 * a / b, unit: "%"}`.

## Calculations

You can use `+ - * /`, comparisons, `and`, `or`, `not`, and the functions `min`, `max`, `abs` and `sqrt`.
Put quotes around text that contains a comma or a colon.

## Adding a probe

Use **Probes** in the app. The profile needs the output per ampere or volt; the errors from the data sheet are used
for the uncertainty. To find the real error of your own probe, run **Calibrate a current probe**.
