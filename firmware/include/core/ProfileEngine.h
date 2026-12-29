#pragma once

#include <Arduino.h>
#include "hal/Types.h"
#include "hal/IEscOutput.h"
#include "TestBenchConfig.h"

namespace TestBench {

// State machine of the test. Decides which pulse the ESC gets at any moment.
//
//   IDLE / COMPLETED --START--> ARMING --> RUNNING (stages, see updateRunning) --> COMPLETED
//   IDLE / COMPLETED --MANUAL-> MANUAL --EXIT--> IDLE
//   any state --STOP or fault--> FAULT --RESET--> IDLE
//
// Nothing here waits: update() is called every CONTROL_TICK_MS and only compares times.
// Faults are detected by SafetyMonitor, this class just reacts to enterFault().
class ProfileEngine {
public:
    explicit ProfileEngine(IEscOutput& esc)
        : esc_(esc),
          state_(SystemState::IDLE),
          stage_(TestStage::NONE),
          activeProfile_(TestProfileId::PROFILE_A_ENDURANCE),
          armSubStep_(0),
          stageStartMs_(0),
          lastRampMs_(0),
          currentPwmFloat_(0.0f),
          manualTargetUs_(0),
          stageChanged_(false),
          justCompleted_(false) {}

    // Starts with the arming sequence. false if a test or manual mode is active, or a fault is latched.
    bool startProfile(TestProfileId profile, const RuntimeTestConfig& cfg, uint32_t nowMs) {
        if (state_ != SystemState::IDLE && state_ != SystemState::COMPLETED) {
            return false;
        }
        activeProfile_ = profile;
        state_ = SystemState::ARMING;
        stage_ = TestStage::NONE;
        armSubStep_ = 0;
        stageStartMs_ = nowMs;
        justCompleted_ = false;
        holdNeutral(cfg);
        return true;
    }

    // Sets the manual target; update() ramps toward it at cfg.rampRateUsPerSec
    bool setManualPwm(uint16_t pulseUs, const RuntimeTestConfig& cfg, uint32_t nowMs) {
        if (state_ == SystemState::FAULT ||
            state_ == SystemState::ARMING ||
            state_ == SystemState::RUNNING) {
            return false;
        }
        // Second line of defense, TestBenchApp has already rejected values outside the range
        if (pulseUs < cfg.minPulseUs) pulseUs = cfg.minPulseUs;
        if (pulseUs > cfg.maxPulseUs) pulseUs = cfg.maxPulseUs;

        manualTargetUs_ = pulseUs;
        if (state_ == SystemState::IDLE || state_ == SystemState::COMPLETED) {
            state_ = SystemState::MANUAL;
            stage_ = TestStage::NONE;
            lastRampMs_ = nowMs;
            holdNeutral(cfg);
        }
        return true;
    }

    // Leaves manual mode. The output jumps to neutral, without a ramp.
    bool exitManual(const RuntimeTestConfig& cfg) {
        if (state_ != SystemState::MANUAL) {
            return false;
        }
        state_ = SystemState::IDLE;
        holdNeutral(cfg);
        return true;
    }

    // Neutral at once, then locked until resetToIdle()
    void enterFault(const RuntimeTestConfig& cfg) {
        state_ = SystemState::FAULT;
        stage_ = TestStage::NONE;
        currentPwmFloat_ = static_cast<float>(cfg.neutralPulseUs);
        esc_.safeShutdown(cfg.neutralPulseUs);
    }

    // Drives the ESC to the configured neutral. Also called after a new CFG is accepted,
    // so an idle ESC never keeps the neutral of the previous configuration.
    void holdNeutral(const RuntimeTestConfig& cfg) {
        currentPwmFloat_ = static_cast<float>(cfg.neutralPulseUs);
        esc_.writeNeutral(cfg.neutralPulseUs);
    }

    // Called after RESET, once SafetyMonitor has cleared the faults
    void resetToIdle(const RuntimeTestConfig& cfg) {
        state_ = SystemState::IDLE;
        stage_ = TestStage::NONE;
        justCompleted_ = false;
        holdNeutral(cfg);
    }

    // One control tick. Not called while a fault is latched.
    void update(uint32_t nowMs, const RuntimeTestConfig& cfg) {
        stageChanged_ = false;
        justCompleted_ = false;

        if (state_ == SystemState::ARMING) {
            updateArming(nowMs, cfg);
        } else if (state_ == SystemState::RUNNING) {
            updateRunning(nowMs, cfg);
        } else if (state_ == SystemState::MANUAL) {
            rampToward(manualTargetUs_, cfg.rampRateUsPerSec, nowMs);
        }
    }

    SystemState state() const { return state_; }
    TestStage stage() const { return stage_; }
    TestProfileId activeProfile() const { return activeProfile_; }

    // True whenever the motor may turn. The heartbeat timeout applies only then.
    bool isActivelyRunning() const {
        return state_ == SystemState::ARMING ||
               state_ == SystemState::RUNNING ||
               state_ == SystemState::MANUAL;
    }

    // These two report an event once: reading it clears it
    bool consumeStageChanged() {
        const bool v = stageChanged_;
        stageChanged_ = false;
        return v;
    }

    bool consumeJustCompleted() {
        const bool v = justCompleted_;
        justCompleted_ = false;
        return v;
    }

private:
    // The three arming steps, described in TestBenchConfig.h section 5
    void updateArming(uint32_t nowMs, const RuntimeTestConfig& cfg) {
        if (armSubStep_ == 0) {
            if ((nowMs - stageStartMs_) >= Config::ESC.armStage1HoldMs) {
                esc_.writeArmZero();
                armSubStep_ = 1;
                stageStartMs_ = nowMs;
            }
        } else if (armSubStep_ == 1) {
            if ((nowMs - stageStartMs_) >= Config::ESC.armStage2HoldMs) {
                holdNeutral(cfg);
                armSubStep_ = 2;
                stageStartMs_ = nowMs;
            }
        } else {
            if ((nowMs - stageStartMs_) >= Config::ESC.armSettleHoldMs) {
                state_ = SystemState::RUNNING;
                enterStage(TestStage::RAMP_UP_1, nowMs);
            }
        }
    }

    // Every stage ends either when its ramp has arrived or when its time is over.
    // Profile A: RAMP_UP_1 -> HOLD_1 (endurancePulseUs) -> RAMP_DOWN_1
    // Profile B: RAMP_UP_1 -> HOLD_1 -> RAMP_DOWN_1 -> RECOVERY (recoveryPulseUs) -> RAMP_UP_2 -> HOLD_2 -> RAMP_DOWN_2
    void updateRunning(uint32_t nowMs, const RuntimeTestConfig& cfg) {
        if (activeProfile_ == TestProfileId::PROFILE_A_ENDURANCE) {
            switch (stage_) {
                case TestStage::RAMP_UP_1:
                    if (rampToward(cfg.endurancePulseUs, cfg.rampRateUsPerSec, nowMs)) {
                        enterStage(TestStage::HOLD_1, nowMs);
                    }
                    break;

                case TestStage::HOLD_1:
                    esc_.writePulseUs(cfg.endurancePulseUs);
                    if ((nowMs - stageStartMs_) >= cfg.enduranceDurationMs) {
                        enterStage(TestStage::RAMP_DOWN_1, nowMs);
                    }
                    break;

                case TestStage::RAMP_DOWN_1:
                    if (rampToward(cfg.neutralPulseUs, cfg.rampRateUsPerSec, nowMs)) {
                        holdNeutral(cfg);
                        state_ = SystemState::COMPLETED;
                        stage_ = TestStage::NONE;
                        justCompleted_ = true;
                    }
                    break;

                default:
                    break;
            }
            return;
        }

        switch (stage_) {
            case TestStage::RAMP_UP_1:
                if (rampToward(cfg.maxPulseUs, cfg.rampRateUsPerSec, nowMs)) {
                    enterStage(TestStage::HOLD_1, nowMs);
                }
                break;

            case TestStage::HOLD_1:
                esc_.writePulseUs(cfg.maxPulseUs);
                if ((nowMs - stageStartMs_) >= cfg.hold1DurationMs) {
                    enterStage(TestStage::RAMP_DOWN_1, nowMs);
                }
                break;

            case TestStage::RAMP_DOWN_1:
                if (rampToward(cfg.recoveryPulseUs, cfg.rampRateUsPerSec, nowMs)) {
                    enterStage(TestStage::RECOVERY, nowMs);
                }
                break;

            case TestStage::RECOVERY:
                esc_.writePulseUs(cfg.recoveryPulseUs);
                if ((nowMs - stageStartMs_) >= cfg.recoveryDurationMs) {
                    enterStage(TestStage::RAMP_UP_2, nowMs);
                }
                break;

            case TestStage::RAMP_UP_2:
                if (rampToward(cfg.maxPulseUs, cfg.rampRateUsPerSec, nowMs)) {
                    enterStage(TestStage::HOLD_2, nowMs);
                }
                break;

            case TestStage::HOLD_2:
                esc_.writePulseUs(cfg.maxPulseUs);
                if ((nowMs - stageStartMs_) >= cfg.hold2DurationMs) {
                    enterStage(TestStage::RAMP_DOWN_2, nowMs);
                }
                break;

            case TestStage::RAMP_DOWN_2:
                if (rampToward(cfg.neutralPulseUs, cfg.rampRateUsPerSec, nowMs)) {
                    holdNeutral(cfg);
                    state_ = SystemState::COMPLETED;
                    stage_ = TestStage::NONE;
                    justCompleted_ = true;
                }
                break;

            default:
                break;
        }
    }

    void enterStage(TestStage nextStage, uint32_t nowMs) {
        stage_ = nextStage;
        stageStartMs_ = nowMs;
        lastRampMs_ = nowMs;
        stageChanged_ = true;
    }

    // Moves the output toward the target by rate * elapsed time. Returns true when it has arrived.
    bool rampToward(uint16_t targetUs, uint16_t rateUsPerSec, uint32_t nowMs) {
        const uint32_t dtMs = nowMs - lastRampMs_;
        lastRampMs_ = nowMs;

        const float step = (static_cast<float>(rateUsPerSec) * static_cast<float>(dtMs)) / 1000.0f;
        const float target = static_cast<float>(targetUs);

        if (currentPwmFloat_ < target) {
            currentPwmFloat_ += step;
            if (currentPwmFloat_ >= target) {
                currentPwmFloat_ = target;
                esc_.writePulseUs(targetUs);
                return true;
            }
        } else if (currentPwmFloat_ > target) {
            currentPwmFloat_ -= step;
            if (currentPwmFloat_ <= target) {
                currentPwmFloat_ = target;
                esc_.writePulseUs(targetUs);
                return true;
            }
        } else {
            esc_.writePulseUs(targetUs);
            return true;
        }

        esc_.writePulseUs(static_cast<uint16_t>(currentPwmFloat_ + 0.5f));
        return false;
    }

    IEscOutput& esc_;
    SystemState state_;
    TestStage stage_;
    TestProfileId activeProfile_;
    uint8_t armSubStep_;       // Arming step: 0, 1 or 2
    uint32_t stageStartMs_;    // Start of the current stage or arming step
    uint32_t lastRampMs_;      // Time of the last ramp step
    float currentPwmFloat_;    // Output in us. A float, because slow ramps move less than 1 us per tick
    uint16_t manualTargetUs_;  // Where manual mode is ramping to
    bool stageChanged_;        // Event flags, see consumeStageChanged()
    bool justCompleted_;
};

} // namespace TestBench
