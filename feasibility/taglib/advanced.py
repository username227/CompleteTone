"""Advanced metadata experiments; fixture-only raw oracles, no source-media inputs."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import random
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
import wave

import mutagen
from mutagen.flac import FLAC
from mutagen.id3 import ID3, APIC, PRIV, TALB, TIT2, TPE1, TPE2, TDRC, TRCK, TPOS, TCON, TXXX

from evaluate import audio_signature, check, disposable, digest
from generate_fixtures import add_flac_metadata, block, pcm, png, write_wave

FIELDS = [
    ("TITLE", "Original technical signal"), ("ALBUM", "Primary release"),
    ("ALBUMARTIST", "Primary artist"), ("DATE", "1990"), ("TRACKNUMBER", "8"),
    ("DISCNUMBER", "1"), ("GENRE", "Classical / Live"),
    ("ARTIST", "AC/DC"), ("ARTIST", "Élodie / 山田"), ("ARTIST", "AC/DC"),
    ("PURCHASE_YEAR", "not a year"), ("FIELD2", "unrelated"),
    ("ALBUM_2_NAME", "Secondary release"), ("ALBUM_2_YEAR", "2003"),
    ("ALBUM_2_TRACK", "3"), ("ALBUM_2_DISCNUMBER", "4"),
    ("ALBUM_2_ALBUMARTIST", "Secondary artist"), ("ALBUM_2_COVER", "secondary-cover"),
    ("ALBUM_4_NAME", "Anthology"), ("ALBUM_4_CUSTOM_FIELD", "custom"),
    ("ALBUM_7_YEAR", "orphan"), ("ALBUM_X_NAME", "malformed context"),
    ("PLAYBACK_GROUP", "Work A / Performance B"), ("PLAYBACK_GROUP_ORDER", "0"),
    ("EMPTY_EXAMPLE", ""), ("MIXED_EMPTY", "before"), ("MIXED_EMPTY", ""),
    ("MIXED_EMPTY", "after"),
]
COVERS = [(3, "primary-cover", png((255, 0, 0))), (3, "secondary-cover", png((0, 0, 255)))]
MARKER = "CompleteTone generated copies only\n"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def flac_layout(path):
    return flac_layout_bytes(path.read_bytes())


def flac_layout_bytes(data):
    check(data.startswith(b"fLaC"), "FLAC signature")
    offset = 4
    chunks = []
    while True:
        check(offset + 4 <= len(data), "truncated FLAC metadata")
        flag = data[offset]
        length = int.from_bytes(data[offset + 1:offset + 4], "big")
        end = offset + 4 + length
        check(end <= len(data), "truncated FLAC block")
        chunks.append((flag & 127, data[offset + 4:end]))
        offset = end
        if flag & 128:
            return chunks, offset, data[offset:]


def flac_snapshot(path):
    return flac_snapshot_bytes(path.read_bytes())


def flac_snapshot_bytes(data):
    chunks, offset, audio = flac_layout_bytes(data)
    fields, malformed, pictures, other = {}, [], [], []
    for kind, value in chunks:
        if kind == 4:
            pos = 4 + struct.unpack_from("<I", value)[0]
            count = struct.unpack_from("<I", value, pos)[0]
            pos += 4
            for _ in range(count):
                size = struct.unpack_from("<I", value, pos)[0]
                pos += 4
                text = value[pos:pos + size].decode("utf-8")
                pos += size
                if "=" not in text:
                    malformed.append(text)
                else:
                    key, item = text.split("=", 1)
                    fields.setdefault(key, []).append(item)
            check(pos == len(value), "invalid comment size")
        elif kind == 6:
            pos = 4
            mime_length = struct.unpack_from(">I", value, pos)[0]
            pos += 4 + mime_length
            desc_length = struct.unpack_from(">I", value, pos)[0]
            pos += 4
            desc = value[pos:pos + desc_length].decode("utf-8")
            pictures.append({"description": desc, "block_sha256": sha(value)})
        elif kind != 1:
            other.append([kind, sha(value)])
    return {"fields": fields, "malformed": malformed,
            "pictures": sorted(pictures, key=lambda p: p["description"]),
            "other_blocks": other, "encoded_audio_sha256": sha(audio),
            "audio_offset": offset, "size_bytes": len(data),
            "padding_bytes": sum(len(v) for k, v in chunks if k == 1)}


def rewrite_fixture_layout(path, padding=0, malformed=False):
    # Only fixture creation; never used by the writer under test.
    chunks, _, audio = flac_layout(path)
    new = []
    for kind, value in chunks:
        if kind == 1:
            continue
        if kind == 4 and malformed:
            pos = 4 + struct.unpack_from("<I", value)[0]
            count = struct.unpack_from("<I", value, pos)[0]
            item = b"MALFORMED_NO_EQUALS"
            value = (value[:pos] + struct.pack("<I", count + 1) +
                     value[pos + 4:] + struct.pack("<I", len(item)) + item)
        new.append((kind, value))
    new.append((2, b"CTST" + b"opaque application payload"))
    if padding:
        new.append((1, bytes(padding)))
    path.write_bytes(b"fLaC" + b"".join(block(k, v, i == len(new) - 1)
                     for i, (k, v) in enumerate(new)) + audio)


def mp3_snapshot(path):
    return id3_snapshot(ID3(path, translate=False))


def id3_snapshot(tags):
    values, pictures, private, custom = {}, [], [], {}
    for frame in tags.values():
        if frame.FrameID == "TXXX":
            custom[frame.desc] = [str(x) for x in frame.text]
        elif frame.FrameID == "APIC":
            pictures.append({"description": frame.desc, "mime": frame.mime,
                             "type": int(frame.type), "data_sha256": sha(frame.data)})
        elif frame.FrameID == "PRIV":
            private.append({"owner": frame.owner, "data_sha256": sha(frame.data)})
        else:
            values[frame.HashKey] = [str(x) for x in frame.text] if hasattr(frame, "text") else str(frame)
    return {"version": list(tags.version), "values": values, "custom": custom,
            "pictures": sorted(pictures, key=lambda p: p["description"]),
            "private": sorted(private, key=lambda p: p["owner"])}


def make_inputs(root, ffmpeg):
    wav = root / "signal.wav"
    write_wave(wav, 2, 2, 48000, pcm(48000, 2, 2))
    flac = root / "advanced.flac"
    subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-n", "-i", str(wav),
                    "-c:a", "flac", str(flac)], check=True)
    add_flac_metadata(flac, FIELDS, COVERS)
    rewrite_fixture_layout(flac, 2048)
    result = {"flac": flac}
    for version in (3, 4):
        target = root / f"advanced-v{version}.mp3"
        subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-n", "-i", str(wav),
                        "-c:a", "libmp3lame", "-id3v2_version", str(version), str(target)],
                       check=True)
        tags = ID3()
        tags.add(TIT2(encoding=1, text=["Original technical signal"]))
        tags.add(TALB(encoding=1, text=["Primary release"]))
        tags.add(TPE2(encoding=1, text=["Primary artist"]))
        tags.add(TDRC(encoding=1, text=["1990"]))
        tags.add(TRCK(encoding=1, text=["8"]))
        tags.add(TPOS(encoding=1, text=["1"]))
        tags.add(TCON(encoding=1, text=["Classical / Live"]))
        # ID3v2.3 deliberately uses a single separator string, not an assertion
        # of standardized native multiple text values.
        tags.add(TPE1(encoding=1, text=["AC/DC / Élodie"] if version == 3
                      else ["AC/DC", "Élodie / 山田", "AC/DC"]))
        values = {}
        for key, val in FIELDS:
            if key not in ("TITLE", "ALBUM", "ARTIST", "ALBUMARTIST", "DATE", "TRACKNUMBER",
                           "DISCNUMBER", "GENRE", "EMPTY_EXAMPLE", "MIXED_EMPTY"):
                values.setdefault(key, []).append(val)
        values["CUSTOM_MULTI"] = ["a / b"] if version == 3 else ["a", "b", "a"]
        for key, vals in values.items():
            tags.add(TXXX(encoding=1, desc=key, text=vals))
        for kind, desc, img in COVERS:
            tags.add(APIC(encoding=1, mime="image/png", type=kind, desc=desc, data=img))
        tags.add(PRIV(owner="fixture-owner", data=b"\0opaque\xff"))
        if version == 3:
            tags.update_to_v23()
        tags.save(target, v2_version=version)
        result[f"mp3_v{version}"] = target
    return result


def metadata_snapshot_bytes(data, suffix):
    """Independent test oracle for a metadata-only prefix; never writes a file."""
    return (flac_snapshot_bytes(data) if suffix == ".flac"
            else id3_snapshot(ID3(io.BytesIO(data), translate=False)))


def snapshot(path):
    return flac_snapshot(path) if path.suffix == ".flac" else mp3_snapshot(path)


def semantic(snap):
    # Ignore only physical offsets/size/padding, not raw values or artwork.
    return {k: v for k, v in snap.items() if k not in ("audio_offset", "size_bytes", "padding_bytes")}


def expected(before, path, op, key, values):
    result = json.loads(json.dumps(semantic(before)))
    if path.suffix == ".flac":
        fields = result["fields"]
    elif key == "TITLE":
        fields = result["values"]
        key = "TIT2"
        if values:
            fields[key] = values
        else:
            fields.pop(key, None)
        return result
    else:
        fields = result["custom"]
    if op == "remove" or values == [""]:
        fields.pop(key, None)
    else:
        fields[key] = values
    return result


def edit(native, target, op, key, values=(), limit=None):
    args = [native, str(target.parent), str(target), op, key, *values]
    kwargs = {}
    if limit is not None:
        import resource
        def restrict():
            signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
            resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
        kwargs["preexec_fn"] = restrict
    start = time.perf_counter()
    result = subprocess.run(args, capture_output=True, text=True, **kwargs)
    return {"exit_code": result.returncode, "stderr": result.stderr,
            "elapsed_seconds": time.perf_counter() - start}


def staged_edit(native, original, op, key, values, ffmpeg, ffprobe,
                limit=None, verify_pcm=True):
    # Experimental workflow, not a production transaction API. Same-directory
    # copy, verified by independent oracles, publish only on success.
    before_hash = digest(original.read_bytes())
    before = snapshot(original)
    before_audio = audio_signature(ffmpeg, ffprobe, original) if verify_pcm else None
    stage = original.with_name("stage-" + original.name)
    check(not stage.exists(), "stage already exists")
    start = time.perf_counter()
    try:
        shutil.copy2(original, stage)
    except OSError as error:
        stage.unlink(missing_ok=True)
        check(digest(original.read_bytes()) == before_hash, "original changed during copy failure")
        return {"published": False, "reason": f"staging copy failed: {error}",
                "original_preserved_on_refusal": True}
    copy_seconds = time.perf_counter() - start
    outcome = {"copy_seconds": copy_seconds, "published": False}
    try:
        result = edit(native, stage, op, key, values, limit)
        outcome.update(result)
        if result["exit_code"]:
            outcome["reason"] = "writer rejected or interrupted"
        else:
            try:
                after = snapshot(stage)
                correct = semantic(after) == expected(before, original, op, key, values)
                outcome["metadata_and_native_audio_match"] = correct
                outcome["audio_match"] = (audio_signature(ffmpeg, ffprobe, stage) == before_audio
                                          if verify_pcm else None)
                if correct and (not verify_pcm or outcome["audio_match"]):
                    with stage.open("rb") as stream:
                        os.fsync(stream.fileno())
                    os.replace(stage, original)
                    outcome["published"] = True
                else:
                    outcome["reason"] = "post-write integrity verification failed"
            except (AssertionError, OSError, ValueError, struct.error, subprocess.CalledProcessError) as error:
                outcome["reason"] = f"post-write verification error: {error}"
        if not outcome["published"]:
            check(digest(original.read_bytes()) == before_hash, "original changed after failure")
        outcome["original_preserved_on_refusal"] = (not outcome["published"])
        outcome["total_seconds"] = time.perf_counter() - start
        return outcome
    finally:
        stage.unlink(missing_ok=True)  # Python 3.8+


def reference_edit(source, root, ffmpeg, ffprobe):
    # Independent third-party library, not the Picard or Mp3tag applications.
    target = root / source.name
    shutil.copyfile(source, target)
    before = snapshot(target)
    audio = audio_signature(ffmpeg, ffprobe, target)
    if target.suffix == ".flac":
        tags = FLAC(target)
        tags["TITLE"] = ["External edit"]
        tags.save()
    else:
        tags = ID3(target, translate=False)
        tags["TIT2"] = TIT2(encoding=1, text=["External edit"])
        tags.save(target, v2_version=tags.version[1])
    after = snapshot(target)
    wanted = expected(before, target, "set", "TITLE", ["External edit"])
    return {"metadata_match": semantic(after) == wanted,
            "audio_match": audio_signature(ffmpeg, ffprobe, target) == audio,
            "before": before, "after": after}


def make_padding_source(root, ffmpeg, seconds):
    # Seeded pseudo-random technical signal, sufficiently incompressible to
    # exercise actual payload relocation. No existing recordings.
    wav = root / "noise.wav"
    rng = random.Random(12345)
    with wave.open(str(wav), "wb") as w:
        w.setparams((2, 2, 48000, 0, "NONE", "not compressed"))
        for _ in range(seconds):
            w.writeframes(rng.getrandbits(48000 * 4 * 8).to_bytes(48000 * 4, "little"))
    output = root / "noise.flac"
    subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-n", "-i", str(wav),
                    "-c:a", "flac", str(output)], check=True)
    return output


def test_padding(args, root):
    source = make_padding_source(root, args.ffmpeg, args.padding_seconds)
    results = {}
    padding_fields = [(k, v) for k, v in FIELDS if v]
    for name, padding, length in (("sufficient", 2048, 512), ("insufficient", 8, 8192),
                                  ("zero", 0, 8192)):
        folder = disposable(root / name)
        path = folder / "padding.flac"
        shutil.copyfile(source, path)
        add_flac_metadata(path, padding_fields, COVERS)
        rewrite_fixture_layout(path, padding)
        before = snapshot(path)
        audio = audio_signature(args.ffmpeg, args.ffprobe, path)
        edit_result = edit(args.native, path, "set", "TITLE", ["x" * length])
        check(edit_result["exit_code"] == 0, f"{name}: {edit_result}")
        after = snapshot(path)
        check(semantic(after) == expected(before, path, "set", "TITLE", ["x" * length]),
              f"{name}: native integrity")
        check(audio_signature(args.ffmpeg, args.ffprobe, path) == audio, f"{name}: PCM")
        moved = before["audio_offset"] != after["audio_offset"]
        check(moved == (name != "sufficient"), f"{name}: unexpected offset movement")
        reduced = edit(args.native, path, "set", "TITLE", ["short"])
        check(reduced["exit_code"] == 0, "metadata reduction")
        final = snapshot(path)
        check(semantic(final) == expected(after, path, "set", "TITLE", ["short"]), "reduction integrity")
        check(audio_signature(args.ffmpeg, args.ffprobe, path) == audio, "reduction PCM")
        results[name] = {"before_bytes": before["size_bytes"], "after_bytes": after["size_bytes"],
                         "before_padding": before["padding_bytes"], "after_padding": after["padding_bytes"],
                         "before_audio_offset": before["audio_offset"], "after_audio_offset": after["audio_offset"],
                         "audio_moved": moved, "edit": edit_result, "reduction": reduced,
                         "final_padding": final["padding_bytes"], "final_audio_offset": final["audio_offset"]}
    if os.name == "posix":
        folder = disposable(root / "limited")
        path = folder / "limited.flac"
        shutil.copyfile(source, path)
        add_flac_metadata(path, padding_fields, COVERS)
        rewrite_fixture_layout(path)
        # Actual OS short-write/EFBIG injection, not claimed as ENOSPC.
        limit = path.stat().st_size
        outcome = staged_edit(args.native, path, "set", "TITLE", ["z" * 16000],
                              args.ffmpeg, args.ffprobe, limit=limit)
        check(not outcome["published"], "failed expansion was published")
        if args.expect_checked_io:
            check(outcome["exit_code"] != 0, "checked TagLib save falsely returned success")
        results["file_size_limit_failure"] = outcome
    return results


def test_advanced(args, root, sources):
    results = {}
    for name, source in sources.items():
        folder = disposable(root / name)
        target = folder / source.name
        shutil.copyfile(source, target)
        before = snapshot(target)
        audio = audio_signature(args.ffmpeg, args.ffprobe, target)
        # Direct native edit: document precise unpatched loss, and demand it
        # disappear when the experimental parser patch is enabled.
        result = edit(args.native, target, "set", "TITLE", ["Edited signal"])
        check(result["exit_code"] == 0, f"{name}: {result}")
        after = snapshot(target)
        wanted = expected(before, target, "set", "TITLE", ["Edited signal"])
        lost_empty = False
        if name == "flac" and not args.expect_empty_patched:
            lost_empty = "EMPTY_EXAMPLE" not in after["fields"]
            if lost_empty:
                wanted["fields"].pop("EMPTY_EXAMPLE")
                wanted["fields"]["MIXED_EMPTY"] = ["before", "after"]
        check(semantic(after) == wanted, f"{name}: unanticipated native loss")
        check(audio_signature(args.ffmpeg, args.ffprobe, target) == audio, f"{name}: audio")
        # Association uses the explicit description, not position. Both front covers
        # have distinct labels; arbitrary FIELD2 and orphan fields are not contexts.
        fields = after["fields"] if name == "flac" else after["custom"]
        check(fields["ALBUM_2_COVER"] == ["secondary-cover"], "cover reference")
        matching = [picture for picture in after["pictures"]
                    if picture["description"] == fields["ALBUM_2_COVER"][0]]
        check(len(matching) == 1, "cover association not unique")
        # Verify the fixture's physical values support the documented context
        # semantics; no production resolver is implemented here.
        check(fields["ALBUM_2_NAME"] == ["Secondary release"] and
              fields["ALBUM_4_NAME"] == ["Anthology"] and "ALBUM_3_NAME" not in fields and
              "ALBUM_7_NAME" not in fields and "ALBUM_4_TRACK" not in fields and
              fields["FIELD2"] == ["unrelated"], "context distinctions")
        native_artists = after["fields"]["ARTIST"] if name == "flac" else after["values"]["TPE1"]
        expected_artists = (["AC/DC / Élodie"] if name == "mp3_v3" else
                            ["AC/DC", "Élodie / 山田", "AC/DC"])
        check(native_artists == expected_artists, "native artist multiplicity/representation")
        # Interpretation example, deliberately not an engine implementation.
        split_artists = [part for value in native_artists for part in value.split(" / ")]
        check("AC/DC" in split_artists and "Élodie" in split_artists, "literal slash example")
        check(fields["PLAYBACK_GROUP"] == ["Work A / Performance B"] and
              fields["PLAYBACK_GROUP_ORDER"] == ["0"], "literal group and zero order")
        edits = []
        for op, key, values in (("set", "ALBUM_2_NAME", ["Renamed secondary"]),
                                ("set", "PLAYBACK_GROUP_ORDER", ["invalid"]),
                                ("set", "PLAYBACK_GROUP_ORDER", ["0"]),
                                ("set", "PURCHASE_YEAR", [""]),
                                ("set", "PLAYBACK_GROUP", ["New / Literal"]),
                                ("remove", "ALBUM_2_YEAR", []),
                                ("set", "CUSTOM_MULTI", ["a", "b", "a"] if name != "mp3_v3" else ["a / b"])):
            previous = snapshot(target)
            expected_after = expected(previous, target, op, key, values)
            write = edit(args.native, target, op, key, values)
            check(write["exit_code"] == 0, f"{name} {key}: {write}")
            check(semantic(snapshot(target)) == expected_after, f"{name} {key}: unrelated loss")
            check(audio_signature(args.ffmpeg, args.ffprobe, target) == audio, f"{name} {key}: audio")
            edits.append({"operation": op, "key": key, "values": values})
        original_bytes = digest(target.read_bytes())
        rejected = edit(args.native, target, "set", "PLAYBACK_GROUP", ["A", "B"])
        check(rejected["exit_code"] != 0 and digest(target.read_bytes()) == original_bytes,
              "multiple group identifiers accepted")
        if name == "mp3_v3":
            rejected = edit(args.native, target, "set", "CUSTOM_MULTI", ["A", "B"])
            check(rejected["exit_code"] != 0 and digest(target.read_bytes()) == original_bytes,
                  "unqualified v2.3 multivalue write accepted")
        # Fresh original with empty fields. Unpatched TagLib's nominal success
        # must be refused by independent validation, not published.
        fresh = folder / ("fresh-" + source.name)
        shutil.copyfile(source, fresh)
        transaction = staged_edit(args.native, fresh, "set", "TITLE", ["Verified edit"],
                                  args.ffmpeg, args.ffprobe)
        check(transaction["published"] == (not lost_empty), f"{name}: staged result {transaction}")
        results[name] = {"native_empty_loss": lost_empty, "before": before, "after_first_edit": after,
                         "repeated_edits": edits, "staged_write": transaction,
                         "audio_signature": audio}
    # Malformed native comments must be preserved or rejected, not quietly
    # normalized. Test fixture parser detects the lost raw entry.
    folder = disposable(root / "malformed")
    target = folder / "malformed.flac"
    shutil.copyfile(sources["flac"], target)
    rewrite_fixture_layout(target, malformed=True)
    outcome = staged_edit(args.native, target, "set", "TITLE", ["Rejected malformed edit"],
                          args.ffmpeg, args.ffprobe)
    check(not outcome["published"], "malformed native comment loss published")
    results["malformed_comment"] = outcome
    folder = disposable(root / "conflicting-group")
    conflict = folder / "conflicting.flac"
    shutil.copyfile(sources["flac"], conflict)
    conflict_fields = [(k, v) for k, v in FIELDS if v] + [("PLAYBACK_GROUP", "Conflicting group")]
    add_flac_metadata(conflict, conflict_fields, COVERS)
    before = snapshot(conflict)
    check(len(before["fields"]["PLAYBACK_GROUP"]) == 2, "conflict fixture")
    result = staged_edit(args.native, conflict, "set", "TITLE", ["Unrelated edit"],
                         args.ffmpeg, args.ffprobe)
    check(result["published"] and snapshot(conflict)["fields"]["PLAYBACK_GROUP"] ==
          before["fields"]["PLAYBACK_GROUP"], "conflicting raw group values were changed")
    results["conflicting_group"] = result
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", required=True, type=lambda p: str(Path(p).resolve()))
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--ffprobe", default="ffprobe")
    parser.add_argument("--expect-empty-patched", action="store_true")
    parser.add_argument("--expect-checked-io", action="store_true")
    parser.add_argument("--padding-seconds", type=int, default=2)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not 1 <= args.padding_seconds <= 600:
        parser.error("padding-seconds must be 1–600 (disposable storage usage)")
    if args.output:
        args.output.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="ct-advanced-") as tmp:
        root = Path(tmp)
        inputs = root / "inputs"
        inputs.mkdir()
        sources = make_inputs(inputs, args.ffmpeg)
        tests = root / "tests"
        tests.mkdir()
        advanced = test_advanced(args, tests, sources)
        padding = root / "padding"
        padding.mkdir()
        padding_results = test_padding(args, padding)
        external = root / "external"
        external.mkdir()
        reference = {name: reference_edit(source, external, args.ffmpeg, args.ffprobe)
                     for name, source in sources.items()}
        for name, outcome in reference.items():
            check(outcome["audio_match"], f"Mutagen {name}: audio changed")
            check(outcome["metadata_match"], f"Mutagen {name}: unrelated metadata changed")
        evidence = {"schema_version": 1, "expected_empty_patch": args.expect_empty_patched,
                    "expected_checked_io": args.expect_checked_io,
                    "mutagen_version": mutagen.version_string, "padding_seconds": args.padding_seconds,
                    "ffmpeg_version": subprocess.check_output([args.ffmpeg, "-version"], text=True).splitlines()[0],
                    "native": advanced, "padding": padding_results, "mutagen_reference": reference}
        if args.output:
            (args.output / "advanced.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2))
            fixtures = args.output / "interop-fixtures"
            fixtures.mkdir()
            for source in sources.values():
                shutil.copyfile(source, fixtures / source.name)
            (fixtures / "expected.json").write_text(json.dumps(
                {p.name: {"snapshot": snapshot(p), "audio": audio_signature(args.ffmpeg, args.ffprobe, p),
                          "file_sha256": digest(p.read_bytes())} for p in sources.values()},
                ensure_ascii=False, indent=2))
        print(json.dumps({"native_empty_loss": advanced["flac"]["native_empty_loss"],
                          "staged_empty_edit_published": advanced["flac"]["staged_write"]["published"],
                          "padding": {k: v.get("audio_moved", v.get("published")) for k, v in padding_results.items()},
                          "mutagen_reference": {k: v["metadata_match"] for k, v in reference.items()}},
                         ensure_ascii=False))
    print("Advanced feasibility experiments passed; inspect explicit limitations.")


if __name__ == "__main__":
    main()
