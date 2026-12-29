// Standalone decoder feasibility; raw PCM serialization exists only for the oracle.
extern "C" {
#include <libavcodec/avcodec.h>
#include <libavformat/avformat.h>
#include <libavutil/channel_layout.h>
#include <libavutil/samplefmt.h>
#include <libavutil/error.h>
}
#include <algorithm>
#include <bit>
#include <chrono>
#include <charconv>
#include <cstdint>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <limits>
#include <memory>
#include <stdexcept>
#include <sstream>
#include <string>
#include <vector>
namespace fs=std::filesystem;
using Clock=std::chrono::steady_clock;
using I=std::int64_t;
static double elapsed(Clock::time_point t){return std::chrono::duration<double,std::milli>(Clock::now()-t).count();}
static void require(bool b,const char* why){if(!b)throw std::runtime_error(why);}
static void avcheck(int r,const char* why){if(r<0){char msg[AV_ERROR_MAX_STRING_SIZE];av_strerror(r,msg,sizeof msg);throw std::runtime_error(std::string(why)+": "+msg);}}
static I number(std::string_view s){I i=0; auto r=std::from_chars(s.data(),s.data()+s.size(),i);require(r.ec==std::errc{}&&r.ptr==s.data()+s.size()&&i>=0,"invalid integer");return i;}
static std::string json(std::string_view s){std::string o="\"";for(char c:s){if(c=='\\'||c=='"')o+='\\';if(c=='\n'){o+="\\n";continue;}if(c=='\r'){o+="\\r";continue;}if(c=='\t'){o+="\\t";continue;}if(static_cast<unsigned char>(c)<32)continue;o+=c;}return o+'"';}
template<class T, void(*Free)(T**)> struct AvDeleter{void operator()(T* x)const{Free(&x);}};
using Codec=std::unique_ptr<AVCodecContext,AvDeleter<AVCodecContext,avcodec_free_context>>;
using Packet=std::unique_ptr<AVPacket,AvDeleter<AVPacket,av_packet_free>>;
using Frame=std::unique_ptr<AVFrame,AvDeleter<AVFrame,av_frame_free>>;
using Format=std::unique_ptr<AVFormatContext,AvDeleter<AVFormatContext,avformat_close_input>>;
struct Layout {
    AVChannelLayout value{};
    ~Layout(){av_channel_layout_uninit(&value);}
    Layout()=default;Layout(const Layout&)=delete;Layout& operator=(const Layout&)=delete;
};
struct Decoder {
    Format fmt;Codec codec;Packet packet{av_packet_alloc()};Frame frame{av_frame_alloc()};
    AVStream* stream=nullptr;int index=-1;bool input_eof=false,draining=false;
    double open_ms=0,first_frame_ms=-1;Clock::time_point started=Clock::now();
    explicit Decoder(const fs::path& path){
        require(packet&&frame,"allocation failure");
        AVDictionary* opts=nullptr;
        av_dict_set(&opts,"protocol_whitelist","file",0);
        av_dict_set(&opts,"format_whitelist","flac,mp3,mov,mp4,m4a,3gp,3g2,mj2,aac,wav,aiff,ogg,wv,ape,matroska,webm,asf,tta,caf",0);
        AVFormatContext* raw=nullptr;
        int rc=avformat_open_input(&raw,path.string().c_str(),nullptr,&opts);
        av_dict_free(&opts);fmt.reset(raw);avcheck(rc,"open input");
        avcheck(avformat_find_stream_info(fmt.get(),nullptr),"stream info");
        const AVCodec* dec=nullptr;
        index=av_find_best_stream(fmt.get(),AVMEDIA_TYPE_AUDIO,-1,-1,&dec,0);avcheck(index,"audio stream");
        stream=fmt->streams[index];codec.reset(avcodec_alloc_context3(dec));require(bool(codec),"codec allocation");
        avcheck(avcodec_parameters_to_context(codec.get(),stream->codecpar),"codec parameters");
        codec->pkt_timebase=stream->time_base;codec->thread_count=1;
        codec->err_recognition=AV_EF_CRCCHECK|AV_EF_CAREFUL|AV_EF_EXPLODE;
        avcheck(avcodec_open2(codec.get(),dec,nullptr),"open codec");open_ms=elapsed(started);
    }
    bool next(){
        av_frame_unref(frame.get());
        for(;;){
            int rc=avcodec_receive_frame(codec.get(),frame.get());
            if(rc==0){
                require(!frame->decode_error_flags&&!(frame->flags&AV_FRAME_FLAG_CORRUPT),"decoder reported corrupt frame");
                if(first_frame_ms<0)first_frame_ms=elapsed(started);
                return true;
            }
            if(rc==AVERROR_EOF)return false;
            if(rc!=AVERROR(EAGAIN))avcheck(rc,"receive frame");
            require(!draining,"decoder requested input after drain");
            if(!input_eof){
                for(;;){
                    av_packet_unref(packet.get());rc=av_read_frame(fmt.get(),packet.get());
                    if(rc==AVERROR_EOF){if(fmt->pb&&fmt->pb->error<0)avcheck(fmt->pb->error,"input I/O");input_eof=true;break;}
                    avcheck(rc,"read packet");
                    if(packet->stream_index==index)break;
                }
            }
            if(input_eof){avcheck(avcodec_send_packet(codec.get(),nullptr),"drain codec");draining=true;}
            else {
                require(!(packet->flags&AV_PKT_FLAG_CORRUPT),"corrupt packet");
                avcheck(avcodec_send_packet(codec.get(),packet.get()),"send packet");
                av_packet_unref(packet.get());
            }
        }
    }
    void seek(I sample,int rate){
        I origin=stream->start_time==AV_NOPTS_VALUE?0:stream->start_time;
        auto delta=av_rescale_q(sample,AVRational{1,rate},stream->time_base);
        require(delta>=0&&origin<=std::numeric_limits<I>::max()-delta,"seek timestamp overflow");
        avcheck(av_seek_frame(fmt.get(),index,origin+delta,AVSEEK_FLAG_BACKWARD),"native seek");
        avcodec_flush_buffers(codec.get());av_packet_unref(packet.get());av_frame_unref(frame.get());
        input_eof=false;draining=false;first_frame_ms=-1;started=Clock::now();
    }
    // MP4 AAC explicitly declares the presentation timeline. Respect exact
    // sample-unit duration when present; raw ADTS has no such authoritative
    // trim information. Do not extrapolate to arbitrary container durations.
    I presentation_frames(int rate)const{
        std::string_view demux=fmt->iformat->name;
        if(codec->codec_id==AV_CODEC_ID_AAC&&demux.starts_with("mov,")
            &&stream->time_base.num==1&&stream->time_base.den==rate
            &&stream->duration>0&&stream->start_time==0)
            return stream->duration;
        return -1;
    }
    I sample_position(int rate)const{
        I p=frame->best_effort_timestamp;
        require(p!=AV_NOPTS_VALUE,"no frame timestamp");
        I origin=stream->start_time==AV_NOPTS_VALUE?0:stream->start_time;
        return av_rescale_q(p-origin,stream->time_base,AVRational{1,rate});
    }
};
struct PCM {
    int rate=0,channels=0,bytes=0,bits=0;AVSampleFormat packed=AV_SAMPLE_FMT_NONE;
    Layout layout;std::string name,native;
    void observe(Decoder& d){
        auto& f=*d.frame;
        auto sf=static_cast<AVSampleFormat>(f.format);auto p=av_get_packed_sample_fmt(sf);
        int b=av_get_bytes_per_sample(p);
        require(b>0&&f.sample_rate>0&&f.ch_layout.nb_channels>0&&f.ch_layout.nb_channels<=64&&f.nb_samples>0,"invalid PCM frame");
        if(!rate){
            rate=f.sample_rate;channels=f.ch_layout.nb_channels;bytes=b;packed=p;
            bits=d.codec->bits_per_raw_sample?d.codec->bits_per_raw_sample:d.stream->codecpar->bits_per_raw_sample;
            if(!bits)bits=d.stream->codecpar->bits_per_coded_sample;
            avcheck(av_channel_layout_copy(&layout.value,&f.ch_layout),"copy layout");
            char out[256];av_channel_layout_describe(&layout.value,out,sizeof out);name=out;native=av_get_sample_fmt_name(sf);
        }else require(rate==f.sample_rate&&channels==f.ch_layout.nb_channels&&packed==p&&av_channel_layout_compare(&layout.value,&f.ch_layout)==0,"PCM format changed midstream");
    }
    // Interleave and normalize endian only. No numerical conversion, resampling,
    // downmix, gain, clipping, silence removal or padding adjustment.
    void write(Decoder& d,std::ostream& out,int start,int count){
        auto& f=*d.frame;bool planar=av_sample_fmt_is_planar(static_cast<AVSampleFormat>(f.format));
        require(start>=0&&count>=0&&start<=f.nb_samples&&count<=f.nb_samples-start,"invalid frame slice");
        std::vector<char> buf(static_cast<size_t>(count)*channels*bytes);
        size_t dest=0;
        for(int i=start;i<start+count;++i)for(int ch=0;ch<channels;++ch){
            auto* src=f.extended_data[planar?ch:0]+static_cast<size_t>(planar?i:i*channels+ch)*bytes;
            for(int k=0;k<bytes;++k)buf[dest++]=static_cast<char>(src[std::endian::native==std::endian::little?k:bytes-1-k]);
        }
        out.write(buf.data(),static_cast<std::streamsize>(buf.size()));require(bool(out),"PCM output write failed");
    }
};
static fs::path input_path(const fs::path& root,const std::string& name,bool output){
    require(fs::path(name).filename()==fs::path(name)&&name!="."&&name!="..","fixture filename required");
    auto p=root/name;
    require(!fs::is_symlink(p),"symlink refused");
    if(output)require(!fs::exists(p),"output exists");else require(fs::is_regular_file(p),"missing fixture");
    return p;
}
static bool lgpl(const char* license){return std::string_view(license).find("LGPL")==0;}
static void licenses(){
    const std::string config=avcodec_configuration();
    require(config.find("--enable-nonfree")==std::string::npos,"nonfree FFmpeg refused");
#ifndef CT_DECODER_ALLOW_GPL_TEST
    require(lgpl(avcodec_license())&&lgpl(avformat_license())&&lgpl(avutil_license()),"not LGPL-configured FFmpeg");
#endif
}
static void report(Decoder& d,PCM& p,I frames,double duration,double seek_ms,I raw_frames){
    std::cout<<"{\"codec\":"<<json(d.codec->codec->name)<<",\"rate\":"<<p.rate<<",\"channels\":"<<p.channels
             <<",\"layout\":"<<json(p.name)<<",\"native_format\":"<<json(p.native)<<",\"packed_format\":"<<json(av_get_sample_fmt_name(p.packed))
             <<",\"source_bits_reported\":"<<p.bits<<",\"frames\":"<<frames<<",\"raw_decoded_frames\":"<<raw_frames<<",\"declared_presentation_frames\":"<<d.presentation_frames(p.rate)<<",\"open_ms\":"<<d.open_ms
             <<",\"first_frame_ms\":"<<d.first_frame_ms<<",\"elapsed_ms\":"<<duration<<",\"seek_ms\":"<<seek_ms
             <<",\"cpu_seconds\":"<<double(std::clock())/CLOCKS_PER_SEC
             <<",\"version\":"<<json(av_version_info())<<",\"avcodec_version\":"<<avcodec_version()<<",\"avformat_version\":"<<avformat_version()
             <<",\"license\":"<<json(avcodec_license())<<",\"configuration\":"<<json(avcodec_configuration());
#ifdef __linux__
    std::ifstream s("/proc/self/status");for(std::string l;std::getline(s,l);)if(l.starts_with("VmHWM:")){std::istringstream in(l.substr(6));I rss=0;if(in>>rss)std::cout<<",\"peak_rss_kib\":"<<rss;break;}
#endif
    std::cout<<"}\n";
}
int main(int argc,char** argv){
    try{
        licenses();
        if(argc==2&&std::string_view(argv[1])=="version"){std::cout<<"{\"version\":"<<json(av_version_info())<<",\"license\":"<<json(avcodec_license())<<",\"configuration\":"<<json(avcodec_configuration())<<"}\n";return 0;}
        require(argc==5||argc==8||argc>=9,"decode DIR INPUT OUTPUT | seek DIR INPUT OUTPUT native|restart COUNT TARGET [TARGET...]");
        fs::path root=argv[2];require(fs::is_directory(root)&&!fs::is_symlink(root),"fixture directory required");
        std::ifstream marker(root/".ct-decoder-fixture");std::string line;std::getline(marker,line);require(line=="CompleteTone synthetic decoder fixtures only","fixture marker required");
        auto input=input_path(root,argv[3],false),output=input_path(root,argv[4],true);
        auto start=Clock::now();auto d=std::make_unique<Decoder>(input);PCM p;I total=0,raw_frames=0;double seek_ms=0;
        std::ofstream out(output,std::ios::binary);require(bool(out),"open output");
        std::string cmd=argv[1];
        if(cmd=="decode"||cmd=="raw"){
            require(argc==5,"decode arguments");
            while(d->next()){
                p.observe(*d);int n=d->frame->nb_samples;raw_frames+=n;
                I extent=cmd=="decode"?d->presentation_frames(p.rate):-1;
                if(extent>=0)n=static_cast<int>(std::max<I>(0,std::min<I>(n,extent-total)));
                p.write(*d,out,0,n);total+=n;
            }
            if(cmd=="decode"&&d->presentation_frames(p.rate)>=0)
                require(total==d->presentation_frames(p.rate),"shorter than declared presentation extent");
        }else if(cmd=="seek"){
            require(argc>=8,"seek arguments");std::string method=argv[5];require(method=="native"||method=="restart","seek method");
            I count=number(argv[6]);require(count>0&&count<=1000000,"seek count");
            require(d->next(),"empty input");p.observe(*d);
            for(int arg=7;arg<argc;++arg){
                I target=number(argv[arg]);require(target<=std::numeric_limits<I>::max()-count,"seek range overflow");
                I extent=d->presentation_frames(p.rate);require(extent<0||target+count<=extent,"seek past presentation extent");auto ts=Clock::now();
                if(method=="native")d->seek(target,p.rate);else d=std::make_unique<Decoder>(input);
                I cursor=0,written=0;
                while(written<count&&d->next()){
                    p.observe(*d);I frame_start=method=="native"?d->sample_position(p.rate):cursor;
                    I end=frame_start+d->frame->nb_samples;cursor=end;
                    if(end<=target+written)continue;
                    require(frame_start<=target+written,"native seek skipped requested samples");
                    int offset=static_cast<int>(target+written-frame_start);
                    int n=static_cast<int>(std::min<I>(count-written,d->frame->nb_samples-offset));
                    p.write(*d,out,offset,n);written+=n;
                }
                require(written==count,"seek beyond decoded samples");total+=written;seek_ms+=elapsed(ts);
            }
        }else throw std::runtime_error("unknown command");
        require(total>0&&p.rate>0,"no decoded audio");out.close();require(bool(out),"close output");
        report(*d,p,total,elapsed(start),seek_ms,raw_frames);return 0;
    }catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
}
