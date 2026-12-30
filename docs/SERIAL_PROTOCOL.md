# Thruster Test Bench — Serial Communication Protocol (v1.3)

## 1. Transport Layer
- **Baud Rate:** `115200 bps` (8N1, no flow control)
- **Framing:** ASCII text lines terminated by `\n` (`\r` ignored)
- **Version:** the app connects only when `PING` returns `v1.3`. App and firmware of different versions do not work together.
- **Max Line Length:** `111` characters before `\n` (RX), `128 bytes` (TX). A longer line is answered with `ERR,RX,LINE_TOO_LONG` and ignored up to its `\n`.
- **Telemetry Rate:** `10 Hz` (`100 ms` period)
- **Heartbeat Watchdog:** PC must send `HB` at least every `500 ms`. Firmware trips `COMM_TIMEOUT` if no valid frame arrives within `1500 ms` from `ARM` on, also while the motor stands still. A fault always disarms.
- **Hardware Watchdog:** if the firmware hangs, the MCU resets after about `2 s`. It then sends `EVT,BOOT,READY` and stays in `DISARMED`; a test is never resumed.
- **Numbers:** every numeric field must be a plain non-negative number. Empty fields, signs, spaces and trailing characters are rejected.

---

## 2. Host (PC GUI) -> Controller (Arduino) Commands

| Command | Format | Description |
| :--- | :--- | :--- |
| **Ping** | `PING` | Handshake check. Returns `ACK,PING,v1.3`. |
| **Heartbeat** | `HB` | Resets communication watchdog timer (no ACK to keep bus clean). |
| **Configure** | `CFG,<minUs>,<neuUs>,<maxUs>,<rampUsPerSec>,<hold1Ms>,<recovMs>,<hold2Ms>,<maxMosfetC>,<maxHeatsinkC>,<maxCurrentA>,<thrustMode>,<endurUs>,<endurMs>,<recovUs>` | Exactly 14 fields. Updates runtime test & safety parameters (not while `ARMING`, `RUNNING` or `MANUAL`). The ESC output moves to the new neutral at once, and a changed neutral disarms. `thrustMode`: `0=NONE`, `1=HX711`, `2=DIGITAL_SCALE` (default, the reading is typed in the PC app). |
| **Sweep** | `SWEEP,<startUs>,<endUs>,<stepUs>,<holdMs>,<reverse>` | The steps of Profile C, exactly 5 fields (not while `ARMING`, `RUNNING` or `MANUAL`). `reverse`: `0` = forward only, `1` = the same steps mirrored around neutral follow. |
| **Arm** | `ARM` | Only from `DISARMED`. Runs the sensor checks and then the ESC arming sequence once (see below). The state goes `ARMING`, then `IDLE` = armed. |
| **Disarm** | `DISARM` | Always accepted. Neutral at once and `DISARMED`, also in the middle of a test. A latched fault stays latched. |
| **Start Profile** | `START,<profileId>` | Needs an armed bench at rest (`IDLE` or `COMPLETED`). Runs the sensor checks, checks the settings of this profile, and starts at once (`0` = Profile A, `1` = Profile B, `2` = Profile C, see below). |
| **Manual PWM** | `MANUAL,<pulseUs>` | Needs an armed bench. Runs pre-test sensor checks when entered from `IDLE`/`COMPLETED`, then ramps to `pulseUs` at the configured ramp rate. A value outside `minUs..maxUs` is rejected, not clamped. |
| **Exit Manual** | `EXIT` | Leaves `MANUAL`: ESC goes to the configured neutral at once, state returns to `IDLE` (still armed). |
| **Tare Sensors** | `TARE` | Zeroes the current sensor and, in `HX711` mode, the load cell. Not while `ARMING`, `RUNNING` or `MANUAL`. Keep the load still: the reply comes when the tare ends, after about `1 s`. |
| **Calibrate Zero** | `CAL_ZERO` | Step 1, nothing on the load cell. Averages 25 raw readings and uses them as 0 g. Returns `ACK,CAL_ZERO,<rawZero>` after about `2.5 s`. |
| **Calibrate Weight** | `CAL_WEIGHT,<grams>` | Step 2, known weight on the load cell, above `0`, up to `50000`. Averages 25 raw readings, computes `(raw - rawZero) / grams` with its sign and saves it in the EEPROM. Returns `ACK,CAL_WEIGHT,<scaleFactor>` in counts/g after about `2.5 s`. A refused weight keeps the old factor. |
| **Reset Calibration** | `CAL_RESET` | Deletes the saved factor and uses `scaleFactor` of `TestBenchConfig.h` again. Returns `ACK,CAL_RESET,<scaleFactor>`. |
| **Emergency Stop** | `STOP` | Immediate software E-STOP: drives ESC to the configured neutral, latches `SW_ESTOP` and disarms. Send it as `\nSTOP\n`, so that a half-received line before it cannot hide it. |
| **Reset Fault** | `RESET` | Clears latched faults and returns to `DISARMED` **only** if all safety conditions are currently healthy. |

The three `CAL_` commands work only in `DISARMED` and in `HX711` mode. `ARM`, `START`, `MANUAL` and `TARE` answer `BUSY` until the reply is sent. The saved factor (EEPROM address 0, 7 bytes with magic number and checksum) survives a power cut and a new upload. The zero point is only kept in RAM: send `TARE` after every boot.

### Profiles

| Profile | Stages | Uses |
| :--- | :--- | :--- |
| `0` Profile A, continuous endurance | `1` ramp to `endurUs`, `2` hold, `3` ramp to neutral | `endurUs`, `endurMs` |
| `1` Profile B, cyclic load | `1` ramp to `maxUs`, `2` hold, `3` ramp to `recovUs`, `4` recovery, `5` ramp to `maxUs`, `6` hold, `7` ramp to neutral | `maxUs`, `hold1Ms`, `recovUs`, `recovMs`, `hold2Ms` |
| `2` Profile C, performance sweep | `8` ramp to the step, `9` hold, for every step from `startUs` to `endUs`; then `8` ramp to neutral. With `reverse`: `10` pause of 3 s at neutral, the mirrored steps (`2 x neuUs - step`), `8` ramp to neutral | `SWEEP` |

In stage `9` the `pwmUs` of the telemetry identifies the step. `endUs` is reached only if the steps hit it exactly.

### CFG limits

`minUs < neuUs < maxUs` is required, otherwise the reply is `INVALID_RANGE`. The firmware also enforces these ceilings (`Config::HardLimits`):

| Field | Allowed |
| :--- | :--- |
| `minUs`, `neuUs`, `maxUs` | `1000` to `2000` us |
| `rampUsPerSec` | `1` to `1000` |
| `maxMosfetC` | above `0`, up to `120` |
| `maxHeatsinkC` | above `0`, up to `100` |
| `maxCurrentA` | above `0`, up to `30` |
| `stepUs` (`SWEEP`) | `10` to `500` us |
| `holdMs` (`SWEEP`) | `2000` to `60000` ms |

The values of a single profile are checked at its `START`, not before. A wrong value of a profile that is not used never blocks a test, and it never reaches the ESC. The reply is `INVALID_PROFILE_CFG` unless:

- Profile A: `neuUs < endurUs <= maxUs`
- Profile B: `neuUs <= recovUs < maxUs` (`recovUs = neuUs` stops the motor during the recovery)
- Profile C: `neuUs < startUs <= endUs <= maxUs`, and with `reverse` the mirrored last step must not be below `minUs`

### Neutral and arming

`neuUs` must match the ESC mode, because STOP, faults and timeouts all output it: the center (about `1500`) for a **bidirectional** ESC, a zero-throttle value (about `1000` to `1050`) for a **forward-only** one. On a forward-only ESC `1500` is about half throttle.

`ARM` runs this sequence once: `neuUs` for `5 s`, `544 us` (zero throttle) for `0.5 s`, `neuUs` for `1 s`. After that the bench stays armed for any number of tests and manual runs.

It is disarmed by: boot or reset of the Uno, `DISARM`, `STOP`, any fault (including `VOLTAGE_RANGE` when the power is cut and `COMM_TIMEOUT` when the PC is gone), and a `CFG` with another `neuUs`. The app sends `DISARM` when it connects and when it disconnects.

In `DISARMED` the Uno still outputs `neuUs`, so the ESC keeps its signal. It is a lock in the firmware, not a power cutoff.

---

## 3. Controller (Arduino) -> Host (PC GUI) Frames

### A. Telemetry Frame (`TEL`, 10 Hz)
```text
TEL,<timestampMs>,<stateId>,<stageId>,<pwmUs>,<voltageV>,<currentA>,<mosfetTempC>,<heatsinkTempC>,<thrustG>,<faultMask>
```
A reading that is disabled, disconnected or not plausible is sent as `-999.0`. `voltageV` is the exception: a voltage below the 9.0 V limit is sent as measured, together with the `VOLTAGE_RANGE` bit. Both temperatures are `-999.0` while the thermistors are switched off in the firmware, which is the default. `thrustG` is always `-999.0` while the firmware is built with `ENABLE_HX711_THRUST_SENSOR = false`, which is the default. `faultMask` is decimal here.

| `stateId` | State | | `stageId` | Stage |
| :--- | :--- | :--- | :--- | :--- |
| `0` | `IDLE` (armed, at rest) | | `0` | `NONE` |
| `1` | `PRE_CHECK` (not used) | | `1` | `RAMP_UP_1` |
| `2` | `ARMING` | | `2` | `HOLD_1` |
| `3` | `RUNNING` | | `3` | `RAMP_DOWN_1` |
| `4` | `MANUAL` | | `4` | `RECOVERY` |
| `5` | `COMPLETED` (still armed) | | `5` | `RAMP_UP_2` |
| `6` | `FAULT` | | `6` | `HOLD_2` |
| `7` | `DISARMED` | | `7` | `RAMP_DOWN_2` |
| | | | `8` | `SWEEP_RAMP` |
| | | | `9` | `SWEEP_HOLD` |
| | | | `10` | `SWEEP_PAUSE` |

### B. Replies (`ACK`, `ERR`)
```text
ACK,<command>[,<info>]
ERR,<command>,<reason>
```

| Reason | Sent for | Meaning |
| :--- | :--- | :--- |
| `INVALID_ARG` | `START`, `MANUAL`, `CFG`, `SWEEP`, `CAL_WEIGHT` | A field is missing or is not a valid number. |
| `INVALID_ARG_COUNT` | `CFG`, `SWEEP` | Not exactly 14 fields, or 5 for `SWEEP`. |
| `INVALID_PROFILE` | `START` | Unknown profile ID. |
| `INVALID_THRUST_MODE` | `CFG` | Unknown thrust mode. |
| `INVALID_RANGE` | `CFG` | `minUs < neuUs < maxUs` is not met, or the ramp rate is `0`. |
| `OUT_OF_LIMITS` | `CFG`, `SWEEP` | A value exceeds the firmware ceilings. |
| `OUT_OF_RANGE` | `MANUAL` | Pulse outside the configured `minUs..maxUs`. |
| `NOT_ARMED` | `START`, `MANUAL` | Send `ARM` first. |
| `INVALID_PROFILE_CFG` | `START` | A setting of this profile is outside its range (see CFG limits). |
| `PRECHECK_FAILED` | `ARM`, `START`, `MANUAL` | A required sensor is not valid or a fault is latched. Followed by `EVT,FAULT` with the blocking bits. |
| `FAULT_LATCHED` | `MANUAL` | Send `RESET` first. |
| `BUSY` | `CFG`, `SWEEP`, `ARM`, `START`, `MANUAL`, `TARE`, `CAL_*` | Not possible in the current state, or a tare or calibration is in progress. |
| `INVALID_STATE` | `ARM`, `START` | `ARM` is only possible from `DISARMED`, `START` only from `IDLE` or `COMPLETED`. |
| `NOT_IN_MANUAL` | `EXIT` | The state is not `MANUAL`. |
| `FAILED` | `TARE`, `CAL_ZERO`, `CAL_WEIGHT` | A sensor is disconnected or not ready. |
| `NOT_DISARMED` | `CAL_*` | Send `DISARM`, or `RESET` after a fault. |
| `NOT_HX711_MODE` | `CAL_*` | `thrustMode` of `CFG` is not `1`. |
| `NO_LOAD_CELL` | `CAL_*` | The firmware is built with `ENABLE_HX711_THRUST_SENSOR = false`. |
| `INVALID_WEIGHT` | `CAL_WEIGHT` | `0`, or above `50000` g. |
| `NO_ZERO` | `CAL_WEIGHT` | Send `CAL_ZERO` first. It is lost at a restart and when the HX711 is unplugged. |
| `NO_LOAD` | `CAL_WEIGHT` | Less than 1000 counts away from the zero point, no weight detected. |
| `OVERLOAD` | `CAL_ZERO`, `CAL_WEIGHT` | A reading at the end of the 24-bit range: too much load, or an open bridge wire. |
| `NOT_SAVED` | `CAL_WEIGHT` | The EEPROM did not keep the value. |
| `ACTIVE_FAULT` | `RESET` | The cause is still present. Followed by `EVT,FAULT`. |
| `LINE_TOO_LONG` | `RX` | Line dropped. |
| `UNKNOWN` | `CMD` | Unknown command. |

### C. Events (`EVT`)

| Event | Meaning |
| :--- | :--- |
| `EVT,BOOT,READY` | The controller (re)started. If it arrives during a test, the test was lost. |
| `EVT,STAGE,<stageId>` | The profile entered this stage (`1` to `10`, table above). |
| `EVT,COMPLETE,DONE` | The profile finished; the state is now `COMPLETED`, still armed. |
| `EVT,FAULT,0x<mask>` | The latched fault mask changed (hexadecimal). |

### D. Fault bits

| Bit | Mask | Fault |
| :--- | :--- | :--- |
| 0 | `0x0001` | `SW_ESTOP` |
| 1 | `0x0002` | `HW_ESTOP` |
| 2 | `0x0004` | `COMM_TIMEOUT` |
| 3 | `0x0008` | `OVERTEMP_MOSFET` |
| 4 | `0x0010` | `OVERTEMP_HEATSINK` |
| 5 | `0x0020` | `OVERCURRENT` |
| 6 | `0x0040` | `VOLTAGE_RANGE` |
| 7 | `0x0080` | `SENSOR_VOLTAGE` |
| 8 | `0x0100` | `SENSOR_CURRENT` |
| 9 | `0x0200` | `SENSOR_MOSFET_NTC` |
| 10 | `0x0400` | `SENSOR_HEATSINK_NTC` |
| 11 | `0x0800` | `SENSOR_THRUST` |

The defaults require the voltage and the current sensor, so a fault can already be latched right after boot (for example `VOLTAGE_RANGE` while the Buck converter is off). Send `CFG` and `SWEEP`, then `RESET`, then `ARM`.
