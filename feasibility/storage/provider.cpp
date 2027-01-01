// Read-only, bounded, position-independent descriptor bridge; not a production decoder.
#include <taglib/tiostream.h>
#include <taglib/flacfile.h>
#include <taglib/tag.h>
extern "C" {
#include <libavformat/avformat.h>
#include <libavcodec/avcodec.h>
#include <libavutil/error.h>
#include <libavutil/sha.h>
#include <libavutil/mem.h>
}
#include <algorithm>
#include <cerrno>
#include <cstdint>
#include <fcntl.h>
#include <iomanip>
#include <iostream>
#include <limits>
#include <memory>
#include <stdexcept>
#include <string>
#include <sys/stat.h>
#include <unistd.h>

namespace {
void check(bool ok, const char* message) { if (!ok) throw std::runtime_error(message); }
void avcheck(int n, const char* message) { check(n >= 0, message); }
struct Source {
    int fd = -1;
    int64_t size = 0;
    explicit Source(const char* path) {
        fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
        check(fd >= 0, "read-only open failed");
        struct stat s{};
        if (fstat(fd, &s) != 0 || !S_ISREG(s.st_mode) || s.st_size <= 0) {
            close(fd); fd = -1; throw std::runtime_error("not a nonempty regular descriptor");
        }
        size = s.st_size;
    }
    ~Source() { if (fd >= 0) close(fd); }
    Source(const Source&) = delete;
    Source& operator=(const Source&) = delete;
    int read(int64_t pos, void* buffer, size_t amount) const {
        if (pos < 0 || pos > size) return AVERROR(EINVAL);
        amount = std::min({amount, static_cast<size_t>(size - pos), size_t(1 << 20)});
        if (!amount) return 0;
        ssize_t n;
        do { n = pread(fd, buffer, amount, pos); } while (n < 0 && errno == EINTR);
        if (n < 0) return AVERROR(errno);
        if (!n) return AVERROR(EIO); // unexpected truncation, not ordinary EOF
        return static_cast<int>(n);
    }
};
struct Cursor {
    const Source& source;
    int64_t pos = 0, bytes = 0, reads = 0, seeks = 0;
    int read(void* buffer, size_t amount) {
        int n = source.read(pos, buffer, amount);
        if (n > 0) { pos += n; bytes += n; ++reads; }
        return n;
    }
    int64_t seek(int64_t offset, int origin) {
        int64_t base;
        switch (origin) {
            case SEEK_SET: base = 0; break;
            case SEEK_CUR: base = pos; break;
            case SEEK_END: base = source.size; break;
            default: return AVERROR(EINVAL);
        }
        if (offset < -base || offset > source.size - base) return AVERROR(EINVAL);
        ++seeks;
        return pos = base + offset;
    }
};
class TagStream final : public TagLib::IOStream {
public:
    Cursor cursor;
    explicit TagStream(const Source& source) : cursor{source} {}
    TagLib::FileName name() const override { return "fixture.flac"; }
    TagLib::ByteVector readBlock(size_t length) override {
        length = std::min(length, static_cast<size_t>(cursor.source.size - cursor.pos));
        check(length <= 16 * 1024 * 1024, "metadata read exceeds fixture cap");
        TagLib::ByteVector result(static_cast<unsigned int>(length));
        size_t received = 0;
        while (received < length) {
            int n = cursor.read(result.data()+received, length-received);
            check(n > 0, "TagLib source read failed");
            received += static_cast<size_t>(n);
        }
        return result;
    }
    void writeBlock(const TagLib::ByteVector&) override { refuse(); }
    void insert(const TagLib::ByteVector&, TagLib::offset_t, size_t) override { refuse(); }
    void removeBlock(TagLib::offset_t, size_t) override { refuse(); }
    bool readOnly() const override { return true; }
    bool isOpen() const override { return true; }
    void seek(TagLib::offset_t off, Position origin) override {
        int whence = origin == Beginning ? SEEK_SET : origin == Current ? SEEK_CUR : SEEK_END;
        check(cursor.seek(off, whence) >= 0, "TagLib seek refused");
    }
    void clear() override {}
    TagLib::offset_t tell() const override { return cursor.pos; }
    TagLib::offset_t length() override { return cursor.source.size; }
    void truncate(TagLib::offset_t) override { refuse(); }
private:
    [[noreturn]] static void refuse() { throw std::runtime_error("read-only provider"); }
};
int read_packet(void* opaque, uint8_t* data, int size) {
    auto& c = *static_cast<Cursor*>(opaque);
    const int ret = c.read(data, static_cast<size_t>(size));
    return ret == 0 ? AVERROR_EOF : ret;
}
int64_t seek_packet(void* opaque, int64_t off, int whence) {
    auto& c = *static_cast<Cursor*>(opaque);
    if (whence & AVSEEK_SIZE) return c.source.size;
    return c.seek(off, whence & ~AVSEEK_FORCE);
}
struct Input {
    AVIOContext* io = nullptr;
    AVFormatContext* format = nullptr;
    Cursor cursor;
    explicit Input(const Source& source) : cursor{source} {}
    void init() {
        auto* buffer = static_cast<unsigned char*>(av_malloc(32768));
        check(buffer != nullptr, "AVIO allocation failed");
        io = avio_alloc_context(buffer, 32768, 0, &cursor, read_packet, nullptr, seek_packet);
        if (!io) { av_free(buffer); throw std::runtime_error("AVIO allocation failed"); }
        io->seekable = AVIO_SEEKABLE_NORMAL;
        format = avformat_alloc_context();
        check(format != nullptr, "format allocation failed");
        format->pb = io;
        format->flags |= AVFMT_FLAG_CUSTOM_IO;
        AVDictionary* opts = nullptr;
        av_dict_set(&opts, "format_whitelist", "flac", 0);
        av_dict_set(&opts, "protocol_whitelist", "file", 0);
        int ret = avformat_open_input(&format, nullptr, nullptr, &opts);
        av_dict_free(&opts);
        avcheck(ret, "custom AVIO open failed");
        avcheck(avformat_find_stream_info(format, nullptr), "stream info failed");
    }
    ~Input() {
        if (format) avformat_close_input(&format);
        if (io) { av_freep(&io->buffer); avio_context_free(&io); }
    }
};
template<class T, void(*Free)(T**)> struct Deleter {
    void operator()(T* p) const { Free(&p); }
};
std::string run(const Source& source, const char* mode) {
    TagStream tags(source);
    TagLib::FLAC::File file(&tags, true);
    check(file.isValid() && file.tag(), "TagLib descriptor open failed");
    const auto title = file.tag()->title().to8Bit(true);
    check(title == "CompleteTone synthetic storage fixture", "unexpected fixture title");
    // Independent cursors share one read-only descriptor, never its OS file offset.
    Input input(source);
    input.init();
    const AVCodec* codec = nullptr;
    int index = av_find_best_stream(input.format, AVMEDIA_TYPE_AUDIO, -1, -1, &codec, 0);
    avcheck(index, "audio stream missing");
    auto* stream = input.format->streams[index];
    std::unique_ptr<AVCodecContext, Deleter<AVCodecContext, avcodec_free_context>> dec(avcodec_alloc_context3(codec));
    std::unique_ptr<AVPacket, Deleter<AVPacket, av_packet_free>> packet(av_packet_alloc());
    std::unique_ptr<AVFrame, Deleter<AVFrame, av_frame_free>> frame(av_frame_alloc());
    check(dec && packet && frame, "decoder allocation failed");
    avcheck(avcodec_parameters_to_context(dec.get(), stream->codecpar), "codec params");
    avcheck(avcodec_open2(dec.get(), codec, nullptr), "codec open");
    auto free_sha = [](AVSHA* s){ av_free(s); };
    std::unique_ptr<AVSHA, decltype(free_sha)> sha(av_sha_alloc(), free_sha);
    check(bool(sha), "hash allocation failed");
    avcheck(av_sha_init(sha.get(), 256), "hash init");
    int64_t frames = 0;
    auto drain = [&] {
        for (;;) {
            int r = avcodec_receive_frame(dec.get(), frame.get());
            if (r == AVERROR(EAGAIN) || r == AVERROR_EOF) return r;
            avcheck(r, "decode failed");
            check(frame->format == AV_SAMPLE_FMT_S16 && frame->sample_rate == 48000
                  && frame->ch_layout.nb_channels == 2 && frame->nb_samples > 0,
                  "unexpected fixture PCM geometry");
            auto* samples = reinterpret_cast<const int16_t*>(frame->data[0]);
            for (int i = 0; i < frame->nb_samples * 2; ++i) {
                auto v = static_cast<uint16_t>(samples[i]);
                uint8_t b[] = {static_cast<uint8_t>(v), static_cast<uint8_t>(v >> 8)};
                av_sha_update(sha.get(), b, 2);
            }
            frames += frame->nb_samples;
            av_frame_unref(frame.get());
        }
    };
    int r;
    while ((r = av_read_frame(input.format, packet.get())) >= 0) {
        if (packet->stream_index == index) {
            avcheck(avcodec_send_packet(dec.get(), packet.get()), "packet send");
            drain();
        }
        av_packet_unref(packet.get());
    }
    check(r == AVERROR_EOF && input.io->error >= 0, "input read failed");
    avcheck(avcodec_send_packet(dec.get(), nullptr), "decoder flush");
    check(drain() == AVERROR_EOF && frames == 480000, "sample count mismatch");
    uint8_t result[32];
    av_sha_final(sha.get(), result);
    // Test native demux seek after EOF; exact sample seeking remains 0.11.8 scope.
    avcheck(av_seek_frame(input.format, index, 0, AVSEEK_FLAG_BACKWARD), "origin seek failed");
    bool saw_audio = false;
    while (av_read_frame(input.format, packet.get()) >= 0) {
        saw_audio = packet->stream_index == index;
        av_packet_unref(packet.get());
        if (saw_audio) break;
    }
    check(saw_audio, "origin seek did not restore input");
    std::cout << "{\"title\":\"" << title << "\",\"mode\":\"" << mode
              << "\",\"frames\":" << frames << ",\"taglib_bytes\":" << tags.cursor.bytes
              << ",\"ffmpeg_bytes\":" << input.cursor.bytes
              << ",\"ffmpeg_reads\":" << input.cursor.reads
              << ",\"ffmpeg_seeks\":" << input.cursor.seeks << ",\"pcm_sha256\":\"";
    for (auto x : result) std::cout << std::hex << std::setw(2) << std::setfill('0') << unsigned(x);
    std::cout << "\"}\n";
    return title;
}
}
int main(int argc, char** argv) {
    try {
        check(argc == 2, "usage: ct_storage_provider GENERATED_FLAC");
        Source source(argv[1]);
        run(source, "descriptor-pread");
        return 0;
    } catch(const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
