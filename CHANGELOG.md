# Changelog

## 2026-12-25 — perm_2024 era re-publication: three columns restored

- DOL re-published all three perm_2024-era disclosure files on 2026-12-21
  (PERM FY2026 Q4 14:13:46 GMT, FY2025 Q4 14:21:23 GMT, New Form FY2024 Q4
  14:19:12 GMT), adding three columns that the files had previously lacked:
  `COUNTRY_OF_CITIZENSHIP`, `FOREIGN_WORKER_BIRTH_COUNTRY`,
  `CLASS_OF_ADMISSION`. These map to canonical columns already populated in
  the perm_2015/perm_2020 eras, so the era's rows (FY2024 new-form, FY2025,
  FY2026) change from all-NULL to populated: `country_of_citizenship` now
  0.0% NULL (was 24.5%), `foreign_worker_birth_country` 0.1% (was 24.6%),
  `class_of_admission` 6.2% (was 30.6%). Three crosswalk rows added.
- Everything else is proven identical to the 2026-12-23 release: per-partition
  row counts equal, every lca column and every other perm column fingerprint-
  identical (gates G1-G7 in `rebuild_20261224.py`); the same 171,079 FY2026
  case numbers with zero value changes in all 138 previously mapped columns.
  `pw_level` / `pw_determination_date` remain structurally absent from the
  perm_2024 era source files.
- First complete per-file source lock recorded
  (`releases/source-lock-2026-12-25.json`): the five FY2026 inputs asserted
  bit-identical to the 2026-11-16 lock (PERM Q4 against its new lock,
  sha256 4166a9cd…), all other inputs hashed and recorded.


## 2026-12-23 — pw_oes_year correction

- **Fix: `lca.pw_oes_year` is now carried verbatim as the source's wage-year
  interval string.** From FY2020 on, the source `PW_OES_YEAR` column holds the
  OFLC wage-year interval as text (`7/1/2020 - 6/30/2021`; also mid-year
  starts such as `10/08/2020 - 6/30/2021`), which the previous `INTEGER` cast
  silently nulled — the column was NULL for every FY2020–FY2026 row. It is
  now `VARCHAR`, kept exactly as disclosed; FY2019-era values are plain years
  like `2018` and are unchanged. No other column and no row count changed
  from the 2026-11-16 release.
- `perm` is carried unchanged from the 2026-11-16 release. The fix touches no
  PERM column, and DOL re-published `PERM_Disclosure_Data_FY2026_Q4.xlsx` on
  2026-12-21 with different content; the revised file is new source data for
  the next quarterly refresh, not for this correction.
- 1,459 text values across 14 LCA columns (e.g.
  `secondary_entity_business_name`, `job_title`, `trade_name_dba`) that were
  previously stored with a literal Excel `="…"` formula guard are now stored
  unwrapped; one FY2019 `pw_oes_year` value (`N/A`) that the INTEGER cast
  dropped is kept verbatim. The technical `_columns` table now lists each
  column once (it previously repeated every row four times).

## 2026-09-14 — Data refresh (FY2026 Q3)

- Rebuilt from the OFLC FY2026 Q3 disclosure files (determinations through
  2026-06-30, posted August 2026), replacing the cumulative Q2 files.
  Total rows 8,533,076 → 8,812,639: `lca` 7,479,697 (FY2026 to date
  437,496, was 259,200), `perm` 1,332,942 (FY2026 to date 112,550).
- **Fix: date columns were 100% NULL in the July release.** DuckDB's
  `read_xlsx(all_varchar=true)` returns Excel date serials as text (`45931`),
  which the DATE cast silently rejected, so `decision_date`, `received_date`,
  `original_cert_date` and `orig_file_date` were empty in both tables (and
  `begin_date`/`end_date` partly). The cast now converts serials, and
  validation fails if `decision_date`/`received_date` are not populated.
- DOL made no layout changes: the Q3 LCA (98 columns) and PERM (137 columns)
  headers are identical to Q2, so the crosswalks are unchanged.
- Builder now fails loudly if a source file carries a column that is neither
  in the crosswalk nor in the new `known_unmapped.json` (the 464 columns we
  intentionally drop, e.g. FY2019 secondary-worksite groups 2-10); previously
  unknown columns were dropped silently. Validation now also asserts every
  fiscal year FY2015-FY2026 is present and `is_latest` is unique per case.
- DuckDB memory limit lowered to 5 GB (was 8 GB) with 4 threads so the build
  fits the 10 GB build VM; `publish_to_hf.py --card-only` re-uploads the
  dataset card without re-uploading the file.

## 2026-07-07 — Initial release

- `lca`: H-1B/H-1B1/E-3 Labor Condition Applications, FY2015 through
  FY2026-to-date (~7.25M rows, 106 harmonized columns from 4 source-layout
  eras).
- `perm`: PERM labor certification applications, FY2015 through
  FY2026-to-date (~1.28M rows, 69 curated analytical columns from 3 form
  eras; remaining source columns documented as drops in the crosswalk).
- All disclosure rows kept; `is_latest` flags the most recent appearance of
  each case number per program.
- Categorical domains normalized across eras (case_status casing, wage
  levels, Y/N flags, literal 'NULL' strings).
- Known upstream limits: FY2024+ PERM form drops citizenship/admission-class
  and foreign-worker education fields; FY2019 LCA secondary worksite groups
  (2-10) not retained; H-2A/H-2B/CW-1/prevailing-wage files out of scope.
