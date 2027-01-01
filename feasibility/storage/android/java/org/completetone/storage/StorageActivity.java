package org.completetone.storage;

import android.app.Activity;
import android.os.Bundle;
import android.os.ParcelFileDescriptor;
import android.content.Intent;
import android.database.Cursor;
import android.net.Uri;
import android.provider.DocumentsContract;
import android.system.Os;
import android.system.OsConstants;
import android.system.ErrnoException;
import android.os.Environment;
import android.os.SystemClock;
import android.widget.*;
import org.json.*;
import java.io.*;
import java.security.MessageDigest;
import java.util.*;

public final class StorageActivity extends Activity {
    private static final int PICK = 10;
    private static final int BLOCK = 65536;
    private TextView status;
    private Button internal, external, saf;
    private boolean busy = false;
    private interface Open { ParcelFileDescriptor open(String mode) throws Exception; }
    private interface Task { JSONObject run() throws Exception; }
    private interface Rename { Open rename() throws Exception; }

    @Override public void onCreate(Bundle b) {
        super.onCreate(b);
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setPadding(24,24,24,24);
        TextView info = new TextView(this);
        info.setText("Synthetic storage qualification. Creates a new test folder on each run. No music is read or modified. No root or broad storage permission.");
        layout.addView(info);
        internal = button(layout, "Internal app storage", () -> launch("internal", () -> direct(getFilesDir())));
        external = button(layout, "App-specific external volumes", () -> launch("external", () -> {
            JSONArray volumes = new JSONArray();
            File[] dirs = getExternalFilesDirs(null);
            for (int i=0;i<dirs.length;i++) {
                if (dirs[i] == null) continue;
                JSONObject item = new JSONObject();
                item.put("index",i);
                item.put("removable",Environment.isExternalStorageRemovable(dirs[i]));
                try { item.put("result",direct(dirs[i])); }
                catch(Exception e) { item.put("error",e.toString()); }
                volumes.put(item);
            }
            return new JSONObject().put("volumes",volumes);
        }));
        saf = button(layout, "Choose folder (SAF, e.g. microSD)", () -> {
            Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE);
            i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_WRITE_URI_PERMISSION);
            startActivityForResult(i,PICK);
        });
        status = new TextView(this);
        status.setText("Reports are saved in app-private storage. Retrieve storage-results.jsonl using adb run-as.");
        ScrollView scroll = new ScrollView(this);
        scroll.addView(status);
        layout.addView(scroll,new LinearLayout.LayoutParams(-1,0,1));
        setContentView(layout);
    }
    private Button button(LinearLayout box,String text,Runnable action) {
        Button b = new Button(this); b.setText(text); b.setOnClickListener(v -> action.run()); box.addView(b); return b;
    }
    @Override protected void onActivityResult(int request,int result,Intent data) {
        super.onActivityResult(request,result,data);
        if(request == PICK && result == RESULT_OK && data != null && data.getData() != null) {
            Uri tree = data.getData();
            launch("saf", () -> documentTree(tree));
        }
    }
    private void launch(String kind,Task task) {
        if(busy)return;
        busy=true;
        internal.setEnabled(false); external.setEnabled(false); saf.setEnabled(false);
        status.setText("Running " + kind + "…");
        new Thread(() -> {
            JSONObject row = new JSONObject();
            String display;
            try {
                row.put("schema",1).put("kind",kind).put("sdk",android.os.Build.VERSION.SDK_INT)
                   .put("device",android.os.Build.MODEL).put("cache","uncontrolled; freshly written");
                try { row.put("result",task.run()); }
                catch(Exception e) { row.put("error",e.toString()); }
                try(FileOutputStream out=openFileOutput("storage-results.jsonl",MODE_APPEND)) {
                    out.write((row.toString()+"\n").getBytes("UTF-8"));
                    out.getFD().sync();
                }
                display=row.toString(2);
            } catch(Exception e) { display="Report failure: "+e; }
            final String text=display;
            runOnUiThread(() -> {
                busy=false; status.setText(text);
                internal.setEnabled(true); external.setEnabled(true); saf.setEnabled(true);
            });
        },"ct-storage-test").start();
    }
    private JSONObject manifest() throws Exception {
        try(InputStream in=getAssets().open("manifest.json"); ByteArrayOutputStream out=new ByteArrayOutputStream()) {
            byte[] buf=new byte[4096]; int n;
            while((n=in.read(buf))!=-1)out.write(buf,0,n);
            return new JSONObject(out.toString("UTF-8")).getJSONObject("payload");
        }
    }
    private static String hex(byte[] bytes) {
        StringBuilder b=new StringBuilder();
        for(byte x:bytes)b.append(String.format(Locale.ROOT,"%02x",x&255));
        return b.toString();
    }
    private static void require(boolean ok,String text) throws IOException {
        if(!ok)throw new IOException(text);
    }
    private static double ms(long t) { return (SystemClock.elapsedRealtimeNanos()-t)/1e6; }
    private static JSONObject stats(ArrayList<Double> samples) throws Exception {
        Collections.sort(samples);
        return new JSONObject().put("count",samples.size())
                .put("p50_ms",samples.get((samples.size()-1)/2))
                .put("p95_ms",samples.get((int)((samples.size()-1)*.95)))
                .put("max_ms",samples.get(samples.size()-1));
    }
    private JSONObject write(Open open) throws Exception {
        long start=SystemClock.elapsedRealtimeNanos();
        long size=0; String sync="accepted";
        try(InputStream in=getAssets().open("payload.raw");
            ParcelFileDescriptor.AutoCloseOutputStream out=new ParcelFileDescriptor.AutoCloseOutputStream(open.open("w"))) {
            byte[] buf=new byte[BLOCK]; int n;
            while((n=in.read(buf))!=-1){out.write(buf,0,n);size+=n;}
            out.flush();
            try{out.getFD().sync();}catch(IOException e){sync=e.toString();}
        }
        return new JSONObject().put("bytes",size).put("wall_ms",ms(start)).put("fsync",sync);
    }
    private JSONObject verify(Open open,JSONObject expected, int chunk) throws Exception {
        long start=SystemClock.elapsedRealtimeNanos(), size=0;
        MessageDigest hash=MessageDigest.getInstance("SHA-256");
        ArrayList<Double> latency=new ArrayList<>();
        try(ParcelFileDescriptor.AutoCloseInputStream in=new ParcelFileDescriptor.AutoCloseInputStream(open.open("r"))) {
            byte[] buf=new byte[chunk];
            while(true){
                long t=SystemClock.elapsedRealtimeNanos();
                int n=in.read(buf);
                if(n==-1)break;
                require(n>0,"zero progress");
                latency.add(ms(t)); hash.update(buf,0,n); size+=n;
            }
        }
        String result=hex(hash.digest());
        require(size==expected.getLong("size") && result.equals(expected.getString("sha256")), "sequential bytes mismatch");
        double elapsed=ms(start);
        return new JSONObject().put("bytes",size).put("sha256",result).put("wall_ms",elapsed)
                .put("chunk_bytes",chunk).put("MiB_s",size/1048576.0/(Math.max(elapsed,.001)/1000))
                .put("read_latency",stats(latency));
    }
    private JSONObject seek(Open open,JSONObject expected) throws Exception {
        ArrayList<Double> latency=new ArrayList<>(), opens=new ArrayList<>();
        for(int i=0;i<24;i++){
            long t=SystemClock.elapsedRealtimeNanos();
            try(ParcelFileDescriptor p=open.open("r")) { opens.add(ms(t)); }
        }
        try(ParcelFileDescriptor p=open.open("r")){
            FileDescriptor fd=p.getFileDescriptor();
            JSONObject row=new JSONObject().put("open_latency",stats(opens)).put("stat_size",p.getStatSize());
            try { Os.lseek(fd,0,OsConstants.SEEK_SET); }
            catch(ErrnoException e) { return row.put("seekable",false).put("error",e.toString()); }
            Random random=new Random(11010);
            JSONArray hashes=expected.getJSONArray("blocks");
            byte[] buf=new byte[BLOCK];
            MessageDigest hash=MessageDigest.getInstance("SHA-256");
            for(int j=0;j<128;j++){
                int i=random.nextInt(hashes.length()), total=0;
                long t=SystemClock.elapsedRealtimeNanos();
                while(total<BLOCK){
                    int n=Os.pread(fd,buf,total,BLOCK-total,(long)i*BLOCK+total);
                    require(n>0,"short positional read");
                    total+=n;
                }
                latency.add(ms(t));
                require(hex(hash.digest(buf)).equals(hashes.getString(i)),"random block mismatch");
            }
            require(Os.pread(fd,buf,0,1,expected.getLong("size"))==0,"EOF mismatch");
            return row.put("seekable",true).put("random_latency",stats(latency));
        }
    }
    private JSONObject exercise(Open open,Rename rename) throws Exception {
        JSONObject expected=manifest();
        JSONObject result=new JSONObject();
        result.put("write",write(open));
        JSONArray seq=new JSONArray();
        for(int chunk:new int[]{4096,BLOCK,262144})seq.put(verify(open,expected,chunk));
        result.put("sequential",seq).put("descriptor",seek(open,expected));
        try {
            long t=SystemClock.elapsedRealtimeNanos();
            Open renamed=rename.rename();
            result.put("rename_ms",ms(t)).put("rename_verified",verify(renamed,expected,BLOCK));
        } catch(Exception e) { result.put("rename_error",e.toString()); }
        return result;
    }
    private JSONObject direct(File parent) throws Exception {
        File dir=new File(parent,"ct-storage-"+UUID.randomUUID());
        require(dir.mkdir(),"new test folder failed");
        File source=new File(dir,"payload.raw"), target=new File(dir,"payload-renamed.raw");
        require(source.createNewFile(),"new fixture failed");
        Open open=mode -> ParcelFileDescriptor.open(source,mode.equals("r")?ParcelFileDescriptor.MODE_READ_ONLY:
                ParcelFileDescriptor.MODE_WRITE_ONLY|ParcelFileDescriptor.MODE_TRUNCATE);
        return exercise(open,()->{
            require(!target.exists() && source.renameTo(target),"rename failed");
            return mode -> ParcelFileDescriptor.open(target,ParcelFileDescriptor.MODE_READ_ONLY);
        }).put("folder",dir.getName());
    }
    private Uri create(Uri parent,String mime,String name) throws Exception {
        Uri result=DocumentsContract.createDocument(getContentResolver(),parent,mime,name);
        require(result!=null && !result.equals(parent),"provider did not create distinct document");
        return result;
    }
    private int children(Uri tree,Uri parent) throws Exception {
        Uri children=DocumentsContract.buildChildDocumentsUriUsingTree(tree,DocumentsContract.getDocumentId(parent));
        try(Cursor c=getContentResolver().query(children,new String[]{DocumentsContract.Document.COLUMN_DOCUMENT_ID},null,null,null)){
            require(c!=null,"provider enumeration unavailable");
            return c.getCount();
        }
    }
    private JSONObject documentTree(Uri tree) throws Exception {
        Uri parent=DocumentsContract.buildDocumentUriUsingTree(tree,DocumentsContract.getTreeDocumentId(tree));
        String name="ct-storage-"+UUID.randomUUID();
        Uri dir=create(parent,DocumentsContract.Document.MIME_TYPE_DIR,name);
        require(children(tree,dir)==0,"provider returned nonempty directory; refused");
        Uri source=create(dir,"application/octet-stream","payload.raw");
        require(children(tree,dir)==1,"unexpected directory contents; refused");
        Open open=mode->{
            ParcelFileDescriptor p=getContentResolver().openFileDescriptor(source,mode);
            require(p!=null,"provider descriptor unavailable"); return p;
        };
        JSONObject r=exercise(open,()->{
            Uri target=DocumentsContract.renameDocument(getContentResolver(),source,"payload-renamed.raw");
            require(target!=null,"provider rename unsupported");
            return mode->{
                ParcelFileDescriptor p=getContentResolver().openFileDescriptor(target,"r");
                require(p!=null,"renamed descriptor unavailable");return p;
            };
        });
        return r.put("provider",tree.getAuthority()).put("folder",name)
                .put("children_after",children(tree,dir));
    }
}
