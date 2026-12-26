# Thruster Test Bench — Serial Communication Protocol (v1.1)

## 1. Transport Layer
- **Baud Rate:** `115200 bps` (8N1, no flow control)
- **Framing:** ASCII text lines terminated by `\n` (`\r` ignored)
- **Max Line Length:** `95` characters before `\n` (RX), `128 bytes` (TX). A longer line is answered with `ERR,RX,LINE_TOO_LONG` and ignored up to its `\n`.
- **Telemetry Rate:** `10 Hz` (`100 ms` period)
- **Heartbeat Watchdog:** PC must send `HB` at least every `500 ms`. Firmware trips `FAULT_COMM_TIMEOUT` if no valid frame arrives within `1500 ms` while armed/running.
- **Hardware Watchdog:** if the firmware hangs, the MCU resets after about `2 s`. It then sends `EVT,BOOT,READY` and stays in `IDLE`; a test is never resumed.
- **Numbers:** every numeric field must be a plain non-negative number. Empty fields, signs, spaces and trailing characters are rejected.

---

## 2. Host (PC GUI) -> Controller (Arduino) Commands

| Command | Format | Description |
| :--- | :--- | :--- |
| **Ping** | `PING` | Handshake check. Returns `ACK,PING,v1.1`. |
| **Heartbeat** | `HB` | Resets communication watchdog timer (no ACK to keep bus clean). |
| **Configure** | `CFG,<minUs>,<neuUs>,<maxUs>,<rampUsPerSec>,<hold1Ms>,<recovMs>,<hold2Ms>,<maxMosfetC>,<maxHeatsinkC>,<maxCurrentA>,<thrustMode>` | Updates runtime test & safety parameters (not while `ARMING`, `RUNNING` or `MANUAL`). The ESC output moves to the new neutral at once. `thrustMode`: `0=NONE`, `1=HX711`, `2=DIGITAL_SCALE` (default, the reading is typed in the PC app). |
| **Start Profile** | `START,<profileId>` | Runs pre-test sensor checks, arms ESC, and executes profile (`0=PROFILE_A_ENDURANCE`, `1=PROFILE_B_REPEATABILITY`). |
| **Manual PWM** | `MANUAL,<pulseUs>` | Runs pre-test sensor checks when entered from `IDLE`/`COMPLETED`, then ramps to `pulseUs` at the configured ramp rate. A value outside `minUs..maxUs` is rejected, not clamped. Does not run the ESC arming sequence. |
| **Exit Manual** | `EXIT` | Leaves `MANUAL`: ESC goes to the configured neutral at once, state returns to `IDLE`. |
| **Tare Sensors** | `TARE` | Zeroes the current sensor and, in `HX711` mode, the load cell. Not while `ARMING`, `RUNNING` or `MANUAL`. Keep the load still: the reply comes when the tare ends, after about `1 s`. |
| **Emergency Stop** | `STOP` | Immediate software E-STOP: drives ESC to the configured neutral and latches `FAULT_SW_ESTOP`. Send it as `\nSTOP\n`, so that a half-received line before it cannot hide it. |
| **Reset Fault** | `RESET` | Clears latched faults and returns to `IDLE` **only** if all safety conditions are currently healthy. |

### CFG limits

`minUs < neuUs < maxUs` is required, and the firmware enforces these ceilings (`Config::HardLimits`):

| Field | Allowed |
| :--- | :--- |
| `minUs`, `neuUs`, `maxUs` | `1000` to `2000` us |
| `rampUsPerSec` | `1` to `1000` |
| `maxMosfetC` | above `0`, up to `120` |
| `maxHeatsinkC` | above `0`, up to `100` |
| `maxCurrentA` | above `0`, up to `30` |

### Neutral and arming

`neuUs` must match the ESC mode, because STOP, faults, timeouts and recovery all output it: the center (about `1500`) for a **bidirectional** ESC, a zero-throttle value (about `1000` to `1050`) for a **forward-only** one. On a forward-only ESC `1500` is about half throttle.

Arming after `START`: `neuUs` for `5 s`, `544 us` (zero throttle) for `0.5 s`, `neuUs` for `1 s`, then the ramp.

---

## 3. Controller (Arduino) -> Host (PC GUI) Frames

### A. Telemetry Frame (`TEL`, 10 Hz)
```text
TEL,<timestampMs>,<stateId>,<stageId>,<pwmUs>,<voltageV>,<currentA>,<mosfetTempC>,<heatsinkTempC>,<thrustG>,<faultMask>
```
A reading that is disabled, disconnected or out of range is sent as `-999.0`. `thrustG` is always `-999.0` while the firmware is built with `ENABLE_HX711_THRUST_SENSOR = false`, which is the default. `faultMask` is decimal here.

| `stateId` | State | | `stageId` | Stage |
| :--- | :--- | :--- | :--- | :--- |
| `0` | `IDLE` | | `0` | `NONE` |
| `1` | `PRE_CHECK` (not used) | | `1` | `RAMP_UP_1` |
| `2` | `ARMING` | | `2` | `HOLD_1` |
| `3` | `RUNNING` | | `3` | `RAMP_DOWN_1` |
| `4` | `MANUAL` | | `4` | `RECOVERY` |
| `5` | `COMPLETED` | | `5` | `RAMP_UP_2` |
| `6` | `FAULT` | | `6` | `HOLD_2` |
| | | | `7` | `RAMP_DOWN_2` |

### B. Replies (`ACK`, `ERR`)
```text
ACK,<command>[,<info>]
ERR,<command>,<reason>
```

| Reason | Sent for | Meaning |
| :--- | :--- | :--- |
| `INVALID_ARG` | `START`, `MANUAL`, `CFG` | A field is missing or is not a valid number. |
| `INVALID_ARG_COUNT` | `CFG` | Not exactly 11 fields. |
| `INVALID_PROFILE` | `START` | Unknown profile ID. |
| `INVALID_THRUST_MODE` | `CFG` | Unknown thrust mode. |
| `INVALID_RANGE` | `CFG` | `minUs < neuUs < maxUs` is not met, or the ramp rate is `0`. |
| `OUT_OF_LIMITS` | `CFG` | A value exceeds the firmware ceilings. |
| `OUT_OF_RANGE` | `MANUAL` | Pulse outside the configured `minUs..maxUs`. |
| `PRECHECK_FAILED` | `START`, `MANUAL` | A required sensor is not valid or a fault is latched. Followed by `EVT,FAULT` with the blocking bits. |
| `FAULT_LATCHED` | `MANUAL` | Send `RESET` first. |
| `BUSY` | `CFG`, `START`, `MANUAL`, `TARE` | Not possible in the current state, or a tare is in progress. |
| `INVALID_STATE` | `START` | Only possible from `IDLE` or `COMPLETED`. |
| `NOT_IN_MANUAL` | `EXIT` | The state is not `MANUAL`. |
| `FAILED` | `TARE` | A sensor is disconnected or not ready. |
| `ACTIVE_FAULT` | `RESET` | The cause is still present. Followed by `EVT,FAULT`. |
| `LINE_TOO_LONG` | `RX` | Line dropped. |
| `UNKNOWN` | `CMD` | Unknown command. |

### C. Events (`EVT`)

| Event | Meaning |
| :--- | :--- |
| `EVT,BOOT,READY` | The controller (re)started. If it arrives during a test, the test was lost. |
| `EVT,STAGE,<stageId>` | The profile entered this stage (`1` to `7`, table above). |
| `EVT,COMPLETE,DONE` | The profile finished; the state is now `COMPLETED`. |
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

The defaults require every sensor except the load cell, so a fault can already be latched right after boot (for example `VOLTAGE_RANGE` while the battery is off). Send `CFG`, then `RESET`.
