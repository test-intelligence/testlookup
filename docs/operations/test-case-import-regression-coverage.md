# Test-case import regression coverage: exploratory QA C1-C4

Baseline: `main` at `8dac24fac7a2c2a1c1fcf6ea07b55d2ac5411f48`, including the background-import and undo implementation from PR #932. The December 30 exploratory report originally tested `8e4ec6414c9dc93b93238222278b2e81040c3f88`.

| Finding | Regression obligations | Executable coverage |
| --- | --- | --- |
| C1: numbered multiline steps collapse | LF, CRLF, semicolon and mixed boundaries; preserve action semicolons, ordered step numbers, plain-line controls and Steps JSON precedence; committed readback | `backend/tests/test_exploratory_import_regressions.py::test_c1_numbered_boundaries_keep_two_steps`, `test_c1_plain_lines_and_json_precedence`; `backend/tests/integration/test_test_case_import_jobs_postgres.py::test_c1_c3_preview_and_committed_steps_and_severity_agree` |
| C2: requirement-link backslashes consume delimiters | CSV/XLSX, zero through four trailing backslashes, embedded semicolons and backslashes, multiple links, every link type; legacy decoding; invalid marked escapes refused; exact committed link equality | `backend/tests/test_exploratory_import_regressions.py::test_c2_requirement_keys_round_trip` and the three other `test_c2_*` tests; `backend/tests/integration/test_test_case_import_undo_postgres.py::test_c2_exported_links_persist_exactly_after_create_import` |
| C3: warning contradicts lowercase normalization | Mixed-case and whitespace controls; preview names the stored severity; standard major has no warning; committed readback | `backend/tests/test_exploratory_import_regressions.py::test_c3_warning_names_the_value_that_will_be_stored`; the C1/C3 PostgreSQL test above |
| C4: literal apostrophe removal is ignored | Literal and formula-like text; unchanged exports and writer-added prefix controls; CSV/XLSX; exact changed-field preview; committed description, version 2, idempotent re-import and undo restoring version 3 | `backend/tests/test_exploratory_import_regressions.py::test_c4_removing_a_literal_apostrophe_is_an_edit`; `backend/tests/integration/test_test_case_import_undo_postgres.py::test_c4_literal_apostrophe_edit_commits_once_and_undo_restores_it` and `test_c4_writer_added_prefix_and_untouched_literal_are_unchanged` |

## Executed evidence

- The initial 42 new unit scenarios on the unchanged baseline produced **16 failures and 26 passing controls**, exposing all four defects. Three additional codec validation controls brought the new unit inventory to 45.
- The corrected implementation passed **182 focused unit/service tests**, including all 45 new unit scenarios, under Python 3.14 with the repository's direct dependency pins.
- All **18 new PostgreSQL scenarios** have passing evidence. The initial run passed 15; three XLSX controls exposed a fixture error (openpyxl inferred a formula for a text edit). The fixture now explicitly writes text cells. All 10 C4 scenarios passed on rerun, including those three. These are fixture-corrected results, not a claim that the original 18-case run was clean.
- PostgreSQL was migrated through revision `0320` in a disposable environment. Valkey and MongoDB were also disposable. The real routes, import service, worker runner, version writes, exports and undo ran; the existing test harness supplies an in-memory object store and a task queue stand-in. Each persisted assertion opens a fresh database session.
- Ruff, the repository quality gate, the touched-module mypy ratchet, prompt-recording checks, API documentation checks, reference-link checks and eight reference-document tests passed.

## CI and remaining boundaries

The new unit module is discovered by the normal backend suite. Both modified PostgreSQL modules are already explicitly included in `.github/workflows/ci.yml`; no new workflow or opt-in switch is required.

Run the focused unit inventory from `backend` with Python 3.14:

```sh
python -m pytest tests/test_exploratory_import_regressions.py \
  tests/test_test_case_import*.py tests/test_test_case_file_columns.py \
  tests/test_test_case_export_v2.py -q
```

With `DATABASE_URL` and `TESTLOOKUP_POSTGRES_TEST_DSN` pointing to a disposable migrated database and the auxiliary service settings pointing to disposable stores:

```sh
python -m pytest tests/integration/test_test_case_import_jobs_postgres.py \
  tests/integration/test_test_case_import_undo_postgres.py \
  -k 'test_c1 or test_c2 or test_c4' -q
```

Full-suite results are reported in the PR separately. This evidence does not cover browser rendering, a live broker/object store, production deployment or release qualification. The requirement-cell format compatibility change and recovery guidance are documented in `UPGRADING.md` and `user-guide/test-management.md`.
