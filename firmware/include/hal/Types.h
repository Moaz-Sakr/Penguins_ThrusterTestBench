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

// How a calibration of the load cell ended
enum class CalibrationResult : uint8_t {
    OK = 0,
    SENSOR_LOST,  // The load cell stopped answering
    OVERLOAD,     // Reading at the end of the HX711 range: too much load, or a bridge wire is open
    NO_LOAD,      // Hardly any difference to the zero point: no weight on the load cell
    NOT_SAVED     // The EEPROM did not keep the value
};

enum class ThrustMode : uint8_t {
    NONE = 0,           // Thrust is not measured
    HX711 = 1,          // Load cell read by this firmware
    DIGITAL_SCALE = 2   // The operator reads a scale and types the value in the PC app
};

// Profile A: one long hold at a fixed PWM.
// Profile B: two full-power holds with a recovery stage at reduced speed (or neutral) between them.
// Profile C: performance sweep, a short hold at every PWM step.
enum class TestProfileId : uint8_t {
    PROFILE_A_ENDURANCE = 0,
    PROFILE_B_REPEATABILITY = 1,
    PROFILE_C_PERFORMANCE = 2
};

// The motor can only turn in RUNNING and MANUAL. Both are reachable only from an armed state,
// so "armed" is not a separate flag that could contradict the state.
enum class SystemState : uint8_t {
    IDLE = 0,       // Armed, neutral, waiting for START or MANUAL
    PRE_CHECK = 1,  // Reserved, not used: the sensor check runs inside ARM, START and MANUAL
    ARMING = 2,     // ESC arming sequence after ARM
    RUNNING = 3,    // Armed, profile active, see TestStage
    MANUAL = 4,     // Armed, operator controls the throttle
    COMPLETED = 5,  // Armed, profile finished, neutral, a new test can start
    FAULT = 6,      // Not armed, neutral and locked until RESET
    DISARMED = 7    // Not armed, neutral. State after boot, RESET and DISARM
};

// Stages of a profile in the order they run. NONE outside of RUNNING.
// Profile A runs 1 to 3, Profile B runs 1 to 7, Profile C repeats 8 and 9 for every step.
enum class TestStage : uint8_t {
    NONE = 0,
    RAMP_UP_1 = 1,
    HOLD_1 = 2,       // Full power
    RAMP_DOWN_1 = 3,
    RECOVERY = 4,     // Profile B: recoveryPulseUs
    RAMP_UP_2 = 5,
    HOLD_2 = 6,       // Full power again, compared with HOLD_1
    RAMP_DOWN_2 = 7,
    SWEEP_RAMP = 8,   // Profile C: moving to the next step, or back to neutral
    SWEEP_HOLD = 9,   // Profile C: measuring, the step is identified by its PWM
    SWEEP_PAUSE = 10  // Profile C: neutral between the forward and the reverse steps
};

// One bit per fault, so several can be active at once in a single mask
namespace Fault {
    constexpr uint16_t NONE                = 0x0000;
    constexpr uint16_t SW_ESTOP            = 1u << 0;   // STOP command from the PC
    constexpr uint16_t HW_ESTOP            = 1u << 1;   // Emergency switch pressed or its wire broken
    constexpr uint16_t COMM_TIMEOUT        = 1u << 2;   // PC silent while armed or arming
    constexpr uint16_t OVERTEMP_MOSFET     = 1u << 3;   // maxMosfetTempC reached
    constexpr uint16_t OVERTEMP_HEATSINK   = 1u << 4;   // maxHeatsinkTempC reached
    constexpr uint16_t OVERCURRENT         = 1u << 5;   // maxCurrentA reached
    constexpr uint16_t VOLTAGE_RANGE       = 1u << 6;   // Buck output below its limit, or off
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

// Steps of Profile C, set with the SWEEP command in the order of its fields.
// The reverse steps mirror the forward ones around neutral: 1600 becomes 1400.
struct SweepConfig {
    uint16_t startPulseUs;    // First step, above neutral
    uint16_t endPulseUs;      // Last step, reached only if the steps hit it exactly
    uint16_t stepUs;          // Distance between two steps
    uint16_t holdDurationMs;  // Time at every step
    bool includeReverse;      // Repeat the steps in reverse after a pause at neutral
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
    SweepConfig sweep;            // Profile C: not part of CFG, set with SWEEP
};

} // namespace TestBench
