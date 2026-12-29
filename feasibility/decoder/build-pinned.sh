#!/usr/bin/env bash
# Native configure/Make build; no implicit downloads by an opted-out module.
set -euo pipefail
if [[ $# != 1 && $# != 2 ]]; then echo "usage: $0 NEW_BUILD_DIRECTORY [verified archive]" >&2; exit 2; fi
mkdir -p "$(dirname "$1")"
mkdir "$1"
root=$(realpath "$1")
archive="$root/ffmpeg.tar.gz"
if [[ $# == 2 ]]; then cp -- "$2" "$archive"; else
  curl --fail --location --retry 3 https://github.com/FFmpeg/FFmpeg/archive/refs/tags/n7.1.6.tar.gz -o "$archive"
fi
echo "49aad8687dbbe198ddedff319716fc6e2bbff34e8ed20b633c6ff174abaabc90  $archive" | sha256sum -c -
tar -xzf "$archive" -C "$root"
cd "$root/FFmpeg-n7.1.6"
# Deliberately disable external autodetection and optional GPL/nonfree code.
# This is an experimental subset, not the final codec coverage or build flags.
./configure --cc="${CC:-cc}" --prefix="$root/install" --disable-autodetect --disable-everything \
  --disable-programs --disable-doc --disable-network --disable-avdevice --disable-avfilter \
  --disable-swscale --disable-postproc --disable-x86asm --enable-shared --disable-static \
  --enable-protocol=file \
  --enable-demuxer=flac,mp3,mov,aac,wav,aiff,ogg,wv,ape,matroska,asf,tta,caf \
  --enable-decoder=flac,mp3,mp3float,aac,aac_fixed,alac,vorbis,opus,wavpack,ape,tta,wmav1,wmav2,pcm_s16le,pcm_s24le,pcm_s32le,pcm_s16be,pcm_s24be,pcm_s32be,pcm_f32le,pcm_f64le,pcm_f32be,pcm_f64be,pcm_u8 \
  --enable-parser=flac,mpegaudio,aac,vorbis,opus --disable-stripping
make -j"${CT_FFMPEG_JOBS:-4}"
make install
