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
    virtual bool tare() = 0;            // Starts a non-blocking tare; false if the sensor is not readable
    virtual bool isTaring() const = 0;  // True until the tare started by tare() ends
    virtual SensorReading readGrams() const = 0;

protected:
    ~IThrustSensor() = default;
};

} // namespace TestBench
