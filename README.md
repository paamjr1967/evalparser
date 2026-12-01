# evalparser

Run-time evaluator of mathematical expressions stored in text columns, written in PL/pgSQL
for PostgreSQL 12+ (tested on 16.15). Port of a Delphi `TExpressionParser`.

## Install

```sql
\i evalparser.sql
```

## Use

```sql
-- variables are fields of the same row
SELECT id, evalparser(expressao, to_jsonb(m)) FROM medicoes m;

-- variables from several tables
SELECT evalparser(f.expressao, to_jsonb(v) || to_jsonb(m))
FROM vigas v JOIN materiais m USING (material_id) CROSS JOIN formulas f;

-- compile once, evaluate many
ALTER TABLE formulas ADD COLUMN codigo ep_instr[]
  GENERATED ALWAYS AS (evalparser_compile(expressao)) STORED;
SELECT evalparser_run(f.codigo, to_jsonb(v)) FROM ...;
```

| Function | Purpose |
|---|---|
| `evalparser(expr, vars jsonb)` | compile and evaluate |
| `evalparser_try(expr, vars)` | same, `NULL` on error |
| `evalparser_compile(expr)` | compile to `ep_instr[]` (IMMUTABLE) |
| `evalparser_run(code, vars)` | evaluate compiled code |
| `evalparser_rpn(expr)` | readable postfix code |

Functions: `abs fabs sign sqr mod hypot if min max round trunc truncate floor ceil ceiling pow power
intpower sqrt cbrt exp ln log log10 log2 logn sin cos tan asin acos atan atan2 arcsin arccos arctan
arctan2 sinh cosh tanh asinh acosh atanh arcsinh arccosh arctanh radians degrees degtorad radtodeg
pi rand random sum avg mean count stddev stdev variance var`.
Operators: `+ - * / div mod ^ ** ! % = == <> != < > <= >= and or xor not && ||`.
`log(x)` is base 10 (SQL convention); `ln(x)` is the natural logarithm.

## Tests

`python3 tests/run_tests.py` (needs `psql` on `PATH` and a server on socket `/tmp`).

## License

MIT
