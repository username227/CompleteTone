// Checkpoint 0.11.3: targeted native operations, never a production editor.
#include <taglib/flacfile.h>
#include <taglib/flacpicture.h>
#include <taglib/attachedpictureframe.h>
#include <taglib/xiphcomment.h>
#include <taglib/mpegfile.h>
#include <taglib/id3v2tag.h>
#include <taglib/id3v2header.h>
#include <taglib/textidentificationframe.h>
#include <taglib/tstringlist.h>
#include <taglib/tfilestream.h>
#include <limits>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace fs = std::filesystem;
using TagLib::String;
using TagLib::StringList;

static void disposable(const fs::path& root, const fs::path& path) {
    if (fs::is_symlink(root) || fs::is_symlink(path) || !fs::is_regular_file(path)
        || fs::hard_link_count(path) != 1 ||
        fs::canonical(path).parent_path() != fs::canonical(root))
        throw std::runtime_error("not a disposable direct child");
    std::ifstream marker(root / ".ct-taglib-disposable");
    std::string token;
    if (!std::getline(marker, token) || token != "CompleteTone generated copies only")
        throw std::runtime_error("missing disposable marker");
}

static void flac_edit(TagLib::FLAC::File& f, const String& key, const StringList& values) {
    if (!f.isValid() || f.readOnly() || !f.hasXiphComment())
        throw std::runtime_error("invalid/read-only FLAC or missing Xiph comments");
    auto* tag = f.xiphComment();
    tag->removeFields(key);
    for (const auto& val : values)
        tag->addField(key, val, false);
    if (!f.save()) throw std::runtime_error("FLAC save failed");
}

static void mp3_edit(TagLib::MPEG::File& f, const String& key, const StringList& values) {
    if (!f.isValid() || f.readOnly() || !f.hasID3v2Tag() || f.hasID3v1Tag() ||
        f.hasAPETag()) throw std::runtime_error("only standalone ID3v2 supported by probe");
    auto* tag = f.ID3v2Tag();
    const auto version = tag->header()->majorVersion();
    if (version != 3 && version != 4) throw std::runtime_error("unsupported ID3 version");
    if (version == 3 && values.size() > 1)
        throw std::runtime_error("v2.3 native multi-value write not qualified; choose explicit separator");
    if (key == "TITLE") {
        if (values.size() > 1) throw std::runtime_error("title is single-valued");
        tag->setTitle(values.isEmpty() ? String() : values.front());
    } else {
        // Work only on the explicitly addressed custom TXXX description.
        std::vector<TagLib::ID3v2::Frame*> matching;
        for (auto* frame : tag->frameList("TXXX")) {
            auto* custom = dynamic_cast<TagLib::ID3v2::UserTextIdentificationFrame*>(frame);
            if (custom && custom->description() == key) matching.push_back(frame);
        }
        for (auto* frame : matching) tag->removeFrame(frame);
        if (!values.isEmpty()) {
            auto* frame = new TagLib::ID3v2::UserTextIdentificationFrame(
                key, values, version == 3 ? String::UTF16 : String::UTF8);
            tag->addFrame(frame);
        }
    }
    if (!f.save(TagLib::MPEG::File::ID3v2, TagLib::File::StripNone,
                version == 3 ? TagLib::ID3v2::v3 : TagLib::ID3v2::v4,
                TagLib::File::DoNotDuplicate))
        throw std::runtime_error("MP3 save failed");
}

// Read the original with TagLib and collect its one rendered insertion,
// without making a write. Refuse any more complicated serialization pattern
// (including a second insert, remove, truncate or read after virtual mutation).
class PlanStream final : public TagLib::FileStream {
public:
    explicit PlanStream(const char* path) : FileStream(path) {}
    bool planned = false;
    TagLib::offset_t start = 0;
    size_t replace = 0;
    TagLib::ByteVector data;
    void insert(const TagLib::ByteVector& bytes, TagLib::offset_t pos, size_t old) override {
        if (planned || pos < 0 || pos > FileStream::length() ||
            old > static_cast<size_t>(FileStream::length() - pos))
            throw std::runtime_error("unsupported insertion plan");
        start = pos;
        replace = old;
        data = bytes;
        planned = true;
    }
    void writeBlock(const TagLib::ByteVector&) override { unexpected(); }
    void removeBlock(TagLib::offset_t, size_t) override { unexpected(); }
    void truncate(TagLib::offset_t) override { unexpected(); }
    TagLib::ByteVector readBlock(size_t length) override {
        if (planned) unexpected();
        return FileStream::readBlock(length);
    }
    void seek(TagLib::offset_t pos, Position p = Beginning) override {
        if (planned) unexpected();
        FileStream::seek(pos, p);
    }
    TagLib::offset_t tell() const override {
        if (planned) unexpected();
        return FileStream::tell();
    }
    TagLib::offset_t length() override {
        if (planned) unexpected();
        return FileStream::length();
    }
    void emit() const {
        if (!planned) throw std::runtime_error("no insertion planned");
        std::cout << start << ' ' << replace << ' ' << data.size() << '\n';
        std::cout.write(data.data(), data.size());
        if (!std::cout) throw std::runtime_error("could not emit insertion plan");
    }
private:
    [[noreturn]] static void unexpected() { throw std::runtime_error("unsupported multi-operation plan"); }
};

// Explicit optimization only: edit the padding of TagLib's *rendered*
// insertion, not the original file or any frame/block payload. The independent
// preview oracle still validates all unrelated metadata before any write.
// Only the simple layouts rendered by the fixture probe are qualified.
static void reclaim_picture_padding(PlanStream& stream, bool flac) {
    auto& b=stream.data;
    if(b.size()>32*1024*1024)throw std::runtime_error("compaction fixture metadata size limit");
    auto byte=[&](size_t i)->unsigned {
        if(i>=b.size())throw std::runtime_error("truncated rendered metadata");
        return static_cast<unsigned char>(b[static_cast<int>(i)]);
    };
    auto zero=[&](size_t first){
        for(size_t i=first;i<b.size();++i)if(byte(i)!=0)
            throw std::runtime_error("nonzero rendered padding");
    };
    if(!stream.planned)throw std::runtime_error("missing picture insertion");
    if(flac){
        if(stream.start!=4)throw std::runtime_error("unsupported FLAC layout");
        size_t p=0;
        while(p<b.size()){
            if(b.size()-p<4)throw std::runtime_error("short FLAC block");
            unsigned flag=byte(p),type=flag&127;
            size_t n=(byte(p+1)<<16)|(byte(p+2)<<8)|byte(p+3);
            if(n>b.size()-p-4)throw std::runtime_error("invalid FLAC block size");
            if(type==1){
                if(!(flag&128)||p+4+n!=b.size())
                    throw std::runtime_error("unsupported FLAC padding layout");
                zero(p+4);
                constexpr unsigned reserve=4096;
                b.resize(static_cast<unsigned>(p+4+reserve),0);
                b[static_cast<int>(p+1)]=0;
                b[static_cast<int>(p+2)]=char(reserve>>8);
                b[static_cast<int>(p+3)]=char(reserve&255);
                return;
            }
            if(flag&128)throw std::runtime_error("missing terminal FLAC padding");
            p+=4+n;
        }
        throw std::runtime_error("missing FLAC padding");
    }
    if(stream.start!=0||b.size()<10||byte(0)!='I'||byte(1)!='D'||byte(2)!='3'||
       (byte(3)!=3&&byte(3)!=4)||byte(5)!=0)throw std::runtime_error("unsupported ID3 padding layout");
    auto syncsafe=[&](size_t p){
        size_t n=0;
        for(size_t j=0;j<4;++j){
            if(byte(p+j)&128)throw std::runtime_error("invalid syncsafe size");
            n=(n<<7)|byte(p+j);
        }
        return n;
    };
    if(syncsafe(6)!=b.size()-10)throw std::runtime_error("ID3 length mismatch");
    size_t p=10;
    while(p<b.size()&&byte(p)!=0){
        if(b.size()-p<10)throw std::runtime_error("truncated ID3 frame");
        for(size_t j=0;j<4;++j){
            unsigned c=byte(p+j);
            if(!((c>='A'&&c<='Z')||(c>='0'&&c<='9')))
                throw std::runtime_error("invalid ID3 frame ID");
        }
        size_t n=byte(3)==4?syncsafe(p+4):
            (std::uint32_t(byte(p+4))<<24)|(byte(p+5)<<16)|(byte(p+6)<<8)|byte(p+7);
        if(n>b.size()-p-10)throw std::runtime_error("invalid ID3 frame size");
        p+=10+n;
    }
    zero(p);
    constexpr size_t reserve=1024;
    size_t n=p+reserve-10;
    if(n>0x0fffffff)throw std::runtime_error("ID3 size limit");
    b.resize(static_cast<unsigned>(p+reserve),0);
    for(int j=9;j>=6;--j){b[j]=char(n&127);n>>=7;}
}

// Fixture-only picture replacement plan. No file writes or optimizer dependency.
// The caller independently validates the exact selected picture and metadata.
static void plan_picture(int argc, char** argv) {
    if (argc != 11 && argc != 12) throw std::runtime_error("invalid picture plan arguments");
    bool compact=argc==12;
    if(compact && std::string(argv[11])!="--reclaim")throw std::runtime_error("invalid picture option");
    disposable(argv[2], argv[3]);
    const String desc(argv[4], String::UTF8);
    const int type = std::stoi(argv[5]);
    const String mime(argv[6], String::UTF8);
    const int width = std::stoi(argv[7]), height = std::stoi(argv[8]), depth = std::stoi(argv[9]);
    if (desc.isEmpty() || type < 0 || type > 20 || width < 1 || width > 4096 ||
        height < 1 || height > 4096 || (depth != 24 && depth != 32) ||
        (mime != "image/jpeg" && mime != "image/png"))
        throw std::runtime_error("invalid picture parameters");
    disposable(argv[2], argv[10]);
    std::ifstream input(argv[10], std::ios::binary | std::ios::ate);
    const auto size = input.tellg();
    if (!input || size <= 0 || size > 16*1024*1024-4096)
        throw std::runtime_error("picture size limit");
    TagLib::ByteVector bytes(static_cast<unsigned int>(size));
    input.seekg(0);
    if (!input.read(bytes.data(), size)) throw std::runtime_error("picture read failure");
    PlanStream stream(argv[3]);
    const auto ext=fs::path(argv[3]).extension();
    if (ext == ".flac") {
        TagLib::FLAC::File f(&stream, false);
        if (!f.isValid() || f.readOnly() || !f.hasXiphComment() || f.hasID3v1Tag() || f.hasID3v2Tag())
            throw std::runtime_error("unsupported FLAC for picture plan");
        TagLib::FLAC::Picture* selected=nullptr;
        for (auto* p:f.pictureList()) {
            if (p->description()==desc && int(p->type())==type) {
                if (selected) throw std::runtime_error("ambiguous picture selection");
                selected=p;
            }
        }
        if (!selected) throw std::runtime_error("picture not found");
        if(compact&&bytes.size()>=selected->data().size())throw std::runtime_error("reclaim requires a smaller selected picture");
        selected->setMimeType(mime); selected->setData(bytes);
        selected->setWidth(width); selected->setHeight(height);
        selected->setColorDepth(depth); selected->setNumColors(0);
        if (!f.save()) throw std::runtime_error("FLAC save failed");
    } else if (ext == ".mp3") {
        TagLib::MPEG::File f(&stream, false);
        if (!f.isValid() || f.readOnly() || !f.hasID3v2Tag() || f.hasID3v1Tag() || f.hasAPETag())
            throw std::runtime_error("unsupported MP3 for picture plan");
        auto* tag=f.ID3v2Tag();
        const auto version=tag->header()->majorVersion();
        if (version!=3 && version!=4) throw std::runtime_error("unsupported ID3 version");
        TagLib::ID3v2::AttachedPictureFrame* selected=nullptr;
        for (auto* frame:tag->frameList("APIC")) {
            auto* p=dynamic_cast<TagLib::ID3v2::AttachedPictureFrame*>(frame);
            if (p && p->description()==desc && int(p->type())==type) {
                if (selected) throw std::runtime_error("ambiguous picture selection");
                selected=p;
            }
        }
        if (!selected) throw std::runtime_error("picture not found");
        if(compact&&bytes.size()>=selected->picture().size())throw std::runtime_error("reclaim requires a smaller selected picture");
        selected->setMimeType(mime); selected->setPicture(bytes);
        if (!f.save(TagLib::MPEG::File::ID3v2, TagLib::File::StripNone,
                    version==3?TagLib::ID3v2::v3:TagLib::ID3v2::v4, TagLib::File::DoNotDuplicate))
            throw std::runtime_error("MP3 save failed");
    } else throw std::runtime_error("unsupported picture plan format");
    if(compact){
        reclaim_picture_padding(stream,ext==".flac");
        if(stream.data.size()>stream.replace)
            throw std::runtime_error("cannot reclaim space while retaining minimum buffer");
    }
    stream.emit();
}

static void apply(const char* path) {
    // For fault injection only: use TagLib's original physical insert with
    // the exact serialization plan supplied by the parent process.
    TagLib::offset_t pos;
    size_t old, size;
    if (!(std::cin >> pos >> old >> size) || std::cin.get() != '\n' ||
        size > std::numeric_limits<unsigned int>::max())
        throw std::runtime_error("invalid plan");
    TagLib::ByteVector data(static_cast<unsigned int>(size));
    if (!std::cin.read(data.data(), size) || std::cin.peek() != EOF)
        throw std::runtime_error("invalid plan payload");
    TagLib::FileStream stream(path);
    if (!stream.isOpen() || stream.readOnly() || pos < 0 || pos > stream.length() ||
        old > static_cast<size_t>(stream.length() - pos))
        throw std::runtime_error("invalid insertion range");
    stream.insert(data, pos, old);
}

int main(int argc, char** argv) {
    try {
        if (argc > 1 && std::string(argv[1]) == "--plan-picture") {
            plan_picture(argc, argv); return 0;
        }
        if (argc == 4 && std::string(argv[1]) == "--apply") {
            disposable(argv[2], argv[3]);
            apply(argv[3]);
            return 0;
        }
        bool planning = argc > 1 && std::string(argv[1]) == "--plan";
        if (planning) { --argc; ++argv; }
        if (argc < 5) throw std::runtime_error("usage: native_probe [--plan] ROOT FILE set|remove KEY [VALUE...]");
        disposable(argv[1], argv[2]);
        const std::string op = argv[3];
        const std::string raw_key = argv[4];
        if (raw_key.empty() || raw_key.find('=') != std::string::npos ||
            raw_key.find_first_not_of("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_") != std::string::npos)
            throw std::runtime_error("probe supports uppercase ASCII field keys");
        if (op != "remove" && op != "set") throw std::runtime_error("unknown operation");
        if ((op == "remove" && argc != 5) || (op == "set" && argc < 6))
            throw std::runtime_error("invalid value count");
        StringList values;
        for (int i = 5; i < argc; ++i) {
            if (std::string(argv[i]).empty()) {
                if (argc != 6) throw std::runtime_error("mixed empty explicit values not qualified");
                // Explicit SET empty has REMOVE semantics.
            } else values.append(String(argv[i], String::UTF8));
        }
        if ((raw_key == "PLAYBACK_GROUP" || raw_key == "PLAYBACK_GROUP_ORDER") && values.size() > 1)
            throw std::runtime_error("playback group fields are single-valued");
        const String key(raw_key, String::UTF8);
        const auto ext = fs::path(argv[2]).extension();
        if (planning) {
            PlanStream stream(argv[2]);
            if (ext == ".flac") {
                TagLib::FLAC::File file(&stream, false);
                if (file.hasID3v1Tag() || file.hasID3v2Tag())
                    throw std::runtime_error("mixed FLAC legacy metadata not qualified");
                flac_edit(file, key, values);
            } else if (ext == ".mp3") {
                TagLib::MPEG::File file(&stream, false);
                mp3_edit(file, key, values);
            } else throw std::runtime_error("unsupported format");
            stream.emit();
        } else if (ext == ".flac") {
            TagLib::FLAC::File file(argv[2], false);
            flac_edit(file, key, values);
        } else if (ext == ".mp3") {
            TagLib::MPEG::File file(argv[2], false);
            mp3_edit(file, key, values);
        } else throw std::runtime_error("native edit probe supports FLAC and MP3 only");
        return 0;
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
