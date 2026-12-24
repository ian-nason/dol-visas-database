"""Quarter-file re-publication rebuild, 2026-12-23/24 (run-20261223-fable, sources lane).

DOL re-published PERM_Disclosure_Data_FY2026_Q4.xlsx on 2026-12-21
(106,517,035 bytes, sha256 4166a9cd..., vs 104,061,394 / 51f2ac7b... in the
2026-11-16 lock). A faithful field-level comparison against the published
release c2c05813 (builder cast + normalize semantics, join on the identical
171,079 case numbers) proved:

  * every one of the 138 previously mapped canonical columns is cell-for-cell
    IDENTICAL (zero changes; zero cases added or removed);
  * pw_level / pw_determination_date remain structurally absent from the
    perm_2024 era source (still all-null; DOL did not add those columns);
  * the re-published file ADDS three fully populated source columns that the
    perm_2015/perm_2020 eras already map: COUNTRY_OF_CITIZENSHIP (171,074
    non-blank), FOREIGN_WORKER_BIRTH_COUNTRY (171,079), CLASS_OF_ADMISSION
    (171,044) — restoring continuity of three EXISTING canonical columns.

That is a content change, so this rebuild republishes with the three new
perm_2024 crosswalk rows. Every other input must be bit-identical to the
2026-11-16 source lock, and the output must be identical to release c2c05813
outside the three restored columns (which may change only in the FY2026 Q4
partition). All gates fail closed.

    python rebuild_20261224.py
"""
from pathlib import Path
import hashlib
import json
import sys
import time

import duckdb

sys.path.insert(0, "/home/inason/datapond-maintenance/datapond-build/src")

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "artifacts-2026-12-24"
PIN = ("https://huggingface.co/datasets/Nason/dol-visas-database/resolve/"
       "c2c05813b8f7dfcc1df6ab5a6c461a6d2c1a60ad/dol_visas.duckdb")

NEW_PERM_LOCK = {
    "file": "PERM_Disclosure_Data_FY2026_Q4.xlsx",
    "url": "https://www.dol.gov/media/PERM_Disclosure_Data_FY2026_Q4.xlsx",
    "bytes": 106_517_035,
    "sha256": "4166a9cd72df7a1a2a2bd6ddf1acc45e07162ba5f1a502fe58272b2cf1db44ff",
    "last_modified": "Mon, 21 Dec 2026 14:13:46 GMT",
    "retrieved_utc": "2026-12-23T23:18:26Z",
}
RESTORED = ["country_of_citizenship", "foreign_worker_birth_country",
            "class_of_admission"]
NEW_SRC = "PERM_Disclosure_Data_FY2026_Q4.xlsx"


def sha(p: Path) -> str:
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def main() -> int:
    t0 = time.time()
    import os
    os.chdir(ROOT)
    OUT.mkdir(exist_ok=False)

    # 1. Download/refresh raws via the builder's own downloader, then verify
    #    EVERY input hash: the 2026-11-16 lock for every file except the
    #    re-published PERM Q4, which must match the new lock.
    import yaml
    import build_database as b
    sources = yaml.safe_load(open("sources.yaml"))
    files = b.download_all(sources)
    lock = json.loads((ROOT / "releases/source-lock-2026-11-16.json").read_text())
    pinned = {s["file"]: s for s in lock["sources"]}
    pinned[NEW_PERM_LOCK["file"]] = NEW_PERM_LOCK
    verified = []
    for program, path in files:
        want = pinned.get(path.name)
        assert want is not None, f"no pinned identity for {path.name}"
        got_bytes = path.stat().st_size
        got_sha = sha(path)
        assert got_bytes == want["bytes"] and got_sha == want["sha256"], (
            f"input mismatch {path.name}: {got_bytes}/{got_sha} != "
            f"{want['bytes']}/{want['sha256']}")
        verified.append({"file": path.name, "bytes": got_bytes, "sha256": got_sha})
        print(f"verified {path.name}", flush=True)
    (OUT / "sources-2026-12-24.json").write_text(json.dumps({
        "note": "all inputs bit-identical to releases/source-lock-2026-11-16.json "
                "except PERM_Disclosure_Data_FY2026_Q4.xlsx (new lock below)",
        "new_perm_lock": NEW_PERM_LOCK,
        "verified": verified}, indent=1) + "\n")

    # 2. Full standard build via the existing builder.
    out_db = OUT / "dol_visas.duckdb"
    sys.argv = ["build_database.py", "--output", str(out_db)]
    os.environ["DATAPOND_REFRESH"] = "skip"   # raws just verified above
    b.main()

    # 3. Fail-closed comparison with the published release c2c05813.
    con = duckdb.connect(str(out_db), read_only=True)
    con.execute("SET threads=2; SET memory_limit='4GB'")
    con.execute(f"ATTACH '{PIN}' AS old (READ_ONLY)")
    report = {"gates": {}}
    fail = []

    def gate(name, ok, detail=""):
        report["gates"][name] = {"pass": bool(ok), "detail": str(detail)[:400]}
        print(f"[{'PASS' if ok else 'FAIL'}] {name} {str(detail)[:200]}", flush=True)
        if not ok:
            fail.append(name)

    # G1 per-table row counts
    for t in ("lca", "perm"):
        a = con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
        o = con.execute(f"SELECT count(*) FROM old.{t}").fetchone()[0]
        gate(f"G1 {t} row count", a == o, f"{a} vs {o}")

    # G2 per-partition row counts
    for t in ("lca", "perm"):
        a = con.execute(f"SELECT fiscal_year, quarter, source_file, count(*) "
                        f"FROM {t} GROUP BY 1,2,3 ORDER BY 1,2,3").fetchall()
        o = con.execute(f"SELECT fiscal_year, quarter, source_file, count(*) "
                        f"FROM old.{t} GROUP BY 1,2,3 ORDER BY 1,2,3").fetchall()
        gate(f"G2 {t} partition counts", a == o,
             f"{len(a)} partitions" if a == o else f"{set(a) ^ set(o)}")

    # G3 lca: every column fingerprint identical (count non-null + sum(hash))
    def fp(conn, rel, col):
        return conn.execute(
            f'SELECT count("{col}"), sum(hash("{col}")) FROM {rel}').fetchone()

    # is_latest is excluded from the fingerprint gates: ROW_NUMBER tie-breaks
    # among identical duplicate rows are engine-order dependent across runs
    # (same convention as compare_old_new.py for release c2c05813). Its
    # invariant is enforced by G7 and its diff is REPORTED below.
    lca_cols = [r[0] for r in con.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name='lca' ORDER BY ordinal_position").fetchall()
        if r[0] != "is_latest"]
    bad = [c for c in lca_cols if fp(con, "lca", c) != fp(con, "old.lca", c)]
    gate("G3 lca column fingerprints identical", not bad, bad)

    # G4 perm: identical fingerprints for every column EXCEPT the restored three
    perm_cols = [r[0] for r in con.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name='perm' ORDER BY ordinal_position").fetchall()
        if r[0] != "is_latest"]
    bad = [c for c in perm_cols if c not in RESTORED
           and fp(con, "perm", c) != fp(con, "old.perm", c)]
    gate("G4 perm non-restored column fingerprints identical", not bad, bad)

    # G5 restored columns: outside the FY2026 Q4 partition nothing changed
    for c in RESTORED:
        a = con.execute(f'SELECT count("{c}"), sum(hash("{c}")) FROM perm '
                        f"WHERE source_file <> '{NEW_SRC}'").fetchone()
        o = con.execute(f'SELECT count("{c}"), sum(hash("{c}")) FROM old.perm '
                        f"WHERE source_file <> '{NEW_SRC}'").fetchone()
        gate(f"G5 {c} unchanged outside FY2026 Q4", a == o, f"{a} vs {o}")

    # G6 restored columns now populated in FY2026 Q4 (previously 0 non-null)
    counts = {}
    for c in RESTORED:
        new_nn = con.execute(f'SELECT count("{c}") FROM perm '
                             f"WHERE source_file = '{NEW_SRC}'").fetchone()[0]
        old_nn = con.execute(f'SELECT count("{c}") FROM old.perm '
                             f"WHERE source_file = '{NEW_SRC}'").fetchone()[0]
        counts[c] = {"new_nonnull": new_nn, "old_nonnull": old_nn}
        gate(f"G6 {c} populated in FY2026 Q4", old_nn == 0 and new_nn > 170_000,
             counts[c])
    report["restored_counts"] = counts

    # G7 is_latest invariant (+ reported, non-gating diff vs old)
    report["is_latest_diff_vs_old"] = {}
    for t in ("lca", "perm"):
        a = con.execute(f"SELECT count(*) FILTER (is_latest), "
                        f"count(DISTINCT case_number) FROM {t}").fetchone()
        gate(f"G7 {t} one is_latest per case", a[0] == a[1], a)
        d = con.execute(f"""
            SELECT count(*) FROM {t} n JOIN old.{t} o
            USING (case_number, source_file, fiscal_year)
            WHERE n.is_latest <> o.is_latest
              AND n.decision_date IS NOT DISTINCT FROM o.decision_date
              AND n.received_date IS NOT DISTINCT FROM o.received_date""").fetchone()[0]
        report["is_latest_diff_vs_old"][t] = d

    con.close()
    report["db"] = {"path": str(out_db), "bytes": out_db.stat().st_size,
                    "sha256": sha(out_db)}
    (OUT / "compare-2026-12-24.json").write_text(json.dumps(report, indent=1) + "\n")
    print(json.dumps(report["db"], indent=1))
    print(f"REBUILD {'FAILED: ' + ', '.join(fail) if fail else 'DONE'} "
          f"in {(time.time() - t0) / 60:.1f} min")
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
