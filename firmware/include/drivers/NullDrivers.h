// Stand-ins for sensors that are switched off in TestBenchConfig.h. They always succeed and
// report DISABLED, which the safety monitor ignores and the PC receives as -999.0.
#pragma once

#include "hal/ISensors.h"

namespace TestBench {

class NullVoltageSensor final : public IVoltageSensor {
public:
    bool begin() override { return true; }
    void update() override {}
    SensorReading readVolts() const override { return SensorReading::disabled(); }
};

class NullCurrentSensor final : public ICurrentSensor {
public:
    bool begin() override { return true; }
    void update() override {}
    bool tare() override { return true; }
    SensorReading readAmps() const override { return SensorReading::disabled(); }
};

class NullTempSensor final : public ITemperatureSensor {
public:
    bool begin() override { return true; }
    void update() override {}
    SensorReading readCelsius() const override { return SensorReading::disabled(); }
};

class NullThrustSensor final : public IThrustSensor {
public:
    bool begin() override { return true; }
    void update() override {}
    bool tare() override { return true; }
    bool isTaring() const override { return false; }
    SensorReading readGrams() const override { return SensorReading::disabled(); }
};

} // namespace TestBench
