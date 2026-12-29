#pragma once

#include <Arduino.h>
#include "hal/ISensors.h"
#include "TestBenchConfig.h"

namespace TestBench {

// Output voltage of the Buck converter through a resistor divider. Formula and wiring: TestBenchConfig.h, section 4.
class VoltageDividerSensor final : public IVoltageSensor {
public:
    explicit VoltageDividerSensor(const Config::VoltageDividerParams& params)
        : params_(params),
          dividerRatio_((params.rTopOhms + params.rBottomOhms) / params.rBottomOhms),
          filteredVolts_(0.0f),
          initialized_(false),
          lastReading_(SensorReading::error(SensorStatus::NOT_READY)) {}

    bool begin() override {
        pinMode(params_.pin, INPUT);
        initialized_ = false;
        update();
        return true;
    }

    void update() override {
        const uint16_t raw = analogRead(params_.pin);
        // Counts -> volts on the pin -> volts on the 12 V bus
        const float vAdc = (static_cast<float>(raw) / Config::ADC_MAX_COUNT) * Config::ADC_VREF_VOLTS;
        const float vBus = vAdc * dividerRatio_;

        // The first sample starts the filter, otherwise it would climb from 0 V and report a fault
        if (!initialized_) {
            filteredVolts_ = vBus;
            initialized_ = true;
        } else {
            filteredVolts_ = (params_.filterAlpha * vBus) +
                             ((1.0f - params_.filterAlpha) * filteredVolts_);
        }

        // A broken wire also reads 0 V, so it cannot be told apart from a supply that is off
        if (filteredVolts_ < params_.minValidVolts || filteredVolts_ > params_.maxValidVolts) {
            lastReading_ = {filteredVolts_, SensorStatus::OUT_OF_RANGE};
        } else {
            lastReading_ = SensorReading::ok(filteredVolts_);
        }
    }

    SensorReading readVolts() const override { return lastReading_; }

private:
    Config::VoltageDividerParams params_;
    float dividerRatio_;  // Bus volts per volt on the pin
    float filteredVolts_;
    bool initialized_;    // false until the filter has its first sample
    SensorReading lastReading_;
};

} // namespace TestBench
