"""Synthetic SQLite feasibility evidence. No files outside a fresh fixture root."""
import argparse
import collections
import hashlib
import json
import os
from pathlib import Path
import platform
import select
import sqlite3
import subprocess
import tempfile
import time

MARKER = "CompleteTone synthetic SQLite fixtures only\n"


def check(condition, why):
    if not condition:
        raise AssertionError(why)


def fixture(base, name):
    root = base / name
    root.mkdir()
    (root / ".ct-sqlite-fixture").write_text(MARKER)
    return root


def run(probe, command, root, *args):
    result = subprocess.run([probe, command, str(root), *map(str, args)],
                            capture_output=True, text=True, timeout=180)
    if result.returncode:
        raise RuntimeError(f"{command}: {result.stderr[-3000:]} {result.stdout[-1000:]}")
    return json.loads(result.stdout)


def connection(root, timeout=5):
    # Independent reader/test oracle; native probe is always the pinned build.
    db = sqlite3.connect(root / "library.sqlite", timeout=timeout, isolation_level=None)
    db.execute("PRAGMA foreign_keys=ON")
    return db


def scalar(db, sql, params=()):
    return db.execute(sql, params).fetchone()[0]


def hash_rows(rows):
    h = 14695981039346656037
    count = 0
    for value in rows:
        for byte in int(value).to_bytes(8, "little", signed=True):
            h = ((h ^ byte) * 1099511628211) & 0xffffffffffffffff
        count += 1
    return {"rows": count, "hash": str(h)}


def num(i):
    if i % 17 == 0 or i % 11 == 0 or i % 13 == 0:
        return None
    return 1980 + i % 45


def expected(n):
    # Independent in-memory calculation from synthetic fixture specification.
    # No SQL query is used for expected results.
    ids = range(1, n + 1)
    groups = collections.Counter()
    for i in ids:
        groups[(f"Album {i//10}", f"Artist {i//10%200}", 1980+i//10%45)] += 1
        if i % 10 == 0:
            groups[(f"Anthology {i%30}", "Secondary artist 0", 2000+i//20%10)
                   if i % 20 == 0 else (f"Anthology {i%30}", "", -1)] += 1
    grouped_names = collections.Counter()
    for (name, _, _), count in groups.items():
        grouped_names[name] += count
    compound = [i for i in ids if i % 3 == 0 and num(i) is not None and
                1990 <= num(i) <= 2005 and i % 100 == 7]
    return {
        "title_prefix": [i for i in ids if f"Track {i:06d}".startswith("Track 0001")],
        "title_substring": [i for i in ids if "777" in f"Track {i:06d}"],
        "artist": [i for i in ids if i % 200 == 17],
        "compound": compound,
        "compound_genre_first": compound,
        "numeric_sort": sorted((i for i in ids if num(i) is not None),
                               key=lambda i: (num(i), i))[:200],
        "album_members": sorted((i for i in ids if i//10 == 17), key=lambda i: (i % 10//5, i % 5, i)),
        "secondary_album": [i for i in ids if i % 30 == 0],
        "album_group_counts": [v for _, v in sorted(groups.items())],
        "album_name_counts": [v for _,v in sorted(grouped_names.items())],
        "queue_restore": [1+(i-1)%n for i in range(1, 20001)],
        "playlist": list(range(1, min(n, 1000)+1)),
        "history_counts": [1] * n,
    }


def verify_queries(report, n):
    want = expected(n)
    check(set(want) == set(report["queries"]), "query set mismatch")
    for name, values in want.items():
        actual = report["queries"][name]
        check(hash_rows(values) == {"rows": actual["rows"], "hash": actual["hash"]},
              f"independent query result mismatch: {name}")


def verify_raw(root, n):
    with connection(root) as db:
        check(scalar(db, "SELECT count(*) FROM track") == n, "track count")
        if n >= 70:
            vals = db.execute("SELECT raw FROM tag WHERE track_id=70 AND field_id=1 ORDER BY ordinal").fetchall()
            check(vals == [("Artist 70",), ("Élodie / 山田",), ("Artist 70",)], "raw artist duplicates")
            check(db.execute("SELECT raw FROM tag WHERE track_id=70 AND field_id=9 ORDER BY ordinal").fetchall()
                  == [("a",), ("",), ("a",)], "mixed empty and duplicate")
            check(db.execute("SELECT album_artist,year,disc,number,cover FROM album_context WHERE track_id=70 AND slot=2").fetchone()
                  == (None, None, None, None, "secondary-cover"), "missing secondary release fields")
            check(db.execute("SELECT album_artist,year,disc,number,cover FROM album_context WHERE track_id=80 AND slot=2").fetchone()
                  == ("Secondary artist 0",2004,2,1,"secondary-cover"), "explicit secondary fields")
            check(db.execute("SELECT raw,num FROM tag WHERE track_id=11 AND field_id=3").fetchone()
                  == ("not a year", None), "invalid numeric preserved")
            check(db.execute("SELECT raw,num FROM tag WHERE track_id=13 AND field_id=3").fetchone()
                  == ("", None), "raw empty")
            check(scalar(db, "SELECT count(*) FROM tag WHERE track_id=17 AND field_id=3")==0, "missing value synthesized")
        check(scalar(db, "SELECT count(*) FROM album_context")==n+n//10, "derived contexts")
        check(scalar(db, "SELECT count(*) FROM artwork_ref")==n+n//10, "reference count")
        check(scalar(db, "SELECT count(*) FROM queue_item")==20000, "large queue")
        check(db.execute("SELECT current_position,resume_ms FROM queue").fetchone()==(3,12345), "queue state")
        return {t: scalar(db, f"SELECT count(*) FROM {t}") for t in
                ("track", "tag", "album_context", "artwork_ref", "queue_item", "playlist_item", "history", "preference")}


def experiment(probe, base, n, batch, journal, indexed, repeats):
    root = fixture(base, f"{n}-{batch}-{journal}-{int(indexed)}")
    init = run(probe, "init", root, n, batch, journal, int(indexed))
    check(init["root1"]["parsed"]+init["root2"]["parsed"] == n, "population count")
    bench = run(probe, "bench", root, repeats)
    verify_queries(bench, n)
    counts = verify_raw(root, n)
    return {"population": init, "benchmark": bench, "validated_counts": counts}


def gated(probe, root, args, expectation):
    p = subprocess.Popen([probe, "scan", str(root), *map(str, args)], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        ready, _, _ = select.select([p.stdout], [], [], 30)
        check(ready, "native process gate timeout")
        line = p.stdout.readline().strip()
        check(line == expectation, f"unexpected native gate {line!r}")
        return p
    except BaseException:
        p.kill()
        p.communicate(timeout=10)
        raise


def recovery(probe, base):
    root = fixture(base, "recovery")
    run(probe, "init", root, 0, 25, "wal", 1)
    proc = gated(probe, root, [1, 1, 100, 25, 0, 0, 0, "complete", "before", 2], "GATE before 2")
    try:
        with connection(root, 0) as db:
            check(scalar(db, "SELECT count(*) FROM track")==25, "uncommitted records visible")
            check(db.execute("SELECT visited,parsed,skipped,state FROM scan_run").fetchone()==(25,25,0,"running"), "progress not atomic")
            bound = False
            try:
                db.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as error:
                bound = "locked" in str(error).lower() or "busy" in str(error).lower()
            else:
                db.execute("ROLLBACK")
            check(bound, "second writer expected SQLITE_BUSY")
    finally:
        proc.kill()
        proc.communicate(timeout=10)
    # Actual process termination while the second transaction is open, not a
    # power loss. Committed data and durable progress must survive reopening.
    check(proc.returncode!=0, "expected terminated writer")
    run(probe, "verify", root)
    with connection(root) as db:
        check(scalar(db, "SELECT count(*) FROM track")==25, "kill lost committed rows or retained uncommitted rows")
        check(scalar(db, "SELECT visited FROM scan_run")==25, "kill lost committed progress")
        old_id = scalar(db, "SELECT id FROM track WHERE root_id=1 AND locator=?", ("folder 0/track 000001.flac",))
        missing_id = scalar(db, "SELECT id FROM track WHERE root_id=1 AND locator=?", ("folder 0/track 000002.flac",))
    # Re-enumerate instead of trusting a stale ordinal cursor: one earlier file
    # was changed, one vanished, one needs a forced reread, one is newly added.
    resumed = run(probe, "scan", root, 1, 1, 101, 25, 1, 2, 3, "complete", "none", 0)
    check((resumed["visited"],resumed["parsed"],resumed["skipped"])==(100,78,22), "resume counts")
    with connection(root) as db:
        check(db.execute("SELECT title,available FROM track WHERE id=?", (old_id,)).fetchone()==("Retagged 000001",1), "same-path identity lost")
        check(db.execute("SELECT title,available FROM track WHERE id=?", (missing_id,)).fetchone()==("Track 000002",0), "missing metadata lost")
        check(scalar(db,"SELECT count(*) FROM track")==101, "missing entry deleted or duplicate new entry")
        check(scalar(db,"SELECT count(*) FROM scan_run WHERE state='interrupted'")==1, "interrupted run status")
    # Another root with identical locators/tags must not reuse IDs.
    run(probe, "scan", root, 2, 1, 5, 5, 0, 0, 0, "complete", "none", 0)
    with connection(root) as db:
        check(scalar(db, "SELECT count(*) FROM track WHERE root_id=2")==5, "cross-root alias")
        check(scalar(db, "SELECT id FROM track WHERE root_id=2 AND locator=?", ("folder 0/track 000001.flac",))!=old_id, "speculative reassociation")
    # Partial scan cannot infer deletions; root2 unaffected.
    run(probe, "scan", root, 1, 1, 10, 4, 2, 0, 0, "failed", "none", 0)
    with connection(root) as db:
        check(scalar(db,"SELECT count(*) FROM track WHERE root_id=1 AND available=1")==101, "failed scan incorrectly marked tracks absent")
        check(scalar(db,"SELECT count(*) FROM track WHERE root_id=2 AND available=1")==5, "other root affected")
        check(db.execute("SELECT id,title FROM track WHERE root_id=1 AND locator=?", ("folder 0/track 000002.flac",)).fetchone()==(missing_id,"Retagged 000002"), "reappearance with changed metadata renumbered")
    # Crash after a data batch commit but before completion cannot mark
    # absent rows. WAL reader holds consistent snapshot while writer commits.
    reader = connection(root)
    reader.execute("BEGIN")
    check(scalar(reader, "SELECT title FROM track WHERE id=?", (old_id,))=="Track 000001", "reader initial snapshot")
    start = time.perf_counter()
    proc = gated(probe, root, [1,1,101,25,1,2,0,"complete","after",1], "GATE after 1")
    foreground_ms = (time.perf_counter()-start)*1000
    try:
        check(scalar(reader, "SELECT title FROM track WHERE id=?", (old_id,))=="Track 000001", "reader snapshot changed")
        with connection(root) as db:
            check(scalar(db,"SELECT title FROM track WHERE id=?", (old_id,))=="Retagged 000001", "new committed value not visible")
            # independent short writer while scanner is between batches
            db.execute("INSERT INTO history VALUES(1,?,1700000000)", (old_id,))
            check(scalar(db,"SELECT count(*) FROM history")==1, "independent write blocked")
        proc.kill()
        proc.communicate(timeout=10)
    finally:
        reader.execute("ROLLBACK");reader.close()
        if proc.poll() is None:
            proc.kill();proc.communicate(timeout=10)
    run(probe,"verify",root)
    with connection(root) as db:
        check(scalar(db,"SELECT available FROM track WHERE id=?", (missing_id,))==1, "interrupted incomplete enumeration implied absence")
        check(scalar(db,"SELECT count(*) FROM history")==1, "committed user history lost")
    resumed2=run(probe,"scan",root,1,1,101,25,1,2,0,"complete","none",0)
    with connection(root) as db:
        check(scalar(db,"SELECT available FROM track WHERE id=?", (missing_id,))==0, "completed enumeration did not mark absence")
        check(scalar(db,"SELECT count(*) FROM track WHERE root_id=2 AND available=1")==5,"root2 lost")
    return {"kill_before_commit": True, "committed_records_visible":25, "writer_busy_reported":True,
            "resume_with_changed_new_removed_forced":resumed, "failed_enumeration_preserved_records": True,
            "snapshot_consistency":True, "independent_history_write":True,
            "kill_after_commit":True,"second_resume":resumed2,
            "writer_gate_startup_to_commit_ms":foreground_ms, "integrity_after_kills":True}


def contracts(probe, base):
    root=fixture(base,"contracts")
    run(probe,"init",root,100,25,"wal",1)
    before=run(probe,"contracts",root)
    with connection(root) as db:
        check(scalar(db,"SELECT count(*) FROM queue_item")==20000,"queue restore")
        check(scalar(db,"SELECT track_id FROM queue_item WHERE position=1")==3,"queue redirect")
        check(scalar(db,"SELECT count(*) FROM history WHERE track_id=3")==3,"merged history")
        check(scalar(db,"SELECT count(*) FROM redirect WHERE survivor=3")==2,"flattened redirects")
        check(scalar(db,"PRAGMA user_version")==2,"migration")
        check(scalar(db,"SELECT count(*) FROM pragma_table_info('track') WHERE name='future_value'")==1,"migration")
        # A new user field requires a row, not a schema/index change.
        db.execute("INSERT INTO field VALUES(99,'NEW_USER_FIELD')")
        db.executemany("INSERT INTO tag VALUES(3,99,?,?,NULL)", [(0,"literal"),(1,""),(2,"literal")])
        check(db.execute("SELECT raw FROM tag WHERE track_id=3 AND field_id=99 ORDER BY ordinal").fetchall()
              == [("literal",),("",),("literal",)],"new arbitrary field")
        high=scalar(db,"SELECT max(id) FROM track")
        db.execute("INSERT INTO track(root_id,locator,title,mtime,size,available) VALUES(1,'other location','Track 000003',1,1,1)")
        check(scalar(db,"SELECT id FROM track WHERE locator='other location'")>high,"retired identity reused")
        # Reordering occurrences without copying metadata, transactional swap.
        db.execute("BEGIN IMMEDIATE")
        db.execute("UPDATE queue_item SET position=-1 WHERE queue_id=1 AND position=1")
        db.execute("UPDATE queue_item SET position=1 WHERE queue_id=1 AND position=4")
        db.execute("UPDATE queue_item SET position=4 WHERE queue_id=1 AND position=-1")
        db.execute("COMMIT")
        check(scalar(db,"SELECT track_id FROM queue_item WHERE position=1")==4,"reordering")
        check(scalar(db,"SELECT track_id FROM queue_item WHERE position=4")==3,"reordering")
        check(scalar(db,"SELECT count(*) FROM queue_item")==20000,"occurrence count")
    run(probe,"verify",root)
    return {**before,"queue_reordering":True,"occurrences_preserved":True,"migration":True}


def page_limit_and_rollback(probe, base):
    root=fixture(base,"page-limit")
    run(probe,"init",root,100,25,"delete",1)
    with connection(root,0) as db:
        db.execute("CREATE TABLE page_limit_test(data BLOB)")
        pages=scalar(db,"PRAGMA page_count")
        check(scalar(db,f"PRAGMA max_page_count={pages}")==pages,"page limit not set")
        original=scalar(db,"SELECT location FROM root WHERE id=1")
        db.execute("BEGIN IMMEDIATE")
        db.execute("UPDATE root SET location='uncommitted' WHERE id=1")
        got_full=False
        try:
            db.execute("INSERT INTO page_limit_test VALUES(zeroblob(8388608))")
            db.execute("COMMIT")
        except sqlite3.OperationalError as error:
            got_full="full" in str(error).lower()
            if db.in_transaction:
                db.execute("ROLLBACK")
        check(got_full,"expected database page-limit SQLITE_FULL")
        check(scalar(db,"SELECT location FROM root WHERE id=1")==original,"failed transaction kept partial update")
        check(scalar(db,"SELECT count(*) FROM page_limit_test")==0,"failed transaction kept blob")
        # Rollback journal readers may block writer commit; explicit BUSY and
        # rollback are preferable to claiming a successful commit.
        reader=connection(root,0)
        try:
            reader.execute("BEGIN")
            check(scalar(reader,"SELECT location FROM root WHERE id=1")==original,"reader")
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE root SET location='rollback-new' WHERE id=1")
            busy=False
            try:
                db.execute("COMMIT")
            except sqlite3.OperationalError as error:
                busy="locked" in str(error).lower() or "busy" in str(error).lower()
                db.execute("ROLLBACK")
            check(busy,"rollback-journal reader expected to block commit")
            check(scalar(reader,"SELECT location FROM root WHERE id=1")==original,"rollback snapshot")
            reader.execute("ROLLBACK")
        finally:
            reader.close()
    run(probe,"verify",root)
    return {"database_page_limit_sqlite_full":True,"partial_transaction_rolled_back":True,
            "rollback_journal_reader_blocks_commit":True,"integrity":True}


def concurrent_workload(probe,base,n):
    root=fixture(base,"concurrent")
    run(probe,"init",root,n,250,"wal",1)
    end=n//2+n//5
    proc=gated(probe,root,[1,1,end,250,0,0,0,"complete","after",1],"GATE after 1")
    readers=connection(root);writer=connection(root)
    latencies=[];writes=[];overlap=0;overlap_writes=0
    try:
        # A bounded foreground workload, not a periodic scanner or timer.
        proc.stdin.write("continue\n");proc.stdin.flush()
        seen=0
        for i in range(40):
            active=proc.poll() is None
            start=time.perf_counter()
            rows=scalar(readers,"SELECT count(*) FROM track WHERE available=1")
            # Real SQL filters and persisted queue retrieval while writer works.
            artist=scalar(readers,"SELECT count(DISTINCT track_id) FROM tag WHERE field_id=1 AND raw='Artist 17' AND raw<>''")
            queue=scalar(readers,"SELECT count(*) FROM queue_item WHERE queue_id=1")
            latencies.append((time.perf_counter()-start)*1000)
            check(rows>=seen and artist>=0 and queue==20000,"concurrent read inconsistency")
            seen=rows
            if active and proc.poll() is None:
                overlap+=1
            if i%2==0:
                active=proc.poll() is None
                start=time.perf_counter()
                writer.execute("INSERT INTO history VALUES(?,?,?)",(n+i+1,1,1800000000+i))
                writes.append((time.perf_counter()-start)*1000)
                if active and proc.poll() is None:
                    overlap_writes+=1
        stdout,stderr=proc.communicate(timeout=60)
        check(proc.returncode==0, f"scan process failed: {stderr}")
        result=json.loads(stdout)
        check(result["parsed"]==n//5,"incremental growth count")
        check(scalar(readers,"SELECT count(*) FROM track")==n+n//5,"concurrent final track count")
        check(scalar(readers,"SELECT count(*) FROM history")==n+20,"history write loss")
    finally:
        readers.close();writer.close()
        if proc.poll() is None:
            proc.kill();proc.communicate(timeout=10)
    run(probe,"verify",root)
    return {"starting_tracks":n,"reader_operations":len(latencies),"writer_operations":len(writes),
            "reader_operations_observed_while_scan_alive":overlap,
            "writer_operations_observed_while_scan_alive":overlap_writes,
            "reader_median_ms":sorted(latencies)[len(latencies)//2],"reader_max_ms":max(latencies),
            "writer_median_ms":sorted(writes)[len(writes)//2],"writer_max_ms":max(writes),
            "scan":result,"integrity":True}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--probe",required=True,type=lambda x:str(Path(x).resolve()))
    p.add_argument("--sizes",nargs="+",type=int,default=[10000,40000,100000])
    p.add_argument("--output",type=Path)
    p.add_argument("--quick",action="store_true")
    p.add_argument("--storage",default="local executor workspace (medium/cache uncontrolled)")
    p.add_argument("--revision",default="local candidate")
    args=p.parse_args()
    check(all(100<=n<=250000 for n in args.sizes) and len(set(args.sizes))==len(args.sizes),"size range")
    report={"schema_version":1,"storage":args.storage,"revision":args.revision,
            "platform":platform.platform(),"python_sqlite_version":sqlite3.sqlite_version,
            "cpu_count":os.cpu_count(),"method":"synthetic deterministic records; FULL synchronous; no OS cache flush; fresh DB per configuration; first prepared query then warm repetitions; integrity gates not ms thresholds",
            "experiments":[]}
    with tempfile.TemporaryDirectory(prefix="ct-sqlite-") as d:
        base=Path(d)
        for n in args.sizes:
            report["experiments"].append(experiment(args.probe,base,n,500,"wal",True,3 if args.quick else 7))
        if not args.quick:
            report["experiments"].append(experiment(args.probe,base,40000,500,"wal",False,7))
            report["experiments"].append(experiment(args.probe,base,10000,500,"delete",True,7))
            report["experiments"].append(experiment(args.probe,base,10000,100,"wal",True,7))
        report["recovery"]=recovery(args.probe,base)
        report["contracts"]=contracts(args.probe,base)
        report["page_limit_and_rollback"]=page_limit_and_rollback(args.probe,base)
        report["concurrency"]=concurrent_workload(args.probe,base,1000 if args.quick else 40000)
    if args.output:
        args.output.mkdir(parents=True,exist_ok=False)
        (args.output/"sqlite.json").write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps(report,indent=2))


if __name__=="__main__":
    main()
