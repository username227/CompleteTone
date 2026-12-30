#include "native_decoder.hpp"
static void report(Decoder& d,PCM& p,I frames,double duration,double seek_ms,I raw_frames){
    std::cout<<"{\"codec\":"<<json(d.codec->codec->name)<<",\"rate\":"<<p.rate<<",\"channels\":"<<p.channels
             <<",\"layout\":"<<json(p.name)<<",\"native_format\":"<<json(p.native)<<",\"packed_format\":"<<json(av_get_sample_fmt_name(p.packed))
             <<",\"source_bits_reported\":"<<p.bits<<",\"frames\":"<<frames<<",\"raw_decoded_frames\":"<<raw_frames<<",\"declared_presentation_frames\":"<<d.presentation_frames(p.rate)<<",\"open_ms\":"<<d.open_ms
             <<",\"vorbis_single_eos_page\":"<<(d.vorbis_extent.enabled()?"true":"false")<<",\"vorbis_nominal_pcm_frames\":"<<d.vorbis_extent.capacity<<",\"vorbis_page_packets\":"<<d.vorbis_extent.packets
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
        require(argc==5||argc==8||argc>=9,"decode DIR INPUT OUTPUT | seek DIR INPUT OUTPUT native|restart|advance|preroll:FRAMES|fresh-preroll:FRAMES COUNT TARGET [TARGET...]");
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
            require(argc>=8,"seek arguments");std::string method=argv[5];
            const bool fresh=method.starts_with("fresh-preroll:"),preroll=method.starts_with("preroll:")||fresh;
            const bool advance=method=="advance";
            require(method=="native"||method=="restart"||advance||preroll,"seek method");
            I pre=preroll?number(std::string_view(method).substr(fresh?14:8)):0;
            require(!preroll||pre>0,"preroll must be positive");
            I count=number(argv[6]);require(count>0&&count<=1000000,"seek count");
            require(d->next(),"empty input");p.observe(*d);
            // Advance is exact by preserving decoder state and at most the
            // current native frame. When a target precedes the last returned
            // sample, reopen from origin. No codec-specific private state.
            I cursor=0,frame_start=0,frame_end=0,next_position=0;
            bool have_frame=false;
            if(advance){
                frame_end=d->frame->nb_samples;cursor=frame_end;
                raw_frames=frame_end;have_frame=true;
            }
            for(int arg=7;arg<argc;++arg){
                I target=number(argv[arg]);require(target<=std::numeric_limits<I>::max()-count,"seek range overflow");
                I extent=d->presentation_frames(p.rate);require(extent<0||target+count<=extent,"seek past presentation extent");auto ts=Clock::now();
                const bool timestamp_seek=method=="native"||(preroll&&target>pre);
                if(!advance||target<next_position){
                    if(timestamp_seek){
                        if(fresh)d=std::make_unique<Decoder>(input);
                        d->seek(target-pre,p.rate);
                    }else d=std::make_unique<Decoder>(input);
                    cursor=0;have_frame=false;
                }
                I written=0;
                while(written<count){
                    if(!have_frame){
                        if(!d->next())break;
                        p.observe(*d);raw_frames+=d->frame->nb_samples;
                        frame_start=timestamp_seek?d->sample_position(p.rate):cursor;
                        require(frame_start<=std::numeric_limits<I>::max()-d->frame->nb_samples,"frame timestamp overflow");
                        frame_end=frame_start+d->frame->nb_samples;cursor=frame_end;
                        have_frame=true;
                    }
                    if(frame_end<=target+written){have_frame=false;continue;}
                    require(frame_start<=target+written,"native seek skipped requested samples");
                    int offset=d->frame->nb_samples-static_cast<int>(frame_end-(target+written));
                    int n=static_cast<int>(std::min<I>(count-written,d->frame->nb_samples-offset));
                    p.write(*d,out,offset,n);written+=n;
                    if(offset+n==d->frame->nb_samples)have_frame=false;
                }
                require(written==count,"seek beyond decoded samples");total+=written;seek_ms+=elapsed(ts);
                next_position=target+written;
            }
        }else throw std::runtime_error("unknown command");
        require(total>0&&p.rate>0,"no decoded audio");out.close();require(bool(out),"close output");
        report(*d,p,total,elapsed(start),seek_ms,raw_frames);return 0;
    }catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
}

