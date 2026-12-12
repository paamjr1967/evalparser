# evalparser

Run-time evaluator of mathematical expressions stored in PostgreSQL tables,
written in PL/pgSQL. No compiled extension, no superuser, no dynamic SQL.

```sql
SELECT id, evalparser(expression, to_jsonb(m)) FROM measurements m;
```

Version 1.1.0 · MIT License · PostgreSQL 12 or later (tested on 16.15; the
workflow in `.github/workflows/tests.yml` runs the tests on 12 to 17).

## Install

Requirements: a PostgreSQL 12+ server, `psql`, and a role with `CREATE` on the
target schema. PL/pgSQL is a trusted language that is installed by default, so
no superuser is needed. No server setting has to be changed.

```bash
createdb evaldemo                       # or use an existing database
psql -d evaldemo -v ON_ERROR_STOP=1 -f evalparser.sql
psql -d evaldemo -c "SELECT evalparser_version(), evalparser('2^10');"
#  1.1.0 | 1024
```

The script can be run again to upgrade: types are created only once, so
generated columns and indexes that depend on them are kept.

## Use

```sql
-- variables are the fields of one row
SELECT evalparser(expression, to_jsonb(m)) FROM measurements m;

-- variables from several joined tables
SELECT evalparser(f.expression, to_jsonb(v) || to_jsonb(m))
FROM beams v JOIN materials m USING (material_id) CROSS JOIN formulas f;

-- compile once, evaluate many: a stored generated column
ALTER TABLE formulas ADD COLUMN code ep_instr[]
  GENERATED ALWAYS AS (evalparser_compile(expression)) STORED;
SELECT evalparser_run(f.code, to_jsonb(v) || to_jsonb(m)) FROM ...;

-- selective binding with arrays (faster; usable in index expressions)
SELECT evalparser_run(code, ARRAY['a','b','c'], ARRAY[a, b, c]) FROM t;
CREATE INDEX ON t ((evalparser_immutable(expression, ARRAY['a','b'], ARRAY[a, b])));
```

| Function | Purpose |
|---|---|
| `evalparser(expr, vars jsonb)` / `(expr, names, vals)` | compile and evaluate |
| `evalparser_try(expr, vars)` | the same, `NULL` on any error |
| `evalparser_immutable(expr, vars)` / `(expr, names, vals)` | IMMUTABLE, PARALLEL SAFE; refuses `random()` |
| `evalparser_compile(expr)` | compile to `ep_instr[]` (IMMUTABLE) |
| `evalparser_run(code, vars)` / `(code, names, vals)` | evaluate compiled code |
| `evalparser_run_immutable(code, …)` | the same, IMMUTABLE, PARALLEL SAFE |
| `evalparser_variables(expr)` | names that must be bound |
| `evalparser_rpn(expr)` | readable postfix code |
| `evalparser_version()` | version string |

Functions, operators, precedence, NULL semantics, limits and binding rules:
[`docs/functions.md`](docs/functions.md).

## Examples and expected output

```bash
for f in examples/0*.sql; do
  psql -X -d evaldemo -f "$f" > "/tmp/$(basename "$f" .sql).out" 2>&1
  diff "/tmp/$(basename "$f" .sql).out" "examples/expected/$(basename "$f" .sql).out" && echo "$f OK"
done
```

Run the examples in order (3 and 5 use the tables of 1 and 2). The expected
outputs were produced on PostgreSQL 16.15.

## PostgreSQL 17 and later

PostgreSQL 17 runs maintenance operations (`CREATE INDEX`, `REINDEX`, `ANALYZE`,
`VACUUM`, `REFRESH MATERIALIZED VIEW`) with `search_path = pg_catalog, pg_temp`.
The last step of `evalparser.sql` qualifies every internal reference with the
schema of installation, so index expressions and materialized views that call
evalparser work on every version. Reinstall after moving the functions to
another schema.

## Tests

Requires Python 3.9+ (standard library only) and `psql` on `PATH`; connection
through the usual `PGHOST`, `PGPORT`, `PGUSER`, `PGDATABASE` variables.

```bash
PGDATABASE=evaldemo python3 tests/run_tests.py           # about 10 s
PGDATABASE=evaldemo python3 tests/run_tests.py --quick   # without the differential test
```

Expected summary: suite 1 `424 / 424`, functions covered `63 / 63`, operators
covered `24 / 24`; suite 2 with every case `ok`; suite 3 `10000 expressions,
0 failures`; last line `ALL PASSED`. The exit status is 0 only when every suite
passes and every function and operator has at least three cases. Results are
written to `tests/results/`.

`sh run_all.sh` installs evalparser, runs every example, compares its output
with `examples/expected/` and runs the test suites.

## Benchmarks

```bash
PGDATABASE=evaldemo python3 tests/bench.py              # all, about 30 min on 2 cores
PGDATABASE=evaldemo python3 tests/bench.py rows sizes   # selected experiments
```

Experiments: `rows sizes variables joins wide arrays memory concurrency
parallel storage updates indexes sensors`. They create tables in the target
database, set `jit = off` and `max_parallel_workers_per_gather = 0` in their
sessions (except `parallel`), and report the median of five runs after one
warm-up run (three for the largest tables). `memory` needs a superuser role
(it reads `/proc/self/status` through `pg_read_file`); `concurrency` needs
`pgbench`. Results: `tests/results/bench_<experiment>.json`; the results
reported in the article are in `tests/results/` of the v1.1.0 release.

## One-command run with Docker

```bash
docker build -t evalparser .
docker run --rm evalparser          # installs, runs the examples and the tests
```

## License

MIT, see [LICENSE](LICENSE).
