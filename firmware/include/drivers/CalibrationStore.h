#pragma once

#include <Arduino.h>
#include <EEPROM.h>
#include <math.h>

namespace TestBench {

// Keeps the scale factor of the load cell in the EEPROM, so it survives a power cut and also a new
// upload of the firmware. A record that is empty, damaged or half-written is ignored.
//
// Writing takes about 25 ms, so it is only done while the bench is disarmed.
namespace CalibrationStore {

struct Record {
    uint16_t magic;
    float scaleFactor;
    uint8_t checksum;
};

constexpr int ADDRESS = 0;
constexpr uint16_t MAGIC = 0x4C43;  // Change it when the layout of Record changes

inline uint8_t checksumOf(const Record& record) {
    const uint8_t* bytes = reinterpret_cast<const uint8_t*>(&record);
    uint8_t sum = 0xA5;
    for (uint8_t i = 0; i < offsetof(Record, checksum); ++i) {
        sum = static_cast<uint8_t>((sum << 1) | (sum >> 7)) ^ bytes[i];
    }
    return sum;
}

// false if there is no usable record, scaleFactor is not changed then
inline bool load(float& scaleFactor) {
    Record record;
    EEPROM.get(ADDRESS, record);
    if (record.magic != MAGIC || record.checksum != checksumOf(record) ||
        !isfinite(record.scaleFactor) || record.scaleFactor == 0.0f) {
        return false;
    }
    scaleFactor = record.scaleFactor;
    return true;
}

// Reads the record back. false if the EEPROM did not keep it.
inline bool save(float scaleFactor) {
    Record record = {MAGIC, scaleFactor, 0};
    record.checksum = checksumOf(record);
    EEPROM.put(ADDRESS, record);  // Writes only the bytes that differ

    float stored = 0.0f;
    return load(stored) && stored == scaleFactor;
}

inline void clear() {
    EEPROM.put(ADDRESS, static_cast<uint16_t>(0xFFFF));
}

} // namespace CalibrationStore
} // namespace TestBench
