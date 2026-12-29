#include "sqlite.hpp"
#include "schema.hpp"
#include <algorithm>
#include <chrono>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>
#include <charconv>
#include <optional>
#include <limits>
using namespace ct::sql;
namespace fs=std::filesystem;
using Clock=std::chrono::steady_clock;
static void require(bool x,const char* why){if(!x)throw std::runtime_error(why);}
static double ms(Clock::time_point t){return std::chrono::duration<double,std::milli>(Clock::now()-t).count();}
static Int number(std::string_view s) {
    Int n=0;auto r=std::from_chars(s.data(),s.data()+s.size(),n);
    require(r.ec==std::errc{}&&r.ptr==s.data()+s.size(),"bad integer argument");return n;
}
static std::optional<Int> numeric(std::string_view s){
    Int n=0;auto r=std::from_chars(s.data(),s.data()+s.size(),n);
    if(s.empty()||r.ec!=std::errc{}||r.ptr!=s.data()+s.size())return {};
    return n;
}
static std::string fixed(Int i){std::ostringstream out;out<<std::setw(6)<<std::setfill('0')<<i;return out.str();}
static std::string locator(Int i){return "folder "+std::to_string(i/100)+"/track "+fixed(i)+".flac";}
static std::string title(Int i,bool changed=false){return std::string(changed?"Retagged ":"Track ")+fixed(i);}
static std::string album(Int i){return "Album "+std::to_string(i/10);}
static std::string artist(Int i){return "Artist "+std::to_string(i%200);}
static std::string albumartist(Int i){return artist(i/10);}
static std::string quote(std::string_view s){
    std::string out="\"";for(char c:s){if(c=='"'||c=='\\')out+='\\';if(c=='\n'){out+="\\n";continue;}if(c=='\r'){out+="\\r";continue;}if(c=='\t'){out+="\\t";continue;}out+=c;}return out+'"';
}
static std::uintmax_t file_bytes(const fs::path& p){return fs::exists(p)?fs::file_size(p):0;}
static fs::path dbpath(const fs::path& dir){
    require(fs::is_directory(dir)&&!fs::is_symlink(dir),"disposable directory required");
    std::ifstream in(dir/".ct-sqlite-fixture");std::string marker;std::getline(in,marker);
    require(marker=="CompleteTone synthetic SQLite fixtures only","missing fixture marker");
    auto p=dir/"library.sqlite";
    require(!fs::is_symlink(p)&&!fs::is_symlink(p.string()+"-wal")&&!fs::is_symlink(p.string()+"-shm")
        &&!fs::is_symlink(p.string()+"-journal"),"symlink refused");
    return p;
}
static void resources(Db& db){
    sqlite3_int64 mem=0,high=0;check(sqlite3_status64(SQLITE_STATUS_MEMORY_USED,&mem,&high,0),db.get());
    int cache=0,ignored=0;check(sqlite3_db_status(db.get(),SQLITE_DBSTATUS_CACHE_USED,&cache,&ignored,0),db.get());
    std::cout<<",\"sqlite_memory_peak_bytes\":"<<high<<",\"sqlite_connection_cache_bytes\":"<<cache
             <<",\"cpu_seconds\":"<<double(std::clock())/CLOCKS_PER_SEC;
#ifdef __linux__
    // VmHWM is the current process's high-water resident set, not a
    // parent's inherited getrusage maximum across fork/exec.
    std::ifstream status("/proc/self/status");
    for(std::string line;std::getline(status,line);)if(line.rfind("VmHWM:",0)==0){
        std::istringstream value(line.substr(6));Int kb=0;if(value>>kb)std::cout<<",\"peak_rss_bytes\":"<<kb*1024;break;
    }
#endif
}
static void valid(Db& db){
    Stmt s(db,"PRAGMA integrity_check");require(s.row()&&s.str(0)=="ok"&&!s.row(),"integrity_check failed");
    Stmt fk(db,"PRAGMA foreign_key_check");require(!fk.row(),"foreign key check failed");
}
struct Loader {
    Db& db;
    Stmt find,insert,refresh,seen,clear_album,clear_art,clear_tag,tag,art,context;
    explicit Loader(Db& d):db(d),
       find(d,"SELECT id,mtime,size,available FROM track WHERE root_id=? AND locator=?;"),
       insert(d,"INSERT INTO track(root_id,locator,title,mtime,size,available,seen_run) VALUES(?,?,?,?,?,1,?);"),
       refresh(d,"UPDATE track SET title=?,mtime=?,size=?,available=1,revision=revision+1,seen_run=? WHERE id=?;"),
       seen(d,"UPDATE track SET seen_run=? WHERE id=?;"),
       clear_album(d,"DELETE FROM album_context WHERE track_id=?"),clear_art(d,"DELETE FROM artwork_ref WHERE track_id=?"),
       clear_tag(d,"DELETE FROM tag WHERE track_id=?"),
       tag(d,"INSERT INTO tag VALUES(?,?,?,?,?)"),art(d,"INSERT INTO artwork_ref VALUES(?,?)"),
       context(d,"INSERT INTO album_context VALUES(?,?,?,?,?,?,?,?)") {}
    void put_tag(Int id,Int field,Int ord,const std::string& value,bool isnum=false){
        tag.bind(1,id);tag.bind(2,field);tag.bind(3,ord);tag.bind(4,value);
        auto n=isnum?numeric(value):std::nullopt;if(n)tag.bind(5,*n);else tag.null(5);tag.done();
    }
    void put_art(Int id,const std::string& label){art.bind(1,id);art.bind(2,label);art.done();}
    void put_context(Int id,Int slot,const std::string& name,std::optional<std::string> aa,
                     std::optional<Int> year,std::optional<Int> disc,std::optional<Int> no,std::optional<std::string> cover){
        context.bind(1,id);context.bind(2,slot);context.bind(3,name);
        if(aa)context.bind(4,*aa);else context.null(4);if(year)context.bind(5,*year);else context.null(5);
        if(disc)context.bind(6,*disc);else context.null(6);if(no)context.bind(7,*no);else context.null(7);
        if(cover)context.bind(8,*cover);else context.null(8);context.done();
    }
    // Synthetic parser output only; layout and the observed attributes are generated.
    // Each tag occurrence keeps its raw value and position. Numeric projection is
    // optional and never overwrites an invalid or empty original.
    void metadata(Int id,Int i){
        put_tag(id,1,0,artist(i));
        if(i%7==0){put_tag(id,1,1,"Élodie / 山田");put_tag(id,1,2,artist(i));}
        put_tag(id,2,0,i%3==0?"Country":i%3==1?"Classical":"Jazz");
        if(i%17!=0)put_tag(id,3,0,i%11==0?"not a year":i%13==0?"":std::to_string(1980+i%45),true);
        if(i%4==0){put_tag(id,4,0,"Work "+std::to_string(i/4));put_tag(id,5,0,std::to_string(i%4),true);}
        put_tag(id,6,0,album(i));put_tag(id,7,0,albumartist(i));put_tag(id,8,0,std::to_string(1980+i/10%45),true);
        if(i%5==0){put_tag(id,9,0,"a");put_tag(id,9,1,"");put_tag(id,9,2,"a");}
        put_tag(id,12,0,"Value "+std::to_string(i%100));
        put_art(id,"primary-cover");
        put_context(id,1,album(i),albumartist(i),1980+i/10%45,1+i%10/5,1+i%5,"primary-cover");
        if(i%10==0){
            auto secondary="Anthology "+std::to_string(i%30);
            put_tag(id,10,0,secondary);put_tag(id,11,0,"secondary-cover");put_art(id,"secondary-cover");
            if(i%20==0){
                auto aa="Secondary artist "+std::to_string(i%10);
                Int yr=2000+i/20%10;
                put_tag(id,13,0,aa);put_tag(id,14,0,std::to_string(yr),true);
                put_tag(id,15,0,"2",true);put_tag(id,16,0,"1",true);
                put_context(id,2,secondary,aa,yr,2,1,"secondary-cover");
            }else{
                // Missing secondary release-specific fields are intentionally NULL.
                put_context(id,2,secondary,{},{},{},{},"secondary-cover");
            }
        }
    }
    // Reconciliation accepts a fresh observation under a single short write
    // transaction. No filesystem or actual parser is used by this prototype.
    bool observe(Int root,Int run,Int i,bool changed,bool force) {
        auto path=locator(i);const Int mtime=100000+i+(changed?1000000:0),bytes=500000+i;
        find.bind(1,root);find.bind(2,path);bool exists=find.row();Int id=0;
        bool unchanged=false;
        if(exists){id=find.integer(0);unchanged=find.integer(1)==mtime&&find.integer(2)==bytes&&find.integer(3)==1&&!force;}
        find.reset();
        if(unchanged){seen.bind(1,run);seen.bind(2,id);seen.done();return false;}
        if(exists){
            refresh.bind(1,title(i,changed));refresh.bind(2,mtime);refresh.bind(3,bytes);refresh.bind(4,run);refresh.bind(5,id);refresh.done();
            for(Stmt* s:{&clear_album,&clear_art,&clear_tag}){s->bind(1,id);s->done();}
        }else{
            insert.bind(1,root);insert.bind(2,path);insert.bind(3,title(i,changed));insert.bind(4,mtime);insert.bind(5,bytes);insert.bind(6,run);insert.done();id=db.last_id();
        }
        metadata(id,i);return true;
    }
};
struct ScanResult{Int run=0,visited=0,parsed=0,skipped=0,batches=0;double elapsed=0;std::uintmax_t peak_wal=0;};
static void gate(const std::string& phase,Int batch){
    std::cout<<"GATE "<<phase<<" "<<batch<<std::endl;
    std::string s;require(bool(std::getline(std::cin,s))&&s=="continue","gate cancelled");
}
static ScanResult scan(Db& db,const fs::path& path,Int root,Int first,Int last,Int batch,
                       Int changed=0,Int omitted=0,Int forced=0,bool complete=true,
                       std::string pause="none",Int pause_batch=0){
    require(root>0&&first>0&&last>=first&&last<=1000000&&batch>0&&batch<=10000,"scan bounds");
    auto start=Clock::now();ScanResult r;
    {
        Tx tx(db);
        Stmt prior(db,"UPDATE scan_run SET state='interrupted' WHERE root_id=? AND state='running'");prior.bind(1,root);prior.done();
        Stmt init(db,"INSERT INTO scan_run(root_id,state) VALUES(?,'running')");init.bind(1,root);init.done();r.run=db.last_id();tx.commit();
    }
    Loader load(db);
    Stmt progress(db,"UPDATE scan_run SET visited=visited+?,parsed=parsed+?,skipped=skipped+? WHERE id=? AND state='running'");
    Int next=first;
    while(next<=last){
        Tx tx(db);Int visited=0,parsed=0;
        while(next<=last&&visited<batch){
            auto i=next++;if(i==omitted)continue;
            ++visited;if(load.observe(root,r.run,i,i==changed,i==forced))++parsed;
        }
        if(visited==0){tx.commit();continue;}
        progress.bind(1,visited);progress.bind(2,parsed);progress.bind(3,visited-parsed);progress.bind(4,r.run);progress.done();
        require(db.changes()==1,"scan ownership lost");++r.batches;
        if(pause=="before"&&r.batches==pause_batch)gate("before",r.batches);
        tx.commit();
        r.visited+=visited;r.parsed+=parsed;r.skipped+=visited-parsed;
        r.peak_wal=std::max(r.peak_wal,file_bytes(path.string()+"-wal"));
        if(pause=="after"&&r.batches==pause_batch)gate("after",r.batches);
    }
    {
        Tx tx(db);
        if(complete){
            // Only a completed authoritative enumeration of the root may change
            // missing-file availability. No hard delete and no cross-root inference.
            Stmt missing(db,"UPDATE track SET available=0,revision=revision+1 WHERE root_id=? AND available=1 AND seen_run IS NOT ?");
            missing.bind(1,root);missing.bind(2,r.run);missing.done();
        }
        Stmt fin(db,"UPDATE scan_run SET state=? WHERE id=? AND state='running'");fin.bind(1,complete?"complete":"failed");fin.bind(2,r.run);fin.done();
        require(db.changes()==1,"scan ownership lost");tx.commit();
    }
    r.elapsed=ms(start);return r;
}
static void print_scan(const ScanResult& r){
    std::cout<<"{\"run\":"<<r.run<<",\"visited\":"<<r.visited<<",\"parsed\":"<<r.parsed
             <<",\"skipped\":"<<r.skipped<<",\"batches\":"<<r.batches<<",\"elapsed_ms\":"<<r.elapsed
             <<",\"observed_wal_peak_bytes\":"<<r.peak_wal<<'}';
}
static void state(Db& db,const fs::path& path){
    std::cout<<",\"database_bytes\":"<<file_bytes(path)<<",\"wal_bytes\":"<<file_bytes(path.string()+"-wal")
             <<",\"page_count\":"<<scalar(db,"PRAGMA page_count")<<",\"page_size\":"<<scalar(db,"PRAGMA page_size")
             <<",\"freelist_pages\":"<<scalar(db,"PRAGMA freelist_count");resources(db);
}
static void user_data(Db& db,Int n){
    Tx tx(db);
    db.exec("INSERT INTO queue VALUES(1,3,12345); INSERT INTO playlist VALUES(1,'Synthetic');");
    Stmt queue(db,"INSERT INTO queue_item VALUES(1,?,?)");
    Stmt playlist(db,"INSERT INTO playlist_item VALUES(1,?,?)");
    Stmt hist(db,"INSERT INTO history VALUES(?,?,?)");
    Stmt pref(db,"INSERT INTO preference VALUES(?,?)");
    for(Int i=1;i<=20000;++i){queue.bind(1,i);queue.bind(2,1+(i-1)%n);queue.done();}
    for(Int i=1;i<=std::min<Int>(n,1000);++i){playlist.bind(1,i);playlist.bind(2,i);playlist.done();}
    for(Int i=1;i<=n;++i){hist.bind(1,i);hist.bind(2,i);hist.bind(3,1700000000+i);hist.done();}
    for(Int i=1;i<=n;i+=20){pref.bind(1,i);pref.bind(2,1+i%5);pref.done();}
    tx.commit();
}
static void init(const fs::path& p,Int n,Int batch,const std::string& mode,bool indexed) {
    require(!fs::exists(p)&&(n==0||n>=2)&&n<=1000000,"new disposable database required");
    require(mode=="wal"||mode=="delete","unsupported journal mode");
    Db db(p.string(),true);
    Stmt journal(db,mode=="wal"?"PRAGMA journal_mode=WAL":"PRAGMA journal_mode=DELETE");
    require(journal.row()&&journal.str(0)==mode&&!journal.row(),"journal mode unavailable");
    db.exec("PRAGMA wal_autocheckpoint=1000");
    db.exec(schema);
    if(indexed)db.exec(indexes);
    auto t=Clock::now();
    ScanResult a,b;
    if(n){a=scan(db,p,1,1,n/2,batch);b=scan(db,p,2,n/2+1,n,batch);}
    auto import_ms=ms(t);t=Clock::now();if(n)user_data(db,n);auto user_ms=ms(t);
    db.exec("ANALYZE");db.exec("PRAGMA wal_checkpoint(TRUNCATE)");
    valid(db);
    std::cout<<"{\"sqlite_version\":"<<quote(sqlite3_libversion())<<",\"sqlite_source_id\":"<<quote(sqlite3_sourceid())
             <<",\"threadsafe\":"<<sqlite3_threadsafe()<<",\"compile_options\":[";
    for(int i=0;const char* option=sqlite3_compileoption_get(i);++i){if(i)std::cout<<',';std::cout<<quote(option);}
    std::cout<<"],\"tracks\":"<<n<<",\"batch_size\":"<<batch<<",\"mode\":"<<quote(mode)
             <<",\"indexed\":"<<(indexed?"true":"false")<<",\"import_ms\":"<<import_ms<<",\"user_data_ms\":"<<user_ms
             <<",\"root1\":";print_scan(a);std::cout<<",\"root2\":";print_scan(b);
    state(db,p);std::cout<<"}\n";
}
struct Sig{std::uint64_t hash=14695981039346656037ull;Int count=0;void add(Int x){
    for(int i=0;i<8;++i){hash^=(std::uint64_t(x)>>(8*i))&255;hash*=1099511628211ull;}++count;
}};
static Sig signature(Stmt& s){Sig result;while(s.row())result.add(s.integer(0));s.reset();return result;}
static void query(Db& db,const char* name,const char* sql,int repeats,bool& comma){
    if(comma)std::cout<<',';
    comma=true;
    auto start=Clock::now();Stmt s(db,sql);auto expected=signature(s);double first=ms(start);
    std::vector<double> times;
    for(int i=0;i<repeats;++i){
        start=Clock::now();auto v=signature(s);times.push_back(ms(start));
        require(v.hash==expected.hash&&v.count==expected.count,"unstable query result");
    }
    std::sort(times.begin(),times.end());
    std::cout<<quote(name)<<":{\"rows\":"<<expected.count<<",\"hash\":"<<quote(std::to_string(expected.hash))
             <<",\"first_ms\":"<<first<<",\"median_ms\":"<<times[times.size()/2]<<",\"max_ms\":"<<times.back()
             <<",\"plan\":[";
    std::string plan="EXPLAIN QUERY PLAN "+std::string(sql);Stmt ps(db,plan.c_str());bool sep=false;
    while(ps.row()){if(sep)std::cout<<',';sep=true;std::cout<<quote(ps.str(3));}
    std::cout<<"]}";
}
static void benchmark(Db& db,const fs::path& path,int repeats){
    require(repeats>=1&&repeats<=100,"invalid repeats");
    bool comma=false;std::cout<<"{\"queries\":{";
    query(db,"title_prefix","SELECT id FROM track WHERE available=1 AND title LIKE 'Track 0001%' ORDER BY title COLLATE NOCASE,id",repeats,comma);
    query(db,"title_substring","SELECT id FROM track WHERE available=1 AND instr(title,'777')>0 ORDER BY id",repeats,comma);
    query(db,"artist","SELECT DISTINCT t.track_id FROM tag t JOIN track a ON a.id=t.track_id WHERE a.available=1 AND t.field_id=1 AND t.raw='Artist 17' AND t.raw<>'' ORDER BY t.track_id",repeats,comma);
    query(db,"compound_genre_first","SELECT DISTINCT g.track_id FROM tag g JOIN track a ON a.id=g.track_id WHERE a.available=1 AND g.field_id=2 AND g.raw='Country' AND g.raw<>'' AND EXISTS(SELECT 1 FROM tag p WHERE p.track_id=g.track_id AND p.field_id=3 AND p.num BETWEEN 1990 AND 2005) AND EXISTS(SELECT 1 FROM tag c WHERE c.track_id=g.track_id AND c.field_id=12 AND c.raw='Value 7') ORDER BY g.track_id",repeats,comma);
    query(db,"compound","SELECT DISTINCT c.track_id FROM tag c JOIN track a ON a.id=c.track_id WHERE a.available=1 AND c.field_id=12 AND c.raw='Value 7' AND c.raw<>'' AND EXISTS(SELECT 1 FROM tag p WHERE p.track_id=c.track_id AND p.field_id=3 AND p.num BETWEEN 1990 AND 2005) AND EXISTS(SELECT 1 FROM tag g WHERE g.track_id=c.track_id AND g.field_id=2 AND g.raw='Country') ORDER BY c.track_id",repeats,comma);
    query(db,"numeric_sort","SELECT track_id FROM tag WHERE field_id=3 AND num IS NOT NULL ORDER BY num,track_id LIMIT 200",repeats,comma);
    query(db,"album_members","SELECT track_id FROM album_context WHERE name='Album 17' AND album_artist='Artist 17' AND year=1997 ORDER BY disc,number,track_id",repeats,comma);
    query(db,"secondary_album","SELECT track_id FROM album_context WHERE name='Anthology 0' ORDER BY track_id",repeats,comma);
    query(db,"album_group_counts","SELECT count(*) FROM album_context GROUP BY name,album_artist,year ORDER BY name,album_artist,year",repeats,comma);
    query(db,"album_name_counts","SELECT count(*) FROM album_context GROUP BY name ORDER BY name",repeats,comma);
    query(db,"queue_restore","SELECT q.track_id FROM queue_item q JOIN track t ON t.id=q.track_id WHERE q.queue_id=1 ORDER BY q.position",repeats,comma);
    query(db,"playlist","SELECT track_id FROM playlist_item WHERE playlist_id=1 ORDER BY position",repeats,comma);
    query(db,"history_counts","SELECT count(*) FROM history GROUP BY track_id ORDER BY track_id",repeats,comma);
    std::cout<<'}';
    auto start=Clock::now();
    {Tx tx(db);db.exec("UPDATE track SET title='Temporary '||title,revision=revision+1 WHERE id IN (SELECT id FROM track ORDER BY id LIMIT 1000)");tx.commit();}
    double updates=ms(start);
    start=Clock::now();
    {Tx tx(db);db.exec("UPDATE track SET title=substr(title,11),revision=revision+1 WHERE id IN (SELECT id FROM track ORDER BY id LIMIT 1000)");tx.commit();}
    double restore=ms(start);
    start=Clock::now();
    {Tx tx(db);db.exec("UPDATE tag SET raw='updated' WHERE field_id=12 AND track_id IN (SELECT id FROM track ORDER BY id LIMIT 1000)");tx.commit();}
    double tags=ms(start);
    {Tx tx(db);db.exec("UPDATE tag SET raw='Value '||(track_id%100) WHERE field_id=12 AND track_id IN (SELECT id FROM track ORDER BY id LIMIT 1000)");tx.commit();}
    db.exec("PRAGMA wal_checkpoint(TRUNCATE)");valid(db);
    std::cout<<",\"batch_title_update_ms\":"<<updates<<",\"batch_title_restore_ms\":"<<restore
             <<",\"batch_custom_update_ms\":"<<tags;state(db,path);std::cout<<"}\n";
}
static void merge(Db& db,Int retired,Int survivor){
    require(retired!=survivor,"self merge");
    Tx tx(db);
    Stmt known(db,"SELECT count(*) FROM track WHERE id IN (?,?)");known.bind(1,retired);known.bind(2,survivor);require(known.row()&&known.integer(0)==2,"merge needs active identities");known.reset();
    Stmt prefs(db,"SELECT count(DISTINCT rating) FROM preference WHERE track_id IN (?,?)");prefs.bind(1,retired);prefs.bind(2,survivor);require(prefs.row()&&prefs.integer(0)<=1,"conflicting ratings require explicit policy");prefs.reset();
    for(auto sql:{"UPDATE queue_item SET track_id=? WHERE track_id=?","UPDATE playlist_item SET track_id=? WHERE track_id=?",
                  "UPDATE history SET track_id=? WHERE track_id=?","UPDATE redirect SET survivor=? WHERE survivor=?"}){
        Stmt s(db,sql);s.bind(1,survivor);s.bind(2,retired);s.done();
    }
    Stmt pref(db,"INSERT OR IGNORE INTO preference SELECT ?,rating FROM preference WHERE track_id=?");pref.bind(1,survivor);pref.bind(2,retired);pref.done();
    Stmt remove(db,"DELETE FROM preference WHERE track_id=?");remove.bind(1,retired);remove.done();
    Stmt del(db,"DELETE FROM track WHERE id=?");del.bind(1,retired);del.done();
    Stmt redir(db,"INSERT INTO redirect VALUES(?,?)");redir.bind(1,retired);redir.bind(2,survivor);redir.done();tx.commit();
}
static void contracts(Db& db) {
    // Test explicit identity operations on the dedicated small fixture, not
    // the benchmark database. All data in this invocation is disposable.
    Int n=scalar(db,"SELECT count(*) FROM track");require(n>=40,"need fixture");
    auto before=scalar(db,"SELECT count(*) FROM queue_item");
    auto history=scalar(db,"SELECT count(*) FROM history");
    auto playlists=scalar(db,"SELECT count(*) FROM playlist_item");
    // A conflicting preference must refuse the entire merge without discarding
    // either record or altering user-owned references.
    db.exec("INSERT INTO preference VALUES(2,5)");
    bool conflict=false;
    try{merge(db,1,2);}catch(const std::runtime_error& e){
        conflict=std::string_view(e.what())=="conflicting ratings require explicit policy";
    }
    require(conflict&&scalar(db,"SELECT count(*) FROM track WHERE id IN(1,2)")==2
        &&scalar(db,"SELECT count(*) FROM queue_item WHERE track_id=1")>0
        &&scalar(db,"SELECT rating FROM preference WHERE track_id=2")==5
        &&scalar(db,"SELECT count(*) FROM redirect")==0,"merge conflict protection");
    db.exec("DELETE FROM preference WHERE track_id=2");
    merge(db,1,2);merge(db,2,3);
    require(scalar(db,"SELECT count(*) FROM redirect WHERE retired IN (1,2) AND survivor=3")==2,"redirect chain");
    require(scalar(db,"SELECT count(*) FROM queue_item")==before&&scalar(db,"SELECT count(*) FROM history")==history&&scalar(db,"SELECT count(*) FROM playlist_item")==playlists,"occurrences lost");
    require(scalar(db,"SELECT rating FROM preference WHERE track_id=3")==2,"compatible user data");
    db.exec("UPDATE root SET location='relocated-test-root' WHERE id=1");
    require(scalar(db,"SELECT count(*) FROM track WHERE id=3 AND root_id=1")==1,"root relocation changed identity");
    // An optimistic revision predicate must not overwrite a newer observation.
    auto rev=scalar(db,"SELECT revision FROM track WHERE id=3");
    db.exec("UPDATE track SET revision=revision+1 WHERE id=3");
    Stmt stale(db,"UPDATE track SET title='stale',revision=revision+1 WHERE id=3 AND revision=?");stale.bind(1,rev);stale.done();
    require(db.changes()==0,"stale write accepted");
    // Transactional schema migration demonstration, rollback on error.
    try{Tx tx(db);db.exec("ALTER TABLE track ADD COLUMN future_value TEXT");db.exec("PRAGMA user_version=2");throw std::runtime_error("injected migration error");}catch(const std::runtime_error&){}
    require(scalar(db,"PRAGMA user_version")==1&&scalar(db,"SELECT count(*) FROM pragma_table_info('track') WHERE name='future_value'")==0,"migration rollback");
    {Tx tx(db);db.exec("ALTER TABLE track ADD COLUMN future_value TEXT; PRAGMA user_version=2");tx.commit();}
    require(scalar(db,"PRAGMA user_version")==2,"migration version");
    require(scalar(db,"SELECT count(*) FROM queue_item")==before,"migration associations");
    valid(db);std::cout<<"{\"contracts\":true}\n";
}
int main(int argc,char** argv){
    try{
        require(argc>=3,"usage: ct_sqlite_probe COMMAND DISPOSABLE_DIR ...");
        const std::string cmd=argv[1];auto path=dbpath(argv[2]);
        if(cmd=="init"){
            require(argc==7,"init DIR COUNT BATCH wal|delete indexed");Int idx=number(argv[6]);require(idx==0||idx==1,"index option");init(path,number(argv[3]),number(argv[4]),argv[5],idx==1);
        }else{
            require(fs::is_regular_file(path),"missing fixture database");
            Db db(path.string());
            if(cmd=="bench"){require(argc==4,"bench DIR REPEATS");benchmark(db,path,int(number(argv[3])));}
            else if(cmd=="scan"){
                require(argc==13,"scan DIR ROOT FIRST LAST BATCH CHANGED OMITTED FORCED complete|failed none|before|after PAUSE_BATCH");
                std::string outcome=argv[10],pause=argv[11];
                require((outcome=="complete"||outcome=="failed")&&(pause=="none"||pause=="before"||pause=="after"),"scan options");
                auto r=scan(db,path,number(argv[3]),number(argv[4]),number(argv[5]),number(argv[6]),number(argv[7]),number(argv[8]),number(argv[9]),outcome=="complete",pause,number(argv[12]));
                print_scan(r);std::cout<<'\n';
            }else if(cmd=="contracts"){require(argc==3,"contracts DIR");contracts(db);}
            else if(cmd=="verify"){require(argc==3,"verify DIR");valid(db);std::cout<<"{\"integrity\":true}\n";}
            else throw std::runtime_error("unknown command");
        }
        return 0;
    }catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
}
