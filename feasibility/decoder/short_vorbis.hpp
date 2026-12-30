#pragma once
// Narrow Ogg/Vorbis feasibility correction, not a general Ogg demuxer.
// FFmpeg still parses headers, packets and audio. Inspect only the physical
// first audio page when it is also the last page, to recover an explicit
// terminal granule and verify packet geometry independently of timestamps.
extern "C" {
#include <libavcodec/vorbis_parser.h>
#include <libavutil/intreadwrite.h>
}
#include <array>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <limits>
#include <memory>
#include <stdexcept>
#include <vector>

struct ShortVorbisExtent {
    int64_t frames=-1, capacity=0, page_pos=-1;
    int packets=0, seen=0;
    int64_t decoded=0;
    bool enabled() const { return frames>=0; }
    static void demand(bool condition,const char* text) {
        if(!condition)throw std::runtime_error(text);
    }
    struct ParserFree { void operator()(AVVorbisParseContext* p)const{av_vorbis_parse_free(&p);} };
    static uint32_t crc(const std::vector<uint8_t>& page) {
        uint32_t v=0;
        for(size_t i=0;i<page.size();++i){
            v^=uint32_t(i>=22&&i<26?0:page[i])<<24;
            for(int bit=0;bit<8;++bit)v=(v<<1)^((v&0x80000000u)?0x04c11db7u:0u);
        }
        return v;
    }
    void inspect(const std::filesystem::path& path,const AVPacket& first,const AVStream& stream){
        if(first.pos<0)return;
        std::ifstream file(path,std::ios::binary);
        demand(bool(file),"cannot inspect Vorbis first audio page");
        file.seekg(first.pos);
        std::array<uint8_t,27> h{};
        file.read(reinterpret_cast<char*>(h.data()),h.size());
        demand(bool(file)&&std::memcmp(h.data(),"OggS\0",5)==0,"invalid Vorbis packet page position");
        if(!(h[5]&4))return; // ordinary multipage files: existing FFmpeg behavior
        demand(h[5]==4&&h[26]>0,"unsupported first/EOS Vorbis page flags");
        std::vector<uint8_t> page(h.begin(),h.end());
        page.resize(27+h[26]);
        file.read(reinterpret_cast<char*>(page.data()+27),h[26]);
        demand(bool(file),"truncated Vorbis EOS lacing");
        size_t bytes=0;
        for(size_t i=27;i<page.size();++i)bytes+=page[i];
        demand(page.back()<255&&bytes>0,"incomplete final Vorbis packet");
        const size_t body=page.size();page.resize(body+bytes);
        file.read(reinterpret_cast<char*>(page.data()+body),bytes);
        demand(bool(file)&&file.peek()==std::char_traits<char>::eof()&&file.eof()&&!file.bad(),"Vorbis EOS page must end the file");
        demand(crc(page)==AV_RL32(page.data()+22),"invalid Vorbis EOS checksum");
        // The file must start with the matching, single Vorbis BOS packet.
        // No chained/continued EOS, multiplexed-stream or arbitrary
        // timestamp-origin repair is inferred from a duration alone.
        file.clear();file.seekg(0);
        std::vector<uint8_t> bos(58);
        file.read(reinterpret_cast<char*>(bos.data()),bos.size());
        demand(bool(file)&&std::memcmp(bos.data(),"OggS\0",5)==0&&bos[5]==2
            &&AV_RL64(bos.data()+6)==0&&AV_RL32(bos.data()+18)==0
            &&bos[26]==1&&bos[27]==30&&std::memcmp(bos.data()+28,"\1vorbis",7)==0
            &&AV_RL32(bos.data()+14)==AV_RL32(page.data()+14)&&crc(bos)==AV_RL32(bos.data()+22)
            &&AV_RL32(page.data()+18)>=2,"unsupported or invalid Vorbis BOS/EOS relationship");
        uint64_t granule=AV_RL64(page.data()+6);
        demand(granule>0&&granule<=uint64_t(std::numeric_limits<int64_t>::max()),"invalid Vorbis EOS granule");
        demand(stream.time_base.num==1&&stream.time_base.den==stream.codecpar->sample_rate
            &&stream.start_time==0&&stream.duration==int64_t(granule),"ambiguous Vorbis presentation origin or extent");
        // Compare first packet with the beginning of the page and derive
        // nominal overlap-add PCM using FFmpeg's public Vorbis packet parser.
        // Packet 1 primes the window and produces no PCM. All remaining
        // packets must fit the stated presentation, with only tail padding
        // in the last overlap span. Do not infer trim from source length.
        std::unique_ptr<AVVorbisParseContext,ParserFree> parser(
            av_vorbis_parse_init(stream.codecpar->extradata,stream.codecpar->extradata_size));
        demand(bool(parser),"Vorbis packet parser initialization failed");
        size_t start=body,length=0;int last=0;
        for(size_t i=27;i<body;++i){
            length+=page[i];
            if(page[i]==255)continue;
            demand(length>0&&start+length<=page.size(),"invalid Vorbis packet lacing");
            if(!packets)demand(size_t(first.size)==length&&std::memcmp(first.data,page.data()+start,length)==0,
                "first Vorbis packet does not start at EOS page");
            last=av_vorbis_parse_frame(parser.get(),page.data()+start,static_cast<int>(length));
            demand(last>0,"unsupported Vorbis packet duration");
            if(packets)capacity+=last;
            ++packets;start+=length;length=0;
        }
        // A nonzero start offset requires the second audio packet to finish
        // the first page (Vorbis I, Appendix A.2). With just two packets,
        // the reference decoder's EOS convention treats a reduced final
        // granule as trailing trim. Never accept a nonzero timestamp
        // origin, oversized granule or trim spanning earlier packets.
        demand(packets>=2&&start==page.size(),"incomplete first/EOS Vorbis packet sequence");
        demand(int64_t(granule)>capacity-last&&int64_t(granule)<=capacity,"Vorbis granule outside final overlap span");
        frames=int64_t(granule);page_pos=first.pos;
    }
    void prepare(AVPacket& packet){
        if(!enabled())return;
        demand(packet.pos==page_pos&&seen<packets,"unexpected packet outside single Vorbis EOS page");
        ++seen;
        size_t size=0;
        auto* trim=av_packet_get_side_data(&packet,AV_PKT_DATA_SKIP_SAMPLES,&size);
        if(trim){
            demand(size>=10&&AV_RL32(trim)==0&&seen==packets,"unexpected Vorbis leading or intermediate trim");
            // Ignore the demuxer's incorrect trailing skip count only in
            // this independently qualified page. Decode all overlap PCM;
            // the consumer applies the explicit extent, not a guess.
            AV_WL32(trim+4,0);
        }
    }
    void observe(int samples){
        if(!enabled())return;
        demand(samples>0&&decoded<=capacity-samples,"Vorbis decoded beyond packet geometry");
        decoded+=samples;
    }
    void finish() const {
        if(enabled())demand(seen==packets&&decoded==capacity,"Vorbis EOS packet or PCM extent incomplete");
    }
};
