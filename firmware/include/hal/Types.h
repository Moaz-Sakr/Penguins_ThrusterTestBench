// Data types shared by all modules. The numbers of ThrustMode, TestProfileId, SystemState,
// TestStage and Fault are sent to the PC: changing one also means changing gui/protocol.py
// and docs/SERIAL_PROTOCOL.md.
#pragma once

#include <stdint.h>

namespace TestBench {

// Sent to the PC in place of a reading that is not valid
constexpr float INVALID_READING = -999.0f;

enum class SensorStatus : uint8_t {
    OK = 0,
    DISABLED,      // Switched off in TestBenchConfig.h, never causes a fault
    NOT_READY,     // No measurement yet after boot
    DISCONNECTED,  // Wire broken, short circuit or module not answering
    OUT_OF_RANGE   // Measured, but outside the plausible range in TestBenchConfig.h
};

// A value always travels together with its status. Check isValid() before using the value.
struct SensorReading {
    float value;
    SensorStatus status;

    constexpr bool isValid() const {
        return status == SensorStatus::OK;
    }

    static constexpr SensorReading ok(float v) {
        return {v, SensorStatus::OK};
    }

    static constexpr SensorReading disabled() {
        return {INVALID_READING, SensorStatus::DISABLED};
    }

    static constexpr SensorReading error(SensorStatus s) {
        return {INVALID_READING, s};
    }
};

enum class ThrustMode : uint8_t {
    NONE = 0,           // Thrust is not measured
    HX711 = 1,          // Load cell read by this firmware
    DIGITAL_SCALE = 2   // The operator reads a scale and types the value in the PC app
};

// Profile A: one long hold at a fixed PWM.
// Profile B: two full-power holds with a recovery stage at reduced speed (or neutral) between them.
enum class TestProfileId : uint8_t {
    PROFILE_A_ENDURANCE = 0,
    PROFILE_B_REPEATABILITY = 1
};

enum class SystemState : uint8_t {
    IDLE = 0,       // Neutral, waiting for a command
    PRE_CHECK = 1,  // Reserved, not used: the sensor check runs inside START
    ARMING = 2,     // ESC arming sequence before a profile
    RUNNING = 3,    // Profile active, see TestStage
    MANUAL = 4,     // Operator controls the throttle
    COMPLETED = 5,  // Profile finished, neutral, a new test can start
    FAULT = 6       // Neutral and locked until RESET
};

// Stages of a profile in the order they run. NONE outside of RUNNING.
// Profile A ends after RAMP_DOWN_1, Profile B runs all of them.
enum class TestStage : uint8_t {
    NONE = 0,
    RAMP_UP_1 = 1,
    HOLD_1 = 2,       // Full power
    RAMP_DOWN_1 = 3,
    RECOVERY = 4,     // Profile B: recoveryPulseUs
    RAMP_UP_2 = 5,
    HOLD_2 = 6,       // Full power again, compared with HOLD_1
    RAMP_DOWN_2 = 7
};

// One bit per fault, so several can be active at once in a single mask
namespace Fault {
    constexpr uint16_t NONE                = 0x0000;
    constexpr uint16_t SW_ESTOP            = 1u << 0;   // STOP command from the PC
    constexpr uint16_t HW_ESTOP            = 1u << 1;   // Emergency switch pressed or its wire broken
    constexpr uint16_t COMM_TIMEOUT        = 1u << 2;   // PC silent while the motor was active
    constexpr uint16_t OVERTEMP_MOSFET     = 1u << 3;   // maxMosfetTempC reached
    constexpr uint16_t OVERTEMP_HEATSINK   = 1u << 4;   // maxHeatsinkTempC reached
    constexpr uint16_t OVERCURRENT         = 1u << 5;   // maxCurrentA reached
    constexpr uint16_t VOLTAGE_RANGE       = 1u << 6;   // Battery voltage outside its allowed range
    constexpr uint16_t SENSOR_VOLTAGE      = 1u << 7;   // SENSOR_x: that sensor gives no usable reading
    constexpr uint16_t SENSOR_CURRENT      = 1u << 8;
    constexpr uint16_t SENSOR_MOSFET_NTC   = 1u << 9;
    constexpr uint16_t SENSOR_HEATSINK_NTC = 1u << 10;
    constexpr uint16_t SENSOR_THRUST       = 1u << 11;
}

// Everything in one telemetry (TEL) line, in the order it is sent
struct TelemetrySnapshot {
    uint32_t timestampMs;
    SystemState state;
    TestStage stage;
    uint16_t pwmUs;
    SensorReading voltage;
    SensorReading current;
    SensorReading mosfetTemp;
    SensorReading heatsinkTemp;
    SensorReading thrust;
    uint16_t faultMask;  // Latched faults, see namespace Fault
};

// Test settings the PC can change with the CFG command, in the order of its fields.
// The values used after boot are in DEFAULT_TEST_CONFIG in TestBenchConfig.h.
struct RuntimeTestConfig {
    uint16_t minPulseUs;          // Full reverse
    uint16_t neutralPulseUs;      // Motor stopped
    uint16_t maxPulseUs;          // Full forward
    uint16_t rampRateUsPerSec;    // How fast the pulse width may change
    uint32_t hold1DurationMs;     // Profile B
    uint32_t recoveryDurationMs;  // Profile B
    uint32_t hold2DurationMs;     // Profile B
    float maxMosfetTempC;         // Reaching one of these three limits stops the motor
    float maxHeatsinkTempC;
    float maxCurrentA;
    ThrustMode thrustMode;
    uint16_t endurancePulseUs;    // Profile A: PWM of the hold
    uint32_t enduranceDurationMs; // Profile A: duration of the hold
    uint16_t recoveryPulseUs;     // Profile B: PWM of the recovery stage, neutral or faster
};

} // namespace TestBench
