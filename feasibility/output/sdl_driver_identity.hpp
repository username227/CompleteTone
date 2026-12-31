#pragma once
#include <string_view>

namespace ct_output {
// The public qualification identifier is lowercase. SDL's pinned bootstrap
// advertises "AAudio" (and its selector matches driver names ignoring case).
// Match the exact advertised identity, never accept another driver or a fallback.
constexpr std::string_view sdl_driver_name(std::string_view request) {
    if(request=="null") return "dummy";
    if(request=="aaudio") return "AAudio";
    return request;
}
constexpr bool sdl_driver_matches(std::string_view request,std::string_view selected) {
    return !selected.empty() && selected==sdl_driver_name(request);
}
constexpr std::string_view sdl_report_backend(std::string_view selected) {
    return selected=="AAudio" ? "aaudio" : selected;
}
}
