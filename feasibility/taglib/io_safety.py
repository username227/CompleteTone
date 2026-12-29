"""Linux feasibility-only safe write strategies, applied to generated fixtures.

TagLib renders a single insertion without mutating the file. A fixed-size
operation journals only its old metadata region. A size-changing operation
streams an entirely new layout once, without a preliminary full-file copy.
The harness uses an independent *metadata-only* preview oracle. It is not a
production format parser, transaction or public API.
"""
import argparse
import base64
import errno
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import tempfile
import time

from advanced import (FIELDS, COVERS, add_flac_metadata, audio_signature,
                      disposable, expected, make_inputs, make_padding_source,
                      rewrite_fixture_layout, semantic, snapshot)
from evaluate import check, digest

BLOCK = 1024 * 1024


def hash_file(path):
    with path.open("rb") as f:
        h = hashlib.sha256()
        for block in iter(lambda: f.read(BLOCK), b""):
            h.update(block)
    return h.hexdigest()


def exact_read(fd, pos, count):
    parts = []
    while count:
        data = os.pread(fd, min(count, BLOCK), pos)
        if not data:
            raise OSError(errno.EIO, "short source read")
        parts.append(data)
        pos += len(data)
        count -= len(data)
    return b"".join(parts)


def write_all(fd, data, pos):
    view = memoryview(data)
    while view:
        count = os.pwrite(fd, view, pos)
        if count <= 0:
            raise OSError(errno.EIO, "short write")
        pos += count
        view = view[count:]


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def identity(st):
    return [st.st_dev, st.st_ino, st.st_size]


def fingerprint(st):
    return identity(st) + [st.st_mtime_ns, st.st_ctime_ns]


def check_target(path, fd, original):
    check(identity(os.fstat(fd)) == identity(original), "target identity/length changed")
    check(identity(path.lstat()) == identity(original),
          "target path no longer names the opened regular file")


def open_target(path):
    import fcntl
    marker = path.parent / ".ct-taglib-disposable"
    check(marker.read_text() == "CompleteTone generated copies only\n", "not disposable")
    fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW)
    try:
        st = os.fstat(fd)
        check(stat.S_ISREG(st.st_mode) and st.st_nlink == 1, "unsafe target")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        check_target(path, fd, st)
        return fd, st
    except BaseException:
        os.close(fd)
        raise


def plan(native, path, op, key, values):
    result = subprocess.run([native, "--plan", str(path.parent), str(path),
                             op, key, *values], capture_output=True, check=True)
    header, data = result.stdout.split(b"\n", 1)
    start, replace, size = map(int, header.split())
    check(start >= 0 and replace >= 0 and len(data) == size, "bad plan")
    return start, replace, data


def preview(path, fd, insertion, op, key, values):
    # Read only the old metadata prefix, then inspect the original/rendered
    # metadata independently. This oracle is fixture-specific, not an engine
    # parser; TagLib is the only source of new serialized metadata.
    start, replace, new = insertion
    prefix = exact_read(fd, 0, start + replace)
    with tempfile.TemporaryDirectory(prefix="ct-preview-", dir=path.parent) as tmp:
        before = Path(tmp) / ("before" + path.suffix)
        after = Path(tmp) / ("after" + path.suffix)
        before.write_bytes(prefix)
        after.write_bytes(prefix[:start] + new)
        original, rendered = snapshot(before), snapshot(after)
        if path.suffix == ".flac":
            check(original["audio_offset"] == len(prefix) and
                  rendered["audio_offset"] == start + len(new), "plan is not metadata-only")
        else:
            def id3_end(data):
                check(data[:3] == b"ID3" and len(data) >= 10 and
                      all(x < 128 for x in data[6:10]) and not data[5] & 0x10,
                      "unsupported ID3 header/footer")
                length = 0
                for byte in data[6:10]:
                    length = (length << 7) | byte
                return 10 + length
            check(id3_end(prefix) == len(prefix) and
                  id3_end(prefix[:start] + new) == start + len(new),
                  "ID3 plan is not metadata-only")
        check(semantic(rendered) == expected(original, path, op, key, list(values)),
              "rendered metadata loses or changes unrelated data")
    return len(prefix)


def child_apply(native, path, insertion, limit=None):
    import resource
    start, replace, data = insertion
    payload = f"{start} {replace} {len(data)}\n".encode() + data
    kwargs = {}
    if limit is not None:
        def set_limit():
            signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
            resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
        kwargs["preexec_fn"] = set_limit
    result = subprocess.run([native, "--apply", str(path.parent), str(path)],
                            input=payload, capture_output=True, **kwargs)
    return {"exit_code": result.returncode, "stderr": result.stderr.decode(errors="replace")}


def journal_path(path):
    return path.with_name(path.name + ".ct-test-undo")


def prepare_journal(path, fd, st, start, replace):
    old = exact_read(fd, start, replace)
    record = {"version": 1, "identity": identity(st), "name": path.name,
              "offset": start, "length": replace, "sha256": digest(old),
              "old": base64.b64encode(old).decode("ascii")}
    content = json.dumps(record, separators=(",", ":")).encode()
    journal = journal_path(path)
    jfd = os.open(journal, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        write_all(jfd, content, 0)
        os.fsync(jfd)
    except BaseException:
        # The target has not been touched; do not leave a partial undo record.
        journal.unlink()
        raise
    finally:
        os.close(jfd)
    sync_directory(path.parent)
    return len(content)


def read_journal(path, fd):
    journal = journal_path(path)
    jfd = os.open(journal, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(jfd, "rb") as f:
        j = json.load(f)
    current = os.fstat(fd)
    check(j["version"] == 1 and j["name"] == path.name and j["identity"] == identity(current),
          "journal target mismatch")
    old = base64.b64decode(j["old"], validate=True)
    check(len(old) == j["length"] and digest(old) == j["sha256"] and
          0 <= j["offset"] <= current.st_size - len(old), "journal integrity/range mismatch")
    return j["offset"], old


def discard_journal(path):
    journal_path(path).unlink()
    sync_directory(path.parent)


def recover_fixed(path):
    fd, st = open_target(path)
    try:
        start, old = read_journal(path, fd)
        write_all(fd, old, start)
        os.fsync(fd)
        check_target(path, fd, st)
        check(exact_read(fd, start, len(old)) == old, "rollback verification failed")
        discard_journal(path)
        return {"restored_bytes": len(old), "recovered": True}
    finally:
        os.close(fd)


def fixed_edit(args, path, key, values, limit=None, leave_journal=False):
    fd, st = open_target(path)
    start_time = time.perf_counter()
    try:
        insertion = plan(args.native, path, "set", key, values)
        start, replace, data = insertion
        check(replace == len(data), "fixed edit requires exact-size plan")
        preview_bytes = preview(path, fd, insertion, "set", key, values)
        check(fingerprint(os.fstat(fd)) == fingerprint(st), "source changed before edit")
        journal_bytes = prepare_journal(path, fd, st, start, replace)
        result = child_apply(args.native, path, insertion, limit)
        outcome = dict(result, original_bytes=st.st_size, journal_bytes=journal_bytes,
                       metadata_bytes=replace, preview_bytes=preview_bytes,
                       audio_bytes_copied=0, elapsed_seconds=time.perf_counter()-start_time,
                       committed=False, journal_retained=True)
        if result["exit_code"] == 0 and exact_read(fd, start, len(data)) == data:
            os.fsync(fd)
            check_target(path, fd, st)
            if not leave_journal:
                discard_journal(path)
                outcome.update(committed=True, journal_retained=False)
        # On any failed write, keep the durable undo record. Recovery runs
        # after the failed child is gone and without its injected file limit.
        return outcome
    finally:
        os.close(fd)


def reserve(fd, size, inject=False):
    # Reserve only on a new private replacement file, not the original.
    # If unsupported, streaming can fail safely without touching original.
    if inject:
        raise OSError(errno.ENOSPC, "injected allocation failure")
    try:
        os.posix_fallocate(fd, 0, size)
        return "reserved"
    except OSError as e:
        if e.errno in (errno.EOPNOTSUPP, errno.ENOSYS, errno.EINVAL):
            return "unsupported; checked private streaming"
        raise


def stream_range(src, dst, source, dest, count, fail_after=None):
    total = 0
    while total < count:
        chunk = exact_read(src, source + total, min(BLOCK, count - total))
        if fail_after is not None and total + len(chunk) > fail_after:
            n = max(0, fail_after - total)
            if n:
                write_all(dst, chunk[:n], dest + total)
            raise OSError(errno.ENOSPC, "injected streaming failure")
        write_all(dst, chunk, dest + total)
        total += len(chunk)
    return total


def resize_edit(args, path, key, values, inject_reserve=False, fail_after=None):
    fd, st = open_target(path)
    out_fd = None
    temp = None
    published = False
    started = time.perf_counter()
    result = {"committed": False, "payload_bytes_written": 0, "original_bytes": st.st_size}
    try:
        check(not journal_path(path).exists(), "unrecovered journal")
        insertion = plan(args.native, path, "set", key, values)
        start, replace, data = insertion
        check(replace != len(data), "resize edit requires size-changing plan")
        result["preview_bytes"] = preview(path, fd, insertion, "set", key, values)
        new_size = st.st_size - replace + len(data)
        out_fd, temp_name = tempfile.mkstemp(prefix=".ct-resize-", dir=path.parent)
        temp = Path(temp_name)
        result["allocation"] = reserve(out_fd, new_size, inject_reserve)
        # One streaming pass: unchanged prefix, TagLib serialization, unchanged
        # suffix. Never copy the original file and then move its payload again.
        stream_range(fd, out_fd, 0, 0, start)
        write_all(out_fd, data, start)
        suffix = st.st_size - start - replace
        result["payload_bytes_written"] = stream_range(fd, out_fd, start + replace,
                                                       start + len(data), suffix, fail_after)
        os.ftruncate(out_fd, new_size)
        os.fchmod(out_fd, stat.S_IMODE(st.st_mode))
        check(os.fstat(out_fd).st_size == new_size and
              exact_read(out_fd, start, len(data)) == data, "replacement verification failed")
        os.fsync(out_fd)
        check_target(path, fd, st)
        check(fingerprint(os.fstat(fd)) == fingerprint(st), "original changed during rewrite")
        os.replace(temp, path)
        published = True
        result.update(committed=True, new_bytes=new_size)
        # Report an uncertain durability outcome if directory sync fails after
        # rename. Never claim original untouched once publication occurred.
        sync_directory(path.parent)
        return result
    except (OSError, AssertionError, subprocess.CalledProcessError) as e:
        result.update(error=str(e), published=published)
        if published:
            result.update(committed=False, durability_uncertain=True)
        return result
    finally:
        if out_fd is not None:
            os.close(out_fd)
        if temp is not None and not published:
            temp.unlink(missing_ok=True)
        result["elapsed_seconds"] = time.perf_counter() - started
        os.close(fd)


def test_fixed(args, root, source, fmt):
    folder = disposable(root / fmt)
    path = folder / source.name
    shutil.copyfile(source, path)
    old = snapshot(path)
    before = hash_file(path)
    inode = path.stat().st_ino
    # Original fixtures have available padding; for MP3 Mutagen supplies
    # padding and TagLib retains total length on short edits.
    result = fixed_edit(args, path, "TITLE", ["Fixed edit"])
    check(result["committed"] and path.stat().st_ino == inode, "fixed edit not in-place")
    check(semantic(snapshot(path)) == expected(old, path, "set", "TITLE", ["Fixed edit"]),
          "fixed semantic mismatch")
    check(audio_signature(args.ffmpeg, args.ffprobe, path) ==
          audio_signature(args.ffmpeg, args.ffprobe, source), "fixed audio mismatch")
    # Recover the exact original bytes after a child partial write. A second
    # fresh generated copy is used solely for the destructive test.
    shutil.copyfile(source, path)
    start, replace, data = plan(args.native, path, "set", "TITLE", ["Partial write"])
    check(replace == len(data), "fault plan not fixed")
    failed = fixed_edit(args, path, "TITLE", ["Partial write"], limit=start + replace // 2)
    check(failed["exit_code"] != 0 and failed["journal_retained"], "short write reported success")
    recovery = recover_fixed(path)
    check(hash_file(path) == before, "partial-write recovery did not restore exact bytes")
    # Simulate a process ending after successful write but before journal
    # retirement by retaining the prepared record; reopen to recover.
    unfinished = fixed_edit(args, path, "TITLE", ["Unfinished edit"], leave_journal=True)
    check(not unfinished["committed"] and unfinished["journal_retained"], "missing undo record")
    recover_fixed(path)
    check(hash_file(path) == before, "unfinished edit recovery mismatch")
    return {"success": result, "short_write": failed, "recovery": recovery,
            "unfinished_recovered": True}


def test_resize(args, root, source, padding):
    folder = disposable(root / ("padding-" + str(padding)))
    path = folder / "resize.flac"
    shutil.copyfile(source, path)
    add_flac_metadata(path, FIELDS, COVERS)
    rewrite_fixture_layout(path, padding)
    baseline = snapshot(path)
    before_hash = hash_file(path)
    before_audio = audio_signature(args.ffmpeg, args.ffprobe, path)
    value = ["x" * 16000]
    # Exact failures before publication, including preallocation and partial
    # payload failure. Injection is labeled; no claim of a physically full fs.
    allocation = resize_edit(args, path, "TITLE", value, inject_reserve=True)
    check(not allocation["committed"] and hash_file(path) == before_hash, "allocation failure changed original")
    injected = resize_edit(args, path, "TITLE", value, fail_after=1024)
    check(not injected["committed"] and hash_file(path) == before_hash, "stream failure changed original")
    result = resize_edit(args, path, "TITLE", value)
    check(result["committed"] and semantic(snapshot(path)) ==
          expected(baseline, path, "set", "TITLE", value), f"resize mismatch: {result}")
    check(result["payload_bytes_written"] == baseline["size_bytes"] - baseline["audio_offset"],
          "payload not streamed exactly once")
    check(audio_signature(args.ffmpeg, args.ffprobe, path) == before_audio, "resize audio mismatch")
    # Direct stock-style insert, on a *new disposable* file, with actual
    # RLIMIT_FSIZE. The corrected library must report a write failure.
    direct = folder / "direct-failure.flac"
    shutil.copyfile(source, direct)
    add_flac_metadata(direct, FIELDS, COVERS)
    rewrite_fixture_layout(direct, padding)
    insertion = plan(args.native, direct, "set", "TITLE", value)
    low = child_apply(args.native, direct, insertion, direct.stat().st_size)
    check(low["exit_code"] != 0, "TagLib falsely reported successful expansion")
    return {"success": result, "allocation_failure": allocation,
            "stream_failure": injected, "direct_write_failure": low}


def test_mp3_resize(args, root, source, fmt):
    folder = disposable(root / ("resize-" + fmt))
    path = folder / source.name
    shutil.copyfile(source, path)
    baseline = snapshot(path)
    before = hash_file(path)
    before_audio = audio_signature(args.ffmpeg, args.ffprobe, path)
    value = ["x" * 16000]
    start, replace, rendered = plan(args.native, path, "set", "TITLE", value)
    check(start == 0 and len(rendered) > replace, "expected MP3 tag growth")
    suffix = path.stat().st_size - replace
    allocation = resize_edit(args, path, "TITLE", value, inject_reserve=True)
    check(not allocation["committed"] and hash_file(path) == before, "MP3 reservation changed original")
    streaming = resize_edit(args, path, "TITLE", value, fail_after=1024)
    check(not streaming["committed"] and hash_file(path) == before, "MP3 stream failure changed original")
    result = resize_edit(args, path, "TITLE", value)
    check(result["committed"] and result["payload_bytes_written"] == suffix,
          f"MP3 resize failed: {result}")
    check(semantic(snapshot(path)) == expected(baseline, path, "set", "TITLE", value),
          "MP3 resize metadata mismatch")
    check(audio_signature(args.ffmpeg, args.ffprobe, path) == before_audio, "MP3 resize audio mismatch")
    return {"success": result, "allocation_failure": allocation, "stream_failure": streaming}


def test_reject_malformed(args, root, source):
    folder = disposable(root / "malformed-plan")
    path = folder / "malformed.flac"
    shutil.copyfile(source, path)
    rewrite_fixture_layout(path, 2048, malformed=True)
    before = hash_file(path)
    fd, st = open_target(path)
    try:
        insertion = plan(args.native, path, "set", "TITLE", ["Not published"])
        try:
            preview(path, fd, insertion, "set", "TITLE", ["Not published"])
        except AssertionError:
            check(hash_file(path) == before, "malformed original changed")
            return {"refused": True}
        raise AssertionError("malformed plan accepted")
    finally:
        os.close(fd)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--native", required=True, type=lambda x: str(Path(x).resolve()))
    p.add_argument("--ffmpeg", default="ffmpeg")
    p.add_argument("--ffprobe", default="ffprobe")
    p.add_argument("--padding-seconds", type=int, default=2)
    p.add_argument("--output", type=Path)
    args = p.parse_args()
    if not 1 <= args.padding_seconds <= 600:
        p.error("padding seconds must be between 1 and 600")
    if args.output:
        args.output.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="ct-io-safety-") as tmp:
        root = Path(tmp)
        inputs = root / "inputs"
        inputs.mkdir()
        sources = make_inputs(inputs, args.ffmpeg)
        tests = root / "tests"
        tests.mkdir()
        fixed = {name: test_fixed(args, tests, path, name) for name, path in sources.items()}
        large = root / "large"
        large.mkdir()
        source = make_padding_source(large, args.ffmpeg, args.padding_seconds)
        # Add sufficient padding with large audio to demonstrate actual
        # metadata-only undo size versus encoded audio size.
        large_fixed = large / "large-fixed.flac"
        shutil.copyfile(source, large_fixed)
        add_flac_metadata(large_fixed, FIELDS, COVERS)
        rewrite_fixture_layout(large_fixed, 2048)
        fixed["large_flac"] = test_fixed(args, tests, large_fixed, "large-flac")
        # Stock TagLib would reclaim excessive existing padding, forcing a
        # needless payload relocation even when all metadata fits.
        excess = large / "excess-padding.flac"
        shutil.copyfile(source, excess)
        add_flac_metadata(excess, FIELDS, COVERS)
        rewrite_fixture_layout(excess, 1100000)
        fixed["excess_padding_flac"] = test_fixed(args, tests, excess, "excess-padding")
        resize = {str(padding): test_resize(args, tests, source, padding) for padding in (0, 8)}
        resize.update({name: test_mp3_resize(args, tests, source, name)
                       for name, source in sources.items() if name.startswith("mp3")})
        evidence = {"schema_version": 1, "padding_seconds": args.padding_seconds,
                    "fixed": fixed, "resize": resize,
                    "malformed": test_reject_malformed(args, tests, sources["flac"])}
        if args.output:
            (args.output / "io-safety.json").write_text(json.dumps(evidence, indent=2))
        print(json.dumps({"fixed": {k: v["success"]["journal_bytes"] for k, v in fixed.items()},
                          "resize": {k: v["success"]["payload_bytes_written"] for k,v in resize.items()},
                          "short_write_reported": True, "malformed_refused": True}))
    print("Checked I/O and no-full-copy routine edit experiments passed.")


if __name__ == "__main__":
    main()
