#pragma once

#include <Arduino.h>
#include <math.h>
#include "hal/Types.h"
#include "TestBenchConfig.h"

namespace TestBench {

// Turns sensor readings, the heartbeat and the emergency stops into fault bits (namespace Fault).
//
// Two masks are kept:
//   activeFaults_  what is wrong right now
//   latchedFaults_ everything that went wrong since the last RESET
// The motor stays locked while anything is latched, even if the cause has disappeared, so it
// can never restart on its own.
class SafetyMonitor {
public:
    SafetyMonitor()
        : activeFaults_(Fault::NONE),
          latchedFaults_(Fault::NONE),
          lastHeartbeatMs_(0) {}

    void begin() {
        if (Config::ENABLE_HW_ESTOP_PIN) {
            pinMode(Config::Pins::HW_ESTOP_INPUT, INPUT_PULLUP);
        }
        lastHeartbeatMs_ = millis();
    }

    // Called for every valid command except STOP, not only for HB
    void feedHeartbeat(uint32_t nowMs) {
        lastHeartbeatMs_ = nowMs;
    }

    // STOP command
    void triggerSoftwareEstop() {
        activeFaults_ |= Fault::SW_ESTOP;
        latchedFaults_ |= Fault::SW_ESTOP;
    }

    // Checks everything once per control tick and returns the latched faults.
    // Sensors with the status DISABLED never cause a fault.
    uint16_t evaluate(
        uint32_t nowMs,
        bool needsHeartbeat,
        const RuntimeTestConfig& cfg,
        const SensorReading& voltage,
        const SensorReading& current,
        const SensorReading& mosfetTemp,
        const SensorReading& heatsinkTemp,
        const SensorReading& thrust
    ) {
        uint16_t faults = Fault::NONE;

        // 1. Emergency switch (normally closed to GND: HIGH = pressed or broken wire)
        if (Config::ENABLE_HW_ESTOP_PIN && digitalRead(Config::Pins::HW_ESTOP_INPUT) == HIGH) {
            faults |= Fault::HW_ESTOP;
        }

        // 2. PC silent. Matters from ARM on, also while the motor stands still
        if (needsHeartbeat && ((nowMs - lastHeartbeatMs_) > Config::COMM_TIMEOUT_MS)) {
            faults |= Fault::COMM_TIMEOUT;
        }

        // 3. Output of the Buck converter
        if (voltage.status == SensorStatus::DISCONNECTED) {
            faults |= Fault::SENSOR_VOLTAGE;
        } else if (voltage.status == SensorStatus::OUT_OF_RANGE) {
            faults |= Fault::VOLTAGE_RANGE;
        }

        // 4. Current, checked in both directions
        if (current.status == SensorStatus::DISCONNECTED) {
            faults |= Fault::SENSOR_CURRENT;
        } else if (current.isValid() && fabsf(current.value) >= cfg.maxCurrentA) {
            faults |= Fault::OVERCURRENT;
        }

        // 5. MOSFET temperature. Without a usable reading it cannot be protected, so that is a fault too
        if (mosfetTemp.status == SensorStatus::DISCONNECTED ||
            mosfetTemp.status == SensorStatus::OUT_OF_RANGE) {
            faults |= Fault::SENSOR_MOSFET_NTC;
        } else if (mosfetTemp.isValid() && mosfetTemp.value >= cfg.maxMosfetTempC) {
            faults |= Fault::OVERTEMP_MOSFET;
        }

        // 6. Heatsink temperature, same rule
        if (heatsinkTemp.status == SensorStatus::DISCONNECTED ||
            heatsinkTemp.status == SensorStatus::OUT_OF_RANGE) {
            faults |= Fault::SENSOR_HEATSINK_NTC;
        } else if (heatsinkTemp.isValid() && heatsinkTemp.value >= cfg.maxHeatsinkTempC) {
            faults |= Fault::OVERTEMP_HEATSINK;
        }

        // 7. Load cell, only in HX711 mode
        // NOT_READY only means the first conversion after boot is pending: it blocks a start
        // through checkPreTestInterlock() and becomes DISCONNECTED after readyTimeoutMs.
        if (cfg.thrustMode == ThrustMode::HX711 &&
            thrust.status == SensorStatus::DISCONNECTED) {
            faults |= Fault::SENSOR_THRUST;
        }

        // STOP has no sensor that could clear it, so it stays active until RESET
        activeFaults_ = faults | (activeFaults_ & Fault::SW_ESTOP);
        latchedFaults_ |= faults;
        return latchedFaults_;
    }

    // Asked before ARM, START and MANUAL. Stricter than evaluate(): every enabled sensor must have a
    // valid reading. Returns Fault::NONE if the motor may start, otherwise the reasons.
    uint16_t checkPreTestInterlock(
        const RuntimeTestConfig& cfg,
        const SensorReading& voltage,
        const SensorReading& current,
        const SensorReading& mosfetTemp,
        const SensorReading& heatsinkTemp,
        const SensorReading& thrust
    ) const {
        uint16_t block = latchedFaults_;

        if (Config::ENABLE_VOLTAGE_SENSOR && !voltage.isValid())       block |= Fault::SENSOR_VOLTAGE;
        if (Config::ENABLE_CURRENT_SENSOR && !current.isValid())       block |= Fault::SENSOR_CURRENT;
        if (Config::ENABLE_MOSFET_TEMP_SENSOR && !mosfetTemp.isValid()) block |= Fault::SENSOR_MOSFET_NTC;
        if (Config::ENABLE_HEATSINK_TEMP_SENSOR && !heatsinkTemp.isValid()) block |= Fault::SENSOR_HEATSINK_NTC;
        if (cfg.thrustMode == ThrustMode::HX711 &&
            Config::ENABLE_HX711_THRUST_SENSOR && !thrust.isValid()) {
            block |= Fault::SENSOR_THRUST;
        }

        return block;
    }

    bool hasLatchedFault() const { return latchedFaults_ != Fault::NONE; }
    uint16_t latchedFaults() const { return latchedFaults_; }

    // RESET command. Refused (false) while the cause of any fault is still present.
    bool resetFaults() {
        const uint16_t nonSwFaults = activeFaults_ & ~Fault::SW_ESTOP;
        if (nonSwFaults != Fault::NONE) {
            return false;
        }
        activeFaults_ = Fault::NONE;
        latchedFaults_ = Fault::NONE;
        return true;
    }

private:
    uint16_t activeFaults_;
    uint16_t latchedFaults_;
    uint32_t lastHeartbeatMs_;  // Time of the last command from the PC
};

} // namespace TestBench
