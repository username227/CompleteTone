#include "ctfeas/measurement.hpp"

#include <array>
#include <cstdint>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <locale>

int main(int argc, char** argv) {
    if (argc != 2) {
        std::cerr << "Usage: ct_fixture_read GENERATED_FIXTURE\n";
        return 2;
    }
    std::array<char, 65536> buffer{};
    std::uint64_t bytes = 0;
    std::uint64_t byte_sum = 0;
    ctfeas::Stopwatch timer;
    std::ifstream input(argv[1], std::ios::binary);
    if (!input) {
        std::cerr << "Cannot open fixture\n";
        return 1;
    }
    while (input.read(buffer.data(), buffer.size()) || input.gcount() > 0) {
        const auto count = input.gcount();
        bytes += static_cast<std::uint64_t>(count);
        for (std::streamsize i = 0; i < count; ++i)
            byte_sum += static_cast<unsigned char>(buffer[static_cast<std::size_t>(i)]);
    }
    if (input.bad() || !input.eof()) {
        std::cerr << "Fixture read failed\n";
        return 1;
    }
    ctfeas::Measurement result{timer.seconds(), bytes};
    std::cout.imbue(std::locale::classic());
    std::cout << std::setprecision(17)
              << "{\"operation\":\"fixture_byte_read_and_sum\","
              << "\"compiler\":\"" CT_COMPILER "\","
              << "\"build_config\":\"" CT_BUILD_CONFIG "\","
              << "\"unit\":\"bytes\",\"units\":" << result.units
              << ",\"elapsed_seconds\":" << result.elapsed_seconds
              << ",\"units_per_second\":" << result.units_per_second()
              << ",\"byte_sum\":" << byte_sum << "}\n";
}
