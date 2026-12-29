"""Read-only comparison of GUI-edited copies of exported generated fixtures."""
import argparse
import json
from pathlib import Path

from advanced import audio_signature, expected, snapshot, semantic, digest


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("original", type=Path, help="exported interop-fixtures directory")
    p.add_argument("edited", type=Path, help="directory of copies after changing only TITLE")
    p.add_argument("--title", default="External edit")
    p.add_argument("--ffmpeg", default="ffmpeg")
    p.add_argument("--ffprobe", default="ffprobe")
    args = p.parse_args()
    manifest = json.loads((args.original / "expected.json").read_text(encoding="utf-8"))
    names = {"advanced.flac", "advanced-v3.mp3", "advanced-v4.mp3"}
    if set(manifest) != names or args.original.resolve() == args.edited.resolve():
        p.error("use exported generated fixtures and a separate edited-copy directory")
    results = {}
    for name in sorted(names):
        original, edited = args.original / name, args.edited / name
        entry = manifest[name]
        if digest(original.read_bytes()) != entry["file_sha256"]:
            p.error(f"original exported fixture changed: {name}")
        try:
            wanted = expected(entry["snapshot"], edited, "set", "TITLE", [args.title])
            actual = semantic(snapshot(edited))
            changes = {k: {"expected": wanted.get(k), "actual": actual.get(k)}
                       for k in sorted(set(wanted) | set(actual)) if wanted.get(k) != actual.get(k)}
            audio_match = audio_signature(args.ffmpeg, args.ffprobe, edited) == entry["audio"]
            results[name] = {"metadata_match": not changes, "audio_match": audio_match,
                             "differences": changes}
        except Exception as error:
            results[name] = {"metadata_match": False, "audio_match": False, "error": str(error)}
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return 0 if all(x["metadata_match"] and x["audio_match"] for x in results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
