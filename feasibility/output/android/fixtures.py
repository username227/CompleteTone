#!/usr/bin/env python3
"""Package identical, deterministic non-musical low-amplitude PCM for both backends."""
import argparse
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from evaluate import fixture, sha

CASES = [
    ("cd", "s16", 16, 44100, 2, 3),
    ("48k", "s16", 16, 48000, 2, 3),
    ("96k-24", "s32", 24, 96000, 2, 3),
    ("96k-full32", "s32", 32, 96000, 2, 3),
    ("192k-full32", "s32", 32, 192000, 2, 3),
    ("float48", "f32", 32, 48000, 2, 3),
    ("mono48", "s16", 16, 48000, 1, 3),
    ("route48", "s16", 16, 48000, 2, 20),
    ("sustained48", "s16", 16, 48000, 2, 60),
]

def generate(root):
    root.mkdir(parents=True, exist_ok=True)
    rows = []
    for name, fmt, bits, rate, channels, duration in CASES:
        a, b, data, split, frames = fixture(root, (name, fmt, bits, rate, channels), duration)
        rows.append(dict(name=name, format=fmt, bits=bits, rate=rate, channels=channels,
                         seconds=duration, frames=frames, split=split, sha256=sha(data),
                         first=a.name, second=b.name))
    (root/"manifest.json").write_text(json.dumps(rows, indent=2) + "\n")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    generate(parser.parse_args().root)
