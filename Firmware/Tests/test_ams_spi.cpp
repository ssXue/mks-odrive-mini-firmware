#include <doctest.h>
#include "MotorControl/ams_spi.hpp"

using Response = AmsSpiEncoder::Response;

TEST_CASE("AMS ignores the first reply and accepts the full 14-bit angle range") {
    AmsSpiEncoder encoder;
    uint16_t angle = 0x1234;
    CHECK(encoder.next_command() == 0xffff);
    CHECK(encoder.decode(0, angle) == Response::discard);
    CHECK(angle == 0x1234);
    CHECK(encoder.decode(0, angle) == Response::angle);
    CHECK(angle == 0);
    CHECK(encoder.decode(0x3fff, angle) == Response::angle);
    CHECK(angle == 0x3fff);
}

TEST_CASE("AMS leaves the last angle intact across an isolated or sustained parity error") {
    AmsSpiEncoder encoder;
    uint16_t angle = 0;
    encoder.decode(0, angle);
    CHECK(encoder.decode(0x8001, angle) == Response::angle);
    for (unsigned bit = 0; bit < 16; ++bit) {
        CHECK(encoder.decode(0x8001 ^ (1u << bit), angle) == Response::parity_error);
        CHECK(angle == 1);
        CHECK(encoder.next_command() == 0xffff);
    }
    CHECK(encoder.decode(0x8002, angle) == Response::angle);
    CHECK(angle == 2);
}

TEST_CASE("AMS clears EF and never publishes the error register as an angle") {
    AmsSpiEncoder encoder;
    uint16_t angle = 17;
    encoder.decode(0, angle);
    CHECK(encoder.decode(0xc000, angle) == Response::error_flag);
    CHECK(encoder.next_command() == 0x4001);
    CHECK(encoder.decode(0xc000, angle) == Response::discard);
    CHECK(encoder.next_command() == 0xffff);
    CHECK(encoder.decode(0x0003, angle) == Response::discard);
    CHECK(angle == 17);
    CHECK(encoder.decode(0x8004, angle) == Response::angle);
    CHECK(angle == 4);
    // MISO stuck high has valid even parity but always reports an error.
    for (unsigned i = 0; i < 16; ++i) {
        CHECK(encoder.decode(0xffff, angle) != Response::angle);
        CHECK(angle == 4);
    }
}

TEST_CASE("AMS re-primes the read pipeline after an uncertain transfer") {
    AmsSpiEncoder encoder;
    uint16_t angle = 17;
    encoder.decode(0, angle);
    encoder.decode(0xc000, angle);
    encoder.reset();
    CHECK(encoder.next_command() == 0xffff);
    CHECK(encoder.decode(0x0003, angle) == Response::discard);
    CHECK(angle == 17);
    CHECK(encoder.decode(0x8008, angle) == Response::angle);
    CHECK(angle == 8);
}
