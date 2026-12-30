// Interfaces of the sensors. The application only knows these, so a real driver, a null driver
// or a new sensor type can be exchanged in main.cpp without touching the rest of the code.
//
// Rules for every implementation:
//   begin()   is called once in setup(). false = already known not to work; the status of the
//             readings tells the same later on, so the application does not depend on it.
//   update()  is called every SENSOR_POLL_MS. It takes a new sample and must not wait.
//   readXxx() returns the last sample with its status. It never touches the hardware.
//
// The destructors are protected and not virtual: all drivers are static objects that are
// never deleted, and this keeps the delete code out of the small flash memory.
#pragma once

#include "Types.h"

namespace TestBench {

class IVoltageSensor {
public:
    virtual bool begin() = 0;
    virtual void update() = 0;
    virtual SensorReading readVolts() const = 0;  // Output of the Buck converter

protected:
    ~IVoltageSensor() = default;
};

class ICurrentSensor {
public:
    virtual bool begin() = 0;
    virtual void update() = 0;
    virtual bool tare() = 0;  // Takes the present value as 0 A, false if the sensor is disconnected
    virtual SensorReading readAmps() const = 0;

protected:
    ~ICurrentSensor() = default;
};

class ITemperatureSensor {
public:
    virtual bool begin() = 0;
    virtual void update() = 0;
    virtual SensorReading readCelsius() const = 0;

protected:
    ~ITemperatureSensor() = default;
};

class IThrustSensor {
public:
    virtual bool begin() = 0;
    virtual void update() = 0;
    virtual SensorReading readGrams() const = 0;

    // These three take several samples without blocking. They return false if the sensor is not
    // readable, otherwise isSampling() is true until the last sample has arrived.
    virtual bool tare() = 0;
    virtual bool calibrateZero() = 0;               // Nothing on the load cell
    virtual bool calibrateWeight(float grams) = 0;  // Known weight on it, computes and saves the scale factor
    virtual bool isSampling() const = 0;

    virtual CalibrationResult calibrationResult() const = 0;  // Of the last calibrateX(), once sampling is over
    virtual bool hasCalibrationZero() const = 0;    // calibrateZero() was successful since boot
    virtual int32_t zeroRaw() const = 0;            // Raw counts at 0 g
    virtual float scaleFactor() const = 0;          // Raw counts per gram, negative if mounted the other way round
    virtual void resetCalibration() = 0;            // Forgets the saved factor and uses TestBenchConfig.h again

protected:
    ~IThrustSensor() = default;
};

} // namespace TestBench
