#!/usr/bin/env bash
# Test-only AAC/MP4 encoder, separate from the reduced candidate decoder.
set -euo pipefail
if [[ $# != 2 ]]; then echo "usage: $0 NEW_BUILD_DIRECTORY VERIFIED_ARCHIVE" >&2; exit 2; fi
archive=$(realpath "$2")
echo "49aad8687dbbe198ddedff319716fc6e2bbff34e8ed20b633c6ff174abaabc90  $archive" | sha256sum -c -
mkdir -p "$(dirname "$1")"
mkdir "$1"
root=$(realpath "$1")
tar -xzf "$archive" -C "$root"
cd "$root/FFmpeg-n7.1.6"
# Statically linked FFmpeg components prevent mixing their ABI with the
# candidate or distro libraries. Only native AAC/MP4 fixture output is needed.
./configure --cc="${CC:-cc}" --disable-autodetect --disable-everything \
  --disable-doc --disable-network --disable-avdevice --disable-swscale --disable-postproc \
  --disable-x86asm --disable-ffplay --disable-ffprobe --enable-ffmpeg --enable-avfilter \
  --enable-protocol=file --enable-demuxer=pcm_s16le --enable-decoder=pcm_s16le \
  --enable-encoder=aac --enable-muxer=mp4 \
  --enable-filter=abuffer,abuffersink,aformat,anull,aresample,atrim \
  --disable-shared --enable-static
make -j"${CT_FFMPEG_JOBS:-4}" ffmpeg
./ffmpeg -hide_banner -h muxer=mp4 | grep -F -- '-movie_timescale'
