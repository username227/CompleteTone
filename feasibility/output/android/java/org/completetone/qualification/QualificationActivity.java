package org.completetone.qualification;

import android.app.AlertDialog;
import android.content.Intent;
import android.media.AudioDeviceCallback;
import android.media.AudioDeviceInfo;
import android.media.AudioManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Debug;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.widget.*;
import org.json.*;
import org.libsdl.app.SDLActivity;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.concurrent.LinkedBlockingQueue;

/** Owner-run AAudio feasibility tool, not a music player. */
public final class QualificationActivity extends SDLActivity {
    private static native String nativeRunSDL(String f,int r,int c,int p,byte[] a,byte[] b,boolean strict,boolean exclusive,boolean conventional);
    private static native String nativeRunMA(String f,int r,int c,int p,byte[] a,byte[] b,boolean strict,boolean exclusive,boolean conventional);
    private static native void nativeArmSDL();
    private static native void nativeArmMA();
    private static native void nativeCancelSDL();
    private static native void nativeCancelMA();

    private final LinkedBlockingQueue<Trial> queue = new LinkedBlockingQueue<>();
    private final Object eventLock = new Object();
    private JSONArray events = new JSONArray();
    private volatile boolean busy, closing, ready;
    private JSONArray cases;
    private Spinner candidate, fixture, period;
    private CheckBox strict, exclusive, consent, conventional, background;
    private EditText route;
    private Button start, stop, share;
    private TextView result, state;
    private AudioManager audio;
    private final AudioDeviceCallback deviceCallback = new AudioDeviceCallback() {
        @Override public void onAudioDevicesAdded(AudioDeviceInfo[] devices) { event("added",devices); }
        @Override public void onAudioDevicesRemoved(AudioDeviceInfo[] devices) { event("removed",devices); }
    };
    private static final class Trial {
        final JSONObject fixture;
        final boolean ma, strict, exclusive, conventional;
        final int period;
        final String route;
        Trial(JSONObject f,boolean m,boolean s,boolean e,int p,String r,boolean conventional) {
            fixture=f;ma=m;strict=s;exclusive=e;period=p;route=r;this.conventional=conventional;
        }
    }
    @Override protected String[] getLibraries() {
        return new String[]{"SDL3","ct_android_sdl","ct_android_miniaudio"};
    }

    @Override protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        if(mBrokenLibraries || isFinishing()) return;
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        setVolumeControlStream(AudioManager.STREAM_MUSIC);
        audio=(AudioManager)getSystemService(AUDIO_SERVICE);
        try { cases=new JSONArray(new String(asset("manifest.json"),StandardCharsets.UTF_8)); }
        catch(Exception e) { new AlertDialog.Builder(this).setMessage("Fixture manifest unavailable: "+e)
            .setPositiveButton("Close",(d,w)->finish()).show(); return; }

        LinearLayout layout=new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        int pad=(int)(16*getResources().getDisplayMetrics().density);
        layout.setPadding(pad,pad,pad,pad);
        layout.setBackgroundColor(0xfffafafa);
        layout.setOnApplyWindowInsetsListener((v,insets)->{
            v.setPadding(pad+insets.getSystemWindowInsetLeft(),pad+insets.getSystemWindowInsetTop(),
                pad+insets.getSystemWindowInsetRight(),pad+insets.getSystemWindowInsetBottom());
            return insets;
        });
        TextView title=new TextView(this);title.setText("CompleteTone · AAudio qualification");title.setTextSize(23);
        title.setTextColor(0xff151515);layout.addView(title);
        label(layout,"Synthetic low-level noise only. Set listening volume low. No playback begins automatically.");
        candidate=spinner(layout,"Backend",new String[]{"SDL3 / AAudio","miniaudio / AAudio"});
        String[] names=new String[cases.length()];
        for(int i=0;i<names.length;i++) {
            JSONObject f=cases.optJSONObject(i);
            names[i]=f.optString("name")+" · "+f.optInt("rate")+" Hz · "+f.optInt("bits")+" bits · "+
                f.optInt("channels")+" ch · "+f.optInt("seconds")+" s";
        }
        fixture=spinner(layout,"Fixture",names);fixture.setSelection(1);
        period=spinner(layout,"Period hint (frames)",new String[]{"Automatic","128","256","512","1024","2048","4096","8192"});period.setSelection(0);
        strict=check(layout,"Require matching library format/rate/channels",true);
        exclusive=check(layout,"Request exclusive mode (miniaudio only; grant unverified)",false);
        conventional=check(layout,"Conventional shared AAudio (no low-latency request)",true);
        background=check(layout,"Allow this bounded test to continue when switching apps",false);
        conventional.setOnCheckedChangeListener((v,checked)->{if(checked)exclusive.setChecked(false);controls();});
        candidate.setOnItemSelectedListener(new android.widget.AdapterView.OnItemSelectedListener(){
            public void onItemSelected(AdapterView<?> p,View v,int pos,long id) {
                exclusive.setEnabled(pos==1&&!busy&&!conventional.isChecked());if(pos==0)exclusive.setChecked(false);
            }
            public void onNothingSelected(AdapterView<?> p){}
        });
        route=new EditText(this);route.setHint("Route / DSP condition (e.g. speaker, ViPER off)");
        route.setSingleLine(true);layout.addView(route);
        consent=check(layout,"I confirm physical audio playback at low volume",false);
        start=button(layout,"Run selected test",v->begin());
        stop=button(layout,"Cancel playback",v->cancel());stop.setEnabled(false);
        share=button(layout,"Share saved JSONL report",v->shareReport());
        state=label(layout,"Waiting for SDL runtime…");
        result=label(layout,"Results will appear here. A submission is not proof of physical fidelity.");
        result.setTextIsSelectable(true);
        ScrollView scroll=new ScrollView(this);scroll.setFillViewport(true);scroll.addView(layout);
        // Retain SDL's surface and Java bootstrap; overlay native Android controls.
        addContentView(scroll,new ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,ViewGroup.LayoutParams.MATCH_PARENT));
        audio.registerAudioDeviceCallback(deviceCallback,new Handler(Looper.getMainLooper()));
        if(ready) state.setText("Ready");
        controls();
    }
    private TextView label(LinearLayout root,String text) {
        TextView v=new TextView(this);v.setText(text);v.setTextColor(0xff202020);v.setTextSize(15);root.addView(v);return v;
    }
    private Spinner spinner(LinearLayout root,String name,String[] values) {
        label(root,name);Spinner s=new Spinner(this);
        ArrayAdapter<String> a=new ArrayAdapter<>(this,android.R.layout.simple_spinner_item,values);
        a.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);s.setAdapter(a);root.addView(s);return s;
    }
    private CheckBox check(LinearLayout root,String text,boolean checked) {
        CheckBox v=new CheckBox(this);v.setText(text);v.setChecked(checked);root.addView(v);return v;
    }
    private Button button(LinearLayout root,String text,View.OnClickListener click) {
        Button v=new Button(this);v.setText(text);v.setOnClickListener(click);root.addView(v);return v;
    }
    private void controls() {
        if(start==null)return;
        start.setEnabled(ready&&!busy&&!closing);stop.setEnabled(busy);
        candidate.setEnabled(!busy);fixture.setEnabled(!busy);period.setEnabled(!busy);
        strict.setEnabled(!busy);exclusive.setEnabled(!busy&&candidate.getSelectedItemPosition()==1&&!conventional.isChecked());
        conventional.setEnabled(!busy);background.setEnabled(!busy);
        route.setEnabled(!busy);consent.setEnabled(!busy);share.setEnabled(!busy);
    }
    private void begin() {
        if(!ready||busy||closing)return;
        if(!consent.isChecked()) {state.setText("Confirm low-volume playback first.");return;}
        boolean ma=candidate.getSelectedItemPosition()==1;
        Trial t=new Trial(cases.optJSONObject(fixture.getSelectedItemPosition()),ma,strict.isChecked(),
            ma&&exclusive.isChecked()&&!conventional.isChecked(),(period.getSelectedItemPosition()==0?0:Integer.parseInt(period.getSelectedItem().toString())),route.getText().toString(),conventional.isChecked());
        if(ma)nativeArmMA();else nativeArmSDL();
        synchronized(eventLock){events=new JSONArray();busy=true;}
        state.setText("Running "+t.fixture.optString("name")+" — "+(ma?"miniaudio":"SDL3"));
        result.setText("Playback in progress…");controls();queue.add(t);
    }
    private void cancel() {
        if(!busy)return;
        nativeCancelSDL();nativeCancelMA();
        if(state!=null)state.setText("Cancelling…");
    }
    @Override protected void onPause(){if(background==null||!background.isChecked())cancel();super.onPause();}
    @Override public void onBackPressed(){if(busy)cancel();else super.onBackPressed();}
    @Override protected void onDestroy(){
        closing=true;cancel();
        if(audio!=null)audio.unregisterAudioDeviceCallback(deviceCallback);
        queue.offer(new Trial(null,false,false,false,0,"",false));
        super.onDestroy();
    }
    // SDLActivity initializes the Java/JNI runtime and invokes main on SDLThread.
    // Exactly one candidate may run at a time; no native audio on the UI thread.
    @Override protected void main() {
        ready=true;
        runOnUiThread(()->{if(state!=null){state.setText("Ready");controls();}});
        try {
            while(!closing) {
                Trial t=queue.take();if(t.fixture==null||closing)break;
                JSONObject row=execute(t);
                String persisted;
                try {
                    synchronized(eventLock){row.put("device_events",new JSONArray(events.toString()));}
                    try(FileOutputStream out=openFileOutput("qualification.jsonl",MODE_APPEND)){
                        out.write((row.toString()+"\n").getBytes(StandardCharsets.UTF_8));
                    }
                    persisted="Saved report";
                } catch(Exception e){persisted="Report write failed: "+e;}
                busy=false;
                final String message=persisted;
                runOnUiThread(()->{if(!closing&&state!=null){
                    state.setText(message);result.setText(row.toString());controls();
                }});
            }
        } catch(InterruptedException ignored) {Thread.currentThread().interrupt();}
        finally {ready=false;}
    }
    private byte[] asset(String name) throws IOException {
        try(InputStream in=getAssets().open(name); ByteArrayOutputStream out=new ByteArrayOutputStream()){
            byte[] buf=new byte[8192];int n;
            while((n=in.read(buf))!=-1){out.write(buf,0,n);if(out.size()>32*1024*1024)throw new IOException("fixture too large");}
            return out.toByteArray();
        }
    }
    private static JSONArray ints(int[] data) {JSONArray a=new JSONArray();for(int n:data)a.put(n);return a;}
    private static JSONArray devices(AudioDeviceInfo[] list) {
        JSONArray a=new JSONArray();for(AudioDeviceInfo d:list) if(d.isSink()) {
            JSONObject obj=new JSONObject();
            try {obj.put("id",d.getId()).put("type",d.getType()).put("name",String.valueOf(d.getProductName()))
                .put("rates",ints(d.getSampleRates())).put("channels",ints(d.getChannelCounts()))
                .put("encodings",ints(d.getEncodings()));a.put(obj);}catch(JSONException ignored){}
        }return a;
    }
    private void event(String kind,AudioDeviceInfo[] list) {
        synchronized(eventLock) {
            if(!busy)return;
            try {events.put(new JSONObject().put("elapsed_ms",SystemClock.elapsedRealtime())
                .put("event",kind).put("outputs",devices(list)));}catch(JSONException ignored){}
        }
    }
    private static long pss() {Debug.MemoryInfo info=new Debug.MemoryInfo();Debug.getMemoryInfo(info);return info.getTotalPss();}
    private JSONObject execute(Trial t) {
        JSONObject row=new JSONObject();
        long startTime=SystemClock.elapsedRealtime();
        try {
            row.put("schema",1).put("app_version",getPackageManager().getPackageInfo(getPackageName(),0).versionName)
                .put("candidate",t.ma?"miniaudio":"SDL3").put("backend_requested","aaudio")
                .put("sdk",Build.VERSION.SDK_INT).put("model",Build.MODEL).put("android",Build.VERSION.RELEASE)
                .put("route_note",t.route).put("fixture",t.fixture).put("period_hint",t.period)
                .put("performance_requested",t.conventional?"none":"low_latency").put("strict_requested",t.strict).put("exclusive_requested",t.exclusive)
                .put("exclusive_granted",JSONObject.NULL).put("actual_aaudio_xruns",JSONObject.NULL)
                .put("physical_pcm_verified",false).put("outputs_before",devices(audio.getDevices(AudioManager.GET_DEVICES_OUTPUTS)))
                .put("music_volume",audio.getStreamVolume(AudioManager.STREAM_MUSIC))
                .put("music_volume_max",audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC))
                .put("process_pss_before_kib",pss()).put("start_elapsed_ms",startTime);
            byte[] a=asset(t.fixture.getString("first")),b=asset(t.fixture.getString("second"));
            MessageDigest md=MessageDigest.getInstance("SHA-256");md.update(a);md.update(b);
            StringBuilder hash=new StringBuilder();for(byte x:md.digest())hash.append(String.format(java.util.Locale.ROOT,"%02x",x&255));
            if(!hash.toString().equals(t.fixture.getString("sha256")))throw new IOException("fixture SHA-256 mismatch");
            String f=t.fixture.getString("format");int r=t.fixture.getInt("rate"),c=t.fixture.getInt("channels");
            String raw=t.ma?nativeRunMA(f,r,c,t.period,a,b,t.strict,t.exclusive,t.conventional):
                nativeRunSDL(f,r,c,t.period,a,b,t.strict,t.exclusive,t.conventional);
            row.put("native",new JSONObject(raw));
        }catch(Exception e){try{row.put("app_error",e.toString());}catch(JSONException ignored){}}
        finally{
            try{row.put("outputs_after",devices(audio.getDevices(AudioManager.GET_DEVICES_OUTPUTS)))
                .put("process_pss_after_kib",pss()).put("end_elapsed_ms",SystemClock.elapsedRealtime());}
            catch(Exception ignored){}
        }
        return row;
    }
    private void shareReport(){
        try(FileInputStream in=openFileInput("qualification.jsonl");ByteArrayOutputStream bytes=new ByteArrayOutputStream()){
            byte[] buffer=new byte[8192];int n;
            while((n=in.read(buffer))!=-1){bytes.write(buffer,0,n);if(bytes.size()>512*1024)throw new IOException("Use adb run-as to export large report");}
            Intent intent=new Intent(Intent.ACTION_SEND);intent.setType("text/plain");
            intent.putExtra(Intent.EXTRA_TEXT,new String(bytes.toByteArray(),StandardCharsets.UTF_8));
            startActivity(Intent.createChooser(intent,"Share qualification report"));
        }catch(Exception e){state.setText("Cannot share report: "+e);}
    }
}
