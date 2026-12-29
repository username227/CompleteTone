#include "optimize.hpp"
#include <algorithm>
#include <array>
#include <cstring>
#include <memory>
#include <stdexcept>
#include <string_view>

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
void require(bool ok, const char* why) { if (!ok) throw std::runtime_error(why); }
std::uint32_t be32(Bytes b, size_t p) {
    return (std::uint32_t(b[p]) << 24) | (std::uint32_t(b[p+1]) << 16)
         | (std::uint32_t(b[p+2]) << 8) | b[p+3];
}
std::uint32_t crc(Bytes b) {
    static constexpr auto table = [] {
        std::array<std::uint32_t,256> t{};
        for (unsigned i=0;i<t.size();++i) {
            std::uint32_t v=i;
            for (int j=0;j<8;++j) v=(v>>1)^((v&1)?0xedb88320u:0);
            t[i]=v;
        }
        return t;
    }();
    std::uint32_t v=0xffffffffu;
    for (auto x:b) v=(v>>8)^table[(v^x)&255];
    return v^0xffffffffu;
}
void validate_png(Bytes b) {
    size_t p=8; bool first=true, idat=false, ended=false;
    while (p<b.size()) {
        require(b.size()-p>=12,"truncated PNG chunk");
        size_t len=be32(b,p);
        require(len<=b.size()-p-12,"invalid PNG chunk length");
        std::string_view type(reinterpret_cast<const char*>(b.data()+p+4),4);
        require(crc(b.subspan(p+4,len+4))==be32(b,p+8+len),"PNG CRC mismatch");
        require((b[p+4]&32) || type=="IHDR" || type=="PLTE" ||
                type=="IDAT" || type=="IEND","unknown critical PNG chunk");
        if (first) {
            require(type=="IHDR" && len==13,"missing PNG IHDR");
            require(b[p+16]<=8,"high bit depth PNG not qualified");
            first=false;
        } else require(type!="IHDR","duplicate PNG header");
        require(type!="iCCP" && type!="gAMA" && type!="cHRM" && type!="sRGB" &&
                type!="cICP" && type!="mDCV" && type!="cLLI" && type!="eXIf",
                "PNG color/orientation metadata not qualified");
        require(type!="acTL" && type!="fcTL" && type!="fdAT","animated PNG not qualified");
        if (type=="IDAT") idat=true;
        if (type=="IEND") {
            require(len==0 && idat && p+12==b.size(),"invalid PNG end");
            ended=true; break;
        }
        p+=len+12;
    }
    require(ended,"missing PNG end");
}
// Marker scan including entropy-coded segments, checking bounds and EOI.
// Conservative: refuse EXIF/XMP, ICC/MPF and Adobe color metadata.
void validate_jpeg(Bytes b) {
    size_t p=2; bool scan=false, sof=false, sos=false;
    while(p<b.size()) {
        if (scan && b[p]!=0xff) { ++p; continue; }
        require(b[p++]==0xff,"invalid JPEG marker");
        while(p<b.size() && b[p]==0xff) ++p;
        require(p<b.size(),"truncated JPEG marker");
        unsigned m=b[p++];
        if(scan && (m==0 || (m>=0xd0 && m<=0xd7))) continue;
        scan=false;
        if(m==0xd9) {
            require(sof && sos && p==b.size(),"invalid JPEG ending");
            return;
        }
        require(m!=0 && m!=0xd8 && m!=1 && !(m>=0xd0 && m<=0xd7),
                "unsupported standalone JPEG marker");
        require(b.size()-p>=2,"truncated JPEG segment");
        size_t len=(size_t(b[p])<<8)|b[p+1];
        require(len>=2 && len<=b.size()-p,"invalid JPEG segment length");
        require(m!=0xe1 && m!=0xe2 && m!=0xee,"JPEG profile/orientation metadata not qualified");
        if(m>=0xc0 && m<=0xcf && m!=0xc4 && m!=0xc8 && m!=0xcc) {
            require((m==0xc0 || m==0xc2) && !sof && len>=8,"unsupported JPEG frame");
            require(b[p+2]==8 && (b[p+7]==1 || b[p+7]==3),"unsupported JPEG depth/colorspace");
            sof=true;
        }
        if(m==0xda) { require(sof,"JPEG scan before frame"); sos=true; scan=true; }
        p+=len;
    }
    throw std::runtime_error("missing JPEG end");
}
struct Output {
    std::vector<std::uint8_t> bytes;
    bool failed=false;
};
void append(void* ctx, void* data, int size) noexcept {
    auto& o=*static_cast<Output*>(ctx);
    if(o.failed || size<0 || size_t(size)>max_encoded-o.bytes.size()) {o.failed=true;return;}
    try {
        auto b=static_cast<const std::uint8_t*>(data);
        o.bytes.insert(o.bytes.end(),b,b+size);
    } catch(...) { o.failed=true; }
}
}
Encoded optimize(Bytes b, Options opt) {
    require(!b.empty() && b.size()<=max_encoded,"encoded input limit");
    require(opt.max_width>=1 && opt.max_width<=4096 && opt.max_height>=1 &&
            opt.max_height<=4096 && opt.jpeg_quality>=1 && opt.jpeg_quality<=100,"invalid options");
    const std::array<std::uint8_t,8> png={137,80,78,71,13,10,26,10};
    if(b.size()>=8 && std::equal(png.begin(),png.end(),b.begin())) validate_png(b);
    else if(b.size()>=2 && b[0]==255 && b[1]==216) validate_jpeg(b);
    else throw std::runtime_error("only still PNG/JPEG qualified");
    int w=0,h=0,n=0;
    require(stbi_info_from_memory(b.data(),int(b.size()),&w,&h,&n)!=0,"image header decode failed");
    require(w>0 && h>0 && w<=8192 && h<=8192 && std::uint64_t(w)*h<=16000000,"decoded pixel limit");
    int dw=w,dh=h;
    if(w>opt.max_width || h>opt.max_height) {
        if(std::int64_t(opt.max_width)*h<=std::int64_t(opt.max_height)*w) {
            dw=opt.max_width; dh=std::max(1,int((std::int64_t(h)*dw+w/2)/w));
        } else {
            dh=opt.max_height; dw=std::max(1,int((std::int64_t(w)*dh+h/2)/h));
        }
    }
    int actual_w=0,actual_h=0,actual_n=0;
    std::unique_ptr<stbi_uc,decltype(&stbi_image_free)> in(
        stbi_load_from_memory(b.data(),int(b.size()),&actual_w,&actual_h,&actual_n,4),stbi_image_free);
    require(in && actual_w==w && actual_h==h,"image decode failed");
    bool alpha=false;
    for(size_t i=3;i<size_t(w)*h*4;i+=4) if(in.get()[i]!=255) {alpha=true;break;}
    // Decode RGBA; resize in sRGB with alpha-weighted filtering.
    std::vector<std::uint8_t> resized;
    auto* pixels=in.get();
    if(dw!=w || dh!=h) {
        resized.resize(size_t(dw)*dh*4);
        require(stbir_resize_uint8_srgb(pixels,w,h,0,resized.data(),dw,dh,0,STBIR_RGBA)!=nullptr,
                "resize failed");
        pixels=resized.data();
    }
    Output out;
    int ok=0;
    if(alpha) ok=stbi_write_png_to_func(append,&out,dw,dh,4,pixels,dw*4);
    else {
        std::vector<std::uint8_t> rgb(size_t(dw)*dh*3);
        for(size_t i=0;i<size_t(dw)*dh;++i) std::memcpy(rgb.data()+i*3,pixels+i*4,3);
        ok=stbi_write_jpg_to_func(append,&out,dw,dh,3,rgb.data(),opt.jpeg_quality);
    }
    require(ok && !out.failed && !out.bytes.empty(),"image encode failed");
    int ow=0,oh=0,on=0;
    require(stbi_info_from_memory(out.bytes.data(),int(out.bytes.size()),&ow,&oh,&on)
                && ow==dw && oh==dh && on==(alpha?4:3),"encoded output header mismatch");
    return {std::move(out.bytes),dw,dh,alpha?4:3};
}
}
