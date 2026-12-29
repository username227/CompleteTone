// Checkpoint 0.11.3: targeted native operations, never a production editor.
#include <taglib/flacfile.h>
#include <taglib/xiphcomment.h>
#include <taglib/mpegfile.h>
#include <taglib/id3v2tag.h>
#include <taglib/id3v2header.h>
#include <taglib/textidentificationframe.h>
#include <taglib/tstringlist.h>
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

static void flac_edit(const char* path, const String& key, const StringList& values) {
    TagLib::FLAC::File f(path, false);
    if (!f.isValid() || f.readOnly() || !f.hasXiphComment())
        throw std::runtime_error("invalid/read-only FLAC or missing Xiph comments");
    auto* tag = f.xiphComment();
    tag->removeFields(key);
    for (const auto& val : values)
        tag->addField(key, val, false);
    if (!f.save()) throw std::runtime_error("FLAC save failed");
}

static void mp3_edit(const char* path, const String& key, const StringList& values) {
    TagLib::MPEG::File f(path, false);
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

int main(int argc, char** argv) {
    try {
        if (argc < 5) throw std::runtime_error("usage: native_probe ROOT FILE set|remove KEY [VALUE...]");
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
        if (ext == ".flac") flac_edit(argv[2], key, values);
        else if (ext == ".mp3") mp3_edit(argv[2], key, values);
        else throw std::runtime_error("native edit probe supports FLAC and MP3 only");
        return 0;
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
