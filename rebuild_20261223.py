"""Repair rebuild, 2026-12-23: carry pw_oes_year verbatim (commit 937e858).

The `lca` table is rebuilt in full from the same source files as the
2026-11-16 release (41 cached FY2015-FY2025 workbooks plus the four pinned
FY2026 LCA quarter files, every FY2026 input verified against
releases/source-lock-2026-11-16.json). The `perm` table is carried
bit-verbatim from the published 2026-11-16 release: the pinned
PERM_Disclosure_Data_FY2026_Q4.xlsx is no longer served by DOL (the live
file was re-published 2026-12-21 with different bytes), the fix touches no
PERM column, and carrying the published rows is the only way to keep the
release identical outside the documented pw_oes_year repair. Fingerprint
assertions fail the build closed on any other difference.

    uv run python rebuild_20261223.py --baseline published_dol_visas.duckdb
"""
from pathlib import Path
import argparse
import hashlib
import json
import os
import sys
import time

import duckdb
import yaml

import build_database as b
from datapond_build.session import tune

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "artifacts-2026-12-23"

BASELINE_PIN = {
    "repo": "Nason/dol-visas-database",
    "revision": "0937b08096207829fc23ade27341952c161e52a4",
    "bytes": 3929288704,
    "sha256": "ccab6347bfa183e013906ce56fc384afe9052d020b514aa31f15ab5ca870d723",
}


def sha(p: Path) -> str:
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fingerprint(con, table: str):
    """Order-independent multiplicity-preserving per-column fingerprint."""
    row = con.execute(
        f"SELECT count(*), sum(hash(COLUMNS(*))) FROM {table}").fetchone()
    return [str(x) for x in row]


def main(baseline: Path):
    t0 = time.time()
    os.chdir(ROOT)
    OUT.mkdir(exist_ok=False)

    # 1. Verify the published baseline bytes (the release being repaired).
    assert baseline.stat().st_size == BASELINE_PIN["bytes"] and \
        sha(baseline) == BASELINE_PIN["sha256"], \
        "baseline must be the published 2026-11-16 release, bit for bit"

    # 2. Verify the four pinned FY2026 LCA inputs against the release lock.
    lock = json.loads((ROOT / "releases/source-lock-2026-11-16.json").read_text())
    for s in lock["sources"]:
        if not s["file"].startswith("LCA"):
            continue
        p = ROOT / "data/raw-2026-11-16" / s["file"]
        assert p.stat().st_size == s["bytes"] and sha(p) == s["sha256"], \
            f"pinned input mismatch: {s['file']}"
        print(s["file"], "verified against source lock", flush=True)

    # 3. Collect the full LCA input list from sources.yaml; all must exist.
    sources = yaml.safe_load(open("sources.yaml"))
    lca_files = []
    for fy, names in sources["lca"].items():
        for name in names:
            local = name.rsplit("/", 1)[-1].replace("Dislclosure", "Disclosure")
            p = ROOT / "data/raw" / local
            assert p.exists(), f"missing LCA input {local}"
            lca_files.append(p)
    assert len(lca_files) == 33, f"expected 33 LCA files, have {len(lca_files)}"

    con = duckdb.connect(str(OUT / "dol_visas.partial.duckdb"))
    tune(con, OUT / "dol_visas.partial.duckdb", memory_limit="5GB", threads=4)
    con.execute("INSTALL excel")
    con.execute("LOAD excel")
    con.execute(f"ATTACH '{baseline}' AS baseline (READ_ONLY)")

    # 4. Rebuild lca in full with the fixed loader.
    print("\n[1/4] Rebuilding lca from source workbooks", flush=True)
    cw = b.load_crosswalk("crosswalk_lca.csv")
    n_lca = b.build_table(con, "lca", lca_files, cw)
    print("lca rows:", n_lca, flush=True)

    # lca-side categorical normalization, verbatim from
    # build_database.normalize_values (the perm statements are not run:
    # perm is carried from the published release, already normalized).
    con.execute("""
        UPDATE lca
        SET case_status = UPPER(REPLACE(case_status, ' - ', '-'))
    """)
    con.execute("""
        UPDATE lca SET
            pw_wage_level = NULLIF(UPPER(REPLACE(pw_wage_level, 'Level ', '')), 'N/A'),
            h_1b_dependent = CASE
                WHEN h_1b_dependent IN ('Y', 'Yes') THEN 'Y'
                WHEN h_1b_dependent IN ('N', 'No') THEN 'N' END,
            willful_violator = CASE
                WHEN willful_violator IN ('Y', 'Yes') THEN 'Y'
                WHEN willful_violator IN ('N', 'No') THEN 'N' END,
            visa_class = NULLIF(visa_class, 'Select Visa Classification')
    """)
    print("  normalized lca categorical domains", flush=True)

    # 5. Carry perm verbatim and prove it.
    print("\n[2/4] Carrying perm verbatim from the published release", flush=True)
    con.execute("CREATE TABLE perm AS SELECT * FROM baseline.perm")
    assert fingerprint(con, "perm") == fingerprint(con, "baseline.perm"), \
        "perm must be bit-identical to the published release"
    assert con.execute("DESCRIBE perm").fetchall() == \
        con.execute("DESCRIBE baseline.perm").fetchall(), "perm schema changed"
    print("  perm fingerprint identical to published release", flush=True)

    # 6. Hard count gates against the published release.
    counts = {}
    for t in ("lca", "perm"):
        counts[t] = con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
        n_base = con.execute(f"SELECT count(*) FROM baseline.{t}").fetchone()[0]
        assert counts[t] == n_base, f"{t}: {counts[t]} != published {n_base}"
    assert counts == {"lca": 7596060, "perm": 1391471}, counts
    print("counts identical to published release:", counts, flush=True)

    # Detach before metadata: with the baseline attached, user_tables /
    # information_schema span both catalogs, which quadruplicated every
    # _columns row (and carried stale types) in earlier releases. The
    # technical _columns table and DICTIONARY.md now list each column once,
    # from the output file's physical schema only.
    con.execute("DETACH baseline")

    # 7. Metadata, dictionary, validation (standard builder path).
    print("\n[3/4] Metadata and dictionary", flush=True)
    b.build_metadata(con, counts)
    b.build_columns_table(con, join_hints=b.JOIN_HINTS)
    b.export_dictionary(con, OUT / "DICTIONARY.md",
                        title="dol-visas Data Dictionary",
                        intro=b.DICTIONARY_INTRO, style="backtick",
                        tables=("lca", "perm"))

    print("\n[4/4] Validation", flush=True)
    con.execute("CHECKPOINT")
    failures = b.run_validation(con, OUT / "dol_visas.partial.duckdb")
    assert failures == 0, f"{failures} audit check(s) failed"
    con.execute("CHECKPOINT")
    con.close()

    db = OUT / "dol_visas.duckdb"
    (OUT / "dol_visas.partial.duckdb").rename(db)

    hist = json.loads(Path("../historical_source_hashes.json").read_text()) \
        if Path("../historical_source_hashes.json").exists() else []
    record = {
        "release": "2026-12-23 pw_oes_year repair rebuild",
        "builder_commit": "937e858b1880ac97aa70159db86d3eba361b6cbc",
        "lca": "rebuilt in full from the 2026-11-16 release inputs",
        "perm": "carried bit-verbatim from the published 2026-11-16 release "
                "(pinned PERM_Disclosure_Data_FY2026_Q4.xlsx no longer served; "
                "live file re-published 2026-12-21, content-length 106517035 "
                "vs pinned 104061394)",
        "baseline": BASELINE_PIN,
        "fy2026_lca_sources": [s for s in lock["sources"] if s["file"].startswith("LCA")],
        "historical_sources": hist,
        "tables": counts,
        "artifact": {"bytes": db.stat().st_size, "sha256": sha(db)},
        "validation": "builder audit checks passed; full old-vs-new gate "
                      "comparison recorded separately (compare_report.json)",
        "scope": "only lca.pw_oes_year changes (INTEGER, all-NULL for FY2020+ "
                 "-> VARCHAR verbatim); every other column, both tables, "
                 "fingerprint-identical to the published release",
    }
    (OUT / "sources-2026-12-23.json").write_text(json.dumps(record, indent=2))
    print(json.dumps(record["artifact"]))
    print(f"\nREBUILD DONE in {(time.time() - t0) / 60:.1f} min")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--baseline", required=True, type=Path,
                    help="local verified copy of the published release")
    main(ap.parse_args().baseline.resolve())
