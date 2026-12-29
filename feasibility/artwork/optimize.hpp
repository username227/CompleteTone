#pragma once
#include <cstdint>
#include <cstddef>
#include <span>
#include <vector>

namespace ct::artwork {
struct Options {
    int max_width = 800;
    int max_height = 800;
    int jpeg_quality = 85; // Experimental setting, not a production default.
    std::size_t max_bytes = 0; // 0: no user byte cap; retain selected quality.
};
struct Encoded {
    std::vector<std::uint8_t> bytes;
    int width, height, channels;
};
// Explicit optimization only; bytes in, bytes out, no file or tag mutation.
// Throws on unsupported/malformed input or resource limits.
Encoded optimize(std::span<const std::uint8_t> input, Options options);
inline constexpr std::size_t max_encoded = 32 * 1024 * 1024;
}
