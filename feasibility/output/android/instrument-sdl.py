#!/usr/bin/env python3
"""Diagnostic-only modification of the pinned SDL AAudio source; fail on drift."""
import pathlib, sys
root=pathlib.Path(sys.argv[1])
p=root/'src/audio/aaudio/SDL_aaudio.c'
f=root/'src/audio/aaudio/SDL_aaudiofuncs.h'
s=p.read_text()
t=f.read_text()
if 'CT_DIAGNOSTIC_R4' in s:
    assert 'CT_DIAGNOSTIC_R4' in t
    sys.exit(0)
def replace(s, old, new):
    assert s.count(old)==1, old
    return s.replace(old,new)
s=replace(s,'    SDL_AtomicInt error_callback_triggered;', '''    SDL_AtomicInt error_callback_triggered;
    // CT_DIAGNOSTIC_R4: callback-owned counters, read after stream close.
    Uint64 ct_missing, ct_events, ct_last_ns, ct_max_gap_ns;
    struct { Uint64 ns; size_t frames; } ct_trace[256];''')
s=replace(s,'    size_t old_buffer_index = hidden->callback_bytes / device->buffer_size;', '''    size_t old_buffer_index = hidden->callback_bytes / device->buffer_size;
    const Uint64 ct_now = SDL_GetTicksNS();
    if (!device->recording) {
        if (hidden->ct_last_ns) {
            Uint64 gap = ct_now - hidden->ct_last_ns;
            if (gap > hidden->ct_max_gap_ns) hidden->ct_max_gap_ns = gap;
        }
        hidden->ct_last_ns = ct_now;
    }''')
s=replace(s,'            LOGI("Audio playback underflow, missed %zu frames", (callback_bytes - size) / framesize);','''            size_t missed = (callback_bytes - size) / framesize;
            hidden->ct_missing += missed;
            if (hidden->ct_events < SDL_arraysize(hidden->ct_trace)) {
                hidden->ct_trace[hidden->ct_events].ns = ct_now;
                hidden->ct_trace[hidden->ct_events].frames = missed;
            }
            ++hidden->ct_events;''')
s=replace(s,'            ctx.AAudioStream_close(hidden->stream);\n        }','''            int ct_xruns = ctx.AAudioStream_getXRunCount(hidden->stream);
            ctx.AAudioStream_close(hidden->stream);
            if (!device->recording) {
                SDL_Log("CT_AAUDIO close missing=%llu events=%llu max_gap_ns=%llu xruns=%d close_ticks_ns=%llu",
                    (unsigned long long)hidden->ct_missing, (unsigned long long)hidden->ct_events,
                    (unsigned long long)hidden->ct_max_gap_ns, ct_xruns, (unsigned long long)SDL_GetTicksNS());
                for (Uint64 i=0; i<hidden->ct_events && i<SDL_arraysize(hidden->ct_trace); ++i) {
                    SDL_Log("CT_AAUDIO underflow ticks_ns=%llu frames=%zu",
                        (unsigned long long)hidden->ct_trace[i].ns, hidden->ct_trace[i].frames);
                }
            }
        }''')
s=replace(s,'    res = ctx.AAudioStream_requestStart(hidden->stream);','''    SDL_Log("CT_AAUDIO open capacity=%d size=%d burst=%d callback=%d ticks_ns=%llu",
        ctx.AAudioStream_getBufferCapacityInFrames(hidden->stream),
        ctx.AAudioStream_getBufferSizeInFrames(hidden->stream),
        ctx.AAudioStream_getFramesPerBurst(hidden->stream),
        ctx.AAudioStream_getFramesPerDataCallback(hidden->stream),
        (unsigned long long)SDL_GetTicksNS());
    res = ctx.AAudioStream_requestStart(hidden->stream);''')
for name in ('AAudioStream_getXRunCount','AAudioStream_getBufferSizeInFrames','AAudioStream_getFramesPerBurst'):
    t=replace(t,'SDL_PROC_UNUSED(int32_t, '+name,'SDL_PROC(int32_t, '+name)
t+='\n// CT_DIAGNOSTIC_R4\n'
p.write_text(s)
f.write_text(t)
