// Entry point. Creates all parts and connects them, the logic itself is in core/TestBenchApp.h.
//
// Settings:  include/TestBenchConfig.h
// Protocol:  docs/SERIAL_PROTOCOL.md
#include <Arduino.h>
#include <avr/wdt.h>
#include "TestBenchConfig.h"
#include "core/TestBenchApp.h"
#include "drivers/Acs712CurrentSensor.h"
#include "drivers/Hx711ThrustSensor.h"
#include "drivers/NtcThermistorSensor.h"
#include "drivers/NullDrivers.h"
#include "drivers/ServoEscOutput.h"
#include "drivers/VoltageDividerSensor.h"

using namespace TestBench;

// Uses the real driver when its flag in TestBenchConfig.h is set, the null driver otherwise
template <typename Sensor>
static Sensor& pick(bool enabled, Sensor& real, Sensor& null) {
    return enabled ? real : null;
}

// All objects are static: nothing is allocated while the firmware runs
static VoltageDividerSensor g_voltage(Config::VOLTAGE_DIVIDER);
static Acs712CurrentSensor  g_current(Config::CURRENT_SENSOR);
static NtcThermistorSensor  g_mosfetTemp(Config::NTC_MOSFET);
static NtcThermistorSensor  g_heatsinkTemp(Config::NTC_HEATSINK);
static Hx711ThrustSensor    g_thrust(Config::HX711_THRUST);
static ServoEscOutput       g_esc(Config::ESC);

// Replacements for sensors that are switched off
static NullVoltageSensor g_nullVoltage;
static NullCurrentSensor g_nullCurrent;
static NullTempSensor    g_nullTemp;
static NullThrustSensor  g_nullThrust;

static TestBenchApp g_app(
    pick<IVoltageSensor>(Config::ENABLE_VOLTAGE_SENSOR, g_voltage, g_nullVoltage),
    pick<ICurrentSensor>(Config::ENABLE_CURRENT_SENSOR, g_current, g_nullCurrent),
    pick<ITemperatureSensor>(Config::ENABLE_MOSFET_TEMP_SENSOR, g_mosfetTemp, g_nullTemp),
    pick<ITemperatureSensor>(Config::ENABLE_HEATSINK_TEMP_SENSOR, g_heatsinkTemp, g_nullTemp),
    pick<IThrustSensor>(Config::ENABLE_HX711_THRUST_SENSOR, g_thrust, g_nullThrust),
    g_esc,
    Serial
);

void setup() {
    MCUSR = 0; // After a watchdog reset this flag would keep the watchdog running
    wdt_disable();
    Serial.begin(Config::SERIAL_BAUD_RATE);
    g_app.begin();
    wdt_enable(WDTO_2S); // If loop() hangs for 2 s the board resets and returns to neutral
}

void loop() {
    wdt_reset();
    g_app.update();
}
