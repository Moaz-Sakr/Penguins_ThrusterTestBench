#pragma once

#include <Arduino.h>
#include <math.h>
#include "hal/ISensors.h"
#include "TestBenchConfig.h"

namespace TestBench {

// Temperature from an NTC thermistor. Used twice: ESC MOSFETs and heatsink.
class NtcThermistorSensor final : public ITemperatureSensor {
public:
    explicit NtcThermistorSensor(const Config::NtcParams& params)
        : params_(params),
          filteredTempC_(25.0f),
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

        // A broken wire or a short circuit pulls the pin to one end of the range
        if (raw <= 5 || raw >= (Config::ADC_MAX_COUNT - 5)) {
            lastReading_ = SensorReading::error(SensorStatus::DISCONNECTED);
            return;
        }

        // Resistance of the thermistor from the divider. The supply voltage cancels out here.
        float rNtc = 0.0f;
        if (params_.ntcToGnd) {
            // 5V -- resistor -- pin -- NTC -- GND
            rNtc = params_.seriesResistorOhms *
                   (static_cast<float>(raw) / static_cast<float>(Config::ADC_MAX_COUNT - raw));
        } else {
            // 5V -- NTC -- pin -- resistor -- GND
            rNtc = params_.seriesResistorOhms *
                   (static_cast<float>(Config::ADC_MAX_COUNT - raw) / static_cast<float>(raw));
        }

        // Beta equation with temperatures in kelvin: 1/T = 1/T0 + ln(R/R0) / Beta
        const float invT0 = 1.0f / (params_.nominalTempC + 273.15f);
        const float invT = invT0 + (logf(rNtc / params_.nominalResOhms) / params_.betaCoefficient);
        const float tempC = (1.0f / invT) - 273.15f;

        if (!initialized_) {
            filteredTempC_ = tempC;
            initialized_ = true;
        } else {
            filteredTempC_ = (params_.filterAlpha * tempC) +
                             ((1.0f - params_.filterAlpha) * filteredTempC_);
        }

        if (filteredTempC_ < params_.minValidTempC || filteredTempC_ > params_.maxValidTempC) {
            lastReading_ = {filteredTempC_, SensorStatus::OUT_OF_RANGE};
        } else {
            lastReading_ = SensorReading::ok(filteredTempC_);
        }
    }

    SensorReading readCelsius() const override { return lastReading_; }

private:
    Config::NtcParams params_;
    float filteredTempC_;
    bool initialized_;  // false until the filter has its first sample
    SensorReading lastReading_;
};

} // namespace TestBench
