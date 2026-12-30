// Feasibility-only integration of the existing native decoder and actual
// low-level output adapters. Only disposable generated fixtures are accepted.
#include "../decoder/native_decoder.hpp"
#include "../output/transport.hpp"
#include <array>
#include <stop_token>

namespace ct_integrated {
using namespace std::chrono_literals;
using ct_output::Spec;
using ct_output::Result;
using ct_output::Input;
using ct_output::Bytes;
struct Track { std::string name; std::uint64_t frames{}, offset{}; };
struct TrackStats { std::uint64_t frames{}, decoded_frames{}; double open_ms{}, decode_ms{}; int raw_bits{}; std::string format, layout; };
constexpr std::size_t chunk_frames=512;

// SPSC ring. All offsets are whole frames; only the producer writes storage,
// and the callback releases a slot only after the device submission/copy.
class Ring {
    std::vector<unsigned char> bytes_;
    const std::size_t width_, capacity_;
    alignas(64) std::atomic<std::uint64_t> read_{0};
    alignas(64) std::atomic<std::uint64_t> write_{0};
public:
    Ring(std::size_t width,std::size_t capacity):bytes_(width*capacity),width_(width),capacity_(capacity) {
        static_assert(std::atomic<std::uint64_t>::is_always_lock_free,"requires lock-free frame counters");
    }
    std::size_t capacity()const{return capacity_;}
    std::size_t used()const{
        // Controller and consumer only; producer uses its own write cursor.
        const auto rd=read_.load(std::memory_order_acquire);
        return static_cast<std::size_t>(write_.load(std::memory_order_acquire)-rd);
    }
    std::size_t push(const unsigned char* data,std::size_t count){
        auto w=write_.load(std::memory_order_relaxed);
        auto r=read_.load(std::memory_order_acquire);
        count=std::min(count,capacity_-static_cast<std::size_t>(w-r));
        count=std::min(count,capacity_-static_cast<std::size_t>(w%capacity_));
        if(count){
            std::memcpy(bytes_.data()+(w%capacity_)*width_,data,count*width_);
            write_.store(w+count,std::memory_order_release);
        }
        return count;
    }
    template<class Deliver> std::size_t pop(std::size_t count,Deliver&& deliver,bool& ok){
        auto r=read_.load(std::memory_order_relaxed);
        const auto w=write_.load(std::memory_order_acquire);
        count=std::min(count,static_cast<std::size_t>(w-r));
        count=std::min(count,capacity_-static_cast<std::size_t>(r%capacity_));
        if(count){
            ok=deliver(bytes_.data()+(r%capacity_)*width_,count*width_);
            if(!ok)return 0;
            read_.store(r+count,std::memory_order_release);
        }
        return count;
    }
};

// Exercise ring wrapping and interleaved producer/consumer positions with
// independently constructed values. Actual endpoint capture remains separate.
void ring_selftest(){
    constexpr std::size_t n=50003, width=8;
    Ring ring(width,127);
    std::vector<unsigned char> source(n*width),observed;
    observed.reserve(source.size());
    for(std::size_t i=0;i<source.size();++i)source[i]=static_cast<unsigned char>((i*29+(i/37)*83)%251);
    std::jthread writer([&](std::stop_token stop){
        for(std::size_t frame=0;frame<n&&!stop.stop_requested();){
            const auto got=ring.push(source.data()+frame*width,std::min<std::size_t>(173,n-frame));
            frame+=got;if(!got)std::this_thread::yield();
        }
    });
    auto deadline=Clock::now()+5s;
    while(observed.size()<source.size()){
        bool ok=true;
        const auto got=ring.pop(91,[&](const unsigned char* p,std::size_t bytes){
            observed.insert(observed.end(),p,p+bytes);return true;
        },ok);
        require(ok,"ring copy refused");
        if(!got){
            require(Clock::now()<deadline,"ring wrap test timed out");std::this_thread::yield();
        }
    }
    writer.join();
    require(source==observed&&ring.used()==0,"ring wrap sequence mismatch");
    // A refused delivery may not release a frame or overwrite its data.
    const std::array<unsigned char,width> v={1,2,3,4,5,6,7,8};
    require(ring.push(v.data(),1)==1,"ring negative setup");
    bool ok=true;require(ring.pop(1,[](const unsigned char*,std::size_t){return false;},ok)==0&&!ok&&ring.used()==1,"ring released refused frame");
    require(ring.pop(1,[&](const unsigned char* p,std::size_t bytes){return bytes==v.size()&&std::equal(v.begin(),v.end(),p);},ok)==1&&ok,"ring refused-frame contents changed");
    std::cout<<"{\"ring_wrap_exact\":true,\"frames\":"<<n<<",\"capacity_frames\":127,\"refused_delivery_preserved\":true}\n";
}

unsigned storage_width(const Spec& s) {
    if(s.format=="s16")return 2;
    if(s.format=="s32"||s.format=="f32")return 4;
    throw std::runtime_error("unsupported integrated output storage format");
}
bool expected_layout(PCM& p,const Spec& spec){
    if(p.channels!=static_cast<int>(spec.channels))return false;
    if(p.layout.value.order==AV_CHANNEL_ORDER_UNSPEC && spec.channels<=2)
        return true; // generated mono/stereo WAV only: conventional order
    Layout want;
    avcheck(av_channel_layout_from_string(&want.value,spec.channels==1?"mono":spec.channels==2?"stereo":"5.1"),"fixture layout");
    return av_channel_layout_compare(&p.layout.value,&want.value)==0;
}

class Stream final:public Input {
    const fs::path root_;
    const Spec spec_;
    const std::vector<Track> tracks_;
    const bool widen_,duplicate_mono_;
    const bool untimed_;
    const unsigned stall_ms_;
    std::uint64_t total_frames_=0;
    Ring ring_;
    std::atomic<bool> eof_{false};
    bool permute_=false;
    std::jthread producer_;
    std::string error_; // read only after join
    std::vector<TrackStats> track_stats_;
    std::uint64_t produced_=0; // producer-owned until joined
    std::size_t boundary_index_=0, next_boundary_=0;
    std::size_t starvation_frames_=0; // callback-owned
    std::uint64_t full_waits_=0;
    double prefill_ms_=0;
    unsigned widened_tracks_=0;
    bool push(std::stop_token stop,const unsigned char* p,std::size_t n){
        while(n){
            if(stop.stop_requested()||failed.load(std::memory_order_acquire))return false;
            auto pushed=ring_.push(p,n);
            if(pushed){p+=pushed*frame_bytes;n-=pushed;produced_+=pushed;}
            else {++full_waits_;std::this_thread::sleep_for(100us);} // bounded test worker, never callback
        }
        return true;
    }
    void produce(std::stop_token stop){
        try{
            std::array<char,chunk_frames*6*4> native{}, adapted{};
            for(std::size_t i=0;i<tracks_.size();++i){
                if(stop.stop_requested())return;
                if(i && stall_ms_){
                    const auto until=Clock::now()+std::chrono::milliseconds(stall_ms_);
                    while(Clock::now()<until){
                        if(stop.stop_requested()||failed.load())return;
                        std::this_thread::sleep_for(1ms);
                    }
                }
                const auto& t=tracks_[i];auto begin=Clock::now();
                Decoder d(input_path(root_,t.name,false));PCM pcm;
                I cursor=0, count=0, raw=0;bool observed=false,widen=false;
                while(d.next()){
                    if(stop.stop_requested()||failed.load())return;
                    pcm.observe(d);
                    if(!observed){
                        require(pcm.rate==static_cast<int>(spec_.rate)&&expected_layout(pcm,spec_),"incompatible rate or layout; explicit reopen required");
                        widen=widen_&&spec_.format=="s32"&&pcm.packed==AV_SAMPLE_FMT_S16;
                        require(widen||(spec_.format=="s16"&&pcm.packed==AV_SAMPLE_FMT_S16)||
                            (spec_.format=="s32"&&pcm.packed==AV_SAMPLE_FMT_S32)||
                            (spec_.format=="f32"&&pcm.packed==AV_SAMPLE_FMT_FLT),"incompatible sample format; explicit adaptation or reopen required");
                        if(widen)++widened_tracks_;
                        observed=true;
                    }
                    int n=d.frame->nb_samples;raw+=n;
                    I extent=d.presentation_frames(pcm.rate);
                    if(extent>=0)n=static_cast<int>(std::max<I>(0,std::min<I>(n,extent-cursor)));
                    const auto old=cursor;cursor+=n;
                    // Exact restart-from-origin seek, never timestamp guessing.
                    int first=static_cast<int>(std::min<I>(n,std::max<I>(0,static_cast<I>(t.offset)-old)));
                    for(int pos=first;pos<n;){
                        int length=std::min<int>(n-pos,chunk_frames);
                        require(count+length<=static_cast<I>(t.frames),"source longer than declared fixture extent");
                        pcm.interleave(d,native.data(),pos,length);
                        const unsigned char* data=reinterpret_cast<unsigned char*>(native.data());
                        if(widen||permute_){
                            constexpr unsigned order[6]={0,1,4,5,2,3};
                            for(int f=0;f<length;++f)for(unsigned ch=0;ch<spec_.channels;++ch){
                                const unsigned src=permute_?order[ch]:ch;
                                auto from=native.data()+(static_cast<std::size_t>(f)*spec_.channels+src)*pcm.bytes;
                                auto to=adapted.data()+(static_cast<std::size_t>(f)*spec_.channels+ch)*storage_width(spec_);
                                if(widen){ // exact signed S16 to left-aligned S32, no floating point
                                    to[0]=to[1]=0;to[2]=from[0];to[3]=from[1];
                                } else std::memcpy(to,from,pcm.bytes);
                            }
                            data=reinterpret_cast<unsigned char*>(adapted.data());
                        }
                        if(!push(stop,data,length))return;
                        pos+=length;count+=length;
                    }
                }
                require(observed,"no decoded audio");
                require(d.presentation_frames(pcm.rate)<0||cursor==d.presentation_frames(pcm.rate),"short presentation");
                require(count==static_cast<I>(t.frames),"source shorter than declared fixture extent");
                track_stats_.push_back({static_cast<std::uint64_t>(count),static_cast<std::uint64_t>(raw),d.open_ms,elapsed(begin),pcm.bits,av_get_sample_fmt_name(pcm.packed),pcm.name});
            }
            eof_.store(true,std::memory_order_release);
        }catch(const std::exception& e){
            error_=e.what();failed.store(true,std::memory_order_release);
        }
    }
public:
    Stream(fs::path root,Spec spec,std::vector<Track> tracks,std::size_t capacity,bool widen,bool duplicate_mono,bool untimed,unsigned stall_ms)
        :root_(std::move(root)),spec_(std::move(spec)),tracks_(std::move(tracks)),widen_(widen),duplicate_mono_(duplicate_mono),untimed_(untimed),stall_ms_(stall_ms),
         ring_(storage_width(spec_)*spec_.channels,capacity){
        frame_bytes=storage_width(spec_)*spec_.channels;
        require(!tracks_.empty(),"empty sequence");
        for(auto& t:tracks_){
            require(t.frames>0&&t.frames<=100000000&&t.offset<=100000000,"fixture extent out of range");
            require(total_frames_<=100000000-t.frames,"sequence too long");
            total_frames_+=t.frames;
        }
        next_boundary_=tracks_.front().frames;
        if(untimed_)require(total_frames_<=capacity,"untimed capture must fit bounded ring");
    }
    ~Stream(){stop_join();}
    void stop_join(){
        if(producer_.joinable()){producer_.request_stop();producer_.join();}
    }
    std::size_t size()const{return total_frames_*frame_bytes;}
    void prepare_alsa_permutation(){permute_=true;}
    void validate_device(const Spec& requested,Result& result){
        auto& a=result.negotiated;
        require(a.rate==requested.rate&&a.format==requested.format,"unexpected output rate/format; no silent conversion");
        // SDL virtual ALSA has exactly verified mono duplication. Allow only
        // this explicit test adaptation, not arbitrary device conversion.
        bool duplicate=duplicate_mono_&&requested.channels==1&&a.channels==2&&result.candidate=="SDL3";
        if(duplicate)result.input_adaptation="explicit mono duplication into negotiated stereo";
        require(a.channels==requested.channels||duplicate,"unexpected output channel count");
    }
    void prepare_playback(){
        auto begin_at=Clock::now();
        producer_=std::jthread([this](std::stop_token stop){produce(stop);});
        auto deadline=begin_at+10s;
        while(!failed.load(std::memory_order_acquire)){
            // Untimed ALSA may run faster than decode: prefill entire short
            // fixture and verify EOF. Clocked tests must stream beyond capacity.
            if(eof_.load(std::memory_order_acquire)||(!untimed_&&ring_.used()==ring_.capacity()))break;
            require(Clock::now()<deadline,"prefill timeout");
            std::this_thread::sleep_for(1ms);
        }
        prefill_ms_=elapsed(begin_at);
        require(!failed.load(std::memory_order_acquire),"decode/prefill failed");
        require(ring_.used()>0,"no prefetched PCM");
    }
    template<class Deliver>void supply(std::size_t bytes,Deliver&& deliver){
        if(bytes%frame_bytes){failed.store(true);return;}
        const auto at=Clock::now();begin(bytes);
        if(failed.load(std::memory_order_acquire))return;
        auto frames=bytes/frame_bytes;
        auto wanted=std::min<std::uint64_t>(frames,total_frames_-sent/frame_bytes);
        const auto initial=sent/frame_bytes;std::size_t left=static_cast<std::size_t>(wanted);
        bool ok=true;
        while(left){
            auto got=ring_.pop(left,deliver,ok);
            if(!ok){failed.store(true);return;}
            if(!got)break;
            sent+=got*frame_bytes;left-=got;
        }
        if(left){
            starvation_frames_+=left;failed.store(true,std::memory_order_release);return;
        }
        while(boundary_index_+1<tracks_.size()&&sent/frame_bytes>=next_boundary_){
            if(initial<next_boundary_&&sent/frame_bytes>next_boundary_)++cross_boundary;
            ++boundary_index_;next_boundary_+=tracks_[boundary_index_].frames;
        }
        tail_frames+=frames-wanted;
        largest_callback_us=std::max(largest_callback_us,std::chrono::duration<double,std::micro>(Clock::now()-at).count());
        if(sent==size()&&eof_.load(std::memory_order_acquire)&&!done.load(std::memory_order_relaxed)){
            completed=Clock::now();done.store(true,std::memory_order_release);
        }
    }
    void extra(bool success,const std::string& reason,double cpu_ms,double wall_ms)const{
        std::cout<<"{\"kind\":\"stream\",\"success\":"<<(success?"true":"false")
            <<",\"error\":"<<json(reason)<<",\"producer_error\":"<<json(error_)
            <<",\"ring_capacity_frames\":"<<ring_.capacity()<<",\"ring_bytes\":"<<ring_.capacity()*frame_bytes
            <<",\"expected_frames\":"<<total_frames_<<",\"produced_frames\":"<<produced_<<",\"submitted_frames\":"<<sent/frame_bytes
            <<",\"starvation_frames\":"<<starvation_frames_<<",\"full_waits\":"<<full_waits_
            <<",\"prefill_ms\":"<<prefill_ms_<<",\"widened_tracks\":"<<widened_tracks_
            <<",\"cpu_ms\":"<<cpu_ms<<",\"wall_ms\":"<<wall_ms<<",\"tracks\":[";
        for(std::size_t i=0;i<track_stats_.size();++i){
            const auto& t=track_stats_[i];if(i)std::cout<<',';
            std::cout<<"{\"frames\":"<<t.frames<<",\"raw_decoded_frames\":"<<t.decoded_frames<<",\"open_ms\":"<<t.open_ms
              <<",\"producer_elapsed_ms_including_wait\":"<<t.decode_ms<<",\"source_bits\":"<<t.raw_bits<<",\"format\":"<<json(t.format)
              <<",\"layout\":"<<json(t.layout)<<'}';
        }
        std::cout<<"]}\n";
    }
};

Track parse_track(std::string_view arg){
    auto a=arg.find(':');require(a!=std::string_view::npos,"track requires filename:frames[:offset]");
    auto b=arg.find(':',a+1);
    return {std::string(arg.substr(0,a)),static_cast<std::uint64_t>(number(arg.substr(a+1,b-a-1))),
            b==std::string_view::npos?0u:static_cast<std::uint64_t>(number(arg.substr(b+1)))};
}
}

int main(int argc,char** argv){
    using namespace ct_integrated;
    try{
        licenses();
        require(std::endian::native==std::endian::little,"little-endian test fixtures only");
        if(argc==2&&std::string_view(argv[1])=="--ring-selftest"){ring_selftest();return 0;}
        require(argc>=12,"ROOT BACKEND DEVICE PERIOD RING STALL_MS MODE FORMAT RATE CHANNELS TRACK... [--next MODE FORMAT RATE CHANNELS TRACK...]");
        fs::path root=argv[1];require(fs::is_directory(root)&&!fs::is_symlink(root),"fixture directory required");
        std::ifstream marker(root/".ct-decoder-fixture");std::string line;std::getline(marker,line);
        require(line=="CompleteTone synthetic decoder fixtures only","fixture marker required");
        const std::string driver=argv[2],device=argv[3];
        const unsigned period=ct_output::number(argv[4],32,8192),capacity=ct_output::number(argv[5],period*2,262144);
        const unsigned stall=ct_output::number(argv[6],0,10000);
        const bool untimed=driver=="alsa"&&std::getenv("CT_OUTPUT_ALSA_FILE_TEST");
        for(int i=7;i<argc;){
            require(i+4<argc,"incomplete group");
            std::string mode=argv[i++];require(mode=="strict"||mode=="widen"||mode=="duplicate-mono"||mode=="refuse","invalid group mode");
            Spec spec{argv[i++],ct_output::number(argv[i++],8000,384000),ct_output::number(argv[i++],1,6),period};
            require(spec.channels==1||spec.channels==2||spec.channels==6,"only qualified fixture layouts");
            std::vector<Track> tracks;
            while(i<argc&&std::string_view(argv[i])!="--next")tracks.push_back(parse_track(argv[i++]));
            if(i<argc)++i;
            const auto cpu=std::clock();auto started=Clock::now();
            Stream stream(root,spec,tracks,capacity,mode=="widen",mode=="duplicate-mono",untimed,stall);
            bool success=false;std::string reason;
            try{
                auto result=ct_output::run(driver,device,spec,stream);
                stream.stop_join();
                require(stream.sent==stream.size()&&stream.done.load()&&!stream.failed.load(),"incomplete integration");
                result.cpu_ms=1000.0*(std::clock()-cpu)/CLOCKS_PER_SEC;
#if defined(__linux__)
                std::ifstream proc("/proc/self/status");std::string row;
                while(std::getline(proc,row))if(row.starts_with("VmHWM:")){
                    std::istringstream bound(row.substr(6));bound>>result.peak_rss_kib;break;
                }
#endif
                ct_output::emit(result,stream);success=true;
            }catch(const std::exception& e){reason=e.what();stream.stop_join();}
            stream.extra(success,reason,1000.0*(std::clock()-cpu)/CLOCKS_PER_SEC,elapsed(started));
            require(success==(mode!="refuse"),"unexpected group outcome");
        }
        return 0;
    }catch(const std::exception& e){std::cerr<<"integration refused: "<<e.what()<<'\n';return 1;}
}
