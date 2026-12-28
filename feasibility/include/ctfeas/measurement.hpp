#pragma once

#include <chrono>
#include <cstdint>

namespace ctfeas {

// Measures only an explicitly delimited synchronous operation.
class Stopwatch {
    using Clock = std::chrono::steady_clock;
    Clock::time_point start_ = Clock::now();

public:
    [[nodiscard]] double seconds() const noexcept {
        return std::chrono::duration<double>(Clock::now() - start_).count();
    }
};

struct Measurement {
    double elapsed_seconds;
    std::uint64_t units;

    [[nodiscard]] double units_per_second() const noexcept {
        return elapsed_seconds > 0 ? static_cast<double>(units) / elapsed_seconds : 0.0;
    }
};

} // namespace ctfeas
