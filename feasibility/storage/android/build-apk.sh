#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "$0")" && pwd)
out=$(realpath -m "${1:-build/storage-android}")
sdk=${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}
: "${sdk:?Set ANDROID_HOME}"
tools="$sdk/build-tools/35.0.0"
jar="$sdk/platforms/android-35/android.jar"
mkdir -p "$out"
stage=$(mktemp -d "$out/package.XXXXXX")
trap 'rm -rf "$stage"' EXIT
mkdir -p "$stage"/{classes,dex,assets}
python3 - "$root" "$stage/assets" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0,str(Path(sys.argv[1]).parent))
from qualify import create_bundle
create_bundle(Path(sys.argv[2]),128)
PY
javac -encoding UTF-8 -source 8 -target 8 -classpath "$jar" -d "$stage/classes" \
    "$root/java/org/completetone/storage/StorageActivity.java"
(cd "$stage/classes" && jar cf "$stage/classes.jar" .)
"$tools/d8" --min-api 26 --lib "$jar" --output "$stage/dex" "$stage/classes.jar"
"$tools/aapt2" link -I "$jar" --manifest "$root/AndroidManifest.xml" -A "$stage/assets" -o "$stage/base.apk"
python3 - "$stage" <<'PY'
import sys,zipfile
from pathlib import Path
p=Path(sys.argv[1])
with zipfile.ZipFile(p/'base.apk','a') as z:
    for f in sorted((p/'dex').glob('classes*.dex')):
        z.write(f,f.name,compress_type=zipfile.ZIP_DEFLATED)
PY
"$tools/zipalign" -f 4 "$stage/base.apk" "$stage/aligned.apk"
key="$out/storage-test.jks"
if [ ! -f "$key" ]; then
    keytool -genkeypair -keystore "$key" -storepass android -keypass android -alias qualification \
        -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=CompleteTone storage test"
fi
apk="$out/CompleteTone-storage-qualification.apk"
"$tools/apksigner" sign --ks "$key" --ks-pass pass:android --key-pass pass:android \
    --ks-key-alias qualification --out "$apk" "$stage/aligned.apk"
"$tools/apksigner" verify --verbose "$apk"
"$tools/zipalign" -c 4 "$apk"
"$tools/aapt2" dump badging "$apk" > "$out/apk-info.txt"
grep -F "package: name='org.completetone.storage'" "$out/apk-info.txt"
python3 - "$apk" <<'PY'
import hashlib,json,sys,zipfile
with zipfile.ZipFile(sys.argv[1]) as z:
    assert z.testzip() is None
    assert {'classes.dex','AndroidManifest.xml','assets/manifest.json','assets/payload.raw'} <= set(z.namelist())
    m=json.loads(z.read('assets/manifest.json'))['payload']
    payload=z.read('assets/payload.raw')
    assert len(payload)==m['size'] and hashlib.sha256(payload).hexdigest()==m['sha256']
PY
(cd "$out" && sha256sum CompleteTone-storage-qualification.apk > SHA256SUMS)
