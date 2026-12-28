"""End-to-end fixture/measurement checks; never use a real collection."""
import argparse
import hashlib
import json
import pathlib
import struct
import subprocess
import sys
import tempfile
import wave

TOOLS = pathlib.Path(__file__).resolve().parents[1] / "tools"


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_pcm(path, expected):
    with wave.open(str(path), "rb") as wav:
        check((wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getnframes())
              == tuple(expected[k] for k in ("channels", "sample_width_bytes",
                                             "sample_rate_hz", "frames")), "WAV parameters")
        data = wav.readframes(wav.getnframes())
    check(digest(data) == expected["pcm_sha256"], "PCM hash")
    return data


def blocks(data):
    check(data[:4] == b"fLaC", "FLAC signature")
    pos = 4
    while True:
        kind, size = data[pos] & 127, int.from_bytes(data[pos + 1:pos + 4], "big")
        last = data[pos] & 128
        pos += 4
        yield kind, data[pos:pos + size]
        pos += size
        if last:
            break


def comments(data):
    size = struct.unpack_from("<I", data)[0]
    pos = 4 + size
    count = struct.unpack_from("<I", data, pos)[0]
    pos += 4
    values = []
    for _ in range(count):
        size = struct.unpack_from("<I", data, pos)[0]
        pos += 4
        values.append(data[pos:pos + size].decode("utf-8").split("=", 1))
        pos += size
    check(pos == len(data), "comment block size")
    return values


def picture(data):
    pos = 0
    def integer():
        nonlocal pos
        n = struct.unpack_from(">I", data, pos)[0]
        pos += 4
        return n
    def string():
        nonlocal pos
        size = integer()
        result = data[pos:pos + size]
        pos += size
        return result
    kind = integer()
    check(string() == b"image/png", "picture mime")
    description = string().decode("utf-8")
    check([integer() for _ in range(4)] == [1, 1, 24, 0], "picture dimensions")
    image = string()
    check(pos == len(data) and image.startswith(b"\x89PNG\r\n\x1a\n"), "picture payload")
    return dict(type=kind, description=description, sha256=digest(image))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--ffmpeg", required=True)
    p.add_argument("--reader", required=True)
    args = p.parse_args()
    with tempfile.TemporaryDirectory(prefix="ct-feasibility-") as temp:
        root = pathlib.Path(temp)
        corpus = root / "corpus"
        cmd = [sys.executable, str(TOOLS / "generate_fixtures.py"), str(corpus),
               "--ffmpeg", args.ffmpeg]
        subprocess.run(cmd, check=True)
        manifest = json.loads((corpus / "manifest.json").read_text(encoding="utf-8"))
        files = manifest["files"]
        check(set(files) == {"mono16.wav", "stereo24.wav", "continuous.wav",
                             "part1.wav", "part2.wav", "tagged.flac"}, "fixture inventory")
        for name, expected in files.items():
            check(digest((corpus / name).read_bytes()) == expected["file_sha256"], name)
        waves = {name: read_pcm(corpus / name, expected) for name, expected in files.items()
                 if name.endswith(".wav")}
        check(waves["part1.wav"] + waves["part2.wav"] == waves["continuous.wav"],
              "split track PCM continuity")
        check(waves["mono16.wav"][:16] == bytes(16), "known silence")
        check(struct.unpack_from("<h", waves["mono16.wav"], 16)[0] == 32767, "known impulse")
        check(waves["stereo24.wav"][48:51] == b"\xff\xff\x7f", "24-bit impulse")
        check(waves["stereo24.wav"][48:51] != waves["stereo24.wav"][51:54], "channel distinction")
        tag = files["tagged.flac"]
        metadata = list(blocks((corpus / "tagged.flac").read_bytes()))
        check([kind for kind, _ in metadata] == [0, 4, 6, 6], "FLAC block inventory")
        check(comments(metadata[1][1]) == tag["fields"], "native comments exact")
        check(["ARTIST", "Élodie"] in tag["fields"] and ["ARTIST", "山田"] in tag["fields"],
              "native multiplicity and Unicode")
        check(["EMPTY_EXAMPLE", ""] in tag["fields"] and
              ["PURCHASE_YEAR", "not a year"] in tag["fields"], "raw empty and invalid values")
        check([picture(p) for _, p in metadata[2:]] == tag["pictures"], "picture bytes")
        check(tag["pictures"][0]["sha256"] != tag["pictures"][1]["sha256"], "distinct art")
        decoded = subprocess.check_output([args.ffmpeg, "-nostdin", "-v", "error", "-i",
                                          str(corpus / "tagged.flac"), "-map", "0:a:0",
                                          "-f", "s24le", "-c:a", "pcm_s24le", "-"])
        check(decoded == waves["stereo24.wav"], "FLAC exact decoded PCM")
        # Reproduction with the same generator and encoder, no file overwrite.
        subprocess.run(cmd[:2] + [str(root / "second")] + cmd[3:], check=True)
        check((root / "second" / "manifest.json").read_bytes() ==
              (corpus / "manifest.json").read_bytes(), "repeat generation")
        check(subprocess.run(cmd, capture_output=True).returncode != 0, "reject existing destination")
        check((corpus / "manifest.json").read_text(encoding="utf-8") ==
              (root / "second" / "manifest.json").read_text(encoding="utf-8"), "no overwrite")

        report = root / "report.json"
        fixture = corpus / "tagged.flac"
        runner = [sys.executable, str(TOOLS / "run_benchmark.py"),
                  "--storage", "temporary fixture directory", "--access", "local path",
                  "--cache", "uncontrolled", "--revision", "test",
                  "--output", str(report), "--", args.reader]
        subprocess.run(runner + [str(fixture)], check=True)
        result = json.loads(report.read_text())
        m = result["measurement"]
        check(m["units"] == fixture.stat().st_size, "measured bytes")
        check(m["byte_sum"] == sum(fixture.read_bytes()), "read checksum")
        check(m["elapsed_seconds"] >= 0 and m["units_per_second"] >= 0, "metrics")
        check(result["environment"]["cache"] == "uncontrolled", "conditions")
        check(result["child_process_peak_rss_bytes"] is None or
              result["child_process_peak_rss_bytes"] >= 0, "RSS")
        previous = report.read_bytes()
        check(subprocess.run(runner + [str(fixture)], capture_output=True).returncode != 0,
              "reject report overwrite")
        check(report.read_bytes() == previous, "report preserved")
        missing = root / "missing-report.json"
        failure = runner.copy()
        failure[failure.index(str(report))] = str(missing)
        check(subprocess.run(failure + [str(root / "missing.flac")],
                             capture_output=True).returncode != 0, "read failure")
        check(not missing.exists(), "no success report on failure")
    print("Generated corpus, native tags/artwork, PCM, reproducibility, safety and reporting passed.")


if __name__ == "__main__":
    main()
