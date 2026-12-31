# Android AAudio qualification APK (0.11.9)

Owner-run test application, not the production player. It uses the same pinned
SDL3 3.4.0 and miniaudio 0.11.23 transport, deterministic synthetic PCM generator,
callback statistics and strict library geometry validation as the desktop probes.
Both select AAudio explicitly; there is no automatic backend fallback. SDL's
pinned Java Activity/JNI bootstrap runs the test on its dedicated thread; native
Android controls select one test at a time. No network, storage, media-library,
microphone, or Bluetooth connection permissions are requested. The app does not
change device routing, mixer settings or system volume.

## Build

Requires Linux, JDK (javac, jar, keytool), CMake, Ninja, Python 3, Android SDK
platform 35, build-tools 35.0.0, and NDK 28.2.13676358. Install the SDK components
with sdkmanager if not present; use the standard Android SDK license procedure.
Set ANDROID_HOME, then from the repository root:

```sh
bash feasibility/output/android/build-apk.sh build/android-qualification
```

The existing experimental GCC CI lane builds, signs, checks APK inventory,
alignment and signature, runs fixture assertions and uploads the
`android-qualification-arm64` artifact. Native code targets API 26+ on arm64 (SDL AAudio itself requires API 27+).
Dependency archives are the same hash-pinned inputs as the desktop probes.
A fresh local/CI test keystore is generated if missing; the APK is debuggable
for report retrieval. Build procedure/dependencies are reproducible, not a
claim of byte-identical APKs across toolchains or fresh signing keys.
Never distribute the test key as a production key. Reinstalling an APK signed
by a different key requires uninstalling the earlier test app; export its
report before doing so.

### Revision 2 (driver identity correction)

The first owner run on Android 17 refused SDL before opening playback.
SDL 3.4.0 advertises its AAudio driver as `AAudio`, whereas the qualification
interface uses `aaudio`. Its selector matches without regard to case; our
original post-init identity check incorrectly required the lowercase string.
Revision 2 requests and validates the exact pinned bootstrap identity, reports
both the normalized backend and raw `native_backend_name`, and reports
requested, expected, selected, hint and compiled drivers on initialization or
identity failures. The APK build also checks that AAudio is in SDL's build
graph. No alternate driver is accepted and no PCM geometry check is relaxed.
Package v2 logs its version in new report rows. A new CI test key is expected
to require uninstall of the previous build; preserve the previous report
before removing it.

## Owner procedure

Download the signed APK artifact, verify SHA256SUMS, install with
`adb install CompleteTone-qualification-arm64.apk`, and open **CompleteTone
Qualification**. Nothing plays until the owner confirms low-volume physical
output and presses Run. Stop playback with Cancel; leaving the Activity pauses
and cancels the trial. Avoid backgrounding during tests; for route transitions,
disconnect/reconnect the peripheral while the app remains in the foreground.

1. Set the Android output route to the built-in speaker, turn DSP off, stop
   unrelated playback. Note the route/DSP condition in the app. Select 48k,
   256 frames and strict matching. Run SDL3 then miniaudio. If strict mode
   refuses a format, retain the refusal and separately repeat with strict
   matching disabled (diagnostic only).
2. Repeat CD, 96k-24, 96k-full32, 192k-full32, float48 and mono48. Each uses
   identical SHA-256-checked low-amplitude fixtures for both candidates.
   Full-32 vs effective-24 precision is deliberately differentiated.
3. Repeat miniaudio 48k with exclusive requested. SDL3 has no generic
   exclusive request; the control is unavailable for SDL. An accepted
   request does not establish granted exclusive ownership. Repeat shared
   mode afterward. Never silently count a refusal as a successful playback.
4. Repeat baseline and precision cases with wired/USB and Bluetooth routes
   as available, then with ViPER4Android enabled. Bluetooth codec/DSP/OS
   mixing may intentionally change samples. Record audible playback,
   interruptions, and the active codec independently.
5. The 20-second route48 test allows an external disconnect/reconnect.
   Run each candidate under identical conditions, preserve route events and
   refusal/timeouts, and reopen after return to verify fresh-session recovery.
   The 60-second sustained48 test measures callback behavior over a longer
   workload. Repeat each measurement; use comparable period hints and
   conditions, not single-run rankings.

The report is append-only JSONL in internal app storage. Share saved report
as text from the app, or export directly (no root needed for this debug APK):

```sh
adb shell run-as org.completetone.qualification cat files/qualification.jsonl > android-qualification.jsonl
```

For a long trial, independently capture available platform diagnostics
while the app is playing:

```sh
adb shell dumpsys media.aaudio > aaudio-during.txt
adb shell dumpsys media.audio_flinger > audio-flinger-during.txt
adb shell dumpsys audio > audio-routing-during.txt
```

These commands may expose unrelated streams, so review before sharing.
Platform dumps vary by OS/vendor; missing fields are unknown, not a pass.
Record hearing/not hearing playback separately. Device inventory snapshots
and Android device-added/removed events are not evidence of the specific
stream's actual routed device. The report's exclusive-granted and actual
AAudio xrun fields are deliberately null; only library callback timing,
requested exclusive mode, and observed native-boundary geometry are
available through the unmodified libraries' common probe interface.
Platform dumps or a separately qualified native instrumentation path are
needed to establish actual AAudio sharing/performance/device/xruns.
The report cannot prove delivered PCM, physical rate, bit-perfect DAC output,
or uninterrupted delivery. Process CPU/PSS include Java and Android app
work; peak RSS is a process-lifetime high-water mark across trials, not
per-backend memory. For a fair independent peak comparison, restart the
app between candidate trials and retain reports. Do not treat EOF padding
or callback gaps as measured device xruns.

CI package checks are not on-device runtime qualification. The [0.11.9
completion record](../../../docs/checkpoints/0.11.9-comparative-device-output-qualification.md)
records the owner results, selected recommendation and remaining gates.

### r3 conventional AAudio comparison

Conventional shared AAudio is selected by default. SDL uses its Android low-latency hint set to false; miniaudio uses its conservative performance profile (AAudio NONE). Uncheck conventional to repeat the original low-latency tests. Exclusive is unavailable in conventional mode. The report records the requested performance mode, not the actual platform route. Verify AudioFlinger mixer/effect chains during playback. Optional bounded background playback removes the Activity's explicit pause cancellation; SDL/Android lifecycle behavior still needs device verification. Destruction and manual cancellation remain enabled. Strict geometry checks are unchanged. Non-root effect compatibility remains unqualified.

### r4 buffering diagnosis

Automatic (period 0) removes the SDL sample-frames hint; explicit 128–8192 options remain. miniaudio receives zero for automatic. The APK build applies a diagnostic-only patch to pinned SDL: CT_AAUDIO logcat open geometry, close xrun count, missing frames, maximum native callback gap and first 256 underrun timestamps (SDL ticks; correlate with close_ticks_ns). Counters include startup/tail; no callback logging or allocation is added. Recovery resets are not separately instrumented; use uninterrupted sessions for comparison. No change to PCM or strict geometry. JSONL still reports application-level counters, not native underruns. Capture unfiltered logcat and export JSONL. This patch is not a production dependency decision.

### r4 owner completion

CI #24 built and verified the r4 APK. On the owner's Moto g84 5G /
Android 17 speaker, conventional SDL3 automatic buffering selected
1922-frame SDL periods and 3844-frame AAudio capacity; two full
sustained48 runs and one explicit 8192 run were audibly smooth.
The internal logs located all recorded SDL missing frames at startup/
shutdown; AAudio xruns at close were zero. ViPERDSP was active in the
automatic mixer snapshot. These do not demonstrate exact DAC samples
or universal device behavior. The completed comparative feasibility
scope recommends SDL3 for consolidated adoption; no further comparative
listening trial is required by 0.11.9. The remaining production gates
are recorded in the completion record, including background and
device/format transitions, actual capture and other routes.

To retrieve diagnostic evidence, run after a trial:
```sh
adb logcat -d -v threadtime | grep 'CT_AAUDIO' > sdl3-buffer-diagnostics.txt
adb shell run-as org.completetone.qualification cat files/qualification.jsonl > android-qualification-r4.jsonl
```
The JSONL xrun field remains null; native measurements are in the
CT_AAUDIO log. Avoid comparing partial logs or cancelled rows as full
successes. Retain only necessary sanitized evidence when sharing.
