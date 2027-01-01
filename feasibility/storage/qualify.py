#!/usr/bin/env python3
"""Storage-only feasibility measurements. Never accept an existing work directory."""
import argparse
import concurrent.futures
import hashlib
import json
import os
import platform
import random
import shutil
import stat
import subprocess
import sys
import time
import uuid
from pathlib import Path

BLOCK = 65536
SCHEMA = 1
TITLE = "CompleteTone synthetic storage fixture"
ARTIST = "Synthetic fixture"
RATE = 192000
CHANNELS = 2
FRAME_BYTES = 8
PCM_BYTES_PER_SECOND = RATE * FRAME_BYTES


def block(i):
    return hashlib.shake_256(("CompleteTone-storage-v1:%d" % i).encode()).digest(BLOCK)


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda: f.read(256 * 1024), b""):
            h.update(b)
    return h.hexdigest()


def checked(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def call(args, timeout=120):
    p = subprocess.run([str(v) for v in args], stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=timeout)
    if p.returncode:
        raise RuntimeError("command failed (%d): %s" %
                           (p.returncode, p.stderr.decode(errors="replace")[-1000:]))
    return p.stdout


def new_root(parent):
    # Never reuse a directory, even if it looks like a previous test directory.
    parent = parent.resolve(strict=True)
    checked(parent.is_dir(), "parent must be a directory")
    root = parent / ("ct-storage-" + uuid.uuid4().hex)
    root.mkdir(mode=0o700, exist_ok=False)
    return root


def create_payload(root, blocks):
    path = root / "payload.raw"
    h = hashlib.sha256()
    hashes = []
    with path.open("xb") as f:
        for i in range(blocks):
            b = block(i)
            hashes.append(hashlib.sha256(b).hexdigest())
            h.update(b)
            f.write(b)
        f.flush()
        os.fsync(f.fileno())
    return {"size": blocks * BLOCK, "sha256": h.hexdigest(), "blocks": hashes}


def create_media(root, ffmpeg):
    # Synthetic PCM data only, deliberately low amplitude. No audio playback.
    # Use a deterministic 48 kHz 16-bit stereo source, 10 seconds.
    import wave
    import struct
    wav = root / "source.wav"
    with wave.open(str(wav), "wb") as w:
        w.setparams((2, 2, 48000, 0, "NONE", "not compressed"))
        for j in range(10):
            w.writeframes(b"".join(struct.pack("<hh", (i * 37 + j) % 4096 - 2048,
                                               (i * 71 + j) % 4096 - 2048)
                                    for i in range(48000)))
    # Small generated RGB PNG; independently preserved by the metadata oracle.
    import zlib
    def png_chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff))
    cover = root / "cover.png"
    with cover.open("xb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", struct.pack(">IIBBBBB", 32, 32, 8, 2, 0, 0, 0))
                + png_chunk(b"IDAT", zlib.compress(b"".join(b"\x00" + bytes([x, y, 128] * 32)
                                                          for x, y in [(j*7, j*3) for j in range(32)])))
                + png_chunk(b"IEND", b""))
    flac = root / "tagged.flac"
    call([ffmpeg, "-nostdin", "-v", "error", "-n", "-i", wav, "-i", cover,
          "-map", "0:a", "-map", "1:v", "-c:v", "copy", "-disposition:v", "attached_pic",
          "-metadata", "title=" + TITLE, "-metadata", "artist=" + ARTIST,
          "-metadata", "album=Storage qualification", "-c:a", "flac", flac])
    return {p.name: {"size": p.stat().st_size, "sha256": digest(p)}
            for p in (wav, flac, cover)}


def create_bundle(root, blocks, ffmpeg=None):
    payload = create_payload(root, blocks)
    media = create_media(root, ffmpeg) if ffmpeg else {}
    m = {"schema": SCHEMA, "block_bytes": BLOCK, "payload": payload,
         "media": media}
    with (root / "manifest.json").open("x", encoding="utf-8") as f:
        json.dump(m, f, indent=2)
    return m


def safe_file(path):
    s = path.lstat()
    checked(stat.S_ISREG(s.st_mode) and s.st_nlink == 1, "not a private regular file")
    return path


def timed(fn):
    t = time.perf_counter()
    result = fn()
    return result, time.perf_counter() - t


def stats(samples):
    a = sorted(samples)
    def q(p):
        return a[min(len(a)-1, int(p * (len(a)-1)))] * 1000
    return {"count": len(a), "p50_ms": q(.5), "p95_ms": q(.95), "max_ms": a[-1]*1000}


def sequential(path, expect, chunk):
    h = hashlib.sha256()
    n, lat = 0, []
    started = time.perf_counter()
    with safe_file(path).open("rb", buffering=0) as f:
        while True:
            b, elapsed = timed(lambda: f.read(chunk))
            if not b:
                break
            h.update(b)
            n += len(b)
            lat.append(elapsed)
    seconds = time.perf_counter() - started
    checked(n == expect["size"] and h.hexdigest() == expect["sha256"],
            "sequential byte integrity mismatch")
    return {"bytes": n, "seconds": seconds, "MiB_s": n / 1048576 / max(seconds, 1e-9),
            "read_latency": stats(lat), "chunk_bytes": chunk,
            "max_read_stall_seconds": max(lat),
            "chunk_pcm_seconds": chunk / PCM_BYTES_PER_SECOND}


def random_reads(path, expect, count=128):
    rng = random.Random(11010)
    lat, opens = [], []
    for i in range(24):
        f, t = timed(lambda: safe_file(path).open("rb", buffering=0))
        opens.append(t)
        f.close()
    with safe_file(path).open("rb", buffering=0) as f:
        for _ in range(count):
            i = rng.randrange(len(expect["blocks"]))
            t = time.perf_counter()
            f.seek(i * BLOCK)
            b = f.read(BLOCK)
            lat.append(time.perf_counter() - t)
            checked(len(b) == BLOCK and hashlib.sha256(b).hexdigest() == expect["blocks"][i],
                    "random seek/read mismatch")
        f.seek(expect["size"])
        checked(f.read(1) == b"", "EOF mismatch")
    return {"open_latency": stats(opens), "seek_read_latency": stats(lat),
            "block_bytes": BLOCK}


def small_files(root, count):
    catalog = root / "catalog"
    catalog.mkdir()
    for i in range(count):
        folder = catalog / ("%03d" % (i // 100))
        if i % 100 == 0:
            folder.mkdir()
        with (folder / ("%05d.fixture" % i)).open("xb") as f:
            f.write(("fixture:%d" % i).encode())
    def scan():
        paths = sorted(catalog.glob("*/*.fixture"))
        checked(len(paths) == count, "enumeration lost entries")
        total = sum(p.stat().st_size for p in paths)
        checked(total == sum(len("fixture:%d" % i) for i in range(count)), "stat mismatch")
        return total
    size, sec = timed(scan)
    return scan, {"files": count, "stat_bytes": size, "seconds": sec,
                  "files_per_second": count / max(sec, 1e-9)}


def replacement(root):
    # Two exclusively created disposable files only; replace never touches media.
    original = root / "replace.original"
    staged = root / "replace.staged"
    old, new = b"old fixture\n", b"new fixture\n" * 65536
    with original.open("xb") as f:
        f.write(old)
    with staged.open("xb") as f:
        f.write(new)
        f.flush()
        _, sync = timed(lambda: os.fsync(f.fileno()))
    checked(original.read_bytes() == old, "original changed before commit")
    _, rename = timed(lambda: os.replace(staged, original))
    checked(original.read_bytes() == new and not staged.exists(), "replacement mismatch")
    directory_sync = "unsupported"
    if hasattr(os, "O_DIRECTORY"):
        try:
            fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
                directory_sync = "accepted"
            finally:
                os.close(fd)
        except OSError as e:
            directory_sync = "errno:%s" % e.errno
    return {"file_fsync_seconds": sync, "replace_seconds": rename,
            "directory_fsync": directory_sync, "power_loss_proven": False}


def media_tests(root, m, args):
    flac = root / "tagged.flac"
    for name, record in m["media"].items():
        checked(digest(safe_file(root / name)) == record["sha256"], "media fixture mismatch")
    report = {}
    if args.ffmpeg:
        def pcm(p):
            return hashlib.sha256(call([args.ffmpeg, "-nostdin", "-v", "error", "-i", p,
                                        "-map", "0:a:0", "-c:a", "pcm_s16le",
                                        "-f", "s16le", "-"])).hexdigest()
        oracle = pcm(root / "source.wav")
        decoded, elapsed = timed(lambda: pcm(flac))
        checked(decoded == oracle, "lossless decode mismatch")
        report["ffmpeg_cli"] = {"pcm_sha256": decoded, "wall_seconds": elapsed}
    if args.taglib:
        def inspect(p):
            return json.loads(call([args.taglib, "inspect", p]))
        before, elapsed = timed(lambda: inspect(flac))
        props = before["fields"]
        checked(props["TITLE"] == [TITLE] and props["ARTIST"] == [ARTIST],
                "TagLib expected metadata mismatch")
        checked(before["pictures"] and before["pictures"][0]["size"] == (root / "cover.png").stat().st_size,
                "embedded artwork missing")
        report["taglib"] = {"inspect_wall_seconds": elapsed, "read": before, "batch": {}}
        batch = root / "metadata-batch"
        batch.mkdir()
        paths = []
        for i in range(16):
            path = batch / ("%02d.flac" % i)
            with path.open("xb") as f, flac.open("rb") as src:
                shutil.copyfileobj(src, f)
            paths.append(path)
        for mode in ("read-basic", "read-full", "read-artwork", "read-technical"):
            data = json.loads(call([args.taglib, mode, *paths]))
            checked(data["units"] == len(paths) and data["failed_files"] == 0,
                    "metadata batch failed")
            report["taglib"]["batch"][mode] = data
        if args.native:
            checked(args.ffmpeg, "native tag edit requires FFmpeg PCM oracle")
            copy = root / "edit.flac"
            with copy.open("xb") as f, flac.open("rb") as src:
                shutil.copyfileobj(src, f)
            (root / ".ct-taglib-disposable").write_text("CompleteTone generated copies only\n")
            _, elapsed = timed(lambda: call([args.native, root, copy, "set", "TITLE", "Edited fixture"]))
            after = inspect(copy)
            expected = dict(props)
            expected["TITLE"] = ["Edited fixture"]
            checked(after["fields"] == expected and after["pictures"] == before["pictures"]
                    and after["unsupported"] == before["unsupported"]
                    and all(after["technical"][k] == before["technical"][k] for k in
                            ("sample_rate_hz", "channels", "duration_ms")), "metadata preservation mismatch")
            checked(pcm(copy) == oracle and digest(flac) == m["media"]["tagged.flac"]["sha256"],
                    "original or edited audio changed")
            report["taglib"]["edit_wall_seconds"] = elapsed
    if args.provider:
        data, elapsed = timed(lambda: call([args.provider, flac]))
        report["native_provider"] = json.loads(data)
        checked(report["native_provider"]["title"] == TITLE, "provider metadata mismatch")
        checked(report["native_provider"]["pcm_sha256"] == oracle, "provider PCM mismatch")
        report["native_provider"]["wall_seconds"] = elapsed
    return report


def run(args):
    root = new_root(args.parent)
    report = {"schema": SCHEMA, "environment": {"platform": platform.platform(),
              "python": platform.python_version(), "access": args.access,
              "cache": "uncontrolled; freshly written; subsequent reads may be warm",
              "revision": os.environ.get("GITHUB_SHA"), "fixture_directory": root.name},
              "failures": [], "cases": {}}
    def case(name, fn):
        try:
            report["cases"][name] = fn()
        except Exception as e:
            report["failures"].append({"case": name, "error": str(e)})
    try:
        m = create_bundle(root, args.mib * 16, args.ffmpeg)
        payload = root / "payload.raw"
        for chunk in (4096, BLOCK, 262144):
            case("sequential_%d" % chunk, lambda c=chunk: sequential(payload, m["payload"], c))
        case("random", lambda: random_reads(payload, m["payload"]))
        scan, result = small_files(root, args.files)
        report["cases"]["enumeration"] = result
        def concurrent_case():
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                reader = pool.submit(sequential, payload, m["payload"], BLOCK)
                scans = pool.submit(scan)
                return {"reader": reader.result(), "scan_bytes": scans.result(),
                        "note": "overlap attempted; scheduling not guaranteed"}
        case("concurrent_scan_read", concurrent_case)
        case("safe_replace", lambda: replacement(root))
        if m["media"]:
            case("media", lambda: media_tests(root, m, args))
        checked(digest(payload) == m["payload"]["sha256"], "final payload mismatch")
    except Exception as e:
        report["failures"].append({"case": "setup_or_final", "error": str(e)})
    # Never overwrite reports, including via a symlink.
    with args.output.open("x", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    print(json.dumps({"fixture_directory": str(root), "failures": report["failures"],
                      "report": str(args.output)}))
    return bool(report["failures"])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--parent", type=Path, required=True, help="existing writable parent; creates random new child")
    p.add_argument("--output", type=Path, required=True, help="new JSON file; never overwritten")
    p.add_argument("--access", required=True, help="local/direct NAS/SMB/SSHFS/etc; owner supplied label")
    p.add_argument("--mib", type=int, default=32)
    p.add_argument("--files", type=int, default=1000)
    p.add_argument("--ffmpeg", help="optional fixture generator and decode oracle (absolute or PATH)")
    p.add_argument("--taglib", type=Path, help="existing ct_taglib_probe")
    p.add_argument("--native", type=Path, help="existing ct_taglib_native_probe")
    p.add_argument("--provider", type=Path, help="ct_storage_provider")
    a = p.parse_args()
    if not 1 <= a.mib <= 256 or not 1 <= a.files <= 10000:
        p.error("bounded fixtures: 1–256 MiB and 1–10000 files")
    if (a.taglib or a.native or a.provider) and not a.ffmpeg:
        p.error("media probes require --ffmpeg")
    if a.native and not a.taglib:
        p.error("--native requires --taglib")
    if os.path.lexists(a.output):
        p.error("report exists")
    for name in ("taglib", "native", "provider"):
        path = getattr(a, name)
        if path:
            setattr(a, name, path.resolve(strict=True))
    return run(a)


if __name__ == "__main__":
    sys.exit(main())
