#pragma once

#include <Arduino.h>
#include <errno.h>
#include <stdlib.h>
#include <string.h>
#include "hal/Types.h"
#include "TestBenchConfig.h"

namespace TestBench {

// Receives the checked commands. Implemented by TestBenchApp.
class ICommandHandler {
public:
    virtual void onPing() = 0;
    virtual void onHeartbeat() = 0;
    virtual void onConfigure(const RuntimeTestConfig& newCfg) = 0;  // newCfg.sweep is not set
    virtual void onConfigureSweep(const SweepConfig& newSweep) = 0;
    virtual void onArm() = 0;
    virtual void onDisarm() = 0;
    virtual void onStartProfile(TestProfileId profile) = 0;
    virtual void onManualPwm(uint16_t pulseUs) = 0;
    virtual void onExitManual() = 0;
    virtual void onTare() = 0;
    virtual void onCalibrateZero() = 0;
    virtual void onCalibrateWeight(float grams) = 0;
    virtual void onResetCalibration() = 0;
    virtual void onStop() = 0;
    virtual void onReset() = 0;

protected:
    ~ICommandHandler() = default;
};

// Text protocol over USB serial, one line per message. Full description: docs/SERIAL_PROTOCOL.md.
//
// Receiving: collects characters into a line, checks the fields and calls ICommandHandler.
// Sending:   TEL (telemetry), ACK / ERR (replies) and EVT (events).
//
// Works with a fixed buffer and no Arduino String, so the memory cannot fragment. F("...")
// keeps the texts in flash instead of the 2 KB of RAM.
class SerialProtocol {
public:
    explicit SerialProtocol(Stream& stream)
        : stream_(stream), rxLen_(0), discardingLine_(false) {
        rxBuf_[0] = '\0';
    }

    // Handles everything that has arrived. Never waits for more.
    void poll(ICommandHandler& handler) {
        while (stream_.available() > 0) {
            const char c = static_cast<char>(stream_.read());
            if (c == '\r') continue;

            if (c == '\n') {
                rxBuf_[rxLen_] = '\0';
                if (!discardingLine_ && rxLen_ > 0) {
                    dispatchLine(rxBuf_, handler);
                }
                discardingLine_ = false;
                rxLen_ = 0;
                rxBuf_[0] = '\0';
                continue;
            }

            if (discardingLine_) continue;

            if (rxLen_ < (RX_BUFFER_SIZE - 1)) {
                rxBuf_[rxLen_++] = c;
            } else {
                // Overflow guard: drop everything up to the next '\n', so the tail of an
                // oversized line is never executed as a new command
                discardingLine_ = true;
                rxLen_ = 0;
                rxBuf_[0] = '\0';
                sendError(F("RX"), F("LINE_TOO_LONG"));
            }
        }
    }

    void sendTelemetry(const TelemetrySnapshot& snap) {
        stream_.print(F("TEL,"));
        stream_.print(snap.timestampMs);
        stream_.print(',');
        stream_.print(static_cast<uint8_t>(snap.state));
        stream_.print(',');
        stream_.print(static_cast<uint8_t>(snap.stage));
        stream_.print(',');
        stream_.print(snap.pwmUs);
        stream_.print(',');
        // An unexpected bus voltage is sent as measured: "8.1 V" explains the fault, "no reading" does not
        printReading(snap.voltage, 2, true);
        stream_.print(',');
        printReading(snap.current, 2);
        stream_.print(',');
        printReading(snap.mosfetTemp, 1);
        stream_.print(',');
        printReading(snap.heatsinkTemp, 1);
        stream_.print(',');
        printReading(snap.thrust, 1);
        stream_.print(',');
        stream_.println(snap.faultMask);
    }

    void sendAck(const __FlashStringHelper* cmd, const __FlashStringHelper* info = nullptr) {
        stream_.print(F("ACK,"));
        stream_.print(cmd);
        if (info != nullptr) {
            stream_.print(',');
            stream_.print(info);
        }
        stream_.println();
    }

    // ACK with a number: raw counts, or a scale factor with four decimals
    void sendAckValue(const __FlashStringHelper* cmd, int32_t value) {
        beginAckValue(cmd);
        stream_.println(value);
    }

    void sendAckValue(const __FlashStringHelper* cmd, float value) {
        beginAckValue(cmd);
        stream_.println(value, 4);
    }

    void sendError(const __FlashStringHelper* cmd, const __FlashStringHelper* reason) {
        stream_.print(F("ERR,"));
        stream_.print(cmd);
        stream_.print(',');
        stream_.println(reason);
    }

    void sendEvent(const __FlashStringHelper* type, const __FlashStringHelper* detail) {
        stream_.print(F("EVT,"));
        stream_.print(type);
        stream_.print(',');
        stream_.println(detail);
    }

    void sendStageEvent(TestStage stage) {
        stream_.print(F("EVT,STAGE,"));
        stream_.println(static_cast<uint8_t>(stage));
    }

    // Four hexadecimal digits, for example EVT,FAULT,0x0040
    void sendFaultEvent(uint16_t faultMask) {
        stream_.print(F("EVT,FAULT,0x"));
        if (faultMask < 0x1000) stream_.print('0');
        if (faultMask < 0x0100) stream_.print('0');
        if (faultMask < 0x0010) stream_.print('0');
        stream_.println(faultMask, HEX);
    }

private:
    static constexpr size_t RX_BUFFER_SIZE = 112;  // The longest CFG has 96 characters

    void beginAckValue(const __FlashStringHelper* cmd) {
        stream_.print(F("ACK,"));
        stream_.print(cmd);
        stream_.print(',');
    }

    void printReading(const SensorReading& r, uint8_t decimals, bool showOutOfRange = false) {
        if (r.isValid() || (showOutOfRange && r.status == SensorStatus::OUT_OF_RANGE)) {
            stream_.print(r.value, decimals);
        } else {
            stream_.print(INVALID_READING, 1);
        }
    }

    // Returns the next comma-separated field, or nullptr when none is left. Unlike strtok()
    // it keeps empty fields, so "CFG,,1500" fails to parse instead of shifting the arguments.
    static char* nextField(char*& cursor) {
        if (cursor == nullptr) return nullptr;
        char* field = cursor;
        char* comma = strchr(cursor, ',');
        if (comma != nullptr) {
            *comma = '\0';
            cursor = comma + 1;
        } else {
            cursor = nullptr;
        }
        return field;
    }

    // The numeric parsers accept a field only if all of it is one number. The first
    // character must be a digit, which rejects signs, spaces, empty fields, "nan" and "inf".
    static bool startsWithDigit(const char* s) {
        return s != nullptr && *s >= '0' && *s <= '9';
    }

    static bool parseUint32(const char* s, uint32_t& out) {
        if (!startsWithDigit(s)) return false;
        char* end = nullptr;
        errno = 0;
        const unsigned long value = strtoul(s, &end, 10);
        if (errno != 0 || *end != '\0') return false;
        out = value;
        return true;
    }

    static bool parseUint16(const char* s, uint16_t& out) {
        uint32_t value = 0;
        if (!parseUint32(s, value) || value > UINT16_MAX) return false;
        out = static_cast<uint16_t>(value);
        return true;
    }

    static bool parseFloat(const char* s, float& out) {
        if (!startsWithDigit(s)) return false;
        char* end = nullptr;
        errno = 0;
        const double value = strtod(s, &end);
        if (errno != 0 || *end != '\0') return false;
        out = static_cast<float>(value);
        return true;
    }

    // Recognizes the command and checks its fields. args becomes nullptr after the last field, so
    // "args != nullptr" means that there is something extra at the end.
    void dispatchLine(char* line, ICommandHandler& handler) {
        char* args = line;
        const char* cmd = nextField(args);

        if (strcmp(cmd, "HB") == 0) {
            handler.onHeartbeat();
        } else if (strcmp(cmd, "PING") == 0) {
            handler.onPing();
        } else if (strcmp(cmd, "STOP") == 0) {
            handler.onStop();
        } else if (strcmp(cmd, "RESET") == 0) {
            handler.onReset();
        } else if (strcmp(cmd, "ARM") == 0) {
            handler.onArm();
        } else if (strcmp(cmd, "DISARM") == 0) {
            handler.onDisarm();
        } else if (strcmp(cmd, "EXIT") == 0) {
            handler.onExitManual();
        } else if (strcmp(cmd, "TARE") == 0) {
            handler.onTare();
        } else if (strcmp(cmd, "CAL_ZERO") == 0) {
            handler.onCalibrateZero();
        } else if (strcmp(cmd, "CAL_RESET") == 0) {
            handler.onResetCalibration();
        } else if (strcmp(cmd, "CAL_WEIGHT") == 0) {
            float grams = 0.0f;
            if (!parseFloat(nextField(args), grams) || args != nullptr) {
                sendError(F("CAL_WEIGHT"), F("INVALID_ARG"));
                return;
            }
            handler.onCalibrateWeight(grams);
        } else if (strcmp(cmd, "START") == 0) {
            uint16_t id = 0;
            if (!parseUint16(nextField(args), id) || args != nullptr) {
                sendError(F("START"), F("INVALID_ARG"));
                return;
            }
            if (id > static_cast<uint16_t>(TestProfileId::PROFILE_C_PERFORMANCE)) {
                sendError(F("START"), F("INVALID_PROFILE"));
                return;
            }
            handler.onStartProfile(static_cast<TestProfileId>(id));
        } else if (strcmp(cmd, "MANUAL") == 0) {
            uint16_t pulseUs = 0;
            if (!parseUint16(nextField(args), pulseUs) || args != nullptr) {
                sendError(F("MANUAL"), F("INVALID_ARG"));
                return;
            }
            handler.onManualPwm(pulseUs);
        } else if (strcmp(cmd, "CFG") == 0) {
            parseCfg(args, handler);
        } else if (strcmp(cmd, "SWEEP") == 0) {
            parseSweep(args, handler);
        } else {
            sendError(F("CMD"), F("UNKNOWN"));
        }
    }

    // CFG is accepted completely or not at all: one bad field rejects the whole command
    void parseCfg(char* args, ICommandHandler& handler) {
        constexpr uint8_t FIELD_COUNT = 14;
        const char* fields[FIELD_COUNT];
        for (uint8_t i = 0; i < FIELD_COUNT; ++i) {
            fields[i] = nextField(args);
        }
        if (fields[FIELD_COUNT - 1] == nullptr || args != nullptr) {
            sendError(F("CFG"), F("INVALID_ARG_COUNT"));
            return;
        }

        RuntimeTestConfig cfg = Config::DEFAULT_TEST_CONFIG;
        uint16_t mode = 0;
        const bool parsed =
            parseUint16(fields[0], cfg.minPulseUs) &&
            parseUint16(fields[1], cfg.neutralPulseUs) &&
            parseUint16(fields[2], cfg.maxPulseUs) &&
            parseUint16(fields[3], cfg.rampRateUsPerSec) &&
            parseUint32(fields[4], cfg.hold1DurationMs) &&
            parseUint32(fields[5], cfg.recoveryDurationMs) &&
            parseUint32(fields[6], cfg.hold2DurationMs) &&
            parseFloat(fields[7], cfg.maxMosfetTempC) &&
            parseFloat(fields[8], cfg.maxHeatsinkTempC) &&
            parseFloat(fields[9], cfg.maxCurrentA) &&
            parseUint16(fields[10], mode) &&
            parseUint16(fields[11], cfg.endurancePulseUs) &&
            parseUint32(fields[12], cfg.enduranceDurationMs) &&
            parseUint16(fields[13], cfg.recoveryPulseUs);
        if (!parsed) {
            sendError(F("CFG"), F("INVALID_ARG"));
            return;
        }

        if (mode > static_cast<uint16_t>(ThrustMode::DIGITAL_SCALE)) {
            sendError(F("CFG"), F("INVALID_THRUST_MODE"));
            return;
        }
        cfg.thrustMode = static_cast<ThrustMode>(mode);

        if (!Config::hasValidPwmOrder(cfg) || cfg.rampRateUsPerSec == 0) {
            sendError(F("CFG"), F("INVALID_RANGE"));
            return;
        }

        if (!Config::isWithinHardLimits(cfg)) {
            sendError(F("CFG"), F("OUT_OF_LIMITS"));
            return;
        }

        handler.onConfigure(cfg);
    }

    // The steps of Profile C. Whether they fit the PWM range is checked at START.
    void parseSweep(char* args, ICommandHandler& handler) {
        constexpr uint8_t FIELD_COUNT = 5;
        uint16_t values[FIELD_COUNT];
        for (uint8_t i = 0; i < FIELD_COUNT; ++i) {
            const char* field = nextField(args);
            if (field == nullptr) {
                sendError(F("SWEEP"), F("INVALID_ARG_COUNT"));
                return;
            }
            if (!parseUint16(field, values[i])) {
                sendError(F("SWEEP"), F("INVALID_ARG"));
                return;
            }
        }
        if (args != nullptr) {
            sendError(F("SWEEP"), F("INVALID_ARG_COUNT"));
            return;
        }
        const SweepConfig sweep = {values[0], values[1], values[2], values[3], values[4] != 0};
        if (values[4] > 1 || !Config::isWithinHardLimits(sweep)) {
            sendError(F("SWEEP"), F("OUT_OF_LIMITS"));
            return;
        }
        handler.onConfigureSweep(sweep);
    }

    Stream& stream_;
    char rxBuf_[RX_BUFFER_SIZE];
    size_t rxLen_;
    bool discardingLine_;  // The current line is too long and is being skipped
};

} // namespace TestBench
