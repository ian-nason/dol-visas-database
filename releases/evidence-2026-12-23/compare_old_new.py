"""Fail-closed comparison: new rebuild vs published dol-visas (local copies).

Usage: uv run python ../compare_old_new.py NEW.duckdb OLD.duckdb OUT.json
Gates (exit 1 on failure):
  G1 per-table row counts identical
  G2 per (fiscal_year, quarter, source_file) row counts identical
  G3 schema identical except pw_oes_year INTEGER->VARCHAR
  G4 per-column fingerprints (count non-null + sum(hash)) identical for every
     shared column except pw_oes_year (is_latest reported separately, not a
     hard gate: ROW_NUMBER tie-breaks among identical duplicate rows)
  G5 pw_oes_year: FY2021_Q1 = 65,000 non-null in new, 0 in old; pre-FY2020
     values identical as strings (old INTEGER cast to VARCHAR vs new verbatim)
  G6 no residual '="..."' guard values in the new DB
"""
import json, sys
import duckdb

new_path, old_path, out_path = sys.argv[1], sys.argv[2], sys.argv[3]
con = duckdb.connect(new_path, read_only=True)
con.execute("SET threads=4; SET memory_limit='4GB'")
con.execute(f"ATTACH '{old_path}' AS old (READ_ONLY)")

report = {"new": new_path, "old": old_path, "gates": {}, "detail": {}}
fail = []

def gate(name, ok, detail=""):
    report["gates"][name] = {"pass": bool(ok), "detail": detail}
    print(f"[{'PASS' if ok else 'FAIL'}] {name} {detail[:300]}")
    if not ok:
        fail.append(name)

# G1 per-table counts
counts = {}
for t in ("lca", "perm"):
    n_new = con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
    n_old = con.execute(f"SELECT count(*) FROM old.{t}").fetchone()[0]
    counts[t] = {"old": n_old, "new": n_new}
gate("G1_table_counts", all(v["old"] == v["new"] for v in counts.values()), json.dumps(counts))
report["detail"]["table_counts"] = counts

# G2 per source_file counts
g2_ok, g2_diff = True, []
pf = {}
for t in ("lca", "perm"):
    q = f"SELECT fiscal_year, coalesce(quarter,''), source_file, count(*) FROM {{}} GROUP BY 1,2,3"
    new_c = {r[:3]: r[3] for r in con.execute(q.format(t)).fetchall()}
    old_c = {r[:3]: r[3] for r in con.execute(q.format('old.' + t)).fetchall()}
    pf[t] = {f"{k[0]}|{k[1]}|{k[2]}": {"old": old_c.get(k, 0), "new": new_c.get(k, 0)}
             for k in sorted(set(new_c) | set(old_c))}
    for k in sorted(set(new_c) | set(old_c)):
        if new_c.get(k) != old_c.get(k):
            g2_ok = False
            g2_diff.append((t, k, old_c.get(k), new_c.get(k)))
gate("G2_per_file_counts", g2_ok, json.dumps(g2_diff[:10]))
report["detail"]["per_file_counts"] = pf

# G3 schema
g3_ok, g3_diff = True, []
for t in ("lca", "perm"):
    new_s = {r[0]: r[1] for r in con.execute(f"DESCRIBE {t}").fetchall()}
    old_s = {r[0]: r[1] for r in con.execute(f"DESCRIBE old.{t}").fetchall()}
    for c in sorted(set(new_s) | set(old_s)):
        if new_s.get(c) != old_s.get(c):
            if not (t == "lca" and c == "pw_oes_year"
                    and old_s.get(c) == "INTEGER" and new_s.get(c) == "VARCHAR"):
                g3_ok = False
            g3_diff.append((t, c, old_s.get(c), new_s.get(c)))
gate("G3_schema", g3_ok, json.dumps(g3_diff))
report["detail"]["schema_diffs"] = g3_diff

# G4 per-column fingerprints
g4_ok, g4_diff, fps = True, [], {}
for t in ("lca", "perm"):
    cols = [r[0] for r in con.execute(f"DESCRIBE {t}").fetchall()]
    for c in cols:
        if t == "lca" and c == "pw_oes_year":
            continue
        q = 'SELECT count("{c}"), sum(hash("{c}")) FROM {t}'
        n = con.execute(q.format(c=c, t=t)).fetchone()
        o = con.execute(q.format(c=c, t="old." + t)).fetchone()
        same = (str(n[0]) == str(o[0]) and str(n[1]) == str(o[1]))
        fps[f"{t}.{c}"] = {"old": [str(o[0]), str(o[1])], "new": [str(n[0]), str(n[1])], "match": same}
        if not same:
            if c == "is_latest":
                continue  # reported, judged below
            g4_ok = False
            g4_diff.append((t, c, [str(o[0]), str(o[1])], [str(n[0]), str(n[1])]))
gate("G4_column_fingerprints", g4_ok, json.dumps(g4_diff[:10]))
il = {k: v for k, v in fps.items() if k.endswith(".is_latest")}
report["detail"]["is_latest_fingerprints"] = il
report["detail"]["fingerprint_mismatches"] = g4_diff

# G5 pw_oes_year
proof = {}
proof["fy2021_q1_nonnull_new"] = con.execute(
    "SELECT count(pw_oes_year) FROM lca WHERE source_file='LCA_Disclosure_Data_FY2021_Q1.xlsx'").fetchone()[0]
proof["fy2021_q1_rows_new"] = con.execute(
    "SELECT count(*) FROM lca WHERE source_file='LCA_Disclosure_Data_FY2021_Q1.xlsx'").fetchone()[0]
proof["fy2021_q1_nonnull_old"] = con.execute(
    "SELECT count(pw_oes_year) FROM old.lca WHERE source_file='LCA_Disclosure_Data_FY2021_Q1.xlsx'").fetchone()[0]
by_fy = {}
for fy, o_n, in con.execute("SELECT fiscal_year, count(pw_oes_year) FROM old.lca GROUP BY 1 ORDER BY 1").fetchall():
    by_fy[fy] = {"old": o_n}
for fy, n_n in con.execute("SELECT fiscal_year, count(pw_oes_year) FROM lca GROUP BY 1 ORDER BY 1").fetchall():
    by_fy.setdefault(fy, {})["new"] = n_n
proof["nonnull_by_fy"] = by_fy
pre = con.execute("""
    SELECT count(pw_oes_year), sum(hash(pw_oes_year)) FROM lca WHERE fiscal_year < 2020""").fetchone()
pre_old = con.execute("""
    SELECT count(pw_oes_year), sum(hash(CAST(pw_oes_year AS VARCHAR))) FROM old.lca WHERE fiscal_year < 2020""").fetchone()
proof["pre2020_new"] = [str(pre[0]), str(pre[1])]
proof["pre2020_old_as_varchar"] = [str(pre_old[0]), str(pre_old[1])]
proof["samples_new"] = {str(fy): [v[0] for v in con.execute(
    "SELECT DISTINCT pw_oes_year FROM lca WHERE fiscal_year=? AND pw_oes_year IS NOT NULL LIMIT 5",
    [fy]).fetchall()] for fy in (2019, 2020, 2021, 2024, 2026)}
g5_ok = (proof["fy2021_q1_nonnull_new"] == 65000 and proof["fy2021_q1_nonnull_old"] == 0
         and proof["fy2021_q1_rows_new"] == 80622
         and proof["pre2020_new"] == proof["pre2020_old_as_varchar"])
gate("G5_pw_oes_year", g5_ok, json.dumps({k: proof[k] for k in
     ("fy2021_q1_nonnull_new", "fy2021_q1_nonnull_old", "fy2021_q1_rows_new",
      "pre2020_new", "pre2020_old_as_varchar")}))
report["detail"]["pw_oes_year"] = proof

# G6 no residual guard values in new DB (varchar cols)
resid = []
for t in ("lca", "perm"):
    vcols = [r[0] for r in con.execute(f"DESCRIBE {t}").fetchall() if r[1] == "VARCHAR"]
    preds = " + ".join(f'count(*) FILTER ("{c}" LIKE \'="%\')' for c in vcols)
    n = con.execute(f"SELECT {preds} FROM {t}").fetchone()[0]
    if n:
        for c in vcols:
            k = con.execute(f'SELECT count(*) FROM {t} WHERE "{c}" LIKE \'="%\'').fetchone()[0]
            if k:
                resid.append((t, c, k))
gate("G6_no_residual_guard", not resid, json.dumps(resid))
report["detail"]["residual_guard"] = resid

report["overall_pass"] = not fail
json.dump(report, open(out_path, "w"), indent=2)
print("OVERALL:", "PASS" if not fail else f"FAIL {fail}")
sys.exit(1 if fail else 0)
