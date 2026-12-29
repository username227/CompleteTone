#include "optimize.hpp"
#include <algorithm>
#include <array>
#include <cmath>
#include <cstring>
#include <memory>
#include <stdexcept>
#include <string_view>
#include <tuple>
#include <type_traits>
#include <lcms2.h>

#define STBI_ONLY_JPEG
#define STBI_ONLY_PNG
#define STBI_NO_STDIO
#define STBI_MAX_DIMENSIONS 8192
#define STB_IMAGE_IMPLEMENTATION
#include <stb_image.h>
#define STB_IMAGE_RESIZE_IMPLEMENTATION
#include <stb_image_resize2.h>
#define STBI_WRITE_NO_STDIO
#define STB_IMAGE_WRITE_IMPLEMENTATION
#include <stb_image_write.h>

namespace ct::artwork {
namespace {
using Bytes = std::span<const std::uint8_t>;
using Buffer = std::vector<std::uint8_t>;
constexpr size_t max_profile=4*1024*1024;
void require(bool ok,const char* why){if(!ok)throw std::runtime_error(why);}
std::uint32_t be32(Bytes b,size_t p){
    return (std::uint32_t(b[p])<<24)|(std::uint32_t(b[p+1])<<16)|(std::uint32_t(b[p+2])<<8)|b[p+3];
}
bool starts(Bytes b,std::string_view s){
    return b.size()>=s.size() && std::equal(s.begin(),s.end(),reinterpret_cast<const char*>(b.data()));
}
void put32(Buffer& b,std::uint32_t v){for(int k=24;k>=0;k-=8)b.push_back(std::uint8_t(v>>k));}
std::uint32_t crc(Bytes b){
    static constexpr auto table=[]{
        std::array<std::uint32_t,256> t{};
        for(unsigned i=0;i<t.size();++i){std::uint32_t v=i;for(int j=0;j<8;++j)v=(v>>1)^((v&1)?0xedb88320u:0);t[i]=v;}return t;
    }();
    std::uint32_t v=0xffffffffu;for(auto x:b)v=(v>>8)^table[(v^x)&255];return v^0xffffffffu;
}
struct Meta {
    Buffer icc;
    int orientation=1;
    bool exif=false, explicit_srgb=false, gray=false, non_srgb_exif=false;
    std::uint32_t gamma=0;
    std::array<std::uint32_t,8> chroma{};
    bool has_chroma=false;
};
// Bounded TIFF IFD0 parser; no arbitrary embedded thumbnail/GPS traversal.
// ExifIFD ColorSpace is checked if present, to avoid silently assuming sRGB
// for explicit non-sRGB JPEG without a usable ICC profile.
void read_exif(Bytes t,Meta& m){
    require(!m.exif,"duplicate EXIF");m.exif=true;
    require(t.size()>=8 && (starts(t,"II")||starts(t,"MM")),"invalid EXIF TIFF");
    bool little=t[0]=='I';
    auto u16=[&](size_t p){require(p<=t.size() && t.size()-p>=2,"truncated EXIF");return unsigned(little?(t[p]|(t[p+1]<<8)):((t[p]<<8)|t[p+1]));};
    auto u32=[&](size_t p){require(p<=t.size() && t.size()-p>=4,"truncated EXIF");
        return little?(std::uint32_t(t[p])|(std::uint32_t(t[p+1])<<8)|(std::uint32_t(t[p+2])<<16)|(std::uint32_t(t[p+3])<<24)):be32(t,p);};
    require(u16(2)==42,"invalid EXIF magic");
    auto bounds=[&](size_t offset){
        require(offset>=8 && offset<=t.size() && t.size()-offset>=6,"invalid EXIF IFD");
        size_t n=u16(offset);
        require(n<=(t.size()-offset-6)/12,"truncated EXIF IFD");return n;
    };
    size_t offset=u32(4),n=bounds(offset),sub=0;bool orientation=false;
    for(size_t i=0;i<n;++i){
        size_t p=offset+2+i*12;auto tag=u16(p);
        if(tag==0x0112){
            require(!orientation&&u16(p+2)==3&&u32(p+4)==1,"invalid EXIF orientation field");
            orientation=true;m.orientation=int(u16(p+8));require(m.orientation>=1&&m.orientation<=8,"invalid EXIF orientation");
        }else if(tag==0x8769){
            require(!sub&&u16(p+2)==4&&u32(p+4)==1,"invalid EXIF sub-IFD");
            sub=u32(p+8);require(sub!=offset&&sub>=8,"invalid EXIF sub-IFD");
        }
    }
    // Hold non-sRGB declaration until ICC segments have been assembled.
    if(sub){
        size_t count=bounds(sub);bool seen=false;
        for(size_t i=0;i<count;++i){
            size_t p=sub+2+i*12;
            if(u16(p)==0xa001){
                require(!seen&&u16(p+2)==3&&u32(p+4)==1,"invalid EXIF colorspace");
                seen=true;
                // 1=sRGB, others may require an external profile.
                if(u16(p+8)!=1) m.non_srgb_exif=true;
            }
        }
    }
}
Buffer inflate_profile(Bytes b){
    require(b.size()>=6,"truncated compressed ICC");
    Buffer result(max_profile);
    int n=stbi_zlib_decode_buffer(reinterpret_cast<char*>(result.data()),int(result.size()),
        reinterpret_cast<const char*>(b.data()),int(b.size()));
    require(n>=128,"invalid or oversized compressed ICC");result.resize(size_t(n));
    std::uint32_t a=1,c=0;for(auto v:result){a=(a+v)%65521u;c=(c+a)%65521u;}
    require((c<<16|a)==be32(b,b.size()-4),"ICC zlib checksum mismatch");
    return result;
}
Meta validate_png(Bytes b){
    Meta m;size_t p=8;bool first=true,idat=false,ended=false,gamma_seen=false;
    while(p<b.size()){
        require(b.size()-p>=12,"truncated PNG chunk");size_t len=be32(b,p);
        require(len<=b.size()-p-12,"invalid PNG chunk length");
        std::string_view type(reinterpret_cast<const char*>(b.data()+p+4),4);
        Bytes d=b.subspan(p+8,len);
        require(crc(b.subspan(p+4,len+4))==be32(b,p+8+len),"PNG CRC mismatch");
        require((b[p+4]&32)||type=="IHDR"||type=="PLTE"||type=="IDAT"||type=="IEND","unknown critical PNG chunk");
        if(first){
            require(type=="IHDR"&&len==13,"missing PNG IHDR");
            require(d[8]<=8,"high bit depth PNG not qualified");m.gray=d[9]==0||d[9]==4;first=false;
        }else require(type!="IHDR","duplicate PNG header");
        if(type=="iCCP"){
            require(m.icc.empty()&&!idat,"duplicate/late PNG ICC");
            auto end=std::find(d.begin(),d.end(),0);size_t n=size_t(end-d.begin());
            require(n>=1&&n<=79&&n+2<d.size()&&d[n+1]==0,"invalid PNG ICC header");
            m.icc=inflate_profile(d.subspan(n+2));
        }else if(type=="sRGB"){
            require(!m.explicit_srgb&&!idat&&len==1&&d[0]<=3,"invalid PNG sRGB");m.explicit_srgb=true;
        }else if(type=="gAMA"){
            require(!gamma_seen&&!idat&&len==4&&be32(d,0)>0&&be32(d,0)<=1000000,"invalid PNG gamma");
            gamma_seen=true;m.gamma=be32(d,0);
        }else if(type=="cHRM"){
            require(!m.has_chroma&&!idat&&len==32,"invalid PNG chromaticity");
            m.has_chroma=true;
            for(size_t i=0;i<8;++i)m.chroma[i]=be32(d,i*4);
            for(size_t i=0;i<8;i+=2) require(m.chroma[i]<=100000&&m.chroma[i+1]>0&&
                m.chroma[i+1]<=100000&&m.chroma[i]+m.chroma[i+1]<=100000,"invalid PNG color coordinates");
        }else if(type=="eXIf")read_exif(d,m);
        else if(type=="cICP"||type=="mDCV"||type=="cLLI")throw std::runtime_error("PNG HDR/CICP not qualified");
        require(type!="acTL"&&type!="fcTL"&&type!="fdAT","animated PNG not qualified");
        if(type=="IDAT")idat=true;
        if(type=="IEND"){require(len==0&&idat&&p+12==b.size(),"invalid PNG end");ended=true;break;}
        p+=len+12;
    }
    require(ended,"missing PNG end");require(m.icc.empty()||!m.explicit_srgb,"conflicting PNG color profiles");
    return m;
}
Meta validate_jpeg(Bytes b){
    Meta meta;size_t p=2;bool scan=false,sof=false,sos=false;
    std::array<Bytes,256> parts{};unsigned total=0;size_t profile_size=0;
    while(p<b.size()){
        if(scan&&b[p]!=0xff){++p;continue;}
        require(b[p++]==0xff,"invalid JPEG marker");while(p<b.size()&&b[p]==0xff)++p;
        require(p<b.size(),"truncated JPEG marker");unsigned m=b[p++];
        if(scan&&(m==0||(m>=0xd0&&m<=0xd7)))continue;
        scan=false;
        if(m==0xd9){
            require(sof&&sos&&p==b.size(),"invalid JPEG ending");
            for(unsigned i=1;i<=total;++i){require(!parts[i].empty(),"missing JPEG ICC segment");meta.icc.insert(meta.icc.end(),parts[i].begin(),parts[i].end());}
            return meta;
        }
        require(m!=0&&m!=0xd8&&m!=1&&!(m>=0xd0&&m<=0xd7),"unsupported standalone JPEG marker");
        require(b.size()-p>=2,"truncated JPEG segment");size_t len=(size_t(b[p])<<8)|b[p+1];
        require(len>=2&&len<=b.size()-p,"invalid JPEG segment length");Bytes d=b.subspan(p+2,len-2);
        if(m==0xe1){
            if(starts(d,std::string_view("Exif\0\0",6)))read_exif(d.subspan(6),meta);
            else throw std::runtime_error("JPEG non-EXIF APP1 (e.g. XMP) not qualified");
        }else if(m==0xe2){
            require(starts(d,std::string_view("ICC_PROFILE\0",12))&&d.size()>14,"unsupported JPEG APP2");
            unsigned index=d[12],count=d[13];
            require(index&&count&&index<=count&&(!total||total==count)&&parts[index].empty(),"invalid JPEG ICC segment");
            total=count;parts[index]=d.subspan(14);
            require(parts[index].size()<=max_profile-profile_size,"ICC profile limit");profile_size+=parts[index].size();
        }else if(m==0xee){
            require(starts(d,"Adobe")&&d.size()==12&&d[11]<=1,"unsupported JPEG Adobe color transform");
        }
        if(m>=0xc0&&m<=0xcf&&m!=0xc4&&m!=0xc8&&m!=0xcc){
            require((m==0xc0||m==0xc2)&&!sof&&len>=8,"unsupported JPEG frame");
            require(b[p+2]==8&&(b[p+7]==1||b[p+7]==3),"unsupported JPEG depth/colorspace");
            meta.gray=b[p+7]==1;sof=true;
        }
        if(m==0xda){require(sof,"JPEG scan before frame");sos=true;scan=true;}
        p+=len;
    }
    throw std::runtime_error("missing JPEG end");
}
// LCMS handles profiles and conversion; no own ICC interpretation beyond
// envelope/size/colorspace checks. Per-call context and RAII, no global state.
using Context=std::unique_ptr<std::remove_pointer_t<cmsContext>,decltype(&cmsDeleteContext)>;
using Profile=std::unique_ptr<void,decltype(&cmsCloseProfile)>;
using Transform=std::unique_ptr<void,decltype(&cmsDeleteTransform)>;
using Curve=std::unique_ptr<cmsToneCurve,decltype(&cmsFreeToneCurve)>;
void convert_to_srgb(std::uint8_t* pixels,int w,int h,const Meta& m,cmsContext ctx,cmsHPROFILE dest){
    require(!m.non_srgb_exif||!m.icc.empty()||m.explicit_srgb||m.gamma||m.has_chroma,"non-sRGB EXIF without ICC");
    Profile source(nullptr,cmsCloseProfile);
    if(!m.icc.empty()){
        require(m.icc.size()>=128&&m.icc.size()<=max_profile&&be32(m.icc,0)==m.icc.size()&&
                starts(Bytes(m.icc).subspan(36),"acsp"),"invalid ICC profile envelope");
        source.reset(cmsOpenProfileFromMemTHR(ctx,m.icc.data(),cmsUInt32Number(m.icc.size())));
        require(bool(source),"ICC open failed");
    }else if(!m.explicit_srgb&&(m.gamma||m.has_chroma)){
        cmsCIExyY white{0.3127,0.3290,1};
        cmsCIExyYTRIPLE prim{{0.6400,0.3300,1},{0.3000,0.6000,1},{0.1500,0.0600,1}};
        if(m.has_chroma){const auto& c=m.chroma;
            white={c[0]/100000.,c[1]/100000.,1};
            prim={{c[2]/100000.,c[3]/100000.,1},{c[4]/100000.,c[5]/100000.,1},{c[6]/100000.,c[7]/100000.,1}};
        }
        Curve curve(m.gamma?cmsBuildGamma(ctx,100000./m.gamma):
                    cmsDupToneCurve(static_cast<const cmsToneCurve*>(cmsReadTag(dest,cmsSigRedTRCTag))),cmsFreeToneCurve);
        require(bool(curve),"invalid color transfer curve");
        cmsToneCurve* curves[3]={curve.get(),curve.get(),curve.get()};
        source.reset(m.gray?cmsCreateGrayProfileTHR(ctx,&white,curve.get()):cmsCreateRGBProfileTHR(ctx,&white,&prim,curves));
        require(bool(source),"PNG color profile synthesis failed");
    }else return; // unprofiled or explicitly standard sRGB
    auto kind=cmsGetDeviceClass(source.get());
    require(kind==cmsSigInputClass||kind==cmsSigDisplayClass||kind==cmsSigOutputClass||
            kind==cmsSigColorSpaceClass,"unsupported ICC profile class");
    auto space=cmsGetColorSpace(source.get());
    require((space==cmsSigRgbData&&!m.gray)||(space==cmsSigGrayData&&m.gray),"ICC colorspace does not match image");
    Transform transform(cmsCreateTransformTHR(ctx,source.get(),m.gray?TYPE_GRAY_8:TYPE_RGBA_8,dest,
        m.gray?TYPE_RGB_8:TYPE_RGBA_8,INTENT_RELATIVE_COLORIMETRIC,
        cmsFLAGS_BLACKPOINTCOMPENSATION|(m.gray?0:cmsFLAGS_COPY_ALPHA)),cmsDeleteTransform);
    require(bool(transform),"ICC transform creation failed");
    if(!m.gray)cmsDoTransform(transform.get(),pixels,pixels,cmsUInt32Number(size_t(w)*h));
    else {
        Buffer gray(w),rgb(size_t(w)*3);
        for(int y=0;y<h;++y){
            auto* row=pixels+size_t(y)*w*4;
            for(int x=0;x<w;++x)gray[x]=row[x*4];
            cmsDoTransform(transform.get(),gray.data(),rgb.data(),w);
            for(int x=0;x<w;++x)std::memcpy(row+x*4,rgb.data()+x*3,3);
        }
    }
}
Buffer orient(const std::uint8_t* pixels,int& w,int& h,int o){
    if(o==1)return {};
    int ow=o>=5?h:w,oh=o>=5?w:h;Buffer b(size_t(ow)*oh*4);
    for(int y=0;y<oh;++y)for(int x=0;x<ow;++x){
        int sx=x,sy=y;
        switch(o){
        case 2:sx=w-1-x;break;
        case 3:sx=w-1-x;sy=h-1-y;break;
        case 4:sy=h-1-y;break;
        case 5:sx=y;sy=x;break;
        case 6:sx=y;sy=h-1-x;break;
        case 7:sx=w-1-y;sy=h-1-x;break;
        case 8:sx=w-1-y;sy=x;break;
        default:throw std::runtime_error("invalid orientation");
        }
        std::memcpy(b.data()+(size_t(y)*ow+x)*4,pixels+(size_t(sy)*w+sx)*4,4);
    }
    w=ow;h=oh;return b;
}
struct Output {Buffer bytes;bool failed=false,exceeded=false;};
void append(void* ctx,void* data,int size) noexcept{
    auto& o=*static_cast<Output*>(ctx);
    if(o.failed)return;
    if(size<0){o.failed=true;return;}
    if(size_t(size)>max_encoded-o.bytes.size()){o.failed=true;o.exceeded=true;return;}
    try{auto b=static_cast<const std::uint8_t*>(data);o.bytes.insert(o.bytes.end(),b,b+size);}
    catch(...){o.failed=true;}
}
void add_srgb(Buffer& b,bool alpha,cmsHPROFILE dest){
    Buffer marker;
    if(alpha){
        require(b.size()>=33,"bad PNG output");put32(marker,1);
        marker.insert(marker.end(),{'s','R','G','B',1});put32(marker,crc(Bytes(marker).subspan(4)));
        b.insert(b.begin()+33,marker.begin(),marker.end());
    }else{
        cmsUInt32Number size=0;require(cmsSaveProfileToMem(dest,nullptr,&size)&&size<=65519,"output ICC size");
        Buffer icc(size);require(cmsSaveProfileToMem(dest,icc.data(),&size)&&size==icc.size(),"output ICC serialization");
        unsigned len=16+size;
        marker={255,226,std::uint8_t(len>>8),std::uint8_t(len)};
        const char name[]="ICC_PROFILE";marker.insert(marker.end(),name,name+sizeof(name));
        marker.push_back(1);marker.push_back(1);marker.insert(marker.end(),icc.begin(),icc.end());
        require(b.size()>=2,"bad JPEG output");
        size_t at=2;
        // Keep JFIF APP0 immediately after SOI when the encoder supplies it.
        if(b.size()>=6&&b[2]==255&&b[3]==224){
            size_t segment=(size_t(b[4])<<8)|b[5];
            require(segment>=2&&segment<=b.size()-4,"bad JPEG APP0");
            at=4+segment;
        }
        b.insert(b.begin()+at,marker.begin(),marker.end());
    }
    require(b.size()<=max_encoded,"encoded output limit");
}
std::pair<int,int> fit(int w,int h,int mw,int mh){
    if(w<=mw&&h<=mh)return {w,h};
    if(std::int64_t(mw)*h<=std::int64_t(mh)*w)return {mw,std::max(1,int((std::int64_t(h)*mw+w/2)/w))};
    return {std::max(1,int((std::int64_t(w)*mh+h/2)/h)),mh};
}
}
Encoded optimize(Bytes b,Options opt){
    require(!b.empty()&&b.size()<=max_encoded,"encoded input limit");
    require(opt.max_width>=1&&opt.max_width<=4096&&opt.max_height>=1&&opt.max_height<=4096&&
            opt.jpeg_quality>=1&&opt.jpeg_quality<=100&&opt.max_bytes<=max_encoded,"invalid options");
    const std::array<std::uint8_t,8> png={137,80,78,71,13,10,26,10};
    Meta meta;
    if(b.size()>=8&&std::equal(png.begin(),png.end(),b.begin()))meta=validate_png(b);
    else if(b.size()>=2&&b[0]==255&&b[1]==216)meta=validate_jpeg(b);
    else throw std::runtime_error("only still PNG/JPEG qualified");
    int w=0,h=0,n=0;
    require(stbi_info_from_memory(b.data(),int(b.size()),&w,&h,&n)!=0,"image header decode failed");
    require(w>0&&h>0&&w<=8192&&h<=8192&&std::uint64_t(w)*h<=16000000,"decoded pixel limit");
    int aw=0,ah=0,an=0;
    std::unique_ptr<stbi_uc,decltype(&stbi_image_free)> in(
        stbi_load_from_memory(b.data(),int(b.size()),&aw,&ah,&an,4),stbi_image_free);
    require(in&&aw==w&&ah==h,"image decode failed");
    bool color_error=false;
    Context ctx(cmsCreateContext(nullptr,&color_error),cmsDeleteContext);require(bool(ctx),"LCMS context failed");
    cmsSetLogErrorHandlerTHR(ctx.get(),[](cmsContext c,cmsUInt32Number,const char*){
        *static_cast<bool*>(cmsGetContextUserData(c))=true;
    });
    Profile dest(cmsCreate_sRGBProfileTHR(ctx.get()),cmsCloseProfile);require(bool(dest),"LCMS sRGB profile failed");
    convert_to_srgb(in.get(),w,h,meta,ctx.get(),dest.get());
    require(!color_error,"LCMS reported a color-management error");
    auto rotated=orient(in.get(),w,h,meta.orientation);
    auto* source=rotated.empty()?in.get():rotated.data();
    if(!rotated.empty())in.reset();
    bool alpha=false;
    for(size_t i=3;i<size_t(w)*h*4;i+=4)if(source[i]!=255){alpha=true;break;}
    auto [dw,dh]=fit(w,h,opt.max_width,opt.max_height);
    // Preserve requested JPEG quality. An explicit byte cap permits additional
    // dimension reduction only; every attempt uses original converted pixels.
    for(int attempt=0;attempt<24;++attempt){
        Buffer resized;auto* pixels=source;
        if(dw!=w||dh!=h){
            resized.resize(size_t(dw)*dh*4);
            require(stbir_resize_uint8_srgb(pixels,w,h,0,resized.data(),dw,dh,0,STBIR_RGBA)!=nullptr,"resize failed");
            pixels=resized.data();
        }
        Output out;int ok=0;
        if(alpha)ok=stbi_write_png_to_func(append,&out,dw,dh,4,pixels,dw*4);
        else{
            Buffer rgb(size_t(dw)*dh*3);for(size_t i=0;i<size_t(dw)*dh;++i)std::memcpy(rgb.data()+i*3,pixels+i*4,3);
            ok=stbi_write_jpg_to_func(append,&out,dw,dh,3,rgb.data(),opt.jpeg_quality);
        }
        require(ok&&(!out.failed||(out.exceeded&&opt.max_bytes))&&(out.exceeded||!out.bytes.empty()),"image encode failed");
        if(!out.exceeded){
            // Reserve enough internal output headroom for the small sRGB marker.
            if(out.bytes.size()>max_encoded-4096 && opt.max_bytes)out.exceeded=true;
            else add_srgb(out.bytes,alpha,dest.get());
        }
        require(!color_error,"LCMS output profile error");
        if(!out.exceeded&&(!opt.max_bytes||out.bytes.size()<=opt.max_bytes)){
            int ow=0,oh=0,on=0;
            require(stbi_info_from_memory(out.bytes.data(),int(out.bytes.size()),&ow,&oh,&on)&&ow==dw&&oh==dh&&on==(alpha?4:3),"encoded output header mismatch");
            return {std::move(out.bytes),dw,dh,alpha?4:3};
        }
        if(dw==1&&dh==1)break;
        double ratio=out.exceeded?0.5:std::clamp(std::sqrt(double(opt.max_bytes)/out.bytes.size())*0.95,0.4,0.85);
        int longest=std::max(dw,dh);
        int next=std::max(1,std::min(longest-1,int(longest*ratio)));
        std::tie(dw,dh)=fit(w,h,next,next);
    }
    throw std::runtime_error("requested byte limit cannot be met");
}
}
