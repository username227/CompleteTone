#pragma once
#include <algorithm>
#include <atomic>
#include <bit>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <cstdlib>
#include <ctime>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <limits>
#include <sstream>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>
#if defined(__linux__)
#include <sys/resource.h>
#endif
#ifdef CT_SDL
#include <SDL3/SDL.h>
#include "sdl_driver_identity.hpp"
#else
#include <miniaudio.h>
#endif

namespace ct_output {
using Clock = std::chrono::steady_clock;
using Bytes = std::vector<unsigned char>;
using namespace std::chrono_literals;

// Test-only clock observations. All callback-owned state is read only after
// shutdown; the controlling thread observes completion/error atomically.
struct Input {
    Bytes first, second;
    std::size_t frame_bytes{};
    std::size_t sent = 0, callbacks = 0, requested = 0, max_request = 0;
    std::size_t cross_boundary = 0, tail_frames = 0;
    Clock::time_point start{}, first_callback{}, last_callback{}, completed{};
    double largest_gap_ms = 0, largest_callback_us = 0;
    std::atomic<bool> done{false}, failed{false};
    std::atomic<unsigned> started{0}, stopped{0}, rerouted{0};
    std::size_t size() const { return first.size() + second.size(); }
    void prepare_playback() {}
    void validate_device(const struct Spec&,const struct Result&);
    void prepare_alsa_permutation() {
        const auto width=frame_bytes/6;
        const unsigned positions[6]={0,1,4,5,2,3};
        for(auto* segment:{&first,&second}) {
            for(std::size_t i=0;i<segment->size();i+=frame_bytes) {
                unsigned char original[24]{};
                std::memcpy(original,segment->data()+i,frame_bytes);
                for(unsigned ch=0;ch<6;++ch)
                    std::memcpy(segment->data()+i+ch*width,original+positions[ch]*width,width);
            }
        }
    }
    void begin(std::size_t bytes) {
        const auto now = Clock::now();
        if (!callbacks) first_callback = now;
        if (callbacks && !done.load(std::memory_order_relaxed))
            largest_gap_ms = std::max(largest_gap_ms,
                std::chrono::duration<double, std::milli>(now-last_callback).count());
        last_callback = now;
        ++callbacks;
        requested += bytes / frame_bytes;
        max_request = std::max(max_request, bytes / frame_bytes);
    }
    void end(Clock::time_point begin_at) {
        largest_callback_us = std::max(largest_callback_us,
            std::chrono::duration<double, std::micro>(Clock::now()-begin_at).count());
        if (sent == size() && !done.load(std::memory_order_relaxed)) {
            completed = Clock::now();
            done.store(true, std::memory_order_release);
        }
    }
    // Same two independently allocated source segments in both candidates.
    // No file I/O, allocation, waits, resampling, gain or logging here.
    template<class Deliver>
    void supply(std::size_t bytes, Deliver&& deliver) {
        if (bytes % frame_bytes) { failed.store(true); return; }
        const auto begin_at = Clock::now();
        begin(bytes);
        const auto payload = std::min(bytes, size()-sent);
        if (sent < first.size() && payload > first.size()-sent) ++cross_boundary;
        std::size_t remaining = payload;
        while (remaining) {
            const bool in_first = sent < first.size();
            const auto& part = in_first ? first : second;
            const auto offset = in_first ? sent : sent-first.size();
            const auto count = std::min(remaining, part.size()-offset);
            if (!deliver(part.data()+offset, count)) {
                failed.store(true);
                return;
            }
            sent += count;
            remaining -= count;
        }
        tail_frames += (bytes-payload)/frame_bytes; // ordinary EOF padding, not underruns
        end(begin_at);
    }
};

struct Spec {
    std::string format;
    unsigned rate{}, channels{}, period{};
};
struct Result {
    std::string candidate, version, backend, native_backend_name, device, input_adaptation="none", direct_alsa_pcm;
    Spec client, negotiated;
    std::vector<int> client_channel_map, device_channel_map;
    unsigned device_count{}, internal_periods{}, removed_events{}, format_changed_events{};
    bool enum_ok{}, native_geometry_at_close{}, exclusive_requested{};
    double init_ms{}, open_ms{}, start_ms{}, elapsed_ms{}, cpu_ms{};
    long peak_rss_kib = -1;
};

// The strict experiment checks the library boundary, not hardware/DAC or
// server DSP. Multi-channel mapping remains a separate qualified adapter.
inline bool same_geometry(const Spec& a,const Spec& b) {
    return a.format==b.format && a.rate==b.rate && a.channels==b.channels;
}
inline bool strict_requested() {
    const char* value=std::getenv("CT_OUTPUT_REQUIRE_NATIVE");return value && std::string(value)=="1";
}
inline void Input::validate_device(const Spec& request,const Result& r) {
    if(!strict_requested()) return;
    const auto describe=[](const Spec& x){return x.format+"/"+std::to_string(x.rate)+"/"+std::to_string(x.channels);};
    if(!same_geometry(request,r.negotiated) || !same_geometry(request,r.client))
        throw std::runtime_error("native geometry refused: requested "+describe(request)+", negotiated "+describe(r.negotiated));
    if(request.channels>2) throw std::runtime_error("strict multichannel mapping not qualified; use explicit mapped experiment");
    if(r.candidate=="SDL3") {
        if(!r.device_channel_map.empty() && r.device_channel_map.size()!=request.channels)
            throw std::runtime_error("native SDL channel mapping refused");
        for(std::size_t i=0;i<r.device_channel_map.size();++i)
            if(r.device_channel_map[i]!=static_cast<int>(i))
                throw std::runtime_error("native SDL channel mapping refused");
    } else if(r.client_channel_map!=r.device_channel_map ||
              (request.channels==2 && r.client_channel_map!=std::vector<int>{2,3})) {
        throw std::runtime_error("native miniaudio channel mapping refused");
    }
}
inline bool flag(const char* name) {
    const char* value=std::getenv(name);return value && std::string(value)=="1";
}
// Physical ALSA access is owner opt-in. No arbitrary PCM expressions,
// plugins, default fallback or string-to-device-name ambiguity here.
inline bool direct_hw(const std::string& driver,const std::string& name) {
    if(name.rfind("hw:",0)!=0) return false;
    if(driver!="alsa" || !flag("CT_OUTPUT_DIRECT_HW_TEST") || !strict_requested())
        throw std::runtime_error("direct ALSA hw requires explicit owner opt-in and native geometry check");
    const auto comma=name.find(',',3);
    auto digits=[](const std::string& x) {
        return !x.empty() && x.size()<=3 &&
            std::all_of(x.begin(),x.end(),[](char c){return c>='0'&&c<='9';});
    };
    if(comma==std::string::npos || !digits(name.substr(3,comma-3)) || !digits(name.substr(comma+1)))
        throw std::runtime_error("use numeric hw:CARD,DEVICE, without plugins or subdevice selection");
    return true;
}
inline double ms(Clock::time_point a, Clock::time_point b) {
    return std::chrono::duration<double, std::milli>(b-a).count();
}
inline std::string quote(const std::string& value) {
    std::ostringstream out;
    out << '"';
    for (const unsigned char c : value) {
        if (c == '"' || c == '\\') out << '\\' << c;
        else if (c < 32) out << "\\u00" << std::hex << std::setw(2) << std::setfill('0')
                             << static_cast<unsigned>(c) << std::dec;
        else out << c;
    }
    out << '"';
    return out.str();
}
inline void emit_spec(const Spec& spec) {
    std::cout << "{\"format\":" << quote(spec.format) << ",\"rate\":" << spec.rate
              << ",\"channels\":" << spec.channels << ",\"period_frames\":" << spec.period << '}';
}
inline void emit_map(const std::vector<int>& map) {
    std::cout << '[';
    for(std::size_t i=0;i<map.size();++i) {
        if(i) std::cout << ',';
        std::cout << map[i];
    }
    std::cout << ']';
}
template<class Source> void emit(const Result& r, const Source& s) {
    std::cout << std::fixed << std::setprecision(4)
        << "{\"candidate\":" << quote(r.candidate) << ",\"version\":" << quote(r.version)
        << ",\"backend\":" << quote(r.backend) << ",\"native_backend_name\":" << quote(r.native_backend_name)
        << ",\"device\":" << quote(r.device)
        << ",\"direct_alsa_pcm\":" << quote(r.direct_alsa_pcm)
        << ",\"exclusive_requested\":" << (r.exclusive_requested ? "true":"false")
        << ",\"native_geometry_at_close\":" << (r.native_geometry_at_close ? "true":"false")
        << ",\"input_adaptation\":" << quote(r.input_adaptation) << ",\"enumeration_ok\":" << (r.enum_ok ? "true":"false")
        << ",\"device_count\":" << r.device_count << ",\"client\":";
    emit_spec(r.client); std::cout << ",\"negotiated\":"; emit_spec(r.negotiated);
    std::cout << ",\"client_channel_map\":";
    emit_map(r.client_channel_map);
    std::cout << ",\"device_channel_map\":";
    emit_map(r.device_channel_map);
    std::cout << ",\"internal_periods\":" << r.internal_periods
        << ",\"initialization_ms\":" << r.init_ms << ",\"open_ms\":" << r.open_ms
        << ",\"start_call_ms\":" << r.start_ms << ",\"elapsed_ms\":" << r.elapsed_ms
        << ",\"process_cpu_ms\":" << r.cpu_ms << ",\"peak_rss_kib\":" << r.peak_rss_kib
        << ",\"first_callback_ms\":" << ms(s.start, s.first_callback)
        << ",\"last_payload_callback_ms\":" << ms(s.start, s.completed)
        << ",\"max_inter_callback_gap_ms_before_eof\":" << s.largest_gap_ms
        << ",\"max_callback_work_us\":" << s.largest_callback_us
        << ",\"callbacks\":" << s.callbacks << ",\"requested_client_frames\":" << s.requested
        << ",\"max_requested_client_frames\":" << s.max_request
        << ",\"supplied_frames\":" << s.sent/s.frame_bytes
        << ",\"source_frames\":" << s.size()/s.frame_bytes
        << ",\"track_boundary_in_callback\":" << s.cross_boundary
        << ",\"requested_tail_frames\":" << s.tail_frames
        << ",\"started_notifications\":" << s.started.load()
        << ",\"stopped_notifications\":" << s.stopped.load()
        << ",\"rerouted_notifications\":" << s.rerouted.load()
        << ",\"format_changed_events\":" << r.format_changed_events
        << ",\"removed_events\":" << r.removed_events << "}\n";
}
inline unsigned number(const std::string& str, unsigned min, unsigned max) {
    std::size_t pos = 0;
    const auto n = std::stoul(str, &pos);
    if (pos != str.size() || n < min || n > max) throw std::runtime_error("integer out of range");
    return static_cast<unsigned>(n);
}
inline Bytes load(const std::string& path) {
    std::ifstream file(path, std::ios::binary | std::ios::ate);
    const auto length = file.tellg();
    if (!file || length <= 0 || length > 128 * 1024 * 1024)
        throw std::runtime_error("expected nonempty fixture <=128 MiB");
    Bytes result(static_cast<std::size_t>(length));
    file.seekg(0);
    if (!file.read(reinterpret_cast<char*>(result.data()), length))
        throw std::runtime_error("fixture read failed");
    return result;
}
template<class Source> void wait_for_payload(const Source& s, unsigned rate, unsigned period, bool untimed) {
    // This is only a bounded TEST controller wait, not an engine polling policy.
    auto deadline = s.start + std::chrono::seconds(5) +
        std::chrono::milliseconds(1000 * (s.size()/s.frame_bytes)/rate);
    while (!s.done.load(std::memory_order_acquire) && !s.failed.load()) {
        if (Clock::now() > deadline) throw std::runtime_error("payload delivery timed out");
        std::this_thread::sleep_for(1ms);
    }
    if (s.failed.load()) throw std::runtime_error("callback refused data");
    // Let the last submitted period reach the test endpoint. This is not
    // a device drain guarantee: verify it independently from capture.
    const auto drain_ms = std::clamp(1000u * period / rate * 4u, 50u, 500u);
    std::this_thread::sleep_for(std::chrono::milliseconds(untimed ? 1 : std::getenv("CT_OUTPUT_PULSE_MONITOR_TEST") ? 350 : drain_ms));
}

#ifdef CT_SDL
inline std::string sdl_format(SDL_AudioFormat f) {
    if (f == SDL_AUDIO_S16) return "s16";
    if (f == SDL_AUDIO_S32) return "s32";
    if (f == SDL_AUDIO_F32) return "f32";
    return "other:" + std::to_string(f);
}
inline SDL_AudioFormat sdl_format(const std::string& f) {
    if (f == "s16") return SDL_AUDIO_S16;
    if (f == "s32") return SDL_AUDIO_S32;
    if (f == "f32") return SDL_AUDIO_F32;
    throw std::runtime_error("SDL3 has no packed s24 format");
}
template<class Source> void SDLCALL supply_sdl(void* user, SDL_AudioStream* stream, int amount, int) {
    auto& s = *static_cast<Source*>(user);
    if (amount <= 0) return;
    // SDL requests bytes in the unconverted input format.
    if (amount % static_cast<int>(s.frame_bytes)) {
        // Round up to whole frames; SDL may overestimate the source requirement.
        amount += static_cast<int>(s.frame_bytes) - amount % static_cast<int>(s.frame_bytes);
    }
    s.supply(static_cast<std::size_t>(amount), [&](const unsigned char* p, std::size_t n) {
        return SDL_PutAudioStreamData(stream, p, static_cast<int>(n));
    });
}
inline void require_sdl(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(std::string(what)+": "+SDL_GetError());
}
inline std::string sdl_driver_details(const std::string& request) {
    const char* current=SDL_GetCurrentAudioDriver();
    const char* hint=SDL_GetHint(SDL_HINT_AUDIO_DRIVER);
    std::string compiled;
    for(int i=0;i<SDL_GetNumAudioDrivers();++i) {
        const char* name=SDL_GetAudioDriver(i);
        if(i) compiled+=",";
        compiled+=name?name:"<unknown>";
    }
    return "requested="+request+", expected="+std::string(sdl_driver_name(request))+
        ", selected="+(current?current:"<none>")+", hint="+(hint?hint:"<none>")+
        ", compiled=["+compiled+"]";
}
inline void select_sdl_driver(const std::string& request) {
    const std::string name(sdl_driver_name(request));
    if(request=="aaudio") require_sdl(SDL_SetHint(SDL_HINT_ANDROID_LOW_LATENCY_AUDIO,
        std::getenv("CT_OUTPUT_CONVENTIONAL")?"0":"1"),"AAudio performance hint");
    if(!SDL_SetHint(SDL_HINT_AUDIO_DRIVER,name.c_str())) {
        const std::string error=SDL_GetError();
        throw std::runtime_error("select SDL driver: "+error+"; "+sdl_driver_details(request));
    }
}
inline void init_sdl_audio(const std::string& request) {
    if(!SDL_Init(SDL_INIT_AUDIO)) {
        const std::string error=SDL_GetError();
        throw std::runtime_error("initialize SDL audio: "+error+"; "+sdl_driver_details(request));
    }
}
inline std::string verified_sdl_driver(const std::string& request) {
    const char* current=SDL_GetCurrentAudioDriver();
    if(!current || !sdl_driver_matches(request,current))
        throw std::runtime_error("unexpected SDL driver: "+sdl_driver_details(request));
    return current;
}
inline void list_devices(const std::string& driver) {
    select_sdl_driver(driver);
    init_sdl_audio(driver);
    struct Quit {~Quit(){SDL_Quit();}} quit;
    (void)verified_sdl_driver(driver);
    int count=0;
    auto* devices=SDL_GetAudioPlaybackDevices(&count);
    if(!devices) throw std::runtime_error("SDL enumeration failed");
    for(int i=0;i<count;++i) {
        const char* name=SDL_GetAudioDeviceName(devices[i]);
        SDL_AudioSpec spec{};int period=0;
        const bool have=SDL_GetAudioDeviceFormat(devices[i],&spec,&period);
        std::cout<<"{\"id\":"<<devices[i]<<",\"name\":"<<quote(name?name:"")
                 <<",\"preferred_known\":"<<(have?"true":"false");
        if(have){std::cout<<",\"preferred\":";emit_spec({sdl_format(spec.format),static_cast<unsigned>(spec.freq),
            static_cast<unsigned>(spec.channels),static_cast<unsigned>(period)});}
        std::cout<<"}\n";
    }
    SDL_free(devices);
}
template<class Source> Result run(const std::string& driver, const std::string& name, const Spec& requested, Source& s) {
    Result r; r.candidate="SDL3";
    const bool direct=direct_hw(driver,name);
    if(flag("CT_OUTPUT_EXCLUSIVE_REQUEST")) throw std::runtime_error("SDL has no generic exclusive sharing request; use explicit owner direct ALSA path");
    if(direct){r.direct_alsa_pcm=name;require_sdl(SDL_SetHint(SDL_HINT_AUDIO_ALSA_DEFAULT_PLAYBACK_DEVICE,name.c_str()),"set explicit ALSA PCM");}
    const int v = SDL_GetVersion();
    r.version = std::to_string(SDL_VERSIONNUM_MAJOR(v))+"."+std::to_string(SDL_VERSIONNUM_MINOR(v))+"."+std::to_string(SDL_VERSIONNUM_MICRO(v));
    const auto begin = Clock::now();
    select_sdl_driver(driver);
    if(requested.period==0) { SDL_ResetHint(SDL_HINT_AUDIO_DEVICE_SAMPLE_FRAMES); if(SDL_GetHint(SDL_HINT_AUDIO_DEVICE_SAMPLE_FRAMES)) throw std::runtime_error("automatic period overridden"); }
    else require_sdl(SDL_SetHint(SDL_HINT_AUDIO_DEVICE_SAMPLE_FRAMES, std::to_string(requested.period).c_str()), "period hint");
    init_sdl_audio(driver);
    struct Cleanup {
        SDL_AudioDeviceID device{};
        SDL_AudioStream* stream{};
        ~Cleanup() { if(stream) SDL_DestroyAudioStream(stream); if(device) SDL_CloseAudioDevice(device); SDL_Quit(); }
    } cleanup;
    r.native_backend_name = verified_sdl_driver(driver);
    r.backend = sdl_report_backend(r.native_backend_name);
    r.init_ms=ms(begin,Clock::now());
    int count=0;
    auto* devices=SDL_GetAudioPlaybackDevices(&count);
    r.enum_ok=devices!=nullptr; r.device_count=static_cast<unsigned>(std::max(0,count));
    SDL_AudioDeviceID id=SDL_AUDIO_DEVICE_DEFAULT_PLAYBACK;
    unsigned matches=0;
    if (!direct && name != "default" && devices) {
        for(int i=0;i<count;++i) {
            const char* n=SDL_GetAudioDeviceName(devices[i]);
            if(n && name==n) {id=devices[i];++matches;}
        }
    }
    SDL_free(devices);
    if(!direct && name!="default" && matches!=1) throw std::runtime_error("requested playback device absent or ambiguous");
    const auto open_at=Clock::now();
    const SDL_AudioSpec spec{sdl_format(requested.format),static_cast<int>(requested.channels),static_cast<int>(requested.rate)};
    cleanup.device=SDL_OpenAudioDevice(id,&spec);
    require_sdl(cleanup.device!=0,"open SDL device");
    require_sdl(SDL_PauseAudioDevice(cleanup.device),"pause SDL device for setup");
    SDL_AudioSpec actual{};
    int period=0;
    require_sdl(SDL_GetAudioDeviceFormat(cleanup.device,&actual,&period),"read SDL device format");
    r.negotiated={sdl_format(actual.format),static_cast<unsigned>(actual.freq),static_cast<unsigned>(actual.channels),static_cast<unsigned>(period)};
    int channel_count=0;
    auto* indices=SDL_GetAudioDeviceChannelMap(cleanup.device,&channel_count);
    if(indices && channel_count>0) r.device_channel_map.assign(indices,indices+channel_count);
    SDL_free(indices);
    r.device=SDL_GetAudioDeviceName(cleanup.device) ? SDL_GetAudioDeviceName(cleanup.device):"unknown";
    cleanup.stream=SDL_CreateAudioStream(&spec,&actual);
    require_sdl(cleanup.stream!=nullptr,"create SDL stream");
    require_sdl(SDL_SetAudioStreamGetCallback(cleanup.stream,supply_sdl<Source>,&s),"set SDL callback");
    require_sdl(SDL_BindAudioStream(cleanup.device,cleanup.stream),"bind SDL stream");
    SDL_AudioSpec source{}, destination{};
    require_sdl(SDL_GetAudioStreamFormat(cleanup.stream,&source,&destination),"read SDL stream format");
    if(destination.format!=actual.format || destination.freq!=actual.freq || destination.channels!=actual.channels)
        throw std::runtime_error("SDL bound destination differs from device format");
    r.client={sdl_format(source.format),static_cast<unsigned>(source.freq),static_cast<unsigned>(source.channels),requested.period};
    if(r.client.format!=requested.format || r.client.rate!=requested.rate || r.client.channels!=requested.channels)
        throw std::runtime_error("unexpected client format before start");
    s.validate_device(requested,r);
    r.open_ms=ms(open_at,Clock::now());
    s.prepare_playback();
    s.start=Clock::now();
    require_sdl(SDL_ResumeAudioDevice(cleanup.device),"start SDL device");
    r.start_ms=ms(s.start,Clock::now());
    wait_for_payload(s,requested.rate,r.negotiated.period,driver=="alsa" && std::getenv("CT_OUTPUT_ALSA_FILE_TEST")!=nullptr);
    require_sdl(SDL_PauseAudioDevice(cleanup.device),"stop SDL device");
    SDL_AudioSpec closing{};int closing_period=0;
    r.native_geometry_at_close=SDL_GetAudioDeviceFormat(cleanup.device,&closing,&closing_period) &&
        same_geometry(requested,{sdl_format(closing.format),static_cast<unsigned>(closing.freq),static_cast<unsigned>(closing.channels),static_cast<unsigned>(closing_period)});
    if(strict_requested() && !r.native_geometry_at_close) throw std::runtime_error("native geometry changed during playback");
    // Disable callback and close before reading callback-owned statistics.
    require_sdl(SDL_SetAudioStreamGetCallback(cleanup.stream,nullptr,nullptr),"remove SDL callback");
    SDL_DestroyAudioStream(cleanup.stream); cleanup.stream=nullptr;
    SDL_CloseAudioDevice(cleanup.device); cleanup.device=0;
    SDL_Event event;
    while(SDL_PollEvent(&event)) {
        if(event.type==SDL_EVENT_AUDIO_DEVICE_REMOVED) ++r.removed_events;
        if(event.type==SDL_EVENT_AUDIO_DEVICE_FORMAT_CHANGED) ++r.format_changed_events;
    }
    r.elapsed_ms=ms(s.start,Clock::now());
    return r;
}
#else
inline ma_format ma_fmt(const std::string& f) {
    if(f=="s16") return ma_format_s16;
    if(f=="s24") return ma_format_s24;
    if(f=="s32") return ma_format_s32;
    if(f=="f32") return ma_format_f32;
    throw std::runtime_error("unsupported miniaudio sample format");
}
inline std::string ma_fmt(ma_format f) {
    if(f==ma_format_s16) return "s16";
    if(f==ma_format_s24) return "s24";
    if(f==ma_format_s32) return "s32";
    if(f==ma_format_f32) return "f32";
    return "other:"+std::to_string(f);
}
template<class Source> void supply_ma(ma_device* device,void* output,const void*,ma_uint32 frames) {
    auto& s=*static_cast<Source*>(device->pUserData);
    auto* cursor=static_cast<unsigned char*>(output);
    // miniaudio requires the entire output buffer to be initialized.
    const auto size=static_cast<std::size_t>(frames)*s.frame_bytes;
    s.supply(size,[&](const unsigned char* p,std::size_t n){std::memcpy(cursor,p,n);cursor+=n;return true;});
    std::memset(cursor,0,size-static_cast<std::size_t>(cursor-static_cast<unsigned char*>(output)));
}
template<class Source> void notify_ma(const ma_device_notification* n) {
    auto& s=*static_cast<Source*>(n->pDevice->pUserData);
    if(n->type==ma_device_notification_type_started) ++s.started;
    if(n->type==ma_device_notification_type_stopped) ++s.stopped;
    if(n->type==ma_device_notification_type_rerouted) ++s.rerouted;
}
inline void require_ma(ma_result rc,const char* what) {
    if(rc!=MA_SUCCESS) throw std::runtime_error(std::string(what)+": "+ma_result_description(rc));
}
inline ma_backend ma_backend_for(const std::string& driver) {
    ma_backend backend{};
    if(driver=="null") backend=ma_backend_null;
    else if(driver=="alsa") backend=ma_backend_alsa;
    else if(driver=="pulseaudio") backend=ma_backend_pulseaudio;
    else if(driver=="wasapi") backend=ma_backend_wasapi;
    else if(driver=="coreaudio") backend=ma_backend_coreaudio;
    else if(driver=="aaudio") backend=ma_backend_aaudio;
    else if(driver=="opensl") backend=ma_backend_opensl;
    else throw std::runtime_error("unsupported explicit miniaudio backend");
    return backend;
}
inline void list_devices(const std::string& driver) {
    auto backend=ma_backend_for(driver);
    ma_context ctx{};
    require_ma(ma_context_init(&backend,1,nullptr,&ctx),"initialize miniaudio context");
    struct Cleanup{ma_context* ctx;~Cleanup(){ma_context_uninit(ctx);}} cleanup{&ctx};
    if(ctx.backend!=backend) throw std::runtime_error("unexpected miniaudio backend");
    ma_device_info* infos=nullptr;ma_uint32 count=0;
    require_ma(ma_context_get_devices(&ctx,&infos,&count,nullptr,nullptr),"list playback devices");
    for(ma_uint32 i=0;i<count;++i) {
        std::cout<<"{\"name\":"<<quote(infos[i].name)<<",\"default\":"<<(infos[i].isDefault?"true":"false");
        if(driver=="alsa")std::cout<<",\"alsa_id\":"<<quote(infos[i].id.alsa);
        if(driver=="pulseaudio")std::cout<<",\"pulse_id\":"<<quote(infos[i].id.pulse);
        std::cout<<"}\n";
    }
}
template<class Source> Result run(const std::string& driver,const std::string& name,const Spec& requested,Source& s) {
    Result r; r.candidate="miniaudio"; r.version=ma_version_string();
    const auto begin=Clock::now();
    const bool direct=direct_hw(driver,name);
    r.exclusive_requested=direct || flag("CT_OUTPUT_EXCLUSIVE_REQUEST");
    if(r.exclusive_requested && !direct && driver=="alsa") throw std::runtime_error("ALSA exclusive request needs explicit direct hw PCM");
    if(direct)r.direct_alsa_pcm=name;
    auto backend=ma_backend_for(driver);
    ma_context ctx{};
    require_ma(ma_context_init(&backend,1,nullptr,&ctx),"initialize miniaudio context");
    struct ContextCleanup {ma_context* ctx;~ContextCleanup(){ma_context_uninit(ctx);}} ctx_cleanup{&ctx};
    if(ctx.backend!=backend) throw std::runtime_error("unexpected miniaudio backend");
    r.backend=driver;
    r.native_backend_name=driver;
    r.init_ms=ms(begin,Clock::now());
    ma_device_info* infos=nullptr;
    ma_uint32 count=0;
    r.enum_ok=ma_context_get_devices(&ctx,&infos,&count,nullptr,nullptr)==MA_SUCCESS;
    r.device_count=count;
    ma_device_id id{};
    unsigned matches=0;
    if(!direct && name!="default" && r.enum_ok) for(ma_uint32 i=0;i<count;++i) {
        if(name==infos[i].name) {id=infos[i].id;++matches;}
    }
    if(!direct && name!="default" && matches!=1) throw std::runtime_error("requested playback device absent or ambiguous");
    auto config=ma_device_config_init(ma_device_type_playback);
    if(driver=="aaudio" && std::getenv("CT_OUTPUT_CONVENTIONAL"))
        config.performanceProfile=ma_performance_profile_conservative;
    if(direct) std::memcpy(id.alsa,name.c_str(),name.size()+1);
    config.playback.pDeviceID=name=="default"?nullptr:&id;
    if(r.exclusive_requested) config.playback.shareMode=ma_share_mode_exclusive;
    config.playback.format=ma_fmt(requested.format);
    config.playback.channels=requested.channels;
    // The common six-channel fixture is FL FR FC LFE BL BR, not miniaudio's
    // default FL FR FC LFE SL SR. Declare it explicitly. The deliberately
    // incompatible default is exercised separately as a diagnostic only.
    ma_channel source_channels[6]={MA_CHANNEL_FRONT_LEFT,MA_CHANNEL_FRONT_RIGHT,
        MA_CHANNEL_FRONT_CENTER,MA_CHANNEL_LFE,MA_CHANNEL_BACK_LEFT,MA_CHANNEL_BACK_RIGHT};
    ma_channel alsa_channels[6]={MA_CHANNEL_FRONT_LEFT,MA_CHANNEL_FRONT_RIGHT,
        MA_CHANNEL_BACK_LEFT,MA_CHANNEL_BACK_RIGHT,MA_CHANNEL_FRONT_CENTER,MA_CHANNEL_LFE};
    const bool permute = driver=="alsa" && requested.channels==6 &&
        std::getenv("CT_OUTPUT_MA_PREPERMUTE_ALSA_TEST")!=nullptr;
    if(permute) config.playback.pChannelMap=alsa_channels;
    else if(requested.channels==6 && std::getenv("CT_OUTPUT_MA_DEFAULT_MAP_TEST")==nullptr)
        config.playback.pChannelMap=source_channels;
    config.sampleRate=requested.rate;
    config.periodSizeInFrames=requested.period;
    config.noFixedSizedCallback=MA_TRUE;
    config.noPreSilencedOutputBuffer=MA_TRUE;
    config.noClip=MA_TRUE;
    config.noDisableDenormals=MA_TRUE;
    config.alsa.noAutoFormat=MA_TRUE;
    config.alsa.noAutoChannels=MA_TRUE;
    config.alsa.noAutoResample=MA_TRUE;
    config.alsa.noMMap=MA_TRUE; // explicit file/null capture workload
    config.dataCallback=supply_ma<Source>;
    config.notificationCallback=notify_ma<Source>;
    config.pUserData=&s;
    ma_device device{};
    const auto open_at=Clock::now();
    require_ma(ma_device_init(&ctx,&config,&device),"open miniaudio device");
    struct DeviceCleanup {ma_device* d;~DeviceCleanup(){ma_device_uninit(d);}} device_cleanup{&device};
    r.device=device.playback.name;
    r.client={ma_fmt(device.playback.format),device.sampleRate,device.playback.channels,requested.period};
    r.negotiated={ma_fmt(device.playback.internalFormat),device.playback.internalSampleRate,
                 device.playback.internalChannels,device.playback.internalPeriodSizeInFrames};
    r.internal_periods=device.playback.internalPeriods;
    for(unsigned i=0;i<device.playback.channels;++i) r.client_channel_map.push_back(device.playback.channelMap[i]);
    for(unsigned i=0;i<device.playback.internalChannels;++i) r.device_channel_map.push_back(device.playback.internalChannelMap[i]);
    if(permute) {
        // Test-only pure byte permutation, outside the audio callback.
        // Refuse unless the observed endpoint has exactly the anticipated map
        // and format. Do not relabel or silently mix an arbitrary device.
        if(r.client_channel_map!=std::vector<int>{2,3,6,7,4,5} ||
           r.device_channel_map!=r.client_channel_map ||
           r.negotiated.format!=requested.format || r.negotiated.rate!=requested.rate ||
           r.negotiated.channels!=6) throw std::runtime_error("ALSA byte-permutation precondition not met");
        s.prepare_alsa_permutation();
        r.input_adaptation="pure byte permutation from canonical back-surround to ALSA order";
    }
    if(r.client.format!=requested.format || r.client.rate!=requested.rate || r.client.channels!=requested.channels)
        throw std::runtime_error("unexpected client format before start");
    s.validate_device(requested,r);
    r.open_ms=ms(open_at,Clock::now());
    s.prepare_playback();
    s.start=Clock::now();
    require_ma(ma_device_start(&device),"start miniaudio device");
    r.start_ms=ms(s.start,Clock::now());
    wait_for_payload(s,requested.rate,r.negotiated.period,driver=="alsa" && std::getenv("CT_OUTPUT_ALSA_FILE_TEST")!=nullptr);
    require_ma(ma_device_stop(&device),"stop miniaudio device");
    r.native_geometry_at_close=same_geometry(requested,{ma_fmt(device.playback.internalFormat),device.playback.internalSampleRate,device.playback.internalChannels,device.playback.internalPeriodSizeInFrames});
    if(strict_requested() && !r.native_geometry_at_close) throw std::runtime_error("native geometry changed during playback");
    r.elapsed_ms=ms(s.start,Clock::now());
    return r;
}
#endif
}
