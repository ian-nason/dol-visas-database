"""Prove the G4/G5 differences are exactly the committed fix, nothing else.

For each mismatched text column: applying the fix's guard strip to the OLD
published values must reproduce the NEW fingerprint exactly, and the count
of guard-wrapped old values is recorded. For pw_oes_year pre-FY2020: the
value multisets must differ only by values the old INTEGER cast nulled.
Exit 1 unless every difference is attributable.
"""
import json, sys
import duckdb

new_path, old_path, out_path = sys.argv[1], sys.argv[2], sys.argv[3]
con = duckdb.connect(new_path, read_only=True)
con.execute("SET threads=4; SET memory_limit='4GB'")
con.execute(f"ATTACH '{old_path}' AS old (READ_ONLY)")

MISMATCHED = ["agent_attorney_address1", "agent_attorney_address2",
              "agent_attorney_first_name", "agent_attorney_middle_name",
              "employer_address2", "employer_poc_address2",
              "employer_poc_address_2", "job_title",
              "lawfirm_name_business_name", "preparer_business_name",
              "preparer_first_name", "preparer_last_name",
              "secondary_entity_business_name", "trade_name_dba"]

STRIP = ('NULLIF(NULLIF(TRIM(CASE WHEN "{c}" LIKE \'="%"\' '
         'THEN SUBSTR("{c}", 3, LENGTH("{c}") - 3) ELSE "{c}" END), \'\'), \'NULL\')')

report = {"columns": {}, "pw_oes_year_pre2020": {}}
fail = []

for c in MISMATCHED:
    n_guard = con.execute(
        f'SELECT count(*) FROM old.lca WHERE "{c}" LIKE \'="%"\'').fetchone()[0]
    expr = STRIP.format(c=c)
    o = con.execute(f"SELECT count({expr}), sum(hash({expr})) FROM old.lca").fetchone()
    n = con.execute(f'SELECT count("{c}"), sum(hash("{c}")) FROM lca').fetchone()
    ok = [str(x) for x in o] == [str(x) for x in n]
    samples = con.execute(
        f'SELECT DISTINCT "{c}" FROM old.lca WHERE "{c}" LIKE \'="%"\' LIMIT 3').fetchall()
    report["columns"][c] = {
        "old_guard_wrapped_values": n_guard,
        "old_with_fix_applied": [str(x) for x in o],
        "new": [str(x) for x in n],
        "attributable": ok,
        "old_samples": [s[0] for s in samples],
    }
    print(f"[{'PASS' if ok else 'FAIL'}] lca.{c}: {n_guard} guard-wrapped old values; "
          f"old+fix == new: {ok}")
    if not ok:
        fail.append(c)

# pw_oes_year pre-2020 multiset diff
newv = dict(con.execute(
    "SELECT pw_oes_year, count(*) FROM lca WHERE fiscal_year < 2020 "
    "AND pw_oes_year IS NOT NULL GROUP BY 1").fetchall())
oldv = dict(con.execute(
    "SELECT CAST(pw_oes_year AS VARCHAR), count(*) FROM old.lca WHERE fiscal_year < 2020 "
    "AND pw_oes_year IS NOT NULL GROUP BY 1").fetchall())
only_new = {k: v - oldv.get(k, 0) for k, v in newv.items() if v != oldv.get(k, 0)}
only_old = {k: v - newv.get(k, 0) for k, v in oldv.items() if v != newv.get(k, 0)}
# attributable iff: every value only in new is non-integer (old cast nulled it)
# and no value is only in old (the fix never drops a value the cast kept)
def is_int(s):
    try:
        int(s); return True
    except ValueError:
        return False
attr = (not only_old) and all(not is_int(k) for k in only_new)
rows = con.execute("""
    SELECT fiscal_year, source_file, pw_oes_year, count(*) FROM lca
    WHERE fiscal_year < 2020 AND pw_oes_year IS NOT NULL
      AND TRY_CAST(TRY_CAST(pw_oes_year AS DOUBLE) AS INTEGER) IS NULL
    GROUP BY 1,2,3""").fetchall()
report["pw_oes_year_pre2020"] = {
    "new_only_values": only_new, "old_only_values": only_old,
    "rows_old_cast_would_null": [list(map(str, r)) for r in rows],
    "attributable": attr,
}
print(f"[{'PASS' if attr else 'FAIL'}] pw_oes_year pre-2020: new-only={only_new} "
      f"old-only={only_old} cast-nulled rows={rows}")
if not attr:
    fail.append("pw_oes_year_pre2020")

report["overall_attributable"] = not fail
json.dump(report, open(out_path, "w"), indent=2)
print("OVERALL:", "ALL DIFFERENCES ATTRIBUTABLE TO THE FIX" if not fail else f"FAIL {fail}")
sys.exit(1 if fail else 0)
