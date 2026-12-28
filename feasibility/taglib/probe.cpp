#include "ctfeas/measurement.hpp"
#include <taglib/fileref.h>
#include <taglib/tfile.h>
#include <taglib/tpropertymap.h>
#include <taglib/tvariant.h>
#include <taglib/tag.h>
#include <taglib/audioproperties.h>
#include <taglib/taglib.h>
#include <taglib/mpegfile.h>
#include <taglib/id3v2tag.h>
#include <taglib/id3v2header.h>

#include <algorithm>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <locale>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

namespace fs = std::filesystem;
using TagLib::String;
using TagLib::StringList;

void quoted(std::ostream& out, std::string_view s) {
    out << '"';
    for (unsigned char c : s) {
        if (c == '"' || c == '\\') out << '\\' << static_cast<char>(c);
        else if (c < 32) {
            const char* hex = "0123456789abcdef";
            out << "\\u00" << hex[c >> 4] << hex[c & 15];
        } else out << static_cast<char>(c);
    }
    out << '"';
}

void string_list(std::ostream& out, const StringList& list) {
    out << '[';
    bool first = true;
    for (const auto& value : list) {
        if (!first) out << ',';
        first = false;
        quoted(out, value.to8Bit(true));
    }
    out << ']';
}

std::uint64_t picture_hash(const TagLib::ByteVector& bytes) {
    std::uint64_t hash = 14695981039346656037ULL;
    for (const auto c : bytes) {
        hash ^= static_cast<unsigned char>(c);
        hash *= 1099511628211ULL;
    }
    return hash;
}

void inspect(TagLib::FileRef& ref) {
    const auto props = ref.properties();
    std::cout << "{\"fields\":{";
    bool first = true;
    for (const auto& item : props) {
        if (!first) std::cout << ',';
        first = false;
        quoted(std::cout, item.first.to8Bit(true));
        std::cout << ':';
        string_list(std::cout, item.second);
    }
    std::cout << "},\"unsupported\":";
    string_list(std::cout, props.unsupportedData());
    const auto* audio = ref.audioProperties();
    if (audio) {
        std::cout << ",\"technical\":{\"sample_rate_hz\":" << audio->sampleRate()
                  << ",\"channels\":" << audio->channels()
                  << ",\"duration_ms\":" << audio->lengthInMilliseconds()
                  << ",\"bitrate_kbps\":" << audio->bitrate() << '}';
    } else std::cout << ",\"technical\":null";
    std::cout << ",\"pictures\":[";
    first = true;
    for (const auto& picture : ref.complexProperties("PICTURE")) {
        if (!first) std::cout << ',';
        first = false;
        auto bytes = picture.value("data").toByteVector();
        std::cout << "{\"size\":" << bytes.size() << ",\"fnv1a64\":";
        quoted(std::cout, std::to_string(picture_hash(bytes)));
        for (const char* key : {"description", "pictureType", "mimeType"}) {
            std::cout << ',';
            quoted(std::cout, key);
            std::cout << ':';
            quoted(std::cout, picture.value(key).toString().to8Bit(true));
        }
        std::cout << '}';
    }
    std::cout << "]}\n";
}

bool is_write(std::string_view mode) {
    return mode == "write-one" || mode == "write-batch" || mode == "write-remove";
}

void check_disposable(const fs::path& root, const fs::path& path) {
    // The evaluator writes only freshly copied regular files in a marked
    // directory. Reject symlinks/hardlinks and files outside that directory.
    if (fs::is_symlink(root) || fs::is_symlink(path) || !fs::is_regular_file(path)
        || fs::hard_link_count(path) != 1
        || fs::canonical(path).parent_path() != fs::canonical(root))
        throw std::runtime_error("not a disposable direct child");
    std::ifstream marker(root / ".ct-taglib-disposable");
    std::string token;
    if (!std::getline(marker, token) || token != "CompleteTone generated copies only")
        throw std::runtime_error("missing disposable marker");
}

std::uint64_t operate(TagLib::FileRef& ref, std::string_view mode) {
    if (mode == "read-basic") {
        const auto* tag = ref.tag();
        return tag->title().size() + tag->artist().size() + tag->album().size();
    }
    if (mode == "read-full") {
        std::uint64_t count = 0;
        const auto props = ref.properties();
        for (const auto& item : props)
            for (const auto& v : item.second) count += v.size();
        return count;
    }
    if (mode == "read-technical") {
        const auto* a = ref.audioProperties();
        if (!a || a->sampleRate() <= 0 || a->channels() <= 0)
            throw std::runtime_error("missing technical properties");
        return static_cast<std::uint64_t>(a->lengthInMilliseconds());
    }
    if (mode == "read-artwork") {
        std::uint64_t count = 0;
        for (const auto& x : ref.complexProperties("PICTURE"))
            count += x.value("data").toByteVector().size();
        return count;
    }
    if (!is_write(mode)) throw std::runtime_error("unknown operation");
    if (ref.file()->readOnly()) throw std::runtime_error("read-only input");
    auto props = ref.properties();
    if (mode == "write-one")
        props.replace("TITLE", StringList(String("Updated fixture")));
    else if (mode == "write-batch") {
        props.replace("TITLE", StringList(String("Batch fixture")));
        props.replace("ARTIST", StringList(String("CompleteTone tester")));
        props.replace("COMMENT", StringList(String("Metadata feasibility")));
    } else props.erase("ALBUM");
    const auto rejected = ref.setProperties(props);
    if (!rejected.isEmpty()) throw std::runtime_error("tag values rejected");
    // FileRef::save() can create/synchronize ID3v1 and convert v2.3 to v2.4.
    // Keep the existing ID3v2 version and avoid implicit duplication.
    bool saved = false;
    if (auto* mpeg = dynamic_cast<TagLib::MPEG::File*>(ref.file())) {
        const auto* tag = mpeg->ID3v2Tag();
        const auto version = tag && tag->header()->majorVersion() == 3
            ? TagLib::ID3v2::v3 : TagLib::ID3v2::v4;
        saved = mpeg->save(TagLib::MPEG::File::ID3v2, TagLib::File::StripNone,
                           version, TagLib::File::DoNotDuplicate);
    } else saved = ref.save();
    if (!saved) throw std::runtime_error("tag write rejected");
    return 1;
}

int main(int argc, char** argv) {
    std::cout.imbue(std::locale::classic());
    if (argc < 3) {
        std::cerr << "Usage: ct_taglib_probe MODE [DISPOSABLE_ROOT for writes] FILE...\n";
        return 2;
    }
    const std::string mode = argv[1];
    const bool writing = is_write(mode);
    const int first = writing ? 3 : 2;
    if (argc <= first || (mode == "inspect" && argc != 3)) return 2;
    std::vector<double> latencies;
    std::uint64_t consumed = 0, failures = 0;
    ctfeas::Stopwatch total;
    for (int i = first; i < argc; ++i) {
        try {
            if (writing) check_disposable(argv[2], argv[i]);
            ctfeas::Stopwatch per_file;
            TagLib::FileRef ref(argv[i], mode == "inspect" || mode == "read-technical");
            if (ref.isNull() || !ref.file()->isValid() || !ref.tag())
                throw std::runtime_error("invalid or unsupported file");
            if (mode == "inspect") {
                inspect(ref);
                return 0;
            }
            consumed += operate(ref, mode);
            latencies.push_back(per_file.seconds());
        } catch (const std::exception& e) {
            ++failures;
            std::cerr << argv[i] << ": " << e.what() << '\n';
        }
    }
    const ctfeas::Measurement m{total.seconds(), latencies.size()};
    std::sort(latencies.begin(), latencies.end());
    const auto quantile = [&](double fraction) {
        return latencies.empty() ? 0.0 : latencies[static_cast<std::size_t>(
            fraction * static_cast<double>(latencies.size() - 1))];
    };
    std::cout << std::setprecision(17) << "{\"operation\":";
    quoted(std::cout, mode);
    std::cout << ",\"compiler\":\"" CT_COMPILER "\",\"build_config\":\"" CT_BUILD_CONFIG
              "\",\"taglib_version\":\"" << TAGLIB_MAJOR_VERSION << '.'
              << TAGLIB_MINOR_VERSION << '.' << TAGLIB_PATCH_VERSION
              << "\",\"unit\":\"files\",\"units\":" << m.units
              << ",\"elapsed_seconds\":" << m.elapsed_seconds
              << ",\"units_per_second\":" << m.units_per_second()
              << ",\"failed_files\":" << failures << ",\"consumed_units\":" << consumed
              << ",\"p50_seconds\":" << quantile(.5) << ",\"p95_seconds\":" << quantile(.95)
              << "}\n";
    return failures ? 1 : 0;
}
