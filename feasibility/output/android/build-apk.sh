#!/usr/bin/env bash
# Reproducible dependency versions; signing uses an explicitly test-only key.
set -euo pipefail
root=$(cd "$(dirname "$0")" && pwd)
out=$(realpath -m "${1:-build/android-qualification}")
sdk=${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}
: "${sdk:?Set ANDROID_HOME to an Android SDK}"
ndk=${CT_ANDROID_NDK:-"$sdk/ndk/28.2.13676358"}
tools="$sdk/build-tools/35.0.0"
jar="$sdk/platforms/android-35/android.jar"
for p in "$ndk/build/cmake/android.toolchain.cmake" "$jar" "$tools/aapt2" "$tools/d8" "$tools/zipalign" "$tools/apksigner"; do
    test -f "$p" || { echo "Missing pinned Android SDK component: $p" >&2; exit 1; }
done
grep -Eq 'Pkg.Revision[[:space:]]*=[[:space:]]*28\.2\.13676358' "$ndk/source.properties"
mkdir -p "$out"
cmake -S "$root/.." -B "$out/native" -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DBUILD_TESTING=OFF -DCT_OUTPUT_ANDROID_APP=ON \
  -DCMAKE_TOOLCHAIN_FILE="$ndk/build/cmake/android.toolchain.cmake" \
  -DANDROID_ABI=arm64-v8a -DANDROID_PLATFORM=android-26 -DANDROID_STL=c++_static
# Fail before packaging if the pinned SDL Android build omitted AAudio.
grep -Fq '/src/audio/aaudio/SDL_aaudio.c' "$out/native/build.ninja"
python3 "$root/instrument-sdl.py" "$out/native/_deps/ct_sdl-src"
cmake --build "$out/native" --target ct_android_sdl ct_android_miniaudio --parallel "${CT_ANDROID_JOBS:-4}"
# SDL Java files must come from the exact same hash-verified archive as SDL3.so.
sdl="$out/native/_deps/ct_sdl-src/android-project/app/src/main/java"
test -f "$sdl/org/libsdl/app/SDLActivity.java"
stage=$(mktemp -d "$out/package.XXXXXX")
trap 'rm -rf "$stage"' EXIT
mkdir -p "$stage"/{classes,dex,assets,lib/arm64-v8a}
python3 "$root/fixtures.py" "$stage/assets"
python3 "$root/test_fixtures.py" "$stage/assets"
cp -L "$out/native/libct_android_sdl.so" "$out/native/libct_android_miniaudio.so" "$stage/lib/arm64-v8a/"
sdl_so=$(find "$out/native/_deps/ct_sdl-build" -name libSDL3.so -print -quit)
test -n "$sdl_so"
cp -L "$sdl_so" "$stage/lib/arm64-v8a/libSDL3.so"
# Confirm JNI entry points and generic SDL Java bootstrap are exported.
nm="$ndk/toolchains/llvm/prebuilt/linux-x86_64/bin/llvm-nm"
for suffix in SDL MA; do
    case "$suffix" in SDL) lib=ct_android_sdl;; MA) lib=ct_android_miniaudio;; esac
    "$nm" -D --defined-only "$stage/lib/arm64-v8a/lib$lib.so" > "$stage/$lib.symbols"
    for method in nativeRun nativeArm nativeCancel; do
        grep -F "Java_org_completetone_qualification_QualificationActivity_${method}${suffix}" "$stage/$lib.symbols"
    done
done
"$nm" -D --defined-only "$stage/lib/arm64-v8a/libSDL3.so" > "$stage/sdl.symbols"
grep -F 'JNI_OnLoad' "$stage/sdl.symbols"
mapfile -d '' sources < <(find "$sdl" "$root/java" -name '*.java' -print0 | sort -z)
javac -encoding UTF-8 -source 8 -target 8 -classpath "$jar" -d "$stage/classes" "${sources[@]}"
(cd "$stage/classes" && jar cf "$stage/classes.jar" .)
"$tools/d8" --min-api 26 --lib "$jar" --output "$stage/dex" "$stage/classes.jar"
"$tools/aapt2" link -I "$jar" --manifest "$root/AndroidManifest.xml" \
    -A "$stage/assets" -o "$stage/base.apk"
python3 - "$stage" <<'PY'
import pathlib, sys, zipfile
p=pathlib.Path(sys.argv[1])
with zipfile.ZipFile(p/'base.apk','a') as z:
    for path in sorted((p/'dex').glob('classes*.dex')):
        z.write(path,path.name,compress_type=zipfile.ZIP_DEFLATED)
    for path in sorted((p/'lib').rglob('*.so')):
        z.write(path,path.relative_to(p).as_posix(),compress_type=zipfile.ZIP_STORED)
PY
"$tools/zipalign" -P 16 -f 4 "$stage/base.apk" "$stage/aligned.apk"
key=${CT_ANDROID_TEST_KEYSTORE:-"$out/qualification-test.jks"}
if [ ! -f "$key" ]; then
    keytool -genkeypair -keystore "$key" -storepass android -keypass android \
      -alias qualification -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=CompleteTone qualification test"
fi
apk="$out/CompleteTone-qualification-arm64.apk"
"$tools/apksigner" sign --ks "$key" --ks-pass pass:android --key-pass pass:android \
  --ks-key-alias qualification --out "$apk" "$stage/aligned.apk"
"$tools/apksigner" verify --verbose "$apk"
"$tools/zipalign" -c -P 16 4 "$apk"
"$tools/aapt2" dump badging "$apk" > "$out/apk-info.txt"
grep -F "package: name='org.completetone.qualification'" "$out/apk-info.txt"
grep -F "native-code: 'arm64-v8a'" "$out/apk-info.txt"
python3 - "$apk" <<'PY'
import json,sys,zipfile
with zipfile.ZipFile(sys.argv[1]) as z:
    assert z.testzip() is None
    names=set(z.namelist())
    required={'classes.dex','AndroidManifest.xml','assets/manifest.json',
              'lib/arm64-v8a/libSDL3.so','lib/arm64-v8a/libct_android_sdl.so',
              'lib/arm64-v8a/libct_android_miniaudio.so'}
    assert required <= names, required-names
    for row in json.loads(z.read('assets/manifest.json')):
        assert all('assets/'+row[key] in names for key in ('first','second'))
PY
sha256sum "$apk" | sed "s|$out/||" > "$out/SHA256SUMS"
cat "$out/SHA256SUMS"
