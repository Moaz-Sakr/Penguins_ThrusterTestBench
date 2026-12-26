#pragma once

#include <stdint.h>

namespace TestBench {

// Interface of the ESC signal. All pulse widths are in microseconds.
//
// Neutral is always supplied by the caller (RuntimeTestConfig::neutralPulseUs), because
// it depends on the ESC mode: ~1500 us on a bidirectional ESC, ~1000 us on a forward-only one.
class IEscOutput {
public:
    virtual bool begin(uint16_t neutralUs) = 0;           // Starts the signal at neutral
    virtual void writePulseUs(uint16_t pulseUs) = 0;      // 0 = stop pulses, hold the pin LOW
    virtual void writeNeutral(uint16_t neutralUs) = 0;
    virtual void writeArmZero() = 0;                      // Zero-throttle step of the arming sequence
    virtual void safeShutdown(uint16_t neutralUs) = 0;    // Used for STOP and every fault
    virtual uint16_t currentPulseUs() const = 0;          // What is being sent now, for the telemetry

protected:
    ~IEscOutput() = default;
};

} // namespace TestBench
