#include "transport.hpp"
using namespace ct_output;
int main(int argc,char** argv) {
    try {
        if(argc==3 && std::string(argv[2])=="--list"){list_devices(argv[1]);return 0;}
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
