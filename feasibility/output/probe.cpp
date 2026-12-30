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
#else
#include <miniaudio.h>
#endif

namespace {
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
    void begin(std::size_t bytes) {
        const auto now = Clock::now();
        if (!callbacks) first_callback = now;
        if (callbacks && sent != size())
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
    std::string candidate, version, backend, device, input_adaptation="none";
    Spec client, negotiated;
    std::vector<int> client_channel_map, device_channel_map;
    unsigned device_count{}, internal_periods{}, removed_events{};
    bool enum_ok{};
    double init_ms{}, open_ms{}, start_ms{}, elapsed_ms{}, cpu_ms{};
    long peak_rss_kib = -1;
};

double ms(Clock::time_point a, Clock::time_point b) {
    return std::chrono::duration<double, std::milli>(b-a).count();
}
std::string quote(const std::string& value) {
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
void emit_spec(const Spec& spec) {
    std::cout << "{\"format\":" << quote(spec.format) << ",\"rate\":" << spec.rate
              << ",\"channels\":" << spec.channels << ",\"period_frames\":" << spec.period << '}';
}
void emit_map(const std::vector<int>& map) {
    std::cout << '[';
    for(std::size_t i=0;i<map.size();++i) {
        if(i) std::cout << ',';
        std::cout << map[i];
    }
    std::cout << ']';
}
void emit(const Result& r, const Input& s) {
    std::cout << std::fixed << std::setprecision(4)
        << "{\"candidate\":" << quote(r.candidate) << ",\"version\":" << quote(r.version)
        << ",\"backend\":" << quote(r.backend) << ",\"device\":" << quote(r.device)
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
        << ",\"removed_events\":" << r.removed_events << "}\n";
}
unsigned number(const std::string& str, unsigned min, unsigned max) {
    std::size_t pos = 0;
    const auto n = std::stoul(str, &pos);
    if (pos != str.size() || n < min || n > max) throw std::runtime_error("integer out of range");
    return static_cast<unsigned>(n);
}
Bytes load(const std::string& path) {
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
void wait_for_payload(const Input& s, unsigned rate, unsigned period, bool untimed) {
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
std::string sdl_format(SDL_AudioFormat f) {
    if (f == SDL_AUDIO_S16) return "s16";
    if (f == SDL_AUDIO_S32) return "s32";
    if (f == SDL_AUDIO_F32) return "f32";
    return "other:" + std::to_string(f);
}
SDL_AudioFormat sdl_format(const std::string& f) {
    if (f == "s16") return SDL_AUDIO_S16;
    if (f == "s32") return SDL_AUDIO_S32;
    if (f == "f32") return SDL_AUDIO_F32;
    throw std::runtime_error("SDL3 has no packed s24 format");
}
void SDLCALL supply_sdl(void* user, SDL_AudioStream* stream, int amount, int) {
    auto& s = *static_cast<Input*>(user);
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
void require_sdl(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(std::string(what)+": "+SDL_GetError());
}
Result run(const std::string& driver, const std::string& name, const Spec& requested, Input& s) {
    Result r; r.candidate="SDL3";
    const int v = SDL_GetVersion();
    r.version = std::to_string(SDL_VERSIONNUM_MAJOR(v))+"."+std::to_string(SDL_VERSIONNUM_MINOR(v))+"."+std::to_string(SDL_VERSIONNUM_MICRO(v));
    const auto begin = Clock::now();
    const char* actual_driver = driver == "null" ? "dummy" : driver.c_str();
    require_sdl(SDL_SetHint(SDL_HINT_AUDIO_DRIVER, actual_driver), "select SDL driver");
    require_sdl(SDL_SetHint(SDL_HINT_AUDIO_DEVICE_SAMPLE_FRAMES, std::to_string(requested.period).c_str()), "period hint");
    require_sdl(SDL_Init(SDL_INIT_AUDIO), "initialize SDL audio");
    struct Cleanup {
        SDL_AudioDeviceID device{};
        SDL_AudioStream* stream{};
        ~Cleanup() { if(stream) SDL_DestroyAudioStream(stream); if(device) SDL_CloseAudioDevice(device); SDL_Quit(); }
    } cleanup;
    r.backend = SDL_GetCurrentAudioDriver() ? SDL_GetCurrentAudioDriver() : "";
    if (r.backend != actual_driver) throw std::runtime_error("unexpected SDL driver");
    r.init_ms=ms(begin,Clock::now());
    int count=0;
    auto* devices=SDL_GetAudioPlaybackDevices(&count);
    r.enum_ok=devices!=nullptr; r.device_count=static_cast<unsigned>(std::max(0,count));
    SDL_AudioDeviceID id=SDL_AUDIO_DEVICE_DEFAULT_PLAYBACK;
    unsigned matches=0;
    if (name != "default" && devices) {
        for(int i=0;i<count;++i) {
            const char* n=SDL_GetAudioDeviceName(devices[i]);
            if(n && name==n) {id=devices[i];++matches;}
        }
    }
    SDL_free(devices);
    if(name!="default" && matches!=1) throw std::runtime_error("requested playback device absent or ambiguous");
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
    require_sdl(SDL_SetAudioStreamGetCallback(cleanup.stream,supply_sdl,&s),"set SDL callback");
    require_sdl(SDL_BindAudioStream(cleanup.device,cleanup.stream),"bind SDL stream");
    SDL_AudioSpec source{}, destination{};
    require_sdl(SDL_GetAudioStreamFormat(cleanup.stream,&source,&destination),"read SDL stream format");
    if(destination.format!=actual.format || destination.freq!=actual.freq || destination.channels!=actual.channels)
        throw std::runtime_error("SDL bound destination differs from device format");
    r.client={sdl_format(source.format),static_cast<unsigned>(source.freq),static_cast<unsigned>(source.channels),requested.period};
    if(r.client.format!=requested.format || r.client.rate!=requested.rate || r.client.channels!=requested.channels)
        throw std::runtime_error("unexpected client format before start");
    r.open_ms=ms(open_at,Clock::now());
    s.start=Clock::now();
    require_sdl(SDL_ResumeAudioDevice(cleanup.device),"start SDL device");
    r.start_ms=ms(s.start,Clock::now());
    wait_for_payload(s,requested.rate,r.negotiated.period,driver=="alsa" && std::getenv("CT_OUTPUT_ALSA_FILE_TEST")!=nullptr);
    require_sdl(SDL_PauseAudioDevice(cleanup.device),"stop SDL device");
    // Disable callback and close before reading callback-owned statistics.
    require_sdl(SDL_SetAudioStreamGetCallback(cleanup.stream,nullptr,nullptr),"remove SDL callback");
    SDL_DestroyAudioStream(cleanup.stream); cleanup.stream=nullptr;
    SDL_CloseAudioDevice(cleanup.device); cleanup.device=0;
    SDL_Event event;
    while(SDL_PollEvent(&event)) if(event.type==SDL_EVENT_AUDIO_DEVICE_REMOVED) ++r.removed_events;
    r.elapsed_ms=ms(s.start,Clock::now());
    return r;
}
#else
ma_format ma_fmt(const std::string& f) {
    if(f=="s16") return ma_format_s16;
    if(f=="s24") return ma_format_s24;
    if(f=="s32") return ma_format_s32;
    if(f=="f32") return ma_format_f32;
    throw std::runtime_error("unsupported miniaudio sample format");
}
std::string ma_fmt(ma_format f) {
    if(f==ma_format_s16) return "s16";
    if(f==ma_format_s24) return "s24";
    if(f==ma_format_s32) return "s32";
    if(f==ma_format_f32) return "f32";
    return "other:"+std::to_string(f);
}
void supply_ma(ma_device* device,void* output,const void*,ma_uint32 frames) {
    auto& s=*static_cast<Input*>(device->pUserData);
    auto* cursor=static_cast<unsigned char*>(output);
    // miniaudio requires the entire output buffer to be initialized.
    const auto size=static_cast<std::size_t>(frames)*s.frame_bytes;
    s.supply(size,[&](const unsigned char* p,std::size_t n){std::memcpy(cursor,p,n);cursor+=n;return true;});
    std::memset(cursor,0,size-static_cast<std::size_t>(cursor-static_cast<unsigned char*>(output)));
}
void notify_ma(const ma_device_notification* n) {
    auto& s=*static_cast<Input*>(n->pDevice->pUserData);
    if(n->type==ma_device_notification_type_started) ++s.started;
    if(n->type==ma_device_notification_type_stopped) ++s.stopped;
    if(n->type==ma_device_notification_type_rerouted) ++s.rerouted;
}
void require_ma(ma_result rc,const char* what) {
    if(rc!=MA_SUCCESS) throw std::runtime_error(std::string(what)+": "+ma_result_description(rc));
}
Result run(const std::string& driver,const std::string& name,const Spec& requested,Input& s) {
    Result r; r.candidate="miniaudio"; r.version=ma_version_string();
    const auto begin=Clock::now();
    ma_backend backend{};
    if(driver=="null") backend=ma_backend_null;
    else if(driver=="alsa") backend=ma_backend_alsa;
    else if(driver=="pulseaudio") backend=ma_backend_pulseaudio;
    else if(driver=="wasapi") backend=ma_backend_wasapi;
    else if(driver=="coreaudio") backend=ma_backend_coreaudio;
    else if(driver=="aaudio") backend=ma_backend_aaudio;
    else if(driver=="opensl") backend=ma_backend_opensl;
    else throw std::runtime_error("unsupported explicit miniaudio backend");
    ma_context ctx{};
    require_ma(ma_context_init(&backend,1,nullptr,&ctx),"initialize miniaudio context");
    struct ContextCleanup {ma_context* ctx;~ContextCleanup(){ma_context_uninit(ctx);}} ctx_cleanup{&ctx};
    if(ctx.backend!=backend) throw std::runtime_error("unexpected miniaudio backend");
    r.backend=driver;
    r.init_ms=ms(begin,Clock::now());
    ma_device_info* infos=nullptr;
    ma_uint32 count=0;
    r.enum_ok=ma_context_get_devices(&ctx,&infos,&count,nullptr,nullptr)==MA_SUCCESS;
    r.device_count=count;
    ma_device_id id{};
    unsigned matches=0;
    if(name!="default" && r.enum_ok) for(ma_uint32 i=0;i<count;++i) {
        if(name==infos[i].name) {id=infos[i].id;++matches;}
    }
    if(name!="default" && matches!=1) throw std::runtime_error("requested playback device absent or ambiguous");
    auto config=ma_device_config_init(ma_device_type_playback);
    config.playback.pDeviceID=name=="default"?nullptr:&id;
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
    config.dataCallback=supply_ma;
    config.notificationCallback=notify_ma;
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
        const auto width=s.frame_bytes/6;
        const unsigned positions[6]={0,1,4,5,2,3};
        for(auto* segment:{&s.first,&s.second}) {
            for(std::size_t i=0;i<segment->size();i+=s.frame_bytes) {
                unsigned char original[24]{};
                std::memcpy(original,segment->data()+i,s.frame_bytes);
                for(unsigned ch=0;ch<6;++ch)
                    std::memcpy(segment->data()+i+ch*width,original+positions[ch]*width,width);
            }
        }
        r.input_adaptation="pure byte permutation from canonical back-surround to ALSA order";
    }
    if(r.client.format!=requested.format || r.client.rate!=requested.rate || r.client.channels!=requested.channels)
        throw std::runtime_error("unexpected client format before start");
    r.open_ms=ms(open_at,Clock::now());
    s.start=Clock::now();
    require_ma(ma_device_start(&device),"start miniaudio device");
    r.start_ms=ms(s.start,Clock::now());
    wait_for_payload(s,requested.rate,r.negotiated.period,driver=="alsa" && std::getenv("CT_OUTPUT_ALSA_FILE_TEST")!=nullptr);
    require_ma(ma_device_stop(&device),"stop miniaudio device");
    r.elapsed_ms=ms(s.start,Clock::now());
    return r;
}
#endif
}
int main(int argc,char** argv) {
    try {
        if(argc!=9 && argc!=10)
            throw std::runtime_error("usage: probe BACKEND FORMAT RATE CHANNELS PERIOD FIRST.raw SECOND.raw DEVICE [CYCLES]");
        if constexpr(std::endian::native!=std::endian::little)
            throw std::runtime_error("this fixture experiment supports little endian hosts only");
        Spec spec{argv[2],number(argv[3],8000,384000),number(argv[4],1,8),number(argv[5],32,8192)};
        unsigned width=spec.format=="s16"?2:spec.format=="s24"?3:4;
        if(spec.format!="s16" && spec.format!="s24" && spec.format!="s32" && spec.format!="f32")
            throw std::runtime_error("format must be s16, s24, s32 or f32");
        const auto cycles=argc==10?number(argv[9],1,4):1;
        for(unsigned i=0;i<cycles;++i) {
            Input input;
            input.frame_bytes=width*spec.channels;
            input.first=load(argv[6]);input.second=load(argv[7]);
            if(input.first.size()%input.frame_bytes || input.second.size()%input.frame_bytes)
                throw std::runtime_error("fixture is not frame aligned");
            const auto cpu_start=std::clock();
            auto r=run(argv[1],argv[8],spec,input);
            r.cpu_ms=1000.0*(std::clock()-cpu_start)/CLOCKS_PER_SEC;
#if defined(__linux__)
            // VmHWM is per executable address space; ru_maxrss may inherit
            // the fixture generator's pre-exec high-water value on Linux.
            std::ifstream proc("/proc/self/status");
            std::string line;
            while(std::getline(proc,line)) if(line.starts_with("VmHWM:")) {
                std::istringstream bound(line.substr(6)); bound>>r.peak_rss_kib;
                break;
            }
#endif
            if(input.sent!=input.size() || !input.done.load() || input.failed.load())
                throw std::runtime_error("incomplete PCM submission");
            if(r.client.format!=spec.format || r.client.channels!=spec.channels || r.client.rate!=spec.rate)
                throw std::runtime_error("unexpected client format (unsafe input interpretation)");
            emit(r,input);
        }
        return 0;
    } catch(const std::exception& e) {
        std::cerr<<"probe refused: "<<e.what()<<'\n';
        return 1;
    }
}
