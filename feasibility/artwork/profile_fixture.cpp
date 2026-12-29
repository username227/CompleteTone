// Generated test profiles only; not part of the private optimizer API.
#include <lcms2.h>
#include <cstdio>
#include <string_view>
#include <vector>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif
int main(int argc,char** argv){
    if(argc!=2)return 1;
    auto mode=std::string_view(argv[1]);
    cmsCIExyY white{0.3127,0.3290,1};
    cmsCIExyYTRIPLE prim{{0.6400,0.3300,1},{0.2100,0.7100,1},{0.1500,0.0600,1}};
    auto* c=cmsBuildGamma(nullptr,mode=="gray"?1.8:2.2);
    if(!c)return 1;
    cmsToneCurve* curves[3]={c,c,c};
    cmsHPROFILE p=mode=="gray"?cmsCreateGrayProfile(&white,c):
        mode=="wide"?cmsCreateRGBProfile(&white,&prim,curves):nullptr;
    cmsFreeToneCurve(c);if(!p)return 1;
    cmsUInt32Number n=0;
    if(!cmsSaveProfileToMem(p,nullptr,&n)||!n){cmsCloseProfile(p);return 1;}
    std::vector<unsigned char> b(n);
    bool ok=cmsSaveProfileToMem(p,b.data(),&n)!=0;
    cmsCloseProfile(p);
#ifdef _WIN32
    if(_setmode(_fileno(stdout),_O_BINARY)==-1)return 1;
#endif
    return ok&&std::fwrite(b.data(),1,n,stdout)==n?0:1;
}
