#include <doctest.h>
#include <array>
#include <cstring>
#include "MotorControl/nvm_config.hpp"

namespace {
// Abbreviated flash records with nonzero bytes in formerly unused padding.
std::array<uint8_t, 10> flash;
}

int NVM_init() { return 0; }
int NVM_read(size_t offset, uint8_t* data, size_t size) {
    if (offset + size > flash.size()) return -1;
    std::memcpy(data, flash.data() + offset, size);
    return 0;
}
size_t NVM_get_max_write_length() { return flash.size(); }
int NVM_start_write(size_t size) { return size <= flash.size() ? 0 : -1; }
int NVM_write(size_t offset, uint8_t* data, size_t size) {
    if (offset + size > flash.size()) return -1;
    std::memcpy(flash.data() + offset, data, size);
    return 0;
}
int NVM_commit() { return 0; }

TEST_CASE("NVM identifies v1 and v2 records and writes v3") {
    flash = {1, 0, 0, 0, 1, 0xab, 0xcd, 0xef, 0xb4, 0x1e};
    ConfigManager manager;
    std::array<uint8_t, 8> payload;
    uint16_t version = 0;
    size_t size = 0;
    REQUIRE(manager.start_load());
    REQUIRE(manager.read(&payload));
    REQUIRE(manager.finish_load(&size, &version));
    CHECK(size == flash.size());
    CHECK(version == 1);

    flash[8] = 0x90;
    flash[9] = 0x35;
    REQUIRE(manager.start_load());
    REQUIRE(manager.read(&payload));
    REQUIRE(manager.finish_load(&size, &version));
    CHECK(version == 2);

    REQUIRE(manager.prepare_store());
    REQUIRE(manager.write(&payload));
    REQUIRE(manager.start_store(&size));
    REQUIRE(manager.write(&payload));
    REQUIRE(manager.finish_store());
    CHECK(flash[8] == 0xaf);
    CHECK(flash[9] == 0xc7);
    REQUIRE(manager.start_load());
    REQUIRE(manager.read(&payload));
    REQUIRE(manager.finish_load(&size, &version));
    CHECK(version == 3);

    SUBCASE("unknown version") {
        flash[8] = 0xd8;
        flash[9] = 0x63;
    }
    SUBCASE("damaged v3 payload") {
        flash[0] ^= 0x01;
    }

    REQUIRE(manager.start_load());
    REQUIRE(manager.read(&payload));
    CHECK_FALSE(manager.finish_load(&size, &version));
}
