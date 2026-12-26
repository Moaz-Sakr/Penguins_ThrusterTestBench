#pragma once

#include <Arduino.h>
#include "hal/ISensors.h"
#include "TestBenchConfig.h"

namespace TestBench {

// Current through an ACS712 Hall sensor. Positive and negative currents are both measured.
class Acs712CurrentSensor final : public ICurrentSensor {
public:
    explicit Acs712CurrentSensor(const Config::CurrentSensorParams& params)
        : params_(params),
          zeroVolts_(params.defaultZeroVolts),
          filteredAmps_(0.0f),
          initialized_(false),
          lastReading_(SensorReading::error(SensorStatus::NOT_READY)) {}

    // Measures the zero point, so no current may flow while the board boots
    bool begin() override {
        pinMode(params_.pin, INPUT);
        initialized_ = false;
        return tare();
    }

    // Averages 32 samples as the new 0 A point. Takes about 4 ms. Only call it with the motor stopped.
    bool tare() override {
        constexpr uint8_t SAMPLES = 32;
        float sumVolts = 0.0f;
        for (uint8_t i = 0; i < SAMPLES; ++i) {
            sumVolts += readPinVolts();
        }
        const float avgVolts = sumVolts / SAMPLES;
        if (avgVolts < params_.minValidVolts || avgVolts > params_.maxValidVolts) {
            lastReading_ = SensorReading::error(SensorStatus::DISCONNECTED);
            return false;
        }
        zeroVolts_ = avgVolts;
        filteredAmps_ = 0.0f;
        initialized_ = true;
        lastReading_ = SensorReading::ok(0.0f);
        return true;
    }

    void update() override {
        const float vPin = readPinVolts();
        // A working sensor never reaches the ends of the 0..5 V range
        if (vPin < params_.minValidVolts || vPin > params_.maxValidVolts) {
            lastReading_ = SensorReading::error(SensorStatus::DISCONNECTED);
            return;
        }

        float amps = (vPin - zeroVolts_) / params_.sensitivityVPerA;
        if (params_.invertPolarity) {
            amps = -amps;
        }

        if (!initialized_) {
            filteredAmps_ = amps;
            initialized_ = true;
        } else {
            filteredAmps_ = (params_.filterAlpha * amps) +
                            ((1.0f - params_.filterAlpha) * filteredAmps_);
        }

        lastReading_ = SensorReading::ok(filteredAmps_);
    }

    SensorReading readAmps() const override { return lastReading_; }

private:
    float readPinVolts() const {
        const uint16_t raw = analogRead(params_.pin);
        return (static_cast<float>(raw) / Config::ADC_MAX_COUNT) * Config::ADC_VREF_VOLTS;
    }

    Config::CurrentSensorParams params_;
    float zeroVolts_;     // Pin voltage at 0 A, from the last tare
    float filteredAmps_;
    bool initialized_;    // false until the filter has its first sample
    SensorReading lastReading_;
};

} // namespace TestBench
