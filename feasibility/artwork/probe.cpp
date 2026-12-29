#include "optimize.hpp"
#include <charconv>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string_view>
#ifdef _WIN32
#include <io.h>
#include <fcntl.h>
#endif
int integer(std::string_view s) {
    int n=0;
    const auto r=std::from_chars(s.data(),s.data()+s.size(),n);
    if(r.ec!=std::errc{} || r.ptr!=s.data()+s.size()) throw std::runtime_error("invalid number");
    return n;
}
int main(int argc,char** argv) {
    try {
        if(argc!=5 && argc!=6) throw std::runtime_error("usage: ct_artwork_probe INPUT MAX_WIDTH MAX_HEIGHT QUALITY [MAX_BYTES]; result on stdout");
        std::ifstream in(argv[1],std::ios::binary|std::ios::ate);
        auto size=in.tellg();
        if(!in || size<=0 || size>static_cast<std::streamoff>(ct::artwork::max_encoded)) throw std::runtime_error("input size limit");
        std::vector<std::uint8_t> bytes(static_cast<size_t>(size));
        in.seekg(0);
        if(!in.read(reinterpret_cast<char*>(bytes.data()),size)) throw std::runtime_error("input read failure");
        int limit=argc==6?integer(argv[5]):0;
        if(limit<0) throw std::runtime_error("invalid byte limit");
        auto out=ct::artwork::optimize(bytes,{integer(argv[2]),integer(argv[3]),integer(argv[4]),static_cast<size_t>(limit)});
#ifdef _WIN32
        if(_setmode(_fileno(stdout),_O_BINARY)==-1) throw std::runtime_error("binary stdout failed");
#endif
        std::cout.write(reinterpret_cast<const char*>(out.bytes.data()),out.bytes.size());
        if(!std::cout) throw std::runtime_error("output write failure");
        return 0;
    } catch(const std::exception& e) {std::cerr<<e.what()<<'\n';return 1;}
}
