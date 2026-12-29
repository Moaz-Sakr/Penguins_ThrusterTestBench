#pragma once

#include <Arduino.h>
#include "hal/Types.h"
#include "hal/ISensors.h"
#include "hal/IEscOutput.h"
#include "comm/SerialProtocol.h"
#include "core/ProfileEngine.h"
#include "core/SafetyMonitor.h"
#include "TestBenchConfig.h"

namespace TestBench {

// Connects all parts: runs the three periodic tasks and carries out the commands of the PC.
//
// update() is called as fast as possible from loop(). Each task runs when its period is over,
// nothing blocks, so a STOP command is handled within a few milliseconds.
class TestBenchApp final : public ICommandHandler {
public:
    TestBenchApp(
        IVoltageSensor& voltage,
        ICurrentSensor& current,
        ITemperatureSensor& mosfetTemp,
        ITemperatureSensor& heatsinkTemp,
        IThrustSensor& thrust,
        IEscOutput& esc,
        Stream& stream
    )
        : voltage_(voltage),
          current_(current),
          mosfetTemp_(mosfetTemp),
          heatsinkTemp_(heatsinkTemp),
          thrust_(thrust),
          esc_(esc),
          engine_(esc),
          proto_(stream),
          cfg_(Config::DEFAULT_TEST_CONFIG),
          lastSensorMs_(0),
          lastControlMs_(0),
          lastTelemetryMs_(0),
          lastFaultMask_(Fault::NONE),
          tarePending_(false) {}

    // Called once from setup()
    void begin() {
        voltage_.begin();
        current_.begin();
        mosfetTemp_.begin();
        heatsinkTemp_.begin();
        thrust_.begin();
        esc_.begin(cfg_.neutralPulseUs);
        engine_.resetToDisarmed(cfg_);
        safety_.begin();

        const uint32_t now = millis();
        lastSensorMs_ = now;
        lastControlMs_ = now;
        lastTelemetryMs_ = now;

        proto_.sendEvent(F("BOOT"), F("READY"));
    }

    void update() {
        proto_.poll(*this);
        const uint32_t now = millis();

        if ((now - lastSensorMs_) >= Config::SENSOR_POLL_MS) {
            lastSensorMs_ = now;
            pollSensors();
        }
        if ((now - lastControlMs_) >= Config::CONTROL_TICK_MS) {
            lastControlMs_ = now;
            runControlTick(now);
        }
        if ((now - lastTelemetryMs_) >= Config::TELEMETRY_PERIOD_MS) {
            lastTelemetryMs_ = now;
            sendTelemetry(now);
        }
    }

    // ---------------- Commands from the PC (ICommandHandler) ----------------
    // Every command answers with ACK or ERR, except HB. The replies are listed in
    // docs/SERIAL_PROTOCOL.md.
    void onPing() override {
        safety_.feedHeartbeat(millis());
        proto_.sendAck(F("PING"), F("v1.3"));
    }

    void onHeartbeat() override {
        safety_.feedHeartbeat(millis());
    }

    void onConfigure(const RuntimeTestConfig& newCfg) override {
        safety_.feedHeartbeat(millis());
        if (engine_.isActivelyRunning()) {
            proto_.sendError(F("CFG"), F("BUSY"));
            return;
        }
        // The ESC was armed at the old neutral, so a new one needs a new ARM
        const bool neutralChanged = newCfg.neutralPulseUs != cfg_.neutralPulseUs;
        const SweepConfig sweep = cfg_.sweep;
        cfg_ = newCfg;
        cfg_.sweep = sweep;
        if (neutralChanged) {
            engine_.disarm(cfg_);
        }
        engine_.holdNeutral(cfg_);
        proto_.sendAck(F("CFG"));
    }

    void onConfigureSweep(const SweepConfig& newSweep) override {
        safety_.feedHeartbeat(millis());
        if (engine_.isActivelyRunning()) {
            proto_.sendError(F("SWEEP"), F("BUSY"));
            return;
        }
        cfg_.sweep = newSweep;
        proto_.sendAck(F("SWEEP"));
    }

    // Runs the ESC arming sequence once. START and MANUAL are refused until it has finished.
    void onArm() override {
        safety_.feedHeartbeat(millis());
        if (tarePending_) {
            proto_.sendError(F("ARM"), F("BUSY"));
            return;
        }
        if (!passesPreCheck(F("ARM"))) {
            return;
        }
        if (engine_.arm(cfg_, millis())) {
            proto_.sendAck(F("ARM"));
        } else {
            proto_.sendError(F("ARM"), F("INVALID_STATE"));
        }
    }

    // Always accepted, in every state. Ends a running test or manual mode at once.
    void onDisarm() override {
        safety_.feedHeartbeat(millis());
        engine_.disarm(cfg_);
        proto_.sendAck(F("DISARM"));
    }

    void onStartProfile(TestProfileId profile) override {
        safety_.feedHeartbeat(millis());
        if (tarePending_) {
            proto_.sendError(F("START"), F("BUSY"));
            return;
        }
        if (!passesPreCheck(F("START"))) {
            return;
        }
        if (!engine_.isArmedOrArming()) {
            proto_.sendError(F("START"), F("NOT_ARMED"));
            return;
        }
        if (!Config::isProfileValid(profile, cfg_)) {
            proto_.sendError(F("START"), F("INVALID_PROFILE_CFG"));
            return;
        }
        if (engine_.startProfile(profile, cfg_, millis())) {
            proto_.sendAck(F("START"));
        } else {
            proto_.sendError(F("START"), F("INVALID_STATE"));
        }
    }

    void onManualPwm(uint16_t pulseUs) override {
        safety_.feedHeartbeat(millis());
        const SystemState state = engine_.state();

        if (safety_.hasLatchedFault()) {
            proto_.sendError(F("MANUAL"), F("FAULT_LATCHED"));
            return;
        }
        if (tarePending_ || state == SystemState::ARMING || state == SystemState::RUNNING) {
            proto_.sendError(F("MANUAL"), F("BUSY"));
            return;
        }
        if (!engine_.isArmedOrArming()) {
            proto_.sendError(F("MANUAL"), F("NOT_ARMED"));
            return;
        }
        // Rejected rather than clamped: clamping would turn MANUAL,0 into full reverse
        if (pulseUs < cfg_.minPulseUs || pulseUs > cfg_.maxPulseUs) {
            proto_.sendError(F("MANUAL"), F("OUT_OF_RANGE"));
            return;
        }
        if (state != SystemState::MANUAL && !passesPreCheck(F("MANUAL"))) {
            return;
        }
        if (engine_.setManualPwm(pulseUs, cfg_, millis())) {
            proto_.sendAck(F("MANUAL"));
        } else {
            proto_.sendError(F("MANUAL"), F("INVALID_STATE"));
        }
    }

    void onExitManual() override {
        safety_.feedHeartbeat(millis());
        if (engine_.exitManual(cfg_)) {
            proto_.sendAck(F("EXIT"));
        } else {
            proto_.sendError(F("EXIT"), F("NOT_IN_MANUAL"));
        }
    }

    // Zeroes the current sensor, and the load cell if it is used. The reply is sent by
    // finishTare(): at once without a load cell, after about 1 s with one.
    void onTare() override {
        safety_.feedHeartbeat(millis());
        if (engine_.isActivelyRunning() || tarePending_) {
            proto_.sendError(F("TARE"), F("BUSY"));
            return;
        }
        if (!current_.tare() || (usesLoadCell() && !thrust_.tare())) {
            proto_.sendError(F("TARE"), F("FAILED"));
            return;
        }
        tarePending_ = true;
    }

    // Always accepted, in every state
    void onStop() override {
        safety_.triggerSoftwareEstop();
        engine_.enterFault(cfg_);
        proto_.sendAck(F("STOP"));
        reportFaults(safety_.latchedFaults());
    }

    void onReset() override {
        safety_.feedHeartbeat(millis());
        if (safety_.resetFaults()) {
            engine_.resetToDisarmed(cfg_);
            lastFaultMask_ = Fault::NONE;
            proto_.sendAck(F("RESET"));
        } else {
            proto_.sendError(F("RESET"), F("ACTIVE_FAULT"));
            proto_.sendFaultEvent(safety_.latchedFaults());
        }
    }

private:
    // ---------------- Periodic tasks ----------------
    // Every SENSOR_POLL_MS
    void pollSensors() {
        voltage_.update();
        current_.update();
        mosfetTemp_.update();
        heatsinkTemp_.update();
        thrust_.update();
        finishTare();
    }

    // Every CONTROL_TICK_MS. Safety comes first: the state machine only runs without a fault.
    void runControlTick(uint32_t now) {
        const uint16_t faults = safety_.evaluate(
            now,
            engine_.isArmedOrArming(),
            cfg_,
            voltage_.readVolts(),
            current_.readAmps(),
            mosfetTemp_.readCelsius(),
            heatsinkTemp_.readCelsius(),
            thrust_.readGrams()
        );

        if (faults != Fault::NONE) {
            if (engine_.state() != SystemState::FAULT) {
                engine_.enterFault(cfg_);
            }
            if (faults != lastFaultMask_) {
                reportFaults(faults);
            }
            return;
        }

        engine_.update(now, cfg_);
        if (engine_.consumeStageChanged()) {
            proto_.sendStageEvent(engine_.stage());
        }
        if (engine_.consumeJustCompleted()) {
            proto_.sendEvent(F("COMPLETE"), F("DONE"));
        }
    }

    // Every TELEMETRY_PERIOD_MS
    void sendTelemetry(uint32_t now) {
        const TelemetrySnapshot snap = {
            now,
            engine_.state(),
            engine_.stage(),
            esc_.currentPulseUs(),
            voltage_.readVolts(),
            current_.readAmps(),
            mosfetTemp_.readCelsius(),
            heatsinkTemp_.readCelsius(),
            thrust_.readGrams(),
            safety_.latchedFaults()
        };
        proto_.sendTelemetry(snap);
    }

    // Sensor check before the motor may start. Reports the reasons to the PC if it fails.
    bool passesPreCheck(const __FlashStringHelper* cmd) {
        const uint16_t block = safety_.checkPreTestInterlock(
            cfg_,
            voltage_.readVolts(),
            current_.readAmps(),
            mosfetTemp_.readCelsius(),
            heatsinkTemp_.readCelsius(),
            thrust_.readGrams()
        );
        if (block == Fault::NONE) {
            return true;
        }
        proto_.sendError(cmd, F("PRECHECK_FAILED"));
        proto_.sendFaultEvent(block);
        return false;
    }

    // Sends the reply of a TARE command once the load cell is done
    void finishTare() {
        if (!tarePending_ || thrust_.isTaring()) {
            return;
        }
        tarePending_ = false;
        if (usesLoadCell() && thrust_.readGrams().status == SensorStatus::DISCONNECTED) {
            proto_.sendError(F("TARE"), F("FAILED"));
        } else {
            proto_.sendAck(F("TARE"));
        }
    }

    // Remembers what was sent, so each change of the faults is reported only once
    void reportFaults(uint16_t faults) {
        lastFaultMask_ = faults;
        proto_.sendFaultEvent(faults);
    }

    bool usesLoadCell() const { return cfg_.thrustMode == ThrustMode::HX711; }

    IVoltageSensor& voltage_;
    ICurrentSensor& current_;
    ITemperatureSensor& mosfetTemp_;
    ITemperatureSensor& heatsinkTemp_;
    IThrustSensor& thrust_;
    IEscOutput& esc_;

    SafetyMonitor safety_;
    ProfileEngine engine_;
    SerialProtocol proto_;
    RuntimeTestConfig cfg_;

    uint32_t lastSensorMs_;
    uint32_t lastControlMs_;
    uint32_t lastTelemetryMs_;
    uint16_t lastFaultMask_;  // Faults the PC already knows about
    bool tarePending_;        // TARE was accepted, its reply is still open
};

} // namespace TestBench
