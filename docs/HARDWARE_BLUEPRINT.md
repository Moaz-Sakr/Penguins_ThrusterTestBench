# Thruster Test Bench: Hardware Blueprint

Wiring reference for the Arduino Uno controller. All pins and values come from `firmware/include/TestBenchConfig.h`. If you change the hardware, change that file too and flash the board again.

## 1. Pinout (Arduino Uno)

| Uno pin | Constant | Type | Connects to | Status |
| :--- | :--- | :--- | :--- | :--- |
| **D9** | `ESC_PWM` | Servo pulse out | ESC signal wire (white or yellow) | Active |
| **A0** | `VOLTAGE_ADC` | Analog in | Middle point of the voltage divider | Active |
| **A1** | `CURRENT_ADC` | Analog in | ACS712 `OUT` | Active |
| **A2** | `NTC_MOSFET_ADC` | Analog in | Middle point of the MOSFET thermistor divider | Active |
| **A3** | `NTC_HEATSINK_ADC` | Analog in | Middle point of the heatsink thermistor divider | Active |
| **D2** | `HW_ESTOP_INPUT` | `INPUT_PULLUP` | NC switch contact to GND. HIGH = pressed or broken wire | **Ignored** until `ENABLE_HW_ESTOP_PIN = true` |
| **D4** | `HX711_DOUT` | `INPUT_PULLUP` | HX711 `DT` | Optional, disabled |
| **D5** | `HX711_SCK` | Digital out | HX711 `SCK` | Optional, disabled |
| **5V** | | Supply out | ACS712 `VCC`, both thermistor dividers | Active |
| **GND** | | Ground | Sensor grounds, ESC signal GND | Active |
| **USB** | | Power and data | PC, 115200 baud | Active |

Leave **D0/D1** free (USB serial). **D10** has no `analogWrite()`, because the Servo library uses Timer1.

HX711: `ENABLE_HX711_THRUST_SENSOR = false`. Thrust is read on a digital scale and typed into the app. Leave D4 and D5 open.

## 2. Wiring Diagram

```text
POWER PATH (thick wires)
                                                                   +-------+
 PSU (+) --[FUSE]--[EMERGENCY CUTOFF]--+-- IP+ [ACS712-30A] IP- ---| (+)   |
                                       |                           |  ESC  |=== 3 wires === THRUSTER
                                      VBUS                         |       |
 PSU (-) ----------------------------------------------------------| (-)   |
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

- **Emergency cutoff:** a switch that breaks the ESC supply itself. The software E-STOP only sends neutral and does not replace it. Because VBUS is taken after the switch, opening it also latches `VOLTAGE_RANGE`, so the motor stays locked when power returns.
- **Fuse:** not above the rating of the wiring and connectors. The ESC is rated 30 A continuous.
- **Resistor position:** mount the divider resistors and the 100k at the Uno end. A broken cable then pulls the pin to a value the firmware detects. A floating pin can look like a valid reading.

## 3. Voltage Divider (A0)

`Vbus = Vpin x (Rtop + Rbottom) / Rbottom`. The pin must never exceed 5 V.

| Rtop (to +V) | Rbottom (to GND) | Full scale | 12.0 V gives | 16.8 V gives | Use with |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **15k** (installed) | **10k** | **12.5 V** | 4.80 V | **6.72 V, can destroy the Uno** | 12 V PSU only |
| 30k (2 x 15k in series) | 10k | 20.0 V | 3.00 V | 4.20 V | 12 V PSU, 3S, 4S |
| 10k | 3.3k | 20.2 V | 2.98 V | 4.17 V | 12 V PSU, 3S, 4S |

> **WARNING: with 15k / 10k, use the 12 V PSU only. Never connect a 4S LiPo (16.8 V).**
> The firmware accepts 9.0 to 12.4 V. A full 3S LiPo (12.6 V) is also out of range and blocks START.
> Measure the PSU before connecting it: 12.3 V at most.

**Changing to a 4S divider** takes three steps, otherwise every voltage and power reading is wrong:

1. In `VOLTAGE_DIVIDER` (`firmware/include/TestBenchConfig.h`) set the new resistors and limits. Keep the order, the values are matched by position:

   ```cpp
   30000.0f,   // rTopOhms     (10000.0f for the 10k / 3.3k pair)
   10000.0f,   // rBottomOhms  (3300.0f for the 10k / 3.3k pair)
   0.25f,      // filterAlpha
   12.0f,      // minValidVolts: 3.0 V per cell
   17.5f       // maxValidVolts
   ```

2. In `gui/protocol.py` set `VOLTAGE_RANGE_V = (12.0, 17.5)`. Mock mode simulates a 12 V supply and then reports `VOLTAGE_RANGE`.
3. Flash the firmware, and rebuild the `.exe` if you use it.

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
3. **One connection only** between Uno GND and the power ground: the ESC signal GND wire. A second wire to PSU (-) lets motor current flow through the Uno ground.
4. **ESC (-) first on, last off.** With (+) connected and (-) open, the motor current returns through the Uno and the USB cable.
5. Keep the thick power and motor wires away from the sensor cables.
6. Choose a PSU that can deliver more than the current limit set in the app (15.0 A by default).

## 7. Checks Before the First Power-Up

Power off, multimeter:

- [ ] No short between PSU (+) and (-).
- [ ] VBUS cable unplugged at the divider: 10k from A0 to GND, 15k from A0 to the open cable terminal.
- [ ] Red ESC wire not connected to the Uno.
- [ ] E-stop contact closed when released, open when pressed.

USB connected, PSU off:

- [ ] Uno 5V pin measured and entered in `ADC_VREF_VOLTS`.
- [ ] A1 about 2.5 V. A2 and A3 about 2.5 V at 25 C.

PSU on:

- [ ] A0 about 4.80 V at 12.0 V.

## 8. Values to Confirm on This Bench

| Constant | Now | Confirm |
| :--- | :--- | :--- |
| `rTopOhms`, `rBottomOhms` | 15000, 10000 | Measured resistor values |
| `sensitivityVPerA` | 0.066 | Print on the ACS712 chip: 30A |
| `betaCoefficient` | 3950 | Thermistor datasheet |
| `ENABLE_HW_ESTOP_PIN` | `false` | Set `true` and flash after wiring D2 |
