// Both JNI libraries reuse the tested transport. Keep their distinct inline
// definitions in separate namespaces, including when loaded in one process.
#ifdef CT_SDL
#define ct_output ct_android_sdl_transport
#define CT_JNI(method) Java_org_completetone_qualification_QualificationActivity_##method##SDL
#else
#define ct_output ct_android_ma_transport
#define CT_JNI(method) Java_org_completetone_qualification_QualificationActivity_##method##MA
#endif
#include "../transport.hpp"
#include <jni.h>
#include <mutex>
using namespace ct_output;
namespace {
std::mutex control;
Input* active = nullptr;
bool cancelled = false;
struct Active {
    explicit Active(Input& input) {
        std::lock_guard lock(control);
        if(cancelled) throw std::runtime_error("cancelled before start");
        active=&input;
    }
    ~Active() { std::lock_guard lock(control); active=nullptr; }
};
struct Capture {
    std::ostringstream stream;
    std::streambuf* old=std::cout.rdbuf(stream.rdbuf());
    ~Capture(){std::cout.rdbuf(old);}
};
struct Flags {
    Flags(bool strict,bool exclusive,bool conventional) {
        if(conventional) setenv("CT_OUTPUT_CONVENTIONAL","1",1); else unsetenv("CT_OUTPUT_CONVENTIONAL");
        setenv("CT_OUTPUT_REQUIRE_NATIVE",strict?"1":"0",1);
        setenv("CT_OUTPUT_EXCLUSIVE_REQUEST",exclusive?"1":"0",1);
    }
    ~Flags(){unsetenv("CT_OUTPUT_CONVENTIONAL");unsetenv("CT_OUTPUT_REQUIRE_NATIVE");unsetenv("CT_OUTPUT_EXCLUSIVE_REQUEST");}
};
Bytes bytes(JNIEnv* env,jbyteArray array) {
    if(!array) throw std::runtime_error("missing fixture");
    const auto n=env->GetArrayLength(array);
    if(n<=0 || n>32*1024*1024) throw std::runtime_error("invalid fixture size");
    Bytes out(static_cast<std::size_t>(n));
    env->GetByteArrayRegion(array,0,n,reinterpret_cast<jbyte*>(out.data()));
    if(env->ExceptionCheck()) throw std::runtime_error("fixture copy failed");
    return out;
}
std::string utf(JNIEnv* env,jstring str) {
    if(!str) throw std::runtime_error("missing format");
    const char* ptr=env->GetStringUTFChars(str,nullptr);
    if(!ptr) throw std::runtime_error("format copy failed");
    std::string result(ptr);env->ReleaseStringUTFChars(str,ptr);return result;
}
}
extern "C" JNIEXPORT void JNICALL CT_JNI(nativeArm)(JNIEnv*,jclass) {
    std::lock_guard lock(control); if(!active) cancelled=false;
}
extern "C" JNIEXPORT void JNICALL CT_JNI(nativeCancel)(JNIEnv*,jclass) {
    std::lock_guard lock(control);cancelled=true;if(active)active->failed.store(true);
}
extern "C" JNIEXPORT jstring JNICALL CT_JNI(nativeRun)(JNIEnv* env,jclass,jstring format,
        jint rate,jint channels,jint period,jbyteArray first,jbyteArray second,jboolean strict,jboolean exclusive,jboolean conventional) {
    std::string result;
    try {
        const auto fmt=utf(env,format);
        if((fmt!="s16" && fmt!="s32" && fmt!="f32") || rate<8000 || rate>192000 ||
           channels<1 || channels>2 || (period!=0 && period<32) || period>8192)
            throw std::runtime_error("unsupported Android qualification geometry");
        Spec spec{fmt,static_cast<unsigned>(rate),static_cast<unsigned>(channels),static_cast<unsigned>(period)};
        Input input;
        input.frame_bytes=(fmt=="s16"?2:4)*spec.channels;
        input.first=bytes(env,first);input.second=bytes(env,second);
        if(input.first.size()%input.frame_bytes || input.second.size()%input.frame_bytes)
            throw std::runtime_error("unaligned fixture");
        Active active_input(input);
        if(conventional && exclusive) throw std::runtime_error("conventional mode requires shared access");
        Flags flags(strict,exclusive,conventional);
        const auto cpu=std::clock();
        auto r=run("aaudio","default",spec,input);
        r.cpu_ms=1000.0*(std::clock()-cpu)/CLOCKS_PER_SEC;
        // High-water RSS is process lifetime, not per-backend allocation.
        std::ifstream proc("/proc/self/status");std::string line;
        while(std::getline(proc,line)) if(line.starts_with("VmHWM:")) {
            std::istringstream bound(line.substr(6));bound>>r.peak_rss_kib;break;
        }
        if(input.failed.load() || !input.done.load() || input.sent!=input.size() ||
           !same_geometry(spec,r.client)) throw std::runtime_error("incomplete or invalid PCM submission");
        Capture capture;emit(r,input);
        result="{\"status\":\"submitted\",\"library\":"+capture.stream.str()+"}";
    } catch(const std::exception& e) {
        if(env->ExceptionCheck()) return nullptr;
        std::lock_guard lock(control);
        result="{\"status\":"+quote(cancelled?"cancelled":"refused_or_failed")+
            ",\"error\":"+quote(e.what())+"}";
    }
    return env->NewStringUTF(result.c_str());
}
