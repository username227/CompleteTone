"""Optional Python-driver comparison with the earlier DuckDB reserve candidate.
Same generated records and checked query results, not native backend qualification.
No DuckDB dependency for the SQLite prototype or CI.
"""
import argparse
import csv
import json
from pathlib import Path
import platform
import statistics
import tempfile
import time

from evaluate import check, connection, expected, fixture, hash_rows, run

# Equivalent logical queries; standard SQL where feasible. Explicit null order
# keeps the reference grouping output identical independent of backend defaults.
QUERIES = {
    "title_prefix": "SELECT id FROM track WHERE available=1 AND title LIKE 'Track 0001%' ORDER BY title,id",
    "title_substring": "SELECT id FROM track WHERE available=1 AND instr(title,'777')>0 ORDER BY id",
    "artist": "SELECT DISTINCT t.track_id FROM tag t JOIN track a ON a.id=t.track_id WHERE a.available=1 AND t.field_id=1 AND t.raw='Artist 17' AND t.raw<>'' ORDER BY t.track_id",
    "compound": "SELECT DISTINCT c.track_id FROM tag c JOIN track a ON a.id=c.track_id WHERE a.available=1 AND c.field_id=12 AND c.raw='Value 7' AND c.raw<>'' AND EXISTS(SELECT 1 FROM tag p WHERE p.track_id=c.track_id AND p.field_id=3 AND p.num BETWEEN 1990 AND 2005) AND EXISTS(SELECT 1 FROM tag g WHERE g.track_id=c.track_id AND g.field_id=2 AND g.raw='Country') ORDER BY c.track_id",
    "numeric_sort": "SELECT track_id FROM tag WHERE field_id=3 AND num IS NOT NULL ORDER BY num,track_id LIMIT 200",
    "album_group_counts": "SELECT count(*) FROM album_context GROUP BY name,album_artist,year ORDER BY name,album_artist NULLS FIRST,year NULLS FIRST",
    "queue_restore": "SELECT q.track_id FROM queue_item q JOIN track t ON t.id=q.track_id WHERE q.queue_id=1 ORDER BY q.position",
    "history_counts": "SELECT count(*) FROM history GROUP BY track_id ORDER BY track_id",
}

# Only data used by the comparative query workload; DuckDB can choose its own
# storage/index design. SQLite's full relational integrity schema remains in
# the native experiment. CSV staging is not an import benchmark.
TABLES = {
    "track": "id BIGINT, title VARCHAR, available BIGINT",
    "tag": "track_id BIGINT, field_id BIGINT, ordinal BIGINT, raw VARCHAR, num BIGINT",
    "album_context": "track_id BIGINT, slot BIGINT, name VARCHAR, album_artist VARCHAR, year BIGINT, disc BIGINT, number BIGINT, cover VARCHAR",
    "queue_item": "queue_id BIGINT, position BIGINT, track_id BIGINT",
    "history": "id BIGINT, track_id BIGINT, played_at BIGINT",
}


def timing(db,want,repeats):
    result={}
    for name,sql in QUERIES.items():
        times=[]
        for _ in range(repeats+1):
            start=time.perf_counter()
            rows=db.execute(sql).fetchall()
            times.append((time.perf_counter()-start)*1000)
            check(hash_rows(row[0] for row in rows)==hash_rows(want[name]),f"comparison {name} result")
        result[name]={"first_ms":times[0],"median_ms":statistics.median(times[1:]),
                      "max_ms":max(times[1:]),"rows":len(rows)}
    return result


def main():
    import duckdb
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--probe",required=True,type=lambda x:str(Path(x).resolve()))
    p.add_argument("--sizes",nargs="+",type=int,default=[40000,100000])
    p.add_argument("--output",required=True,type=Path)
    args=p.parse_args()
    check(all(100<=n<=250000 for n in args.sizes),"invalid sizes")
    report={"duckdb_version":duckdb.__version__,"platform":platform.platform(),
            "method":"one DuckDB thread, identical query semantics and results, Python row materialization for both; SQLite full indexed native fixture, DuckDB columnar tables and selected simple indexes; different durability/schema coverage; excludes import/write/Android comparison; cache uncontrolled",
            "experiments":[]}
    with tempfile.TemporaryDirectory(prefix="ct-duckdb-compare-") as d:
        base=Path(d)
        for n in args.sizes:
            root=fixture(base,f"records-{n}")
            pop=run(args.probe,"init",root,n,500,"wal",1)
            sqlite=connection(root)
            duckpath=root/"compare.duckdb"
            duck=duckdb.connect(str(duckpath),config={"threads":"1","enable_external_access":"true"})
            try:
                for table,definition in TABLES.items():
                    fields=", ".join(x.split()[0] for x in definition.split(", "))
                    path=root/f"{table}.csv"
                    with path.open("w",newline="",encoding="utf-8") as out:
                        w=csv.writer(out)
                        for row in sqlite.execute(f"SELECT {fields} FROM {table}"):
                            w.writerow(["\\N" if x is None else x for x in row])
                    duck.execute(f"CREATE TABLE {table}({definition})")
                    # Paths come from the newly created harness-owned temp root.
                    escaped=str(path).replace("'","''")
                    duck.execute(f"COPY {table} FROM '{escaped}' (FORMAT CSV, HEADER FALSE, NULLSTR '\\N')")
                duck.execute("CREATE INDEX track_idx ON track(id); CREATE INDEX tag_track_idx ON tag(track_id); CREATE INDEX tag_raw_idx ON tag(field_id,raw); CREATE INDEX album_name_idx ON album_context(name);")
                duck.execute("CHECKPOINT")
                want=expected(n)
                sql_times=timing(sqlite,want,5)
                duck_times=timing(duck,want,5)
                report["experiments"].append({"tracks":n,"sqlite_runtime":sqlite.execute("SELECT sqlite_version()").fetchone()[0],
                    "sqlite_native_fixture_version":pop["sqlite_version"],"sqlite_ms":sql_times,"duckdb_ms":duck_times,
                    "sqlite_fixture_bytes":(root/"library.sqlite").stat().st_size,"duckdb_subset_bytes":duckpath.stat().st_size})
            finally:
                duck.close();sqlite.close()
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open("x") as f:json.dump(report,f,indent=2);f.write("\n")
    print(json.dumps(report,indent=2))


if __name__=="__main__":
    main()
