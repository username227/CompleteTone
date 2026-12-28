"""Disposable TagLib correctness and preliminary per-format benchmarks."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
from generate_fixtures import generate, pcm, write_wave  # noqa: E402
sys.path.insert(0, str(TOOLS.parent / "tests"))
from test_infrastructure import blocks, comments, picture  # noqa: E402

FORMATS = {"flac": ("flac", []), "mp3": ("libmp3lame", ["-id3v2_version", "3"]),
           "mp3_v4": ("libmp3lame", ["-id3v2_version", "4"]),
           "m4a": ("aac", []), "ogg": ("libvorbis", []), "opus": ("libopus", [])}
MODES = ("read-basic", "read-full", "read-technical", "read-artwork",
         "write-one", "write-batch", "write-remove")
TITLE = "Échantillon 日本語"
ARTIST = "Synthetic artist"
ALBUM = "Synthetic album"
COMMENT = "Original comment"


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def command(args):
    return subprocess.check_output([str(x) for x in args], stderr=subprocess.PIPE)


def inspect(probe, path):
    return json.loads(command([probe, "inspect", path]))


def corpus(root, ffmpeg):
    generated = root / "base"
    generate(generated, ffmpeg)
    # Longer arbitrary integer technical signal for lossy codec padding tests.
    wav = root / "reference.wav"
    write_wave(wav, 2, 2, 48000, pcm(48000, 2, 2))
    files = {}
    for fmt, (codec, options) in FORMATS.items():
        target = root / ("standard-" + fmt + "." + ("mp3" if fmt == "mp3_v4" else fmt))
        subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-n", "-i", str(wav),
                        "-map_metadata", "-1", "-c:a", codec, *options,
                        "-metadata", f"title={TITLE}", "-metadata", f"artist={ARTIST}",
                        "-metadata", f"album={ALBUM}", "-metadata", f"comment={COMMENT}",
                        str(target)], check=True)
        files[fmt] = target
    files["tagged_flac"] = generated / "tagged.flac"
    return files


def disposable(root):
    root.mkdir()
    (root / ".ct-taglib-disposable").write_text("CompleteTone generated copies only\n")
    return root


def digest(data):
    return hashlib.sha256(data).hexdigest()


def audio_signature(ffmpeg, ffprobe, path):
    # Compare a format to itself before/after metadata editing, not to the
    # pre-lossy-encoding signal. FFprobe hashes actual demuxed packet payloads.
    packets = json.loads(command([ffprobe, "-v", "error", "-select_streams", "a:0",
                                  "-show_packets", "-show_data_hash", "sha256",
                                  "-show_entries", "packet=data_hash", "-of", "json", path]))
    hashes = [p["data_hash"] for p in packets["packets"]]
    check(bool(hashes), f"{path}: no encoded audio packets")
    decoded = command([ffmpeg, "-nostdin", "-v", "error", "-i", path,
                       "-map", "0:a:0", "-c:a", "pcm_s32le", "-f", "s32le", "-"])
    check(bool(decoded), f"{path}: no decoded audio")
    return {"packets": len(hashes), "packet_hashes_sha256": digest("\n".join(hashes).encode()),
            "decoded_bytes": len(decoded), "decoded_sha256": digest(decoded)}


def expected_fields(before, mode):
    fields = dict(before)
    if mode == "write-one":
        fields["TITLE"] = ["Updated fixture"]
    elif mode == "write-batch":
        fields.update(TITLE=["Batch fixture"], ARTIST=["CompleteTone tester"],
                      COMMENT=["Metadata feasibility"])
    else:
        fields.pop("ALBUM", None)
    return fields


def independent_fields(ffprobe, path):
    info = json.loads(command([ffprobe, "-v", "error", "-show_entries",
                               "format_tags:stream_tags", "-select_streams", "a:0",
                               "-of", "json", path]))
    fields = dict(info.get("format", {}).get("tags", {}))
    for stream in info.get("streams", []):
        fields.update(stream.get("tags", {}))
    return {key.upper(): value for key, value in fields.items()}


def native_flac(path):
    native = list(blocks(path.read_bytes()))
    raw_fields = {}
    for kind, payload in native:
        if kind == 4:
            for key, value in comments(payload):
                raw_fields.setdefault(key, []).append(value)
    return raw_fields, [picture(payload) for kind, payload in native if kind == 6]


def functional(root, files, probe, ffmpeg, ffprobe):
    results = {}
    for name, source in files.items():
        original_hash = digest(source.read_bytes())
        before = inspect(probe, source)
        if name != "tagged_flac":
            for key, expected in (("TITLE", TITLE), ("ARTIST", ARTIST), ("ALBUM", ALBUM)):
                check(before["fields"].get(key) == [expected], f"{name}: {key}: {before}")
            check(before["fields"].get("COMMENT", before["fields"].get("DESCRIPTION")) == [COMMENT],
                  f"{name}: comment mapping: {before}")
        else:
            check(before["fields"]["ARTIST"] == ["Élodie", "山田"], "FLAC native values")
            check(len(before["pictures"]) == 2, "tagged FLAC pictures")
        check(before["technical"]["channels"] == 2 and
              before["technical"]["sample_rate_hz"] == (96000 if name == "tagged_flac" else 48000),
              f"{name}: technical metadata")
        source_audio = audio_signature(ffmpeg, ffprobe, source)
        independent_before = independent_fields(ffprobe, source)
        for key in ("TITLE", "ALBUM"):
            check(independent_before.get(key) == before["fields"][key][0],
                  f"{name}: independent initial {key}")
        raw_before, art_before = native_flac(source) if name == "tagged_flac" else ({}, [])

        writes = {}
        for mode in MODES[4:]:
            folder = disposable(root / (name + "-" + mode))
            target = folder / source.name
            shutil.copyfile(source, target)
            outcome = json.loads(command([probe, mode, folder, target]))
            check(outcome["units"] == 1 and outcome["failed_files"] == 0, "write count")
            after = inspect(probe, target)
            check(after["fields"] == expected_fields(before["fields"], mode),
                  f"{name} {mode}: fields changed: {before['fields']} -> {after['fields']}")
            check(after["unsupported"] == before["unsupported"], f"{name}: unsupported keys changed")
            check(after["pictures"] == before["pictures"], f"{name}: artwork changed")
            after_audio = audio_signature(ffmpeg, ffprobe, target)
            check(after_audio == source_audio, f"{name} {mode}: audio changed: {source_audio} -> {after_audio}")
            independent_after = independent_fields(ffprobe, target)
            for key in ("TITLE", "ALBUM"):
                expected = after["fields"].get(key, [None])[0]
                check(independent_after.get(key) == expected, f"{name} {mode}: independent {key}")
            if source.suffix == ".mp3":
                check(source.read_bytes()[:4] == target.read_bytes()[:4], "ID3 version changed")
                check(target.read_bytes()[-128:-125] != b"TAG", "unexpected ID3v1 created")
            raw_observation = None
            if name == "tagged_flac":
                raw_after, art_after = native_flac(target)
                raw_expected = expected_fields(raw_before, mode)
                # TagLib 2.0.2 omits empty native comment values from PropertyMap
                # and may remove them on a full-map write. Record the exact gap;
                # no other loss/reordering of values is accepted.
                empty_lost = "EMPTY_EXAMPLE" not in raw_after
                if empty_lost:
                    raw_expected.pop("EMPTY_EXAMPLE")
                check(raw_after == raw_expected, "native FLAC raw fields changed unexpectedly")
                check(art_after == art_before, "native FLAC picture bytes changed")
                raw_observation = {"empty_field_removed": empty_lost, "raw_fields": raw_after}
            writes[mode] = {"fields": after["fields"], "audio": after_audio,
                            "pictures": after["pictures"], "native_flac": raw_observation}
        check(digest(source.read_bytes()) == original_hash, f"{name}: original changed")
        results[name] = {"size_bytes": source.stat().st_size, "before": before,
                         "audio": source_audio, "writes": writes,
                         "native_flac_fields_before": raw_before or None}
    # Unrecognized file, missing file, corrupt FLAC, unmarked directory,
    # hardlink and symlink are deliberately outside successful cases.
    invalid = root / "broken.flac"
    invalid.write_bytes(b"not a FLAC")
    for target in (invalid, root / "missing.mp3"):
        result = subprocess.run([probe, "read-full", str(target)], capture_output=True)
        check(result.returncode != 0, f"invalid read accepted: {target}")
    result = subprocess.run([probe, "write-one", str(root), str(files["flac"])],
                            capture_output=True)
    check(result.returncode != 0, "unmarked write accepted")
    readonly = disposable(root / "readonly")
    target = readonly / "readonly.flac"
    shutil.copyfile(files["flac"], target)
    if os.name == "posix" and os.geteuid() != 0:
        original = digest(target.read_bytes())
        target.chmod(0o444)
        try:
            check(subprocess.run([probe, "write-one", str(readonly), str(target)],
                                 capture_output=True).returncode != 0, "read-only write accepted")
            check(digest(target.read_bytes()) == original, "read-only file changed")
        finally:
            target.chmod(0o644)
    links = disposable(root / "links")
    if os.name == "posix":
        for kind in ("symlink", "hardlink"):
            target = links / (kind + ".flac")
            if kind == "symlink":
                target.symlink_to(files["flac"].resolve())
            else:
                os.link(files["flac"], target)
            check(subprocess.run([probe, "write-one", str(links), str(target)],
                                 capture_output=True).returncode != 0, f"{kind} accepted")
            target.unlink()
    return results


def benchmark(root, files, args):
    reports = []
    # Separate directory per write mode; setup/copy time not part of timed probe.
    for name, source in files.items():
        for mode in MODES:
            folder = disposable(root / (name + "-" + mode))
            paths = []
            for i in range(args.count):
                path = folder / f"{i:05d}{source.suffix}"
                shutil.copyfile(source, path)
                paths.append(path)
            output = args.output / f"{name}-{mode}.json"
            call = [args.probe, mode]
            if mode.startswith("write"):
                call.append(folder)
            call += paths
            subprocess.run([sys.executable, str(TOOLS / "run_benchmark.py"),
                            "--storage", args.storage, "--access", args.access,
                            "--cache", "uncontrolled; newly copied files", "--revision", args.revision,
                            "--output", str(output), "--", *map(str, call)], check=True)
            report = json.loads(output.read_text())
            check(report["measurement"]["units"] == args.count, "benchmark count")
            reports.append(output.name)
    return reports


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--probe", required=True, type=lambda x: str(Path(x).resolve()))
    p.add_argument("--ffmpeg", default="ffmpeg")
    p.add_argument("--ffprobe", default="ffprobe")
    p.add_argument("--output", type=Path, help="new directory for functional evidence and benchmarks")
    p.add_argument("--count", type=int, default=10, help="copies per format/operation")
    p.add_argument("--storage", default="unrecorded temporary workspace")
    p.add_argument("--access", default="local path")
    p.add_argument("--revision", default="not recorded")
    args = p.parse_args()
    if args.count <= 0:
        p.error("count must be positive")
    if args.output:
        args.output.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="ct-taglib-") as tmp:
        root = Path(tmp)
        input_dir, test_dir = root / "inputs", root / "tests"
        input_dir.mkdir()
        test_dir.mkdir()
        files = corpus(input_dir, args.ffmpeg)
        results = functional(test_dir, files, args.probe, args.ffmpeg, args.ffprobe)
        if args.output:
            evidence = {"schema_version": 1, "revision": args.revision,
                        "ffmpeg_version": command([args.ffmpeg, "-version"]).decode().splitlines()[0],
                        "ffprobe_version": command([args.ffprobe, "-version"]).decode().splitlines()[0],
                        "formats": results}
            (args.output / "integrity.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2))
            bench_dir = root / "benchmark"
            bench_dir.mkdir()
            reports = benchmark(bench_dir, files, args)
            print(f"Saved {len(reports)} exploratory reports plus integrity evidence.")
    if any(w["native_flac"] and w["native_flac"]["empty_field_removed"]
           for w in results["tagged_flac"]["writes"].values()):
        print("QUALIFICATION LIMITATION: unrelated empty native FLAC field removed by full-map write.")
    print("TagLib exploratory checks passed; see explicit qualification limitations.")


if __name__ == "__main__":
    main()
