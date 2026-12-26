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

**Try it without hardware:** switch on `Mock mode` in the sidebar. The bottom bar shows a simulated scale value to type in, and `Simulate` triggers faults. Mock runs are marked `SIMULATED DATA`.

### Flash the firmware

Needed once per board, and after every change in `firmware/include/TestBenchConfig.h`. Close the app first, it blocks the serial port. Then use **Upload** in PlatformIO, or in a PlatformIO terminal in the `firmware` folder:

```bat
pio run -t upload
```

### Build a standalone .exe

From the `gui` folder, after the app has been started once from source:

```bat
.venv\Scripts\python -m pip install pyinstaller
.venv\Scripts\python -m PyInstaller --noconfirm --onefile --windowed --name ThrusterBench --add-data "assets;assets" main.py
```

The result is `gui/dist/ThrusterBench.exe`. Put it in a folder of its own: it creates its `logs` folder next to itself. Rebuild it after every change in `gui`.

## 2. First Run: Propeller OFF (mandatory)

Repeat this after changing the ESC, its firmware, the wiring or the Uno. Do not mount the propeller until every box is checked.

**Setup**

- [ ] Propeller removed, thruster clamped, physical power cutoff within reach.
- [ ] Checks in [HARDWARE_BLUEPRINT.md](HARDWARE_BLUEPRINT.md), section 7, done. PSU at 12.3 V or less.
- [ ] USB plugged in first, then PSU on, then `Connect`. State `IDLE`, no red banner.

**Sensors**, on the `Live Dashboard`

- [ ] `Bus voltage` matches a multimeter within 0.2 V.
- [ ] Press `TARE`. `Current` reads about 0 A.
- [ ] `MOSFET` and `Heatsink` read room temperature, and each rises when you warm that sensor with a finger.
- [ ] Unplug one thermistor: red banner within a second. Plug it in again, press `RESET`: `IDLE`.

**ESC is bidirectional (1100 / 1500 / 1900)**

- [ ] With the PSU on and no command sent, the Uno outputs 1500. The ESC plays its ready tone and the motor stands still. **If it keeps beeping, stop here:** the ESC is not in bidirectional mode, and 1500 would be about half throttle.
- [ ] `Manual Control`: `Fwd 25 %` (1600), `RAMP TO TARGET`. The motor turns slowly and `Current` is positive.
- [ ] `Rev 25 %` (1400), `RAMP TO TARGET`. The motor stops, then turns the other way.
- [ ] `Fwd 100 %` (1900) and `Rev 100 %` (1100) both work. `EXIT` stops the motor.

**Emergency stops**, each with the motor at `Fwd 25 %`

- [ ] `Esc` key: motor stops, state `FAULT`, banner shows `SW_ESTOP`, `START` is disabled. `RESET` returns to `IDLE` and the motor stays off.
- [ ] `E-STOP` button: same result.
- [ ] USB cable pulled: motor stops. The Uno loses power and the ESC loses its signal.
- [ ] Physical power cutoff: motor stops, banner shows `VOLTAGE_RANGE`.

`Esc` only works while the app window is active. The software E-STOP sends neutral, only the physical cutoff removes power.

## 3. Running a Test

1. **Connect.** PSU on, choose the port, `Connect`. The Uno restarts and receives the configuration automatically.
2. **Verify the configuration.** `Test Config` must show `Confirmed by controller`. After a change press `APPLY (CFG)`. Enter `Thruster ID`, `ESC` and `Notes`, they are saved with the run.
3. **Zero.** Motor stopped: press `TARE` in the app (current sensor) and the tare button of the digital scale.
4. **Start.** On the `Live Dashboard` select the profile and press `START`. The motor arms for 6.5 s, then ramps up.

   | Profile | Purpose |
   | :--- | :--- |
   | `Profile A` Full Load Endurance | Temperatures under sustained load |
   | `Profile B` Power Repeatability | Performance of Hold 2 compared with Hold 1 |

   Both run the same stages: `ARMING`, `RAMP_UP_1`, `HOLD_1`, `RAMP_DOWN_1`, `RECOVERY`, `RAMP_UP_2`, `HOLD_2`, `RAMP_DOWN_2`. With the defaults this takes 62.5 s.
5. **Record thrust in both holds.** When `HOLD_1` begins, the cursor jumps to the `Manual scale` input. Choose `g` or `kgf`, type the value, press **Enter**. Repeat in `HOLD_2`. The reading is stored in the stage that is active when you press Enter, so do it before the hold ends. If 15 s is too short, increase `Hold 1` and `Hold 2`.
6. **Review.** Press `Open in Sessions`. `Hold 1 vs Hold 2` compares thrust, thrust drop, efficiency (g/W), current, power and MOSFET temperature. A missed or wrong reading can be entered under `Scale readings`, then `Save readings`.

### Files

Every run is saved automatically, also after a fault or an E-STOP:

```text
gui/logs/
  run_20261226_224205_profileB.csv      raw data, 10 rows per second
  run_20261226_224205_profileB/         report folder (Open report)
    data.csv                            copy of the raw data
    config.json                         configuration, thruster, ESC, result
    summary.txt                         result and Hold 1 / Hold 2 table
    thermal.png  electrical.png  power_pwm.png
```

Change readings only in the app. It updates the CSV and the report together.

### Defaults and limits

| `Test Config` field | Default | Allowed |
| :--- | :--- | :--- |
| `Minimum` / `Neutral` / `Maximum` | 1100 / 1500 / 1900 us | 1000 to 2000 us |
| `Ramp rate` | 100 us/s | 1 to 1000 us/s |
| `Hold 1` / `Recovery` / `Hold 2` | 15.0 / 10.0 / 15.0 s | |
| `MOSFET temperature` | 80.0 C | up to 120 C |
| `Heatsink temperature` | 70.0 C | up to 100 C |
| `Current, either direction` | 15.0 A | up to 30 A |
| `Thrust measurement` | `Manual scale` | |

Bus voltage must stay within 9.0 to 12.4 V (15k / 10k divider, 12 V PSU only).

## 4. Special Note: Underwater ESC Test (30A Hardware, EMAX 20A Firmware)

The ESC under test is a 30A board flashed with EMAX 20A firmware. **Watch the MOSFET curve for the whole run.** BLHeli has no EMAX 30A target, and its three "20A" targets are not interchangeable:

| BLHeli target | MCU | FET switching delay N / P (values from the BLHeli source) |
| :--- | :--- | :--- |
| `EMAX_20A` | F330 | 8 / 10 |
| `EMAX_Nano_20A` | F330 | 3 / 5 |
| `EMAX_Lightning_20A` | F390 | 0 / 0, handled by the gate driver |

If the delay is too short for the board, both MOSFETs of a phase conduct at the same time for a moment. The ESC then heats up even at low throttle.

**Before the test**

- [ ] Read the target name in BLHeliSuite and write it into the `ESC` field, so it is stored with every run.
- [ ] For the first loaded run set `MOSFET temperature` to 60.0, `Maximum` to 1700, and `Hold 1` and `Hold 2` to 5.0. Raise them step by step. These are suggested starting values, not measured limits.

**Press `Esc` if**

- the MOSFET warms up at neutral, or keeps climbing at `Fwd 25 %` without levelling off,
- the MOSFET curve pulls away from the heatsink curve much faster than in earlier runs,
- the current is higher than in earlier runs at the same PWM.

**Keep in mind**

- Water cools the heatsink, so `Heatsink` can look normal while the MOSFETs overheat. The MOSFET sensor is the one that counts.
- Do not rely on a thermal protection inside the ESC. With firmware from another board its threshold is unverified.
- Compare `MOSFET rise` of Hold 1 and Hold 2. A clearly larger rise in Hold 2 means the ESC does not recover in the pause.

## 5. Fault Codes

After any fault the output goes to neutral and stays locked. Remove the cause, then press `RESET`. The motor never restarts by itself. Masks add up: `0x0048` is `OVERTEMP_MOSFET` and `VOLTAGE_RANGE`.

| Bit | Mask | Fault | Cause | What to do |
| :--- | :--- | :--- | :--- | :--- |
| 0 | `0x0001` | `SW_ESTOP` | `E-STOP` or `Esc` pressed | Make sure the bench is safe |
| 1 | `0x0002` | `HW_ESTOP` | E-stop switch pressed or its wire broken (only if enabled) | Release the switch, check D2 and GND |
| 2 | `0x0004` | `COMM_TIMEOUT` | No command from the PC for 1.5 s while the motor was active | Check the USB cable, restart the app |
| 3 | `0x0008` | `OVERTEMP_MOSFET` | MOSFET limit reached | Let it cool down, then find out why (section 4) |
| 4 | `0x0010` | `OVERTEMP_HEATSINK` | Heatsink limit reached | Let it cool down, improve the cooling |
| 5 | `0x0020` | `OVERCURRENT` | Current limit reached, in either direction | Check for a blocked propeller, lower `Maximum` |
| 6 | `0x0040` | `VOLTAGE_RANGE` | Bus voltage outside 9.0 to 12.4 V | PSU off or set too high, check the divider |
| 7 | `0x0080` | `SENSOR_VOLTAGE` | No valid voltage at START | Same as `VOLTAGE_RANGE` |
| 8 | `0x0100` | `SENSOR_CURRENT` | ACS712 output below 0.3 V or above 4.7 V | Check VCC, OUT and GND of the ACS712 |
| 9 | `0x0200` | `SENSOR_MOSFET_NTC` | MOSFET thermistor open, shorted or not plausible | Check the cable to A2 |
| 10 | `0x0400` | `SENSOR_HEATSINK_NTC` | Heatsink thermistor open, shorted or not plausible | Check the cable to A3 |
| 11 | `0x0800` | `SENSOR_THRUST` | HX711 not answering (only with a load cell) | Not used now. Set `Thrust measurement` to `Manual scale` |

### Other problems

| Symptom | Solution |
| :--- | :--- |
| `No serial port found` | Plug in the Uno, press `Refresh`. Clones need the CH340 driver |
| Port cannot be opened | Close the Arduino IDE, the serial monitor, or a second copy of the app |
| `No reply to PING` | Wrong port, or the firmware is not flashed |
| Red `VOLTAGE_RANGE` banner after connecting | The PSU was off. Switch it on, press `RESET` |
| `RESET refused, the cause is still present` | The banner names the cause. Fix it first |
| `g/W` shows `--` | Power below 5 W, no meaningful efficiency |
