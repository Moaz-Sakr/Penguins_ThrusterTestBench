// =====================================================================================
// TestBenchConfig.h - every setting of the thruster test bench firmware
//
// This is the only file to edit when the wiring, a sensor or a default value changes.
//
// How to use it:
//   1. Edit a value, build with "pio run" and upload. Nothing here is read at run time
//      from the PC, so a change has no effect until the board is flashed again.
//   2. In the { ... } blocks the values are matched by POSITION, not by name. Keep the
//      order of the struct above the block. Two swapped numbers still compile, but the
//      sensor then reports nonsense or a permanent fault.
//   3. The PC app has its own copy of some values, marked [PC APP] below. Change the same
//      value in gui/protocol.py, otherwise the app shows wrong limits.
//
// Units are part of the names: Us = microseconds, Ms = milliseconds, A = ampere, C = Celsius.
// =====================================================================================
#pragma once

#include <Arduino.h>
#include "hal/Types.h"

namespace TestBench {
namespace Config {

// ============================================================
// 1. Hardware Presence Flags
// ============================================================
// true  = the sensor is connected. It is read, logged and required before a test can start.
// false = the sensor is not there. A "null" driver replaces it, the PC receives -999.0.
// WARNING: false also switches off the protection that depends on the sensor. Without the
// current sensor, for example, there is no overcurrent shutdown.
constexpr bool ENABLE_VOLTAGE_SENSOR      = true;   // Resistor divider on the battery voltage
constexpr bool ENABLE_CURRENT_SENSOR      = true;   // ACS712 module in the ESC supply line
// The thermistors are not installed yet. Until both flags are true there is NO temperature shutdown.
constexpr bool ENABLE_MOSFET_TEMP_SENSOR  = false;  // Thermistor on the ESC MOSFETs. Set true once it is wired to A2
constexpr bool ENABLE_HEATSINK_TEMP_SENSOR = false; // Thermistor on the ESC heatsink. Set true once it is wired to A3
constexpr bool ENABLE_HX711_THRUST_SENSOR = false;  // Load cell removed: thrust is read on a digital scale and typed in the PC app
constexpr bool ENABLE_HW_ESTOP_PIN        = false;  // Set true once the emergency switch is wired to HW_ESTOP_INPUT

// ============================================================
// 2. Pin Map (Arduino Uno)
// ============================================================
namespace Pins {
    constexpr uint8_t ESC_PWM           = 9;   // Signal wire of the ESC
    constexpr uint8_t VOLTAGE_ADC       = A0;  // Middle point of the voltage divider
    constexpr uint8_t CURRENT_ADC       = A1;  // OUT pin of the ACS712
    constexpr uint8_t NTC_MOSFET_ADC    = A2;  // Middle point of the MOSFET thermistor divider
    constexpr uint8_t NTC_HEATSINK_ADC  = A3;  // Middle point of the heatsink thermistor divider
    constexpr uint8_t HX711_DOUT        = 4;   // Load cell amplifier, data (not used while its flag is false)
    constexpr uint8_t HX711_SCK         = 5;   // Load cell amplifier, clock (not used while its flag is false)
    constexpr uint8_t HW_ESTOP_INPUT    = 2;   // Normally closed switch to GND: HIGH = pressed or broken wire
}

// ============================================================
// 3. Hard Limits [PC APP]
// ============================================================
// The highest values a CFG command from the PC may ask for. Anything above is answered
// with ERR,CFG,OUT_OF_LIMITS. The limits that are active in a test are in section 6.
namespace HardLimits {
    constexpr uint16_t MIN_PWM_US          = 1000;    // Shortest throttle pulse
    constexpr uint16_t MAX_PWM_US          = 2000;    // Longest throttle pulse
    constexpr uint16_t MAX_RAMP_RATE       = 1000;    // Fastest ramp, in us of pulse width per second
    constexpr float    MAX_MOSFET_TEMP_C   = 120.0f;  // Highest MOSFET shutdown temperature
    constexpr float    MAX_HEATSINK_TEMP_C = 100.0f;  // Highest heatsink shutdown temperature
    constexpr float    MAX_CURRENT_A       = 30.0f;   // Continuous rating of the EMAX BLHeli 30A ESC
}

// ============================================================
// 4. Sensor Calibration
// ============================================================
// The Uno converts 0..5 V on an analog pin to a number from 0 to 1023.
constexpr float ADC_VREF_VOLTS   = 5.0f;  // Measure the 5V pin and enter it here: an error of 2 % shifts the voltage reading by 2 %
constexpr uint16_t ADC_MAX_COUNT = 1023;  // Highest number of the 10-bit converter, do not change

// filterAlpha, used by all analog sensors, smooths the noise: new = alpha * sample + (1 - alpha) * old.
// 1.0 = no smoothing, smaller = smoother but slower. Sampled every 20 ms, 0.25 settles with a
// time constant of about 70 ms and 0.20 with about 90 ms. Must be above 0 and at most 1.

// ---------------- Battery voltage ----------------
// Vbus --- rTop ---+--- rBottom --- GND      Vbus = Vpin * (rTop + rBottom) / rBottom
//                  |
//               VOLTAGE_ADC
struct VoltageDividerParams {
    uint8_t pin;          // Analog input
    float rTopOhms;       // Resistor from the battery to the pin
    float rBottomOhms;    // Resistor from the pin to GND
    float filterAlpha;    // Smoothing, see above
    float minValidVolts;  // Below: VOLTAGE_RANGE fault (battery off, empty, or wire broken)
    float maxValidVolts;  // Above: VOLTAGE_RANGE fault (overvoltage or wiring error)
};

// 30k / 10k divides by 4, so the pin reaches its 5 V at 20 V. The 30k are two 15k in series.
// Limits for a 3S LiPo: 9.0 V = 3.0 V per cell, full = 12.6 V.
//
// If START is blocked by VOLTAGE_RANGE, do not widen the limits. Compare the reading with a
// multimeter: a wrong reading means that the resistors here do not match the real ones.
// The old 15k / 10k pair stops at 12.5 V and cannot measure a full 3S LiPo.
constexpr VoltageDividerParams VOLTAGE_DIVIDER = {
    Pins::VOLTAGE_ADC,  // pin
    30000.0f,           // rTopOhms: enter the measured value
    10000.0f,           // rBottomOhms: enter the measured value
    0.25f,              // filterAlpha
    9.0f,               // minValidVolts [PC APP]
    13.0f               // maxValidVolts [PC APP]
};

// ---------------- Current ----------------
// The ACS712 gives half its supply (about 2.5 V) at 0 A and moves up or down with the current:
// amps = (Vpin - zero) / sensitivity
struct CurrentSensorParams {
    uint8_t pin;            // Analog input
    float sensitivityVPerA; // Volts per ampere: ACS712-30A = 0.066, ACS712-20A = 0.100, ACS712-5A = 0.185
    float defaultZeroVolts; // Output at 0 A, only used until the first tare measures it
    float filterAlpha;      // Smoothing, see above
    bool invertPolarity;    // true flips the sign, if the current reads negative in normal operation
    float minValidVolts;    // Pin voltage below this: sensor disconnected, SENSOR_CURRENT fault
    float maxValidVolts;    // Pin voltage above this: sensor disconnected, SENSOR_CURRENT fault
};

// The zero point is measured at boot and by TARE, so the motor must be stopped at both times.
constexpr CurrentSensorParams CURRENT_SENSOR = {
    Pins::CURRENT_ADC,  // pin
    0.066f,             // sensitivityVPerA: 0.066 is the 30 A module. Check the print on the chip
    2.5f,               // defaultZeroVolts
    0.25f,              // filterAlpha
    false,              // invertPolarity
    0.3f,               // minValidVolts (equals -33 A on the 30 A module)
    4.7f                // maxValidVolts (equals +33 A on the 30 A module)
};

// ---------------- Temperatures ----------------
// Each thermistor (NTC) forms a divider with a fixed resistor. Its resistance falls when it
// gets hot, and the Beta formula in NtcThermistorSensor.h turns it into a temperature.
struct NtcParams {
    uint8_t pin;              // Analog input
    float seriesResistorOhms; // Fixed resistor of the divider
    float nominalResOhms;     // Resistance of the thermistor at nominalTempC (datasheet)
    float nominalTempC;       // Temperature of that value, almost always 25
    float betaCoefficient;    // Beta value (datasheet), a wrong one gives wrong high temperatures
    bool ntcToGnd;            // true:  5V -- resistor -- pin -- NTC -- GND
                              // false: 5V -- NTC -- pin -- resistor -- GND
    float filterAlpha;        // Smoothing, see above
    float minValidTempC;      // Below: not plausible, reported as a thermistor fault
    float maxValidTempC;      // Above: not plausible, reported as a thermistor fault
};

// Thermistor on the ESC MOSFETs
constexpr NtcParams NTC_MOSFET = {
    Pins::NTC_MOSFET_ADC,  // pin
    10000.0f,              // seriesResistorOhms
    10000.0f,              // nominalResOhms
    25.0f,                 // nominalTempC
    3950.0f,               // betaCoefficient
    true,                  // ntcToGnd
    0.2f,                  // filterAlpha
    -10.0f,                // minValidTempC
    150.0f                 // maxValidTempC
};

// Thermistor on the heatsink, same type and same wiring
constexpr NtcParams NTC_HEATSINK = {
    Pins::NTC_HEATSINK_ADC,  // pin
    10000.0f,                // seriesResistorOhms
    10000.0f,                // nominalResOhms
    25.0f,                   // nominalTempC
    3950.0f,                 // betaCoefficient
    true,                    // ntcToGnd
    0.2f,                    // filterAlpha
    -10.0f,                  // minValidTempC
    150.0f                   // maxValidTempC
};

// ---------------- Load cell (not installed) ----------------
// Kept for later. To use it again, set ENABLE_HX711_THRUST_SENSOR = true here and
// LOAD_CELL_ENABLED = True in gui/simulator.py, and calibrate scaleFactor.
struct Hx711Params {
    uint8_t doutPin;          // Data pin
    uint8_t sckPin;           // Clock pin
    float scaleFactor;        // Raw counts per gram
    bool invertSign;          // true flips the sign, if forward thrust reads negative
    uint16_t readyTimeoutMs;  // No new value for this long: disconnected, SENSOR_THRUST fault
};

constexpr Hx711Params HX711_THRUST = {
    Pins::HX711_DOUT,  // doutPin
    Pins::HX711_SCK,   // sckPin
    420.0f,            // scaleFactor: placeholder, calibrate with a known mass (e.g. 500 g)
    false,             // invertSign
    500                // readyTimeoutMs
};

// ============================================================
// 5. ESC Signal & Arming Sequence
// ============================================================
// Every START first runs three timed steps, so the ESC accepts throttle [PC APP: the times]:
//   step 1: neutral        5 s
//   step 2: zero throttle  0.5 s
//   step 3: neutral        1 s    -> then the ramp starts
// Steps 1 and 3 use neutralPulseUs of the active configuration on purpose. A fixed 1500 us
// would be about half throttle on an ESC that is set to forward-only.
struct EscParams {
    uint8_t pin;               // Signal pin
    uint16_t attachMinUs;      // Shortest pulse the Servo library may send, not above armStage2Us
    uint16_t attachMaxUs;      // Longest pulse the Servo library may send
    uint16_t armStage1HoldMs;  // Duration of step 1
    uint16_t armStage2Us;      // Pulse of step 2: BLHeli reads anything below 800 us as zero throttle
    uint16_t armStage2HoldMs;  // Duration of step 2
    uint16_t armSettleHoldMs;  // Duration of step 3
};

constexpr EscParams ESC = {
    Pins::ESC_PWM,  // pin
    544,            // attachMinUs (default of the Servo library)
    2400,           // attachMaxUs (default of the Servo library)
    5000,           // armStage1HoldMs
    544,            // armStage2Us
    500,            // armStage2HoldMs
    1000            // armSettleHoldMs
};

// ============================================================
// 6. Default Test Configuration [PC APP]
// ============================================================
// Active after every power-up or reset, until the PC sends its own values with CFG.
// The PC app does that on every connection, so for a normal test change them in the app.
constexpr RuntimeTestConfig DEFAULT_TEST_CONFIG = {
    1100,                     // minPulseUs: full reverse
    1500,                     // neutralPulseUs: motor stopped. STOP, faults and timeouts all output this value
    1900,                     // maxPulseUs: full forward, the "full power" of Profile B
    100,                      // rampRateUsPerSec: 1500 to 1900 takes 4 s
    15000,                    // hold1DurationMs: Profile B, first full-power stage, 15 s
    10000,                    // recoveryDurationMs: Profile B, between the holds, 10 s
    15000,                    // hold2DurationMs: Profile B, second full-power stage, 15 s
    80.0f,                    // maxMosfetTempC: shutdown. Do not rely on a thermal protection inside the ESC
    70.0f,                    // maxHeatsinkTempC: shutdown
    15.0f,                    // maxCurrentA: shutdown, in either current direction
    ThrustMode::DIGITAL_SCALE, // thrustMode: use HX711 only together with ENABLE_HX711_THRUST_SENSOR
    1850,                     // endurancePulseUs: Profile A, PWM of the long hold
    30000,                    // enduranceDurationMs: Profile A, 30 s
    1650                      // recoveryPulseUs: Profile B, keeps turning slowly. 1500 = stop during recovery
};

// Checks a configuration against section 3. Used for every CFG command and for the defaults.
constexpr bool isWithinHardLimits(const RuntimeTestConfig& cfg) {
    return cfg.minPulseUs >= HardLimits::MIN_PWM_US &&
           cfg.maxPulseUs <= HardLimits::MAX_PWM_US &&
           cfg.rampRateUsPerSec <= HardLimits::MAX_RAMP_RATE &&
           cfg.maxMosfetTempC > 0.0f && cfg.maxMosfetTempC <= HardLimits::MAX_MOSFET_TEMP_C &&
           cfg.maxHeatsinkTempC > 0.0f && cfg.maxHeatsinkTempC <= HardLimits::MAX_HEATSINK_TEMP_C &&
           cfg.maxCurrentA > 0.0f && cfg.maxCurrentA <= HardLimits::MAX_CURRENT_A;
}

// Checks that the PWM values fit together: min < neutral < max, both profile values in between
constexpr bool hasValidPwmOrder(const RuntimeTestConfig& cfg) {
    return cfg.minPulseUs < cfg.neutralPulseUs &&
           cfg.neutralPulseUs < cfg.maxPulseUs &&
           cfg.endurancePulseUs > cfg.neutralPulseUs && cfg.endurancePulseUs <= cfg.maxPulseUs &&
           cfg.recoveryPulseUs >= cfg.neutralPulseUs && cfg.recoveryPulseUs < cfg.maxPulseUs;
}

// Stop the build when a value above does not make sense
static_assert(isWithinHardLimits(DEFAULT_TEST_CONFIG), "DEFAULT_TEST_CONFIG exceeds HardLimits");
static_assert(hasValidPwmOrder(DEFAULT_TEST_CONFIG), "DEFAULT_TEST_CONFIG: PWM values in the wrong order");
static_assert(VOLTAGE_DIVIDER.filterAlpha > 0.0f && VOLTAGE_DIVIDER.filterAlpha <= 1.0f &&
              VOLTAGE_DIVIDER.minValidVolts > 0.0f &&
              VOLTAGE_DIVIDER.minValidVolts < VOLTAGE_DIVIDER.maxValidVolts,
              "VOLTAGE_DIVIDER: values swapped, or the minimum voltage is switched off");
static_assert(VOLTAGE_DIVIDER.maxValidVolts <
              ADC_VREF_VOLTS * (VOLTAGE_DIVIDER.rTopOhms + VOLTAGE_DIVIDER.rBottomOhms) / VOLTAGE_DIVIDER.rBottomOhms,
              "VOLTAGE_DIVIDER: maxValidVolts is higher than this divider can measure");

// ============================================================
// 7. System Timing
// ============================================================
constexpr uint32_t SERIAL_BAUD_RATE     = 115200;  // USB serial speed [PC APP]
constexpr uint32_t SENSOR_POLL_MS       = 20;      // Sensors are read 50 times per second
constexpr uint32_t CONTROL_TICK_MS      = 20;      // Safety checks and ramp run 50 times per second
constexpr uint32_t TELEMETRY_PERIOD_MS  = 100;     // 10 telemetry lines per second to the PC
constexpr uint32_t COMM_TIMEOUT_MS      = 1500;    // No command from the PC for this long while the motor is active:
                                                   // back to neutral. The app sends one every 400 ms [PC APP]

} // namespace Config
} // namespace TestBench
