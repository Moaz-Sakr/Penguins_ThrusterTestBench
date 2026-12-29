# Thruster Test Bench: Hardware Blueprint

Wiring reference for the Arduino Uno controller. All pins and values come from `firmware/include/TestBenchConfig.h`. If you change the hardware, change that file too and flash the board again.

## 1. Pinout (Arduino Uno)

| Uno pin | Constant | Type | Connects to | Status |
| :--- | :--- | :--- | :--- | :--- |
| **D9** | `ESC_PWM` | Servo pulse out | ESC signal wire (white or yellow) | Active |
| **A0** | `VOLTAGE_ADC` | Analog in | Middle point of the voltage divider | Active |
| **A1** | `CURRENT_ADC` | Analog in | ACS712 `OUT` | Active |
| **A2** | `NTC_MOSFET_ADC` | Analog in | Middle point of the MOSFET thermistor divider | **Not installed**, `ENABLE_MOSFET_TEMP_SENSOR = false` |
| **A3** | `NTC_HEATSINK_ADC` | Analog in | Middle point of the heatsink thermistor divider | **Not installed**, `ENABLE_HEATSINK_TEMP_SENSOR = false` |
| **D2** | `HW_ESTOP_INPUT` | `INPUT_PULLUP` | NC switch contact to GND. HIGH = pressed or broken wire | **Ignored** until `ENABLE_HW_ESTOP_PIN = true` |
| **D4** | `HX711_DOUT` | `INPUT_PULLUP` | HX711 `DT` | Optional, disabled |
| **D5** | `HX711_SCK` | Digital out | HX711 `SCK` | Optional, disabled |
| **5V** | | Supply out | ACS712 `VCC`, both thermistor dividers | Active |
| **GND** | | Ground | Sensor grounds, ESC signal GND | Active |
| **USB** | | Power and data | PC, 115200 baud | Active |

Leave **D0/D1** free (USB serial). **D10** has no `analogWrite()`, because the Servo library uses Timer1.

HX711: `ENABLE_HX711_THRUST_SENSOR = false`. Thrust is read on a digital scale and typed into the app. Leave D4 and D5 open.
To use a load cell later: wire it, set the flag to `true`, calibrate `scaleFactor` with a known mass, flash, and choose `Load cell + HX711` in `Test Config`. All profiles, reports and exports work with both methods.

**D3** (`INT1`) is free. It is the pin for an RPM sensor, which is not implemented yet.

## 2. Wiring Diagram

```text
POWER PATH (thick wires)

 AC MAINS --[48 V supply]--[BUCK 48 V -> 12 V]--> 12 V (+) and (-)

                                                                   +-------+
 12 V (+) --[FUSE]--[EMERGENCY CUTOFF]-+-- IP+ [ACS712-30A] IP- ---| (+)   |
                                       |                           |  ESC  |=== 3 wires === THRUSTER
                                      VBUS                         |       |
 12 V (-) ---------------------------------------------------------| (-)   |
                                                                   +-------+


SIGNAL PATH (thin wires)                           ARDUINO UNO
                                                 +-------------+
 VBUS --[15k]--+--[10k]-- GND                    |             |
               +-------------------------------->| A0          |
                                                 |             |
 ACS712 OUT ---+-------------------------------->| A1          |
               +--[100k]-- GND                   |             |
                                                 |             |
 5V --[10k]--+--[NTC MOSFET]-- GND               |             |
             +---------------------------------->| A2          |
                                                 |             |
 5V --[10k]--+--[NTC HEATSINK]-- GND             |             |
             +---------------------------------->| A3          |
                                                 |             |
 GND --[E-STOP, NC contact]--------------------->| D2          |
                                                 |             |
 ESC signal (white/yellow) <---------------------| D9          |
 ESC GND (black/brown) --------------------------| GND         |
 ESC BEC 5V (red)     NOT CONNECTED, insulated   |             |
                                                 |             |
 ACS712 VCC, both NTC dividers <-----------------| 5V          |
 ACS712 GND, divider GND, NTC GND ---------------| GND         |
                                                 |             |
 PC <===================== USB =================>| USB         |
                                                 +-------------+
```

- **48 V side:** it ends at the Buck input. Never connect it to the ESC, the divider or the Uno.
- **Buck output:** set it to **12.0 V** with a multimeter before the ESC is connected. Some Buck converters pass their full input voltage when they fail. The firmware then stops the motor, but it cannot protect the ESC and the Uno. Prefer a converter with overvoltage protection.

- **Emergency cutoff:** a switch that breaks the ESC supply itself. The software E-STOP only sends neutral and does not replace it. Because VBUS is taken after the switch, opening it also latches `VOLTAGE_RANGE`, so the motor stays locked when power returns.
- **Fuse:** not above the rating of the wiring and connectors. The ESC is rated 30 A continuous.
- **Resistor position:** mount the divider resistors and the 100k at the Uno end. A broken cable then pulls the pin to a value the firmware detects. A floating pin can look like a valid reading.

## 3. Voltage Divider (A0)

`Vbus = Vpin x (Rtop + Rbottom) / Rbottom`. The pin must never exceed the 5V pin of the Uno.

| Rtop (to VBUS) | Rbottom (to GND) | Highest reading | 12.0 V gives | Status |
| :--- | :--- | :--- | :--- | :--- |
| **15k** | **10k** | **12.5 V** | **4.80 V** | **Installed, the firmware expects this one** |
| 30k (2 x 15k in series) | 10k | 20.0 V | 3.00 V | Alternative with more reserve |

The firmware accepts **9.0 to 12.4 V**. Outside of it the motor stops, the bench is disarmed, and ARM is blocked.

> **This divider has little reserve above 12 V. Measure two values before the first test:**
>
> 1. **Buck output: 12.0 V.** Above 12.4 V ARM is blocked, and from 12.5 V on the reading does not rise any more. Both runs of 27 December 2026 show exactly 12.50 V without load, so the voltage was at or above that.
> 2. **5V pin of the Uno: 4.84 V or more**, with USB connected. The reading rises when this voltage is lower: at 4.80 V a Buck output of 12.0 V already reads 12.5 V.
>
> Enter the 5V pin in `ADC_VREF_VOLTS` for exact readings. Below 4.97 V also set `maxValidVolts` to 2.48 times this value, here and in `VOLTAGE_RANGE_V` of `gui/protocol.py`.

Do not widen the limits to get rid of the fault. The lower one stops the test when the power is cut, so the motor cannot start again by itself when it returns.

**Changing to 30k / 10k**, if one of the two values cannot be reached:

1. Power off, add a second 15k in series between VBUS and the first one.
2. In `VOLTAGE_DIVIDER` (`firmware/include/TestBenchConfig.h`) set `rTopOhms` to `30000.0f` and `maxValidVolts` to `13.0f`.
3. In `gui/protocol.py` set `VOLTAGE_RANGE_V = (9.0, 13.0)` and `VOLTAGE_CEILING_V = 20.0`.
4. Flash the firmware, and rebuild the `.exe` if you use it.

The build stops with an error if `maxValidVolts` is higher than the divider can measure.

## 4. Current Sensor ACS712-30A (A1)

| ACS712 | Connects to |
| :--- | :--- |
| `VCC` | Uno 5V |
| `GND` | Uno GND |
| `OUT` | A1, plus 100k from A1 to GND at the Uno |
| `IP+` | Emergency cutoff (supply side) |
| `IP-` | ESC (+) |

`I = (Vpin - Vzero) / 0.066`. Zero is measured at boot and by `TARE`, so the motor must be stopped at both times.

| Current | -5 A | 0 A | +5 A | +10 A | +15 A | +30 A |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `OUT` | 2.17 V | 2.50 V | 2.83 V | 3.16 V | 3.49 V | 4.48 V |

**Polarity check:** run the motor slowly in Manual Control. `Current` must be positive. If it is negative, switch the power off and swap `IP+` and `IP-`, or set `invertPolarity = true` in `CURRENT_SENSOR`. The overcurrent shutdown works in both directions either way.

`OUT` below 0.3 V or above 4.7 V is reported as `SENSOR_CURRENT`. For a 20 A module set `sensitivityVPerA` to `0.100`.

## 5. Thermistors 10k NTC (A2, A3)

> **Not installed yet, so there is no temperature shutdown.** After wiring them, set `ENABLE_MOSFET_TEMP_SENSOR` and
> `ENABLE_HEATSINK_TEMP_SENSOR` to `true` in `TestBenchConfig.h` and flash the firmware. Leave A2 and A3 open until then.

Per sensor: `5V -- 10k -- pin -- NTC -- GND` (`ntcToGnd = true`, Beta 3950).

| Temperature | 10 C | 25 C | 40 C | 60 C | 80 C | 100 C |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| NTC resistance | 20.2k | 10.0k | 5.3k | 2.5k | 1.27k | 0.70k |
| Pin voltage | 3.34 V | 2.50 V | 1.73 V | 1.00 V | 0.56 V | 0.33 V |

- **Mounting:** MOSFET sensor directly on a MOSFET, heatsink sensor on the heatsink. Use thermal adhesive and insulate the leads, the MOSFET tabs carry supply or motor voltage.
- **Underwater:** seal both leads up to the cable. Water between them lowers the resistance, and the reading becomes too hot.
- **Broken wire or short circuit:** reported as `SENSOR_MOSFET_NTC` or `SENSOR_HEATSINK_NTC`.

## 6. Power and Grounding Rules

1. **Never connect the red BEC wire (5 V) of the ESC to the Uno while USB is connected.** Two 5 V sources would feed each other and can damage the USB port. Pull the red pin out of the servo connector and insulate it. The Uno runs from USB.
2. **Common ground is mandatory** between the Uno, all sensors and the ESC signal ground. Without it the ESC does not see valid pulses.
3. **One connection only** between Uno GND and the power ground: the ESC signal GND wire. A second wire to 12 V (-) lets motor current flow through the Uno ground.
4. **ESC (-) first on, last off.** With (+) connected and (-) open, the motor current returns through the Uno and the USB cable.
5. Keep the thick power and motor wires away from the sensor cables.
6. The Buck converter must deliver more than the current limit set in the app (15.0 A by default). If it cannot, lower the limit below its rating. Measured so far: 8.5 A peak at 1900 us, with the voltage falling from 12.5 V or more to about 11.6 V.

## 7. Checks Before the First Power-Up

Power off, multimeter:

- [ ] No short between 12 V (+) and (-).
- [ ] VBUS cable unplugged at the divider: 10k from A0 to GND, 15k from A0 to the open cable terminal.
- [ ] Red ESC wire not connected to the Uno.
- [ ] E-stop contact closed when released, open when pressed.

Buck on, ESC and divider not connected:

- [ ] Buck output set to 12.0 V. The 48 V side touches nothing but the Buck input.

USB connected, Buck off:

- [ ] Uno 5V pin at 4.84 V or more, and entered in `ADC_VREF_VOLTS`.
- [ ] A1 about 2.5 V. With thermistors: A2 and A3 about 2.5 V at 25 C.

Buck on, everything connected:

- [ ] A0 about 4.80 V at 12.0 V. `Bus voltage` in the app matches the multimeter.

## 8. Values to Confirm on This Bench

| Constant | Now | Confirm |
| :--- | :--- | :--- |
| Buck output | 12.0 V | Multimeter, without load and at full power |
| `rTopOhms`, `rBottomOhms` | 15000, 10000 | Measured resistor values |
| `ADC_VREF_VOLTS` | 5.0 | Measured voltage of the Uno 5V pin |
| `sensitivityVPerA` | 0.066 | Print on the ACS712 chip: 30A |
| `betaCoefficient` | 3950 | Thermistor datasheet, once they are bought |
| `ENABLE_HW_ESTOP_PIN` | `false` | Set `true` and flash after wiring D2 |
