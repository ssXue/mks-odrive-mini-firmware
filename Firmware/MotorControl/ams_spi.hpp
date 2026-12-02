#pragma once

#include <cstdint>

// AS5047P / AS5048A return the response to the previous SPI command.
class AmsSpiEncoder {
public:
    enum class Response { angle, discard, parity_error, error_flag };

    uint16_t next_command() const {
        // Even-parity read of ANGLE (0x3fff) or the clear-on-read ERRFL (0x0001).
        return phase_ == Phase::send_clear ? 0x4001 : 0xffff;
    }

    void reset() { phase_ = Phase::prime; }

    Response decode(uint16_t frame, uint16_t& angle) {
        if (phase_ == Phase::send_clear) {
            // The clear command is on the wire; this is still an older response.
            phase_ = Phase::discard_clear_reply;
            return Response::discard;
        }
        if (phase_ != Phase::angle) {
            // No previous angle request at startup, after a failed transfer,
            // or while receiving the error register.
            phase_ = Phase::angle;
            return Response::discard;
        }
        if (has_odd_parity(frame)) {
            return Response::parity_error;
        }
        if (frame & 0x4000) {
            phase_ = Phase::send_clear;
            return Response::error_flag;
        }
        angle = frame & 0x3fff;
        return Response::angle;
    }

private:
    static bool has_odd_parity(uint16_t word) {
        word ^= word >> 8;
        word ^= word >> 4;
        word ^= word >> 2;
        word ^= word >> 1;
        return word & 1;
    }

    enum class Phase : uint8_t { prime, angle, send_clear, discard_clear_reply };
    Phase phase_ = Phase::prime;
};
