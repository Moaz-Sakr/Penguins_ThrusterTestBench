# Thruster Test Bench: User Guide

For operators and new team members. Wiring: [HARDWARE_BLUEPRINT.md](HARDWARE_BLUEPRINT.md). Serial protocol: [SERIAL_PROTOCOL.md](SERIAL_PROTOCOL.md).

## 1. Quick Start

### Option A: Standalone App (Recommended for Operators)

Download `ThrusterBench.exe` from [GitHub Releases](https://github.com/Moaz-Sakr/Penguins_ThrusterTestBench/releases/latest), place it in its own folder, and double-click it. No Python installation is required. It automatically creates a `logs` folder next to itself.

### Option B: Run from Source (For Developers)

**Needs:** Windows, [Python 3.10](https://www.python.org/downloads/), and PlatformIO (VS Code extension) for flashing.

Double-click `gui/run.bat` (the first launch creates `.venv` and installs packages). Or run manually from `gui`:

```bat
py -3.10 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python main.py
```

Use `py -3.10`, not `python` (MSYS2 Python cannot install PySide6).

**Try it without hardware:** switch on `Mock mode` in the sidebar. The bottom bar shows a simulated scale value to type in, and `Inject fault` triggers faults. With `Load cell + HX711` selected it simulates a load cell instead. Mock runs carry a `MOCK` badge, their reports are marked `SIMULATED DATA`.

### Flash the firmware

Needed once per board, and after every change in `firmware/include/TestBenchConfig.h`. Close the app first, it blocks the serial port. Then use **Upload** in PlatformIO, or in a PlatformIO terminal in the `firmware` folder:

```bat
pio run -t upload
```

### Build a standalone .exe

From the `gui` folder, after the app has been started once from source:

```bat
.venv\Scripts\python -m pip install pyinstaller
.venv\Scripts\python -m PyInstaller --noconfirm --onefile --windowed --name ThrusterBench --icon="assets/app.ico" --add-data "assets;assets" main.py
```

The result is `gui/dist/ThrusterBench.exe`. Put it in a folder of its own: it creates its `logs` folder next to itself. Rebuild it after every change in `gui`.

**Pin it to the taskbar:** start the `.exe`, right-click its taskbar button, `Pin to taskbar`. If a pin still shows an old icon after an update, unpin and pin again, Windows keeps the icon of a pin.

**App and firmware must have the same version (now v1.3).** After an update flash the firmware and replace the `.exe` together, otherwise the app refuses to connect.

## 2. First Run: Propeller OFF (mandatory)

Repeat this after changing the ESC, its firmware, the wiring or the Uno. Do not mount the propeller until every box is checked.

**Setup**

- [ ] Propeller removed, thruster clamped, physical power cutoff within reach.
- [ ] Checks in [HARDWARE_BLUEPRINT.md](HARDWARE_BLUEPRINT.md), section 7, done. Power comes from the 48 V supply through the Buck converter, set to 12.0 V.
- [ ] USB plugged in first, then the Buck on, then `Connect`. State `DISARMED`, no red banner.

**Sensors**, on the `Live Dashboard`

- [ ] `Bus voltage` matches a multimeter within 0.2 V. From 12.5 V on it stays at 12.50 V.
- [ ] Press `TARE`. `Current` reads about 0 A.
- [ ] Without thermistors (now): `MOSFET` and `Heatsink` show `No sensor`, and the app warns that there is no temperature shutdown.
- [ ] With thermistors: both read room temperature, and each rises when you warm that sensor with a finger. Unplug one: red banner within a second. Plug it in again, press `RESET`: `DISARMED`.

**ESC is bidirectional (1100 / 1500 / 1900)**

- [ ] With the power on and no command sent, the Uno outputs 1500. The ESC plays its ready tone and the motor stands still. **If it keeps beeping, stop here:** the ESC is not in bidirectional mode, and 1500 would be about half throttle. If the motor creeps, see *Neutral* below.
- [ ] `Manual Control`: `RAMP TO TARGET` is disabled and the line next to it shows `NOT ARMED`. Press `ARM`. The motor stands still for the whole 6.5 s, then the state is `ARMED`.
- [ ] `Fwd 25 %` (1600), `RAMP TO TARGET`. The motor turns slowly and `Current` is positive.
- [ ] `Rev 25 %` (1400), `RAMP TO TARGET`. The motor stops, then turns the other way.
- [ ] `Fwd 100 %` (1900) and `Rev 100 %` (1100) both work. `EXIT` stops the motor, the bench stays armed.

**Emergency stops**, each with the motor at `Fwd 25 %`

- [ ] `Esc` key: motor stops, state `FAULT`, banner shows `E-STOP pressed`, `START` is disabled. `RESET` returns to `DISARMED`, and only `ARM` makes `START` possible again.
- [ ] `E-STOP` button: same result.
- [ ] `DISARM`: motor stops, state `DISARMED`.
- [ ] USB cable pulled: motor stops. The Uno loses power and the ESC loses its signal.
- [ ] Physical power cutoff: motor stops, banner shows `Bus voltage ... (min 9.0 V)`. Power on again: the motor stays off until `RESET` and `ARM`.

**Neutral.** The clocks of the Uno and the ESC differ slightly, so the ESC may see 1500 as a small throttle. On our ESC the motor stopped at 1480 and crept at 1500, until `PPM Center Throttle` was set to 1520 in BLHeliSuite (measured by Ayman). To repeat this for another ESC:

1. In `Manual Control` move in steps of 10 us around 1500 and note the range in which the motor stands still.
2. Shift `PPM Center Throttle` by the distance from the middle of that range to 1500: middle at 1480 means 20 us higher.
3. Repeat step 1. 1500 must be inside the range with at least 10 us on both sides.

`Esc` only works while the app window is active. The software E-STOP sends neutral, only the physical cutoff removes power.

## 3. Running a Test

1. **Connect.** Buck on, choose the port, `Connect`. The Uno restarts, receives the configuration and is `DISARMED`.
2. **Identify.** Enter the `Thruster ID` on the `Live Dashboard` or in `Test Config`. A test on the real bench does not start without it. `ESC` and `Notes` are in `Test Config`. All of them are saved with the run.
3. **Verify the configuration.** `Test Config` must show `APPLIED`. After a change press `APPLY`. Only the common values and those of the selected profile must be valid. Wrong values of the other profiles are amber and are not sent.
4. **Zero.** Motor stopped: press `TARE` in the app (current sensor) and the tare button of the digital scale.
5. **Arm, once.** Keep clear of the propeller and press `ARM`. The ESC is armed for 6.5 s, then the state is `ARMED`. It stays armed for all following tests and for `Manual Control`.

   These disarm the bench: `DISARM`, any fault, `E-STOP`, power loss, a lost or closed connection, a new `Neutral` value. After a fault: fix the cause, `RESET`, `ARM`.
6. **Start.** Select the profile and press `START`. The motor ramps up **at once**.

   | Profile | Sequence with the defaults | Time | Purpose |
   | :--- | :--- | :--- | :--- |
   | `Profile A` Continuous Endurance | Ramp to 1850, hold 30 s, ramp to neutral | 37 s | Behaviour under one long, steady load |
   | `Profile B` Continuous Cyclic Load | Ramp to 1900, hold 15 s, ramp to 1650 for 10 s, ramp to 1900, hold 15 s, ramp to neutral | 53 s | Performance of Hold 2 compared with Hold 1 |
   | `Profile C` Performance Sweep | 1600 to 1900 in steps of 50, 10 s each, ramp to neutral | 78 s | Thrust, power and g/W at every PWM, lookup table |

   At 1650 the motor keeps turning slowly. To stop it during the recovery, set `Recovery PWM` to the neutral value.
7. **Record thrust in every hold.** When a hold or a step begins, the cursor jumps to the `Manual scale` input, and the line next to `START` asks for the reading. Choose `g` or `kgf`, type the value, press **Enter** before the hold ends. With a load cell this is automatic. A test without any reading is saved, but the app warns that it has no thrust and no g/W.
8. **Review.** Press `Open run`. See section 4.

**`START` or `RAMP TO TARGET` is disabled?** The line next to the button names the reason, the value and what to do, for example `BLOCKED: Bus voltage 0.02 V (min 9.0 V) — Switch on Buck supply, press RESET.` Further reasons follow in the second line.

### Calibrate the load cell

Only with `Load cell + HX711`. Needed once per load cell, and again after changing its mounting. The bench must be `DISARMED`.

1. `Test Config`: set `Thrust measurement` to `Load cell + HX711`, press `APPLY`, then `Calibrate Load Cell`.
2. **Zero:** remove all weight, press `Tare / Zero`. Do not touch the load cell for 2.5 s.
3. **Reference weight:** place a known weight, enter its mass in g, press `Calibrate & Save`. Choose one near the highest thrust you expect. Load the cell in the direction of forward thrust, so forward reads positive.
4. **Verify:** the reading must match the weight, and return to about 0 g without it. A second, different weight is the better check.

The scale factor is stored in the Uno and survives a power cut and a new upload. The zero point is not: press `TARE` after every connection. `Reset Default` deletes the calibration. In mock mode the switch `Weight placed` simulates the weight.

### Files

Every run is saved automatically, also after a fault or an E-STOP:

```text
gui/logs/
  run_20261226_224205_profileB.csv      raw data, 10 rows per second
  run_20261226_224205_profileB/         report folder (Open report)
    data.csv                            copy of the raw data
    config.json                         configuration, thruster, ESC, result
    summary.txt                         result and table of the holds or steps
    thermal.png  electrical.png  power_pwm.png  (thrust_pwm.png with a load cell)
    performance.png                     Profile C only
    thrust_lut_t_03.h  thrust_lut_t_03.py   Profile C, after Export LUT
```

Change readings only in the app. It updates the CSV and the report together.

### Defaults and limits

| `Test Config` field | Default | Allowed |
| :--- | :--- | :--- |
| `Minimum` / `Neutral` / `Maximum` | 1100 / 1500 / 1900 us | 1000 to 2000 us |
| `Ramp rate` | 100 us/s | 1 to 1000 us/s |
| Profile A: `Hold PWM`, `Hold time` | 1850 us, 30.0 s | above neutral, up to `Maximum` |
| Profile B: `Hold 1 time`, `Hold 2 time` | 15.0 / 15.0 s, both at `Maximum` | |
| Profile B: `Recovery PWM`, `Recovery time` | 1650 us, 10.0 s | from neutral to below `Maximum` |
| Profile C: `First step`, `Last step` | 1600 / 1900 us | above neutral, up to `Maximum` |
| Profile C: `Step size`, `Time per step` | 50 us, 10.0 s | 10 to 500 us, 2 to 60 s |
| Profile C: `Reverse sweep` | off | mirrored steps, 1400 to 1100 |
| `MOSFET temperature` | 80.0 C | up to 120 C, needs the thermistor |
| `Heatsink temperature` | 70.0 C | up to 100 C, needs the thermistor |
| `Current` | 15.0 A | up to 30 A, both directions |
| `Thrust measurement` | `Manual scale` | |

Below 9.0 V at the Buck output the motor stops. There is no upper limit, keep the Buck below 13 V (15k / 10k divider).

## 4. Results

### Sessions: one run

The list shows every run with its result: `DONE` (completed), `STOP` (operator), `FAULT` or `ABORT` (link lost, file incomplete), plus `MOCK` for simulated runs. `DONE` only says that the sequence ran to its end, it does not judge the thruster. Filter by profile or with `Hide mock runs`. `Delete selected` moves the marked runs (Ctrl or Shift for several) with their report folders to the Recycle Bin.

- **Profile A and B:** thrust, thrust drop, g/W, power, current, voltage and MOSFET temperature of the holds. For Profile B, `Hold 1 vs Hold 2` shows the change. A missed or wrong reading can be entered under `Scale readings`, then `Save readings`.
- **Profile C:** one row per step with PWM, voltage, current, power, thrust and g/W. Double-click a `Thrust` cell to enter or correct a scale reading. Reverse thrust is shown as negative. The first second of every step is left out of the averages.
- **Voltage sag:** `Voltage sag from idle` is the voltage right before `START` minus the voltage under load. To find where it is lost, measure at full power with a multimeter: a drop at the Buck output itself means that the Buck or its 48 V supply is at its limit, a drop between the Buck and the ESC comes from cables and connectors.

### Lookup table for the ROV

`Export LUT` on a completed Profile C writes a C++ header and a Python module with the same table into the report folder:

```cpp
#include "thrust_lut_t_03.h"
uint16_t pwm = thrust_lut_t_03::pwmForThrust(-450.0f);   // grams, negative = reverse
```

```python
from thrust_lut_t_03 import PWM_TO_THRUST_G, pwm_for_thrust
```

Read the comment at the top of the file, it lists missing steps and other warnings. Switch on `Reverse sweep` if the ROV uses reverse thrust. The table is only valid for the supply voltage it was measured at.

### Compare Runs: several thrusters

Tick 2 to 6 runs. The dot next to a run has the color of its curve. The charts lay the runs over each other, point at a curve to read the values. `Key figures` shows them side by side at the highest PWM they have in common. The change in blue refers to the run that was ticked first, marked `REF`. Drag the gaps between list, chart and table to resize them. Runs with the same profile and settings compare best.

## 5. Special Note: Underwater ESC Test (30A Hardware, EMAX 20A Firmware)

The ESC under test is a 30A board flashed with EMAX 20A firmware. **Watch the MOSFET curve for the whole run.** Without thermistors there is no curve and no temperature shutdown: keep the holds at 5 to 10 s, use 5 s per step in Profile C, switch the power off after each run, and compare the ESC temperature with an infrared thermometer before the next one. Switching the power off disarms the bench, so press `RESET` and `ARM` again.

BLHeli has no EMAX 30A target, and its three "20A" targets are not interchangeable:

| BLHeli target | MCU | FET switching delay N / P (values from the BLHeli source) |
| :--- | :--- | :--- |
| `EMAX_20A` | F330 | 8 / 10 |
| `EMAX_Nano_20A` | F330 | 3 / 5 |
| `EMAX_Lightning_20A` | F390 | 0 / 0, handled by the gate driver |

If the delay is too short for the board, both MOSFETs of a phase conduct at the same time for a moment. The ESC then heats up even at low throttle.

**Before the test**

- [ ] Read the target name in BLHeliSuite and write it into the `ESC` field, so it is stored with every run. The ESC was flashed again in December 2026, and its new target is not recorded yet.
- [ ] For the first loaded run set `MOSFET temperature` to 60.0, `Maximum` to 1700, select `Profile A` with `Hold PWM` 1700 and `Hold time` 5.0. Raise them step by step. These are suggested starting values, not measured limits.

**Press `Esc` if**

- the MOSFET warms up at neutral, or keeps climbing at `Fwd 25 %` without levelling off,
- the MOSFET curve pulls away from the heatsink curve much faster than in earlier runs,
- the current is higher than in earlier runs at the same PWM.

**Keep in mind**

- Water cools the heatsink, so `Heatsink` can look normal while the MOSFETs overheat. The MOSFET sensor is the one that counts.
- Do not rely on a thermal protection inside the ESC. With firmware from another board its threshold is unverified.
- Compare `MOSFET rise` of Hold 1 and Hold 2. A clearly larger rise in Hold 2 means the ESC does not recover in the pause.

## 6. Fault Codes

After any fault the output goes to neutral and the bench is disarmed. Remove the cause, press `RESET`, then `ARM`. The motor never restarts by itself. Masks add up: `0x0048` is `OVERTEMP_MOSFET` and `VOLTAGE_RANGE`.

| Bit | Mask | Fault | Cause | What to do |
| :--- | :--- | :--- | :--- | :--- |
| 0 | `0x0001` | `SW_ESTOP` | `E-STOP` or `Esc` pressed | Make sure the bench is safe |
| 1 | `0x0002` | `HW_ESTOP` | E-stop switch pressed or its wire broken (only if enabled) | Release the switch, check D2 and GND |
| 2 | `0x0004` | `COMM_TIMEOUT` | No command from the PC for 1.5 s while the bench was armed | Check the USB cable, restart the app |
| 3 | `0x0008` | `OVERTEMP_MOSFET` | MOSFET limit reached | Let it cool down, then find out why (section 5) |
| 4 | `0x0010` | `OVERTEMP_HEATSINK` | Heatsink limit reached | Let it cool down, improve the cooling |
| 5 | `0x0020` | `OVERCURRENT` | Current limit reached, in either direction | Check for a blocked propeller, lower `Maximum` |
| 6 | `0x0040` | `VOLTAGE_RANGE` | Buck output below 9.0 V | Power off or Buck overloaded. Compare `Bus voltage` with a multimeter, see [HARDWARE_BLUEPRINT.md](HARDWARE_BLUEPRINT.md), section 3 |
| 7 | `0x0080` | `SENSOR_VOLTAGE` | No valid voltage at `ARM` or `START` | Comes together with `VOLTAGE_RANGE`, same solution |
| 8 | `0x0100` | `SENSOR_CURRENT` | ACS712 output below 0.3 V or above 4.7 V | Check VCC, OUT and GND of the ACS712 |
| 9 | `0x0200` | `SENSOR_MOSFET_NTC` | MOSFET thermistor open, shorted or not plausible | Check the cable to A2. Not installed: see below |
| 10 | `0x0400` | `SENSOR_HEATSINK_NTC` | Heatsink thermistor open, shorted or not plausible | Check the cable to A3. Not installed: see below |
| 11 | `0x0800` | `SENSOR_THRUST` | HX711 not answering (only with a load cell) | Check D4, D5 and the supply of the HX711. Without a load cell set `Thrust measurement` to `Manual scale` |

### ARM or START is blocked

Every reason is listed next to the button, and faults are explained in the red banner.

1. `NOT ARMED`: press `ARM`. `Thruster ID missing`: enter it. A fault: fix the cause, `RESET`, `ARM`.
2. A sensor is not installed: set its flag to `false` in section 1 of `firmware/include/TestBenchConfig.h` and flash the firmware. This also switches off its protection.
3. **Never widen a limit to make the fault disappear.** With a lower voltage limit of 0 V, a power cut during a hold is not noticed: the output stays at full power, and the motor can start without warning when the power returns.

### Other problems

| Symptom | Solution |
| :--- | :--- |
| `No serial port` | Plug in the Uno, press `Refresh`. Clones need the CH340 driver |
| `PORT NOT AVAILABLE` | Close the Arduino IDE, the serial monitor, or a second copy of the app |
| `NO REPLY: no answer to PING` | Wrong port, or the firmware is not flashed |
| `VERSION MISMATCH` | App and firmware have different versions. Flash the current firmware and use the current `.exe` |
| Red `Bus voltage` banner after connecting | The Buck was off. Switch it on, press `RESET` |
| `Bus voltage` stays at 12.50 V | The divider is at its highest reading, the real voltage is the same or higher. This does not block a test. Check it with a multimeter, see [HARDWARE_BLUEPRINT.md](HARDWARE_BLUEPRINT.md), section 3 |
| The motor does not turn although `ARMED` | The ESC missed the arming sequence, for example because its power came later. `DISARM`, then `ARM` with the power on |
| `Export LUT` is disabled | Only for a completed Profile C with at least two thrust readings |
| `RESET REFUSED` | The banner names the cause. Fix it first |
| `g/W` shows `--` | Power below 5 W, no meaningful efficiency |
