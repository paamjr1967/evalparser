"""Run the examples, write examples/expected/*.out and tests/results/examples.json.

Usage (from the repository root, after installing evalparser.sql):
    PGHOST=... PGUSER=... PGDATABASE=... python3 tests/example_data.py
"""
import json, os, re, subprocess, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EX = os.path.join(ROOT, 'examples')
OUT = os.path.join(EX, 'expected')
RES = os.path.join(ROOT, 'tests', 'results')
os.makedirs(OUT, exist_ok=True)


def psql(sql, *extra):
    return subprocess.run(['psql', '-X', '-q', '-A', '-t', '-v', 'ON_ERROR_STOP=1', *extra, '-c', sql],
                          capture_output=True, text=True, check=True).stdout


def rows(sql):
    return [l.split('|') for l in psql(sql).strip().split('\n') if l]


# 1. expected outputs, in order (examples 3 and 5 use the tables of 1 and 2)
for f in sorted(os.listdir(EX)):
    if f.endswith('.sql'):          # same command as run_all.sh, so that its diff compares like with like
        r = subprocess.run(['psql', '-X', '-f', os.path.join('examples', f)], cwd=ROOT,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if r.returncode or 'ERROR' in r.stdout:
            raise SystemExit(f'{f} failed:\n{r.stdout}')
        open(os.path.join(OUT, f[:-4] + '.out'), 'w').write(r.stdout)
        print('ok', f)

D = {}
# 2. Example 1 (run again: example 5 changes one of its rows)
subprocess.run(['psql', '-X', '-q', '-v', 'ON_ERROR_STOP=1', '-f', os.path.join(EX, '01_formula_column.sql')],
               capture_output=True, check=True)
D['ex1'] = [[int(i), a, b, c, ' '.join(e.split()), f'{float(v):.6f}'] for i, a, b, c, e, v in
            rows("SELECT id, field_a, field_b, field_c, expression, result FROM measurements ORDER BY id")]
# 3. Example 2
beams = rows("""SELECT v.beam_id, v.p, v.l, v.b, v.h, m.material, m.e, m.fy,
                 evalparser_run(f1.code, to_jsonb(v) || to_jsonb(m)), evalparser_run(f2.code, to_jsonb(v) || to_jsonb(m)),
                 evalparser_run(f3.code, to_jsonb(v) || to_jsonb(m)), evalparser_run(f4.code, to_jsonb(v) || to_jsonb(m)),
                 evalparser_run(f5.code, to_jsonb(v) || to_jsonb(m))
               FROM beams v JOIN materials m USING (material_id), formulas f1, formulas f2, formulas f3, formulas f4, formulas f5
               WHERE f1.formula_id = 1 AND f2.formula_id = 2 AND f3.formula_id = 3 AND f4.formula_id = 4 AND f5.formula_id = 5
               ORDER BY 1""")
D['beams'] = [dict(beam_id=int(r[0]), p=float(r[1]), l=float(r[2]), b=float(r[3]), h=float(r[4]), material=r[5],
                   e=float(r[6]), fy=float(r[7]), I=float(r[8]), delta=float(r[9]), sigma=float(r[10]), util=float(r[11]),
                   safe=int(float(r[12]))) for r in beams]
# independent check of Example 2 in Python
for b in D['beams']:
    I = b['b'] * b['h'] ** 3 / 12
    d = b['p'] * b['l'] ** 3 / (48 * b['e'] * I)
    s = b['p'] * b['l'] / 4 * (b['h'] / 2) / I
    ok = int(s <= b['fy'] and d <= b['l'] / 250)
    for k, v in (('I', I), ('delta', d), ('sigma', s), ('util', s / b['fy'])):
        assert abs(b[k] - v) <= 1e-12 * max(1, abs(v)), (b, k, v)
    assert ok == b['safe'], b
D['json_beam1'] = psql("SELECT jsonb_pretty(to_jsonb(v) || to_jsonb(m)) FROM beams v JOIN materials m USING (material_id) WHERE beam_id = 1").rstrip()
D['rpn'] = {r[0]: r[1] for r in rows("SELECT formula_id, evalparser_rpn(expression) FROM formulas ORDER BY 1")}
D['instructions'] = {r[0]: int(r[1]) for r in rows("SELECT formula_id, cardinality(code) FROM formulas ORDER BY 1")}
D['rpn_ex1'] = {r[0]: r[1] for r in rows("SELECT id, evalparser_rpn(expression) FROM measurements ORDER BY 1")}
D['code_ex11'] = rows("SELECT (c).k, (c).s, (c).v, (c).n FROM measurements, unnest(evalparser_compile(expression)) c WHERE id = 11")
# 4. Example 3
D['newton'] = rows("""WITH RECURSIVE newton(k, x) AS (SELECT 0, 1.0::float8 UNION ALL
                       SELECT k + 1, evalparser('x - (x^2 - 2)/(2*x)', jsonb_build_object('x', x)) FROM newton WHERE k < 5)
                     SELECT k, x, abs(x - sqrt(2)) FROM newton""")
D['having'] = rows("""SELECT m.material, max(evalparser_run(f.code, to_jsonb(v) || to_jsonb(m)))
                      FROM beams v JOIN materials m USING (material_id) JOIN formulas f ON f.formula_id = 4
                      GROUP BY m.material HAVING max(evalparser_run(f.code, to_jsonb(v) || to_jsonb(m))) > 0.1 ORDER BY 1""")
D['rollup_rows'] = int(psql("""SELECT count(*) FROM (SELECT 1 FROM beams v JOIN materials m USING (material_id) JOIN formulas f ON f.formula_id IN (2, 4)
                      GROUP BY ROLLUP (m.material, f.quantity)) s""").strip())
D['cube_rows'] = int(psql("""SELECT count(*) FROM (SELECT 1 FROM beams v JOIN materials m USING (material_id) JOIN formulas f ON f.formula_id IN (2, 4)
                      GROUP BY CUBE (m.material, f.quantity)) s""").strip())
D['window_rows'] = int(psql("SELECT count(*) FROM (SELECT avg(evalparser(expression, to_jsonb(m))) OVER (ORDER BY id ROWS 2 PRECEDING) FROM measurements m) s").strip())
D['lateral'] = rows("""SELECT v.beam_id, r.delta FROM beams v JOIN materials m USING (material_id),
                       LATERAL (SELECT evalparser('P*L^3/(48*E*b*h^3/12)', to_jsonb(v) || to_jsonb(m)) AS delta) r
                       WHERE r.delta > 1 ORDER BY 1""")
D['filter'] = rows("""SELECT count(*) FILTER (WHERE evalparser_run(f.code, to_jsonb(v) || to_jsonb(m)) = 1), count(*)
                      FROM beams v JOIN materials m USING (material_id) JOIN formulas f ON f.formula_id = 5""")[0]
D['tvl'] = rows("""SELECT e, coalesce(evalparser(e, '{"x": null, "y": 2}')::text, 'NULL')
                   FROM (VALUES ('x > 0'), ('x > 0 and y > 5'), ('x > 0 or y > 1'), ('not (x > 0)'), ('if(x > 0, 1, 2)'),
                                ('if(isnull(x), -1, x)'), ('coalesce(x, 0) + y'), ('max(x, y)')) t(e)""")
# 5. installed size
src = open(os.path.join(ROOT, 'evalparser.sql')).read()
D['sql_lines'] = src.count('\n')
D['sql_functions'] = int(psql("SELECT count(*) FROM pg_proc WHERE proname ~ '^(ep_|evalparser)'").strip())
D['pg'] = psql("SHOW server_version").strip().split()[0]
# 6. compilation of expressions at the length limit
long_ms = []
for seed in range(5):
    body = ' + '.join(f'{seed + i}.5*sin(x{i % 7})' for i in range(400))
    expr = (body + ' + 1' * 2000)[:10000]
    expr = expr[:expr.rfind(' +')]
    out = psql("CREATE TEMP TABLE e (x text); INSERT INTO e VALUES ('" + expr + "');"
               + "EXPLAIN (ANALYZE, TIMING OFF, SUMMARY ON) SELECT cardinality(evalparser_compile(x)) FROM e;" * 5)
    t = [float(x) for x in re.findall(r'Execution Time: ([\d.]+) ms', out)]
    long_ms.append({'chars': len(expr), 'ms_median': sorted(t)[len(t) // 2]})
# adversarial expressions at the limit: shortest tokens, constant folding, deepest nesting
adv = {'1+1+...+1': '+'.join(['1'] * 5000), 'x+x+...+x': '+'.join(['x'] * 5000),
       '-(-(...))': ('-(' * 256 + 'x' + ')' * 256) + '+x' * 3000,
       'sin(sin(...))': 'sin(' * 250 + 'x' + ')' * 250 + '*x' * 4000}
for name, expr in adv.items():
    expr = expr[:10000] if len(expr) > 10000 else expr
    while len(expr) > 10000 or expr[-1] in '+*-(':
        expr = expr[:-1]
    out = psql("CREATE TEMP TABLE e (x text); INSERT INTO e VALUES ('" + expr + "');"
               + "EXPLAIN (ANALYZE, TIMING OFF, SUMMARY ON) SELECT cardinality(evalparser_compile(x)) FROM e;" * 5)
    t = [float(x) for x in re.findall(r'Execution Time: ([\d.]+) ms', out)]
    long_ms.append({'name': name, 'chars': len(expr), 'ms_median': sorted(t)[len(t) // 2]})
D['long_compile'] = long_ms
json.dump(D, open(os.path.join(RES, 'examples.json'), 'w'), indent=1)
print('written', os.path.join(RES, 'examples.json'))
