"""Generate original technical signals; never accept input media or overwrite files."""
import argparse
import hashlib
import json
import pathlib
import struct
import subprocess
import wave
import zlib


def sha(data):
    return hashlib.sha256(data).hexdigest()


def png(rgb):
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\0" + bytes(rgb)))
            + chunk(b"IEND", b""))


def pcm(frames, channels, width, start=0):
    # Integer-only distinguishable channel sequences with intentional silence
    # and impulses. Index is absolute so split files form one continuous signal.
    peak = (1 << (8 * width - 1)) - 1
    samples = bytearray()
    for i in range(start, start + frames):
        for channel in range(channels):
            value = 0 if i % 257 < 8 else (
                peak if i % 257 == 8 and channel == 0 else
                ((i * (97 + channel * 34) + channel * 509) % 4096 - 2048)
                * (1 << (8 * (width - 2))))
            samples.extend(value.to_bytes(width, "little", signed=True))
    return bytes(samples)


def write_wave(path, channels, width, rate, data):
    with wave.open(str(path), "wb") as f:
        f.setparams((channels, width, rate, 0, "NONE", "not compressed"))
        f.writeframes(data)


def block(kind, data, last=False):
    return bytes([kind | (128 if last else 0)]) + len(data).to_bytes(3, "big") + data


def add_flac_metadata(path, fields, covers):
    # Fixture-only encoder for native FLAC metadata blocks. It leaves encoded
    # audio frames and STREAMINFO untouched; no candidate tagger is required.
    data = path.read_bytes()
    if data[:4] != b"fLaC":
        raise ValueError("not native FLAC")
    offset = 4
    streaminfo = None
    while True:
        header = data[offset:offset + 4]
        length = int.from_bytes(header[1:], "big")
        payload = data[offset + 4:offset + 4 + length]
        if header[0] & 127 == 0:
            streaminfo = payload
        offset += 4 + length
        if header[0] & 128:
            break
    if streaminfo is None or len(streaminfo) != 34:
        raise ValueError("missing FLAC STREAMINFO")
    vendor = b"CompleteTone synthetic fixture"
    comments = [f"{key}={value}".encode("utf-8") for key, value in fields]
    comment = struct.pack("<I", len(vendor)) + vendor + struct.pack("<I", len(comments))
    for item in comments:
        comment += struct.pack("<I", len(item)) + item
    blocks = [(0, streaminfo), (4, comment)]
    for picture_type, description, image in covers:
        mime = b"image/png"
        desc = description.encode("utf-8")
        picture = (struct.pack(">II", picture_type, len(mime)) + mime
                   + struct.pack(">I", len(desc)) + desc
                   + struct.pack(">IIIII", 1, 1, 24, 0, len(image)) + image)
        blocks.append((6, picture))
    path.write_bytes(b"fLaC" + b"".join(block(kind, payload, i == len(blocks) - 1)
                     for i, (kind, payload) in enumerate(blocks)) + data[offset:])


def generate(output, ffmpeg):
    output.mkdir(parents=True, exist_ok=False)
    files = {}
    for name, channels, width, rate, frames, start in [
        ("mono16.wav", 1, 2, 44100, 1024, 0),
        ("stereo24.wav", 2, 3, 96000, 1024, 0),
        ("continuous.wav", 2, 2, 48000, 2048, 0),
        ("part1.wav", 2, 2, 48000, 1024, 0),
        ("part2.wav", 2, 2, 48000, 1024, 1024),
    ]:
        data = pcm(frames, channels, width, start)
        path = output / name
        write_wave(path, channels, width, rate, data)
        files[name] = dict(channels=channels, sample_width_bytes=width,
                           sample_rate_hz=rate, frames=frames,
                           pcm_sha256=sha(data), file_sha256=sha(path.read_bytes()))

    fields = [
        ("TITLE", "Échantillon 日本語"), ("ARTIST", "Élodie"),
        ("ARTIST", "山田"), ("ALBUM", "Primary album"),
        ("GENRE", "Classical / Live"), ("PURCHASE_YEAR", "not a year"),
        ("PLAYBACK_GROUP", "Test work A"), ("PLAYBACK_GROUP_ORDER", "0"),
        ("ALBUM_2_NAME", "Secondary album"), ("ALBUM_2_YEAR", "2003"),
        ("EMPTY_EXAMPLE", ""),
    ]
    covers = [(3, "primary", png((255, 0, 0))), (0, "secondary", png((0, 0, 255)))]
    target = output / "tagged.flac"
    subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-n", "-i",
                    str(output / "stereo24.wav"), "-map_metadata", "-1",
                    "-c:a", "flac", str(target)], check=True)
    add_flac_metadata(target, fields, covers)
    files[target.name] = dict(files["stereo24.wav"],
                              file_sha256=sha(target.read_bytes()), fields=fields,
                              pictures=[dict(type=t, description=d, sha256=sha(p))
                                        for t, d, p in covers])
    manifest = {
        "schema_version": 1,
        "provenance": "Generated integer PCM and solid-color PNG; no source recordings.",
        "ffmpeg_version": subprocess.check_output([ffmpeg, "-version"], text=True).splitlines()[0],
        "files": files,
    }
    (output / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=pathlib.Path, help="New directory; must not exist")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    generate(args.output, args.ffmpeg)
