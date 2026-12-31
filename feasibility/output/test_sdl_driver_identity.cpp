#include "sdl_driver_identity.hpp"
using namespace ct_output;
static_assert(sdl_driver_name("aaudio")=="AAudio");
static_assert(sdl_driver_matches("aaudio","AAudio"));
static_assert(!sdl_driver_matches("aaudio","openslES"));
static_assert(!sdl_driver_matches("aaudio","dummy"));
static_assert(!sdl_driver_matches("aaudio",""));
static_assert(!sdl_driver_matches("aaudio","AAudio,openslES"));
static_assert(sdl_report_backend("AAudio")=="aaudio");
static_assert(sdl_driver_matches("null","dummy"));
static_assert(sdl_driver_matches("alsa","alsa"));
static_assert(sdl_driver_matches("pipewire","pipewire"));
static_assert(sdl_driver_matches("pulseaudio","pulseaudio"));
static_assert(!sdl_driver_matches("pipewire","pulseaudio"));
int main() {
    // These checks remain active in Release and exercise the same helpers as
    // both device enumeration and the transport open path.
    return sdl_driver_matches("aaudio","AAudio") &&
           !sdl_driver_matches("aaudio","openslES") &&
           sdl_report_backend("AAudio")=="aaudio" ? 0 : 1;
}
