"""Linux fixture-only qualification of the approved interim write policy.

Use TagLib's existing single-insertion plan and the independent metadata
oracle. No persistent journal or full-file backup. Never use on user media.
The legacy io_safety experiment remains regression evidence, not the policy.
"""
import argparse
import errno
import json
import os
from pathlib import Path
import resource
import shutil
import signal
import stat
import struct
import subprocess
import tempfile
import time

from mutagen import MutagenError

from advanced import (FIELDS, COVERS, add_flac_metadata, audio_signature,
                      disposable, expected, make_inputs, make_padding_source,
                      rewrite_fixture_layout, semantic, snapshot)
from evaluate import check
from io_safety import (BLOCK, check_target, exact_read, fingerprint, hash_file,
                       open_target, plan, preview, reserve, sync_directory,
                       write_all)

# Deliberate resource bound for this fixture harness only, not a product limit.
MAX_TEST_METADATA = 32 * 1024 * 1024
UNSUPPORTED = {errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS}
TITLE = "TITLE"


def attributes(fd):
    st = os.fstat(fd)
    try:
        xattrs = {key: os.getxattr(fd, key) for key in os.listxattr(fd)}
    except OSError as e:
        if e.errno not in UNSUPPORTED:
            raise
        xattrs = None  # Provider reports no xattr capability.
    return (st.st_uid, st.st_gid, stat.S_IMODE(st.st_mode), xattrs)


def apply_attributes(fd, attr, st, preserve_mtime):
    uid, gid, mode, xattrs = attr
    current = os.fstat(fd)
    if (current.st_uid, current.st_gid) != (uid, gid):
        os.fchown(fd, uid, gid)
    os.fchmod(fd, mode)
    if xattrs is not None:
        existing = set(os.listxattr(fd))
        for name in existing - xattrs.keys():
            os.removexattr(fd, name)
        for name, value in xattrs.items():
            if name not in existing or os.getxattr(fd, name) != value:
                os.setxattr(fd, name, value)
    # ACL and chmod can interact; verify the final effective attributes.
    if attributes(fd) != attr:
        raise OSError(errno.EIO, "replacement attributes did not match source")
    os.utime(fd, ns=(st.st_atime_ns,
                     st.st_mtime_ns if preserve_mtime else os.fstat(fd).st_mtime_ns))
    if preserve_mtime and os.fstat(fd).st_mtime_ns != st.st_mtime_ns:
        raise OSError(errno.EIO, "replacement mtime preservation failed")


def verify_source(path, fd, st, unchanged=True):
    check_target(path, fd, st)
    check(os.fstat(fd).st_nlink == 1, "source link count changed")
    if unchanged:
        check(fingerprint(os.fstat(fd)) == fingerprint(st), "source changed since plan")


def error_detail(exc):
    return {"error": str(exc) or type(exc).__name__,
            "errno": getattr(exc, "errno", None)}


def injected(stage, fault):
    if fault == stage:
        raise OSError(errno.EIO, "injected " + stage)
    if fault == "cancel_" + stage:
        raise KeyboardInterrupt("cooperative cancellation at " + stage)
    if fault == "kill_" + stage:
        os.kill(os.getpid(), signal.SIGKILL)


def limited_write(fd, data, start):
    """Actual kernel short write/EFBIG, on this generated fixture only."""
    old_limit = resource.getrlimit(resource.RLIMIT_FSIZE)
    old_signal = signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    try:
        resource.setrlimit(resource.RLIMIT_FSIZE, (start + len(data) // 2, old_limit[1]))
        write_all(fd, data, start)
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, old_limit)
        signal.signal(signal.SIGXFSZ, old_signal)


def inplace_edit(path, fd, st, attr, insertion, fault, preserve_mtime, result):
    start, replace, new = insertion
    old = exact_read(fd, start, replace)
    verify_source(path, fd, st)
    result.update(strategy="in_place", metadata_undo_bytes=len(old),
                  audio_bytes_copied=0, persistent_journal=False)
    attempted = False
    try:
        injected("before_write", fault)
        attempted = True
        if fault == "actual_short_write":
            limited_write(fd, new, start)
        elif fault in ("cancel_partial", "kill_partial", "rollback_failure"):
            # A real partial overwrite before delivering cancellation/death.
            write_all(fd, new[:max(1, len(new)//2)], start)
            if fault == "rollback_failure":
                raise OSError(errno.EIO, "injected write failure before rollback")
            injected("partial", fault)
        else:
            write_all(fd, new, start)
        injected("verify", fault)
        check(exact_read(fd, start, replace) == new, "in-place metadata differs")
        verify_source(path, fd, st, unchanged=False)
        check(attributes(fd) == attr, "in-place attributes changed")
        if preserve_mtime:
            os.utime(fd, ns=(st.st_atime_ns, st.st_mtime_ns))
            check(os.fstat(fd).st_mtime_ns == st.st_mtime_ns, "mtime was not preserved")
        injected("sync", fault)
        os.fsync(fd)
        result["committed"] = True
    except (OSError, AssertionError, KeyboardInterrupt) as exc:
        result.update(error_detail(exc), cancelled=isinstance(exc, KeyboardInterrupt))
        if not attempted:
            result["original_not_written_by_operation"] = True
            return
        # Retain only the old metadata in RAM, and restore on caught failures.
        # No promise of recovery if the process dies or the storage is lost.
        try:
            verify_source(path, fd, st, unchanged=False)
            if fault == "rollback_failure":
                raise OSError(errno.EIO, "injected rollback failure")
            if fault == "actual_short_write":
                result["partial_metadata_observed"] = exact_read(fd, start, replace) != old
            write_all(fd, old, start)
            check(exact_read(fd, start, replace) == old, "rollback readback mismatch")
            os.utime(fd, ns=(st.st_atime_ns, st.st_mtime_ns))
            verify_source(path, fd, st, unchanged=False)
            check(attributes(fd) == attr and os.fstat(fd).st_mtime_ns == st.st_mtime_ns,
                  "rollback attributes or mtime differ")
            os.fsync(fd)
            result.update(original_unchanged=True, restored=True)
        except (OSError, AssertionError, KeyboardInterrupt) as undo_error:
            result.update(recovery_unconfirmed=True, rollback_error=str(undo_error))


def copy_range(src, dst, start, dest, count, fault):
    copied = 0
    while copied < count:
        chunk = exact_read(src, start+copied, min(BLOCK, count-copied))
        if fault in ("stream_enospc", "cancel_stream", "kill_stream"):
            part = min(1024, len(chunk))
            write_all(dst, chunk[:part], dest+copied)
            if fault == "stream_enospc":
                raise OSError(errno.ENOSPC, "injected payload write failure")
            injected("stream", fault)
        write_all(dst, chunk, dest+copied)
        copied += len(chunk)
    return copied


def replacement_edit(path, fd, st, attr, insertion, fault, preserve_mtime, result, reserve_space):
    start, replace, new = insertion
    size = st.st_size - replace + len(new)
    out = None
    temp = None
    published = False
    result.update(strategy="replace", published=False)
    try:
        out, name = tempfile.mkstemp(prefix=".ct-policy-", dir=path.parent)
        temp = Path(name)
        injected("reserve", fault)
        result["allocation"] = reserve(out, size) if reserve_space else "reservation disabled for test"
        prefix = exact_read(fd, 0, start)
        write_all(out, prefix, 0)
        write_all(out, new, start)
        payload = st.st_size - start - replace
        result["audio_bytes_copied"] = copy_range(fd, out, start+replace,
                                                  start+len(new), payload, fault)
        injected("truncate", fault)
        os.ftruncate(out, size)
        injected("validate", fault)
        if fault == "corrupt_metadata":
            # Corrupt the actual candidate after staging, not the plan.
            write_all(out, bytes([prefix[0] ^ 0xff]) if prefix else bytes([new[0] ^ 0xff]), 0)
        check(result["audio_bytes_copied"] == payload and
              os.fstat(out).st_size == size and
              exact_read(out, 0, start+len(new)) == prefix+new,
              "replacement length/metadata readback mismatch")
        # The complete actual metadata prefix equals the independently
        # validated plan. Do not reread the entire audio in the edit path.
        injected("attributes", fault)
        apply_attributes(out, attr, st, preserve_mtime)
        injected("sync", fault)
        os.fsync(out)
        replacement_identity = fingerprint(os.fstat(out))
        # Close before publication; never retry a failed close on Linux.
        closing, out = out, None
        os.close(closing)
        injected("close", fault)  # deterministic failure at close boundary
        if fault == "source_changed":
            os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
        verify_source(path, fd, st)
        check(attributes(fd) == attr, "source attributes changed")
        check(fingerprint(temp.lstat()) == replacement_identity, "private replacement changed")
        injected("publish", fault)
        # Do not unlink original. A single same-filesystem atomic replace is
        # the sole publication operation. A final path race remains possible.
        os.replace(temp, path)
        published = True
        result.update(published=True, new_bytes=size)
        injected("directory_sync", fault)
        sync_directory(path.parent)
        result["committed"] = True
    except (OSError, AssertionError, KeyboardInterrupt) as exc:
        result.update(error_detail(exc), cancelled=isinstance(exc, KeyboardInterrupt),
                      published=published)
        if published:
            result["durability_uncertain"] = True
        else:
            result["source_not_replaced"] = True
    finally:
        if out is not None:
            closing, out = out, None
            try:
                os.close(closing)
            except OSError as exc:
                result["cleanup_error"] = str(exc)
        if temp is not None and not published:
            try:
                temp.unlink(missing_ok=True)
            except OSError as exc:
                result["cleanup_error"] = str(exc)


def edit(args, path, values, fault=None, preserve_mtime=False, reserve_space=True, op="set", key=TITLE,
         render_plan=None, expected_snapshot=None):
    """Private fixture probe; per-item outcome is truthful even on refusal."""
    fd = None
    result = {"committed": False, "published": False}
    started = time.perf_counter()
    try:
        fd, st = open_target(path)
        verify_source(path, fd, st)
        attr = attributes(fd)
        insertion = render_plan(path) if render_plan else plan(args.native, path, op, key, values)
        start, replace, new = insertion
        check(start+replace <= st.st_size and max(start+replace, start+len(new))
              <= MAX_TEST_METADATA, "fixture plan out of bounds")
        result["preview_bytes"] = preview(path, fd, insertion, op, key, values, expected_snapshot)
        verify_source(path, fd, st)
        if replace == len(new):
            inplace_edit(path, fd, st, attr, insertion, fault, preserve_mtime, result)
        else:
            replacement_edit(path, fd, st, attr, insertion, fault, preserve_mtime, result, reserve_space)
    except (OSError, AssertionError, ValueError, struct.error, MutagenError, subprocess.CalledProcessError, KeyboardInterrupt) as exc:
        result.update(error_detail(exc), cancelled=isinstance(exc, KeyboardInterrupt))
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError as exc:
                if result["committed"]:
                    result.update(committed=False, durability_uncertain=True)
                result["source_close_error"] = str(exc)
        result["elapsed_seconds"] = time.perf_counter()-started
    return result


def prepare(source, root, name):
    folder = disposable(root / name)
    dest = folder / source.name
    shutil.copyfile(source, dest)
    return dest


def install_attributes(path):
    """Exercise mode, user xattr and a real named ACL when supported."""
    os.chmod(path, 0o666)
    os.utime(path, ns=(1700000000000000000, 1700000001000000000))
    caps = {}
    with path.open("rb") as f:
        fd = f.fileno()
        for name, value in (
            ("user.ct-test", b"native\x00attribute\xff"),
            # Linux ACL xattr version 2, with a named user entry, mask and
            # owner/group/other entries. Use mapped UID in sandbox.
            ("system.posix_acl_access", struct.pack("<I", 2) + b"".join(
                struct.pack("<HHI", tag, perm, uid) for tag, perm, uid in
                ((1, 6, 0xffffffff), (2, 4, os.getuid()), (4, 6, 0xffffffff),
                 (16, 6, 0xffffffff), (32, 6, 0xffffffff))))):
            try:
                os.setxattr(fd, name, value)
                check(os.getxattr(fd, name) == value, "fixture xattr not installed")
                caps[name] = "tested"
            except OSError as exc:
                if exc.errno not in UNSUPPORTED:
                    raise
                caps[name] = "unsupported on fixture filesystem"
    return caps


def attrs_of(path):
    with path.open("rb") as f:
        return attributes(f.fileno())


def verify_success(args, path, source, before, value, result):
    check(result["committed"], f"edit failed: {result}")
    check(semantic(snapshot(path)) == expected(before, path, "set", TITLE, value),
          "metadata changed unexpectedly")
    check(audio_signature(args.ffmpeg, args.ffprobe, path) ==
          audio_signature(args.ffmpeg, args.ffprobe, source), "audio changed")


def test_fixed(args, root, source, name):
    path = prepare(source, root, "fixed-"+name)
    baseline = snapshot(path)
    before = hash_file(path)
    caps = install_attributes(path)
    attr = attrs_of(path)
    st = path.stat()
    result = edit(args, path, ["Fixed edit"], preserve_mtime=True)
    verify_success(args, path, source, baseline, ["Fixed edit"], result)
    check(result["strategy"] == "in_place" and path.stat().st_ino == st.st_ino and
          result["audio_bytes_copied"] == 0 and result["persistent_journal"] is False,
          "not an in-place edit")
    check(attrs_of(path) == attr and path.stat().st_mtime_ns == st.st_mtime_ns,
          "fixed attributes")
    failures = {}
    for fault in ("actual_short_write", "cancel_partial", "verify", "sync"):
        shutil.copyfile(source, path)
        failed = edit(args, path, ["Partial edit"], fault)
        check(not failed["committed"] and failed.get("restored") and hash_file(path) == before,
              f"rollback failed ({fault}): {failed}")
        check(attrs_of(path) == attr, "rollback attributes")
        if fault == "actual_short_write":
            check(failed["errno"] == errno.EFBIG and failed["partial_metadata_observed"],
                  f"not actual partial write/file limit: {failed}")
        failures[fault] = failed
    check(not list(path.parent.glob(".ct-policy-*")) and
          not list(path.parent.glob("*.ct-test-undo")), "unexpected temporary file")
    return {"success": result, "attribute_capabilities": caps, "failures": failures}


def test_replace(args, root, source, name):
    path = prepare(source, root, "replace-"+name)
    baseline, before = snapshot(path), hash_file(path)
    caps = install_attributes(path)
    attr = attrs_of(path)
    st = path.stat()
    value = ["x"*16000]
    failures = {}
    for fault in ("reserve", "stream_enospc", "cancel_stream", "truncate", "validate",
                  "attributes", "sync", "close", "publish", "corrupt_metadata", "source_changed"):
        failed = edit(args, path, value, fault)
        check(not failed["committed"] and not failed["published"] and
              hash_file(path) == before and path.stat().st_ino == st.st_ino and attrs_of(path) == attr,
              f"original not preserved ({fault}): {failed}")
        check(not list(path.parent.glob(".ct-policy-*")), "temporary leaked on caught error")
        if fault == "source_changed":
            check(path.stat().st_mtime_ns != st.st_mtime_ns and
                  failed["source_not_replaced"] and not failed.get("original_unchanged"),
                  "outside change not reported accurately")
            os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
        failures[fault] = failed
    result = edit(args, path, value, preserve_mtime=True)
    verify_success(args, path, source, baseline, value, result)
    check(result["strategy"] == "replace" and path.stat().st_ino != st.st_ino and
          attrs_of(path) == attr and path.stat().st_mtime_ns == st.st_mtime_ns,
          "replacement did not preserve attributes")
    # Exact suffix-byte count comes from the plan on the marked source copy.
    check(result["audio_bytes_copied"] == st.st_size - result["preview_bytes"],
          "payload copied more/less than once")
    return {"success": result, "attribute_capabilities": caps, "failures": failures}


def batch_edit(args, items, cancelled):
    """Stop opening new items on cancellation; never undo preceding commits."""
    results = []
    stopped = False
    for path, value, fault in items:
        stopped = stopped or cancelled()
        if stopped:
            results.append({"committed": False, "cancelled_before_start": True})
            continue
        outcome = edit(args, path, value, fault)
        results.append(outcome)
        stopped = bool(outcome.get("cancelled"))
    return results


def test_special(args, root, source, growth):
    results = {}
    for name, src, fault, value in (
        ("rollback_failure", source, "rollback_failure", ["Partial edit"]),
        ("directory_sync", growth, "directory_sync", ["x"*16000])):
        path = prepare(src, root, name)
        result = edit(args, path, value, fault)
        check(not result["committed"], "uncertain outcome reported success")
        if name == "rollback_failure":
            check(result.get("recovery_unconfirmed"), "rollback failure hidden")
        else:
            check(result.get("published") and result.get("durability_uncertain"), "publication hidden")
            check(semantic(snapshot(path)) == expected(snapshot(src), path, "set", TITLE, value),
                  "published replacement invalid")
        results[name] = result
    for name, src, fault, value in (
        ("kill_inplace", source, "kill_partial", ["Interrupted edit"]),
        ("kill_replacement", growth, "kill_stream", ["x"*16000])):
        path = prepare(src, root, name)
        before = hash_file(path)
        pid = os.fork()
        if pid == 0:
            edit(args, path, value, fault)
            os._exit(77)
        _, status = os.waitpid(pid, 0)
        check(os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL, "child was not killed")
        if name == "kill_inplace":
            check(hash_file(path) != before and path.stat().st_size == src.stat().st_size,
                  "expected an actual interrupted metadata write")
            offset = snapshot(src)["audio_offset"]
            with src.open("rb") as original, path.open("rb") as actual:
                original.seek(offset)
                actual.seek(offset)
                check(original.read() == actual.read(), "in-place interruption changed audio")
            results[name] = {"metadata_changed": True, "audio_unchanged": True,
                             "automatic_recovery": False}
        else:
            check(hash_file(path) == before, "killed replacement damaged original")
            leftovers = list(path.parent.glob(".ct-policy-*"))
            check(len(leftovers) == 1, "missing partial replacement")
            results[name] = {"original_unchanged": True, "private_orphan": True}
            # Only the fixture harness deliberately removes a known orphan.
            leftovers[0].unlink()
    # Conservative refusal: don't silently detach a hard link or follow symlink.
    path = prepare(growth, root, "links")
    original = hash_file(path)
    hard = path.with_name("hard.flac")
    os.link(path, hard)
    result = edit(args, path, ["x"*16000])
    check(not result["committed"] and hash_file(hard) == original and path.stat().st_nlink == 2,
          "hard link changed")
    hard.unlink()
    symlink = path.with_name("symlink.flac")
    symlink.symlink_to(path.name)
    rejected = edit(args, symlink, ["x"*16000])
    check(not rejected["committed"] and hash_file(path) == original, "symlink modified")
    results["links"] = {"hard_link_refused": True, "symlink_refused": True}
    path = prepare(source, root, "malformed")
    rewrite_fixture_layout(path, malformed=True)
    before = hash_file(path)
    result = edit(args, path, ["Rejected malformed edit"])
    check(not result["committed"] and not result["published"] and hash_file(path) == before,
          "malformed comment loss permitted")
    results["malformed"] = result
    # Per-file outcomes; cancellation leaves previously committed files alone.
    first, second, third, fourth = [prepare(growth, root, "batch-"+str(i)) for i in range(4)]
    cancellation = iter((False, False, True))
    ok, failed, cancelled, skipped = batch_edit(args, [(first, ["x"*16000], None),
        (second, ["x"*16000], "stream_enospc"), (third, ["x"*16000], None),
        (fourth, ["x"*16000], None)],
        lambda: next(cancellation))
    third_hash = hash_file(third)
    check(ok["committed"] and not failed["committed"] and hash_file(second) == hash_file(growth)
          and cancelled["cancelled_before_start"] and skipped["cancelled_before_start"]
          and third_hash == hash_file(growth) and hash_file(fourth) == third_hash, "batch outcome mismatch")
    check(not any(list(p.parent.glob(".ct-policy-*")) for p in (first, second, third, fourth)), "batch leaked temp")
    results["batch"] = {"committed": 1, "failed": 1, "cancelled_before_start": 2}
    return results


def test_real_disk_full(args, root, growth):
    """Only fill a private, empty, explicitly mounted <=16 MiB tmpfs."""
    root = root.resolve()
    check(root.is_mount() and not list(root.iterdir()), "requires empty dedicated mount")
    check(subprocess.check_output(["stat", "-f", "-c", "%T", str(root)], text=True).strip() == "tmpfs",
          "refusing non-tmpfs filesystem")
    st = os.statvfs(root)
    check(2*1024*1024 <= st.f_blocks*st.f_frsize <= 16*1024*1024, "unsafe mount capacity")
    path = prepare(growth, root, "disk-full")
    before, baseline = hash_file(path), path.stat()
    filler = root/"filler"
    with filler.open("xb") as f:
        # Leave at most 32 KiB free for a replacement much larger than that.
        v = os.statvfs(root)
        os.posix_fallocate(f.fileno(), 0, (v.f_bavail-8)*v.f_frsize)
        try:
            results = {}
            for use_reserve in (True, False):
                result = edit(args, path, ["x"*16000], reserve_space=use_reserve)
                check(not result["committed"] and not result["published"] and
                      result.get("errno") == errno.ENOSPC and hash_file(path) == before and
                      path.stat().st_ino == baseline.st_ino, f"real disk-full failure: {result}")
                check(not list(path.parent.glob(".ct-policy-*")), "disk-full temp leaked")
                results["reservation" if use_reserve else "streaming"] = result
            return results
        finally:
            filler.unlink()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--native", required=True, type=lambda x: str(Path(x).resolve()))
    p.add_argument("--ffmpeg", default="ffmpeg")
    p.add_argument("--ffprobe", default="ffprobe")
    p.add_argument("--output", type=Path)
    p.add_argument("--isolated-full-fs", type=Path)
    p.add_argument("--padding-seconds", type=int, default=2)
    args = p.parse_args()
    check(1 <= args.padding_seconds <= 600, "fixture duration out of range")
    if args.output:
        args.output.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="ct-write-policy-") as d:
        root = Path(d)
        inp = root/"inputs"
        inp.mkdir()
        sources = make_inputs(inp, args.ffmpeg)
        noise = make_padding_source(inp, args.ffmpeg, args.padding_seconds)
        growth = inp/"growth.flac"
        shutil.copyfile(noise, growth)
        add_flac_metadata(growth, FIELDS, COVERS)
        rewrite_fixture_layout(growth, 0)
        fixed = {name: test_fixed(args, root, src, name) for name, src in sources.items()}
        padded = inp/"padded.flac"
        shutil.copyfile(growth, padded)
        rewrite_fixture_layout(padded, 1100000)
        fixed["flac_excess_padding"] = test_fixed(args, root, padded, "flac_excess_padding")
        expansions = {"flac": growth, **{n: s for n,s in sources.items() if n.startswith("mp3")}}
        resize = {name: test_replace(args, root, src, name) for name, src in expansions.items()}
        evidence = {"schema_version": 1, "fixed": fixed, "replacement": resize,
                    "special": test_special(args, root, sources["flac"], growth),
                    "real_disk_full": test_real_disk_full(args, args.isolated_full_fs, growth)
                        if args.isolated_full_fs else "not run (no dedicated mount provided)"}
        if args.output:
            (args.output/"write-policy.json").write_text(json.dumps(evidence, indent=2))
        print(json.dumps({"fixed": list(fixed), "replacement": list(resize),
                          "special": evidence["special"],
                          "real_disk_full": evidence["real_disk_full"]}, indent=2))
    print("Interim write-policy feasibility tests passed.")


if __name__ == "__main__":
    main()
