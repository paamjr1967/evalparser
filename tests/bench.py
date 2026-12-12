#!/usr/bin/env python3
"""evalparser 1.1 benchmarks.

  python3 tests/bench.py [experiment ...]     # default: all
Experiments: rows sizes variables joins wide arrays memory concurrency parallel
             storage updates indexes sensors
Connection: libpq variables (PGHOST, PGPORT, PGUSER, PGDATABASE); the role must
be allowed to read /proc/self/status through pg_read_file (superuser) for the
memory experiment, and pgbench must be on PATH for the concurrency experiment.
Results: tests/results/bench_<experiment>.json
"""
import json, math, os, re, statistics, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'results'); os.makedirs(OUT, exist_ok=True)
PSQL = ['psql', '-X', '-At', '-q', '-v', 'ON_ERROR_STOP=1']
PRE = "SET jit = off; SET max_parallel_workers_per_gather = 0;\n"

def q(sql, pre=PRE):
    r = subprocess.run(PSQL, input=pre + sql, capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(r.stderr)
    return r.stdout

def timed(sql, reps=5, pre=PRE):
    """median wall time (ms) of `sql` measured by psql \\timing, after one warm-up run"""
    ts = []
    for i in range(reps + 1):
        out = q("\\timing on\n" + sql, pre)
        t = float(re.findall(r'Time: ([\d.]+) ms', out)[-1])
        if i: ts.append(t)
    return statistics.median(ts), ts

def save(name, obj):
    json.dump(obj, open(os.path.join(OUT, f'bench_{name}.json'), 'w'), indent=1)
    print(name, json.dumps(obj)[:600], flush=True)

F11 = ['a + 2*b - sin(c)', 'a/52*b - cos(c)', 'ln(a) + 2*b - sin(c)', 'a + b + c', 'cos(a) + 2*b - sin(c)', 'arctan(a)',
       'sin(c)', 'a + sin(c)', 'a - 20*b - sin(c)', 'a + 2.8765*b - sin(c)', 'a + (2*b - sin(c))*4 - a*7']
NATIVE = ("CASE k WHEN 0 THEN a+2*b-sin(c) WHEN 1 THEN a/52*b-cos(c) WHEN 2 THEN ln(a)+2*b-sin(c) WHEN 3 THEN a+b+c "
          "WHEN 4 THEN cos(a)+2*b-sin(c) WHEN 5 THEN atan(a) WHEN 6 THEN sin(c) WHEN 7 THEN a+sin(c) "
          "WHEN 8 THEN a-20*b-sin(c) WHEN 9 THEN a+2.8765*b-sin(c) ELSE a+(2*b-sin(c))*4-a*7 END")
V3 = "jsonb_build_object('a', a, 'b', b, 'c', c)"
A3 = "ARRAY['a', 'b', 'c'], ARRAY[a, b, c]"

def make_bench(n):
    arr = "ARRAY[" + ",".join("'" + e + "'" for e in F11) + "]"
    q(f"""DROP TABLE IF EXISTS bench;
      CREATE TABLE bench AS SELECT g AS id, (g % 11) AS k, 0.1 + random()*3 AS a, 0.1 + random()*3 AS b,
             0.1 + random()*3 AS c, ({arr})[(g % 11) + 1] AS expression FROM generate_series(1, {n}) g;
      ALTER TABLE bench ADD COLUMN code ep_instr[] GENERATED ALWAYS AS (evalparser_compile(expression)) STORED;
      CREATE INDEX ON bench (id); VACUUM ANALYZE bench;""")

def dynamic_sql_function():
    # naive alternative: substitute values and EXECUTE the text as SQL (exposed to injection)
    q("""CREATE OR REPLACE FUNCTION dyn_eval(expr text, vars jsonb) RETURNS float8 LANGUAGE plpgsql AS $$
         DECLARE k text; v text; s text := lower(expr); r float8;
         BEGIN
           FOR k, v IN SELECT key, value #>> '{}' FROM jsonb_each(vars) LOOP
             s := regexp_replace(s, '\\m' || k || '\\M', '(' || v || ')', 'g');
           END LOOP;
           EXECUTE 'SELECT ' || replace(s, 'arctan', 'atan') INTO r;
           RETURN r;
         END $$;""")

def app_level(n):
    """export rows, evaluate in Python with one compiled code object per formula, import results"""
    tmp = tempfile.mkdtemp()
    f_in, f_out = os.path.join(tmp, 'in.tsv'), os.path.join(tmp, 'out.tsv')
    t0 = time.perf_counter()
    subprocess.run(PSQL + ['-c', f"\\copy (SELECT id, a, b, c, expression FROM bench) TO '{f_in}'"], check=True)
    t1 = time.perf_counter()
    env = {'sin': math.sin, 'cos': math.cos, 'ln': math.log, 'arctan': math.atan}
    cache, total = {}, 0.0
    with open(f_in) as fi, open(f_out, 'w') as fo:
        for line in fi:
            i, a, b, c, e = line.rstrip('\n').split('\t')
            code = cache.get(e) or cache.setdefault(e, compile(e, '<f>', 'eval'))
            v = eval(code, env, {'a': float(a), 'b': float(b), 'c': float(c)})
            fo.write(f'{i}\t{v!r}\n')
    t2 = time.perf_counter()
    subprocess.run(PSQL + ['-c', "DROP TABLE IF EXISTS app_res; CREATE TABLE app_res (id int, v float8);",
                           '-c', f"\\copy app_res FROM '{f_out}'"], check=True)
    t3 = time.perf_counter()
    return {'export_ms': (t1 - t0) * 1e3, 'eval_ms': (t2 - t1) * 1e3, 'import_ms': (t3 - t2) * 1e3, 'total_ms': (t3 - t0) * 1e3}

# ------------------------------------------------------------------ experiments
def exp_rows():
    dynamic_sql_function()
    res = {}
    for n in [1000, 3000, 10000, 30000, 100000, 300000, 1000000]:
        make_bench(n)
        reps = 5 if n <= 100000 else 3
        r = {}
        r['native'] = timed(f"SELECT sum({NATIVE}) FROM bench;")[0]
        r['jsonb_only'] = timed(f"SELECT count({V3}) FROM bench;")[0]
        r['precompiled'] = timed(f"SELECT sum(evalparser_run(code, {V3})) FROM bench;")[0]
        r['precompiled_immutable'] = timed(f"SELECT sum(evalparser_run_immutable(code, {V3})) FROM bench;")[0]
        r['precompiled_arrays'] = timed(f"SELECT sum(evalparser_run(code, {A3})) FROM bench;")[0]
        r['per_formula'] = timed(f"""WITH f AS MATERIALIZED (SELECT expression, evalparser_compile(expression) AS code
                                      FROM (SELECT DISTINCT expression FROM bench) d)
                                    SELECT sum(evalparser_run(f.code, {V3})) FROM bench JOIN f USING (expression);""")[0]
        r['per_row'] = timed(f"SELECT sum(evalparser(expression, {V3})) FROM bench;", reps)[0]
        if n <= 100000:
            r['dynamic_sql'] = timed(f"SELECT sum(dyn_eval(expression, {V3})) FROM bench;", 3)[0]
        r['application'] = app_level(n)
        r['maxdiff'] = float(q(f"SELECT max(abs(evalparser_run(code, {V3}) - ({NATIVE}))) FROM bench;").strip().split('\n')[-1])
        res[n] = r
        save('rows', res)

def exp_sizes():
    q("""CREATE OR REPLACE FUNCTION ep_bench_size(expr text, reps int, OUT ntok int, OUT ninstr int,
                                                   OUT t_tok float8, OUT t_comp float8, OUT t_run float8)
         LANGUAGE plpgsql AS $$
         DECLARE t0 timestamptz; i int; code ep_instr[]; z float8; v jsonb := '{"x":0.7,"y":1.3,"z":2.1}';
         BEGIN
           ntok := cardinality(ep_tokenize(expr)); code := ep_compile(expr); ninstr := cardinality(code);
           t0 := clock_timestamp(); FOR i IN 1..reps LOOP PERFORM ep_tokenize(expr || repeat(' ', i % 2)); END LOOP;
           t_tok := extract(epoch FROM clock_timestamp() - t0) * 1e6 / reps;
           t0 := clock_timestamp(); FOR i IN 1..reps LOOP code := ep_compile(expr || repeat(' ', i % 2)); END LOOP;
           t_comp := extract(epoch FROM clock_timestamp() - t0) * 1e6 / reps;
           t0 := clock_timestamp(); FOR i IN 1..reps*5 LOOP z := evalparser_run(code, v); END LOOP;
           t_run := extract(epoch FROM clock_timestamp() - t0) * 1e6 / (reps*5);
         END $$;""")
    res = []
    for m in [1, 2, 4, 8, 16, 32, 64, 128]:
        terms = [f"{1.5 + i}*sin({'xyz'[i % 3]})" for i in range(m)]
        e = ' + '.join(terms)
        out = q(f"SELECT * FROM ep_bench_size('{e}', 200);").strip().split('\n')[-1].split('|')
        res.append({'terms': m, 'chars': len(e), 'tokens': int(out[0]), 'instr': int(out[1]), 't_tok': float(out[2]),
                    't_comp': float(out[3]), 't_run': float(out[4])})
        print(res[-1], flush=True)
    # deep nesting
    for dpt in [1, 4, 16, 64, 128]:
        e = 'sin(' * dpt + 'x' + ')' * dpt
        out = q(f"SELECT * FROM ep_bench_size('{e}', 200);").strip().split('\n')[-1].split('|')
        res.append({'depth': dpt, 'chars': len(e), 'tokens': int(out[0]), 'instr': int(out[1]), 't_tok': float(out[2]),
                    't_comp': float(out[3]), 't_run': float(out[4])})
        print(res[-1], flush=True)
    save('sizes', res)

def exp_variables():
    res = [eval(l) for l in os.environ.get('EP_VARS_DONE', '').split('\n') if l.strip()]
    done = {r['k'] for r in res}
    n = 100000
    for k in [k for k in [1, 2, 4, 8, 16, 32, 64] if k not in done]:
        cols = ", ".join(f"random() AS x{i}" for i in range(1, k + 1))
        q(f"DROP TABLE IF EXISTS tv; CREATE TABLE tv AS SELECT g AS id, {cols} FROM generate_series(1,{n}) g; VACUUM ANALYZE tv;")
        expr = " + ".join(f"x{i}" for i in range(1, k + 1))
        # jsonb_build_object takes at most 100 arguments: concatenate chunks of 32 pairs
        jb = " || ".join("jsonb_build_object(" + ", ".join(f"'x{i}', x{i}" for i in range(s, min(s + 32, k + 1))) + ")"
                         for s in range(1, k + 1, 32))
        code = f"evalparser_compile('{expr}')"
        r = {'k': k,
             'native': timed(f"SELECT sum({expr}) FROM tv;")[0],
             'bind_build': timed(f"SELECT count({jb}) FROM tv;")[0],
             'bind_row': timed("SELECT count(to_jsonb(tv)) FROM tv;")[0],
             'run_build': timed(f"SELECT sum(evalparser_run({code}, {jb})) FROM tv;")[0],
             'run_row': timed(f"SELECT sum(evalparser_run({code}, to_jsonb(tv))) FROM tv;")[0],
             'run_arrays': timed(f"SELECT sum(evalparser_run({code}, ARRAY[{', '.join(repr('x%d' % i) for i in range(1, k + 1))}], "
                                 f"ARRAY[{', '.join('x%d' % i for i in range(1, k + 1))}])) FROM tv;")[0]}
        res.append(r); print(r, flush=True)
    save('variables', res)

def exp_joins():
    n = 100000
    sql = "DROP TABLE IF EXISTS j1, j2, j3, j4;"
    for t in range(1, 5):
        sql += f"CREATE TABLE j{t} AS SELECT g AS id, 0.1 + random() AS p{t}, 0.1 + random() AS q{t} FROM generate_series(1,{n}) g;" \
               f"ALTER TABLE j{t} ADD PRIMARY KEY (id); VACUUM ANALYZE j{t};"
    q(sql)
    res = []
    for m in [1, 2, 3, 4]:
        frm = "j1" + "".join(f" JOIN j{t} USING (id)" for t in range(2, m + 1))
        expr = " + ".join(f"p{t}*q{t}" for t in range(1, m + 1))
        build = "jsonb_build_object(" + ", ".join(f"'p{t}', p{t}, 'q{t}', q{t}" for t in range(1, m + 1)) + ")"
        rowcat = " || ".join(f"to_jsonb(j{t})" for t in range(1, m + 1))
        code = f"evalparser_compile('{expr}')"
        r = {'tables': m, 'variables': 2 * m,
             'join_native': timed(f"SELECT sum({expr}) FROM {frm};")[0],
             'run_build': timed(f"SELECT sum(evalparser_run({code}, {build})) FROM {frm};")[0],
             'run_rowcat': timed(f"SELECT sum(evalparser_run({code}, {rowcat})) FROM {frm};")[0],
             'run_arrays': timed(f"SELECT sum(evalparser_run({code}, ARRAY[{', '.join(repr(f'{x}{t}') for t in range(1, m + 1) for x in 'pq')}], "
                                 f"ARRAY[{', '.join(f'{x}{t}' for t in range(1, m + 1) for x in 'pq')}])) FROM {frm};")[0]}
        res.append(r); print(r, flush=True)
    save('joins', res)

def exp_wide():
    n = 100000
    res = []
    for w in [3, 10, 50, 200]:
        cols = ", ".join(f"random() AS c{i}" for i in range(1, w + 1))
        q(f"DROP TABLE IF EXISTS tw; CREATE TABLE tw AS SELECT g AS id, {cols} FROM generate_series(1,{n}) g; VACUUM ANALYZE tw;")
        code = "evalparser_compile('c1 + 2*c2 - sin(c3)')"
        r = {'columns': w,
             'native': timed("SELECT sum(c1 + 2*c2 - sin(c3)) FROM tw;")[0],
             'run_selective': timed(f"SELECT sum(evalparser_run({code}, jsonb_build_object('c1', c1, 'c2', c2, 'c3', c3))) FROM tw;")[0],
             'run_row': timed(f"SELECT sum(evalparser_run({code}, to_jsonb(tw))) FROM tw;")[0],
             'run_arrays': timed(f"SELECT sum(evalparser_run({code}, ARRAY['c1', 'c2', 'c3'], ARRAY[c1, c2, c3])) FROM tw;")[0]}
        res.append(r); print(r, flush=True)
    save('wide', res)

def exp_arrays():
    res = []
    for n in [100, 1000, 10000, 100000, 1000000]:
        q(f"DROP TABLE IF EXISTS ta; CREATE TABLE ta AS SELECT random() AS x FROM generate_series(1,{n});"
          f"DROP TABLE IF EXISTS tj; CREATE TABLE tj AS SELECT jsonb_build_object('x', jsonb_agg(x)) AS v FROM ta;")
        reps = 5 if n <= 100000 else 3
        r = {'n': n,
             'native': timed("SELECT avg(x) + 2*stddev(x) FROM ta;", reps)[0],
             'build_array': timed("SELECT jsonb_build_object('x', jsonb_agg(x)) IS NOT NULL FROM ta;", reps)[0],
             'evalparser': timed("SELECT evalparser_run(evalparser_compile('avg(x) + 2*stddev(x)'), v) FROM tj;", reps)[0]}
        nat = float(q("SELECT avg(x) + 2*stddev(x) FROM ta;").strip().split('\n')[-1])
        ev = float(q("SELECT evalparser_run(evalparser_compile('avg(x) + 2*stddev(x)'), v) FROM tj;").strip().split('\n')[-1])
        r['reldiff'] = abs(nat - ev) / abs(nat)
        res.append(r); print(r, flush=True)
    save('arrays', res)

def mem_of(sql):
    out = q("SELECT pg_read_file('/proc/self/status');\n" + sql + "\nSELECT pg_read_file('/proc/self/status');"
            "\nSELECT sum(total_bytes) FROM pg_backend_memory_contexts;")
    hwm = [int(x) for x in re.findall(r'VmHWM:\s+(\d+) kB', out)]
    rss = [int(x) for x in re.findall(r'VmRSS:\s+(\d+) kB', out)]
    ctx = int(out.strip().split('\n')[-1])
    return {'hwm_before_kB': hwm[0], 'hwm_after_kB': hwm[1], 'rss_after_kB': rss[1], 'contexts_after_bytes': ctx}

def exp_memory():
    make_bench(1000000)
    res = {'idle': mem_of("SELECT 1;"),
           'native': mem_of(f"SELECT sum({NATIVE}) FROM bench;"),
           'precompiled': mem_of(f"SELECT sum(evalparser_run(code, {V3})) FROM bench;"),
           'per_row': mem_of(f"SELECT sum(evalparser(expression, {V3})) FROM bench;"),
           'array_1e6': mem_of("SELECT evalparser('avg(x)', jsonb_build_object('x', jsonb_agg(random()))) FROM generate_series(1,1000000);")}
    save('memory', res)

def exp_concurrency():
    make_bench(100000)
    res = []
    scripts = {'precompiled': f"\\set s random(1, 99000)\nSELECT sum(evalparser_run(code, {V3})) FROM bench WHERE id BETWEEN :s AND :s + 999;\n",
               'per_row': f"\\set s random(1, 99000)\nSELECT sum(evalparser(expression, {V3})) FROM bench WHERE id BETWEEN :s AND :s + 999;\n",
               'native': f"\\set s random(1, 99000)\nSELECT sum({NATIVE}) FROM bench WHERE id BETWEEN :s AND :s + 999;\n"}
    for name, body in scripts.items():
        f = os.path.join(tempfile.mkdtemp(), 'b.sql'); open(f, 'w').write(body)
        for c in [1, 2, 4, 8]:
            env = dict(os.environ, PGOPTIONS='-c jit=off -c max_parallel_workers_per_gather=0')
            out = subprocess.run(['pgbench', '-n', '-c', str(c), '-j', str(c), '-T', '15', '-f', f],
                                 capture_output=True, text=True, env=env).stdout
            tps = float(re.findall(r'tps = ([\d.]+)', out)[0])
            lat = float(re.findall(r'latency average = ([\d.]+) ms', out)[0])
            r = {'mode': name, 'clients': c, 'tps': tps, 'rows_per_s': tps * 1000, 'latency_ms': lat}
            res.append(r); print(r, flush=True)
    save('concurrency', res)

def exp_parallel():
    make_bench(1000000)
    res = []
    for w in [0, 1, 2]:
        pre = (f"SET jit = off; SET max_parallel_workers_per_gather = {w}; SET parallel_setup_cost = 0; "
               "SET parallel_tuple_cost = 0; SET min_parallel_table_scan_size = 0;\n")
        plan = q(f"EXPLAIN SELECT sum(evalparser_run_immutable(code, {V3})) FROM bench;", pre)
        workers = re.findall(r'Workers Planned: (\d+)', plan)
        r = {'workers': w, 'planned': int(workers[0]) if workers else 0,
             'immutable': timed(f"SELECT sum(evalparser_run_immutable(code, {V3})) FROM bench;", 3, pre)[0],
             'volatile': timed(f"SELECT sum(evalparser_run(code, {V3})) FROM bench;", 3, pre)[0],
             'immutable_arrays': timed(f"SELECT sum(evalparser_run_immutable(code, {A3})) FROM bench;", 3, pre)[0]}
        res.append(r); print(r, flush=True)
    save('parallel', res)

def exp_storage():
    make_bench(100000)
    out = q("""SELECT expression, pg_column_size(expression), pg_column_size(code), cardinality(code)
               FROM (SELECT DISTINCT ON (expression) expression, code FROM bench) s ORDER BY 1;""")
    per = [dict(zip(['expression', 'text_bytes', 'code_bytes', 'instructions'], l.split('|'))) for l in out.strip().split('\n')[2:]]
    sizes = q("""SELECT pg_total_relation_size('bench');
                 CREATE TABLE bench_nocode AS SELECT id, k, a, b, c, expression FROM bench; VACUUM ANALYZE bench_nocode;
                 SELECT pg_total_relation_size('bench_nocode'); DROP TABLE bench_nocode;""").strip().split('\n')
    nums = [int(x) for x in sizes if x.strip().isdigit()]
    save('storage', {'per_formula': per, 'table_with_code_bytes': nums[0], 'table_without_code_bytes': nums[1], 'rows': 100000})

def exp_updates():
    q("""DROP TABLE IF EXISTS fu, fu_code; CREATE TABLE fu AS SELECT g AS id, 'c0 + ' || (random()*9)::numeric(6,3) || '*raw + '
             || (random())::numeric(6,4) || '*raw^2 - ' || (random())::numeric(6,4) || '*ln(1 + raw)' AS expression, 0 AS other
             FROM generate_series(1, 2000) g;
         CREATE TABLE fu_code AS SELECT * FROM fu;
         ALTER TABLE fu_code ADD COLUMN code ep_instr[] GENERATED ALWAYS AS (evalparser_compile(expression)) STORED;
         VACUUM ANALYZE fu; VACUUM ANALYZE fu_code;""")
    r = {'formulas': 2000,
         'update_expression_plain': timed("UPDATE fu SET expression = expression || ' + 0';", 3)[0],
         'update_expression_generated': timed("UPDATE fu_code SET expression = expression || ' + 0';", 3)[0],
         'update_other_generated': timed("UPDATE fu_code SET other = other + 1;", 3)[0],
         'insert_generated': timed("CREATE TEMP TABLE x (LIKE fu_code INCLUDING GENERATED); INSERT INTO x (id, expression, other) SELECT id, expression, other FROM fu;", 3)[0]}
    save('updates', r)

def exp_indexes():
    make_bench(100000)
    pred = f"evalparser_immutable(expression, {A3})"
    q("DROP INDEX IF EXISTS bench_val;")
    no_idx = timed(f"SELECT count(*) FROM bench WHERE {pred} > 9;", 3)[0]
    t_build = timed(f"DROP INDEX IF EXISTS bench_val; CREATE INDEX bench_val ON bench (({pred}));", 1)[0]
    q("ANALYZE bench;")
    with_idx = timed(f"SELECT count(*) FROM bench WHERE {pred} > 9;", 5)[0]
    plan = q(f"EXPLAIN SELECT count(*) FROM bench WHERE {pred} > 9;")
    nsel = int(q(f"SELECT count(*) FROM bench WHERE {pred} > 9;").strip().split('\n')[-1])
    order = q(f"EXPLAIN SELECT count(*) FROM bench WHERE evalparser_run(code, {V3}) > 0 AND id < 1000;")
    q("DROP INDEX IF EXISTS bench_val;")
    save('indexes', {'rows': 100000, 'selected': nsel, 'seqscan_ms': no_idx, 'index_build_ms': t_build, 'indexscan_ms': with_idx,
                     'plan_index': plan.strip().split('\n'), 'plan_filter_order': order.strip().split('\n')})

def exp_sensors():
    # 2 000 sensors with individual calibration formulas, 500 readings each
    q(r"""DROP TABLE IF EXISTS readings, sensors;
      CREATE TABLE sensors AS
      SELECT s AS sensor_id, fam, round((random()*0.4 - 0.2)::numeric, 3)::float8 AS offset_value,
        CASE fam
          WHEN 0 THEN format('%s + %s*raw + offset_value', round((random()*2)::numeric,4), round((1+random())::numeric,4))
          WHEN 1 THEN format('%s + %s*raw + %s*raw^2 + offset_value', round((random())::numeric,4), round((random()*2)::numeric,4), round((random()*0.1)::numeric,5))
          WHEN 2 THEN format('(%s + %s*raw + %s*raw^2 + %s*raw^3)*(1 + %s*(temp - 20)) + offset_value', round((random())::numeric,4),
                             round((random()*2)::numeric,4), round((random()*0.1)::numeric,5), round((random()*0.01)::numeric,6), round((random()*0.004)::numeric,6))
          WHEN 3 THEN format('%s*exp(%s*raw) + %s + offset_value', round((random())::numeric,4), round((random()*0.3)::numeric,4), round((random())::numeric,4))
          WHEN 4 THEN format('1/(%s + %s*ln(1000*raw) + %s*ln(1000*raw)^3) - 273.15 + offset_value', '0.001129148', '0.000234125', '0.0000000876741')
          ELSE format('if(raw < %s, %s*raw, %s*%s + %s*(raw - %s)) + offset_value', round((2+random()*2)::numeric,3), round((1+random())::numeric,4),
                      round((1+random())::numeric,4), round((2+random()*2)::numeric,3), round((random())::numeric,4), round((2+random()*2)::numeric,3))
        END AS formula
      FROM (SELECT s, s % 6 AS fam FROM generate_series(1, 2000) s) x;
      ALTER TABLE sensors ADD PRIMARY KEY (sensor_id);
      ALTER TABLE sensors ADD COLUMN code ep_instr[] GENERATED ALWAYS AS (evalparser_compile(formula)) STORED;
      CREATE TABLE readings AS
      SELECT s AS sensor_id, t, 0.5 + random()*9.5 AS raw, 10 + random()*20 AS temp
      FROM generate_series(1, 2000) s, generate_series(1, 500) t;
      VACUUM ANALYZE sensors; VACUUM ANALYZE readings;""")
    V = "jsonb_build_object('raw', r.raw, 'temp', r.temp, 'offset_value', s.offset_value)"
    t_join = timed("SELECT count(*) FROM readings r JOIN sensors s USING (sensor_id);", 3)[0]
    t_eval = timed(f"SELECT sum(evalparser_run(s.code, {V})) FROM readings r JOIN sensors s USING (sensor_id);", 3)[0]
    t_group = timed(f"""SELECT r.sensor_id, avg(v), stddev(v), min(v), max(v) FROM
                        (SELECT r.sensor_id, evalparser_run(s.code, {V}) AS v FROM readings r JOIN sensors s USING (sensor_id)) r
                        GROUP BY r.sensor_id;""", 3)[0]
    t_store = timed(f"""DROP TABLE IF EXISTS calibrated; CREATE TABLE calibrated AS
                        SELECT r.sensor_id, r.t, evalparser_run(s.code, {V}) AS value FROM readings r JOIN sensors s USING (sensor_id);""", 1)[0]
    t_compile = timed("SELECT count(evalparser_compile(formula || ' ')) FROM sensors;", 3)[0]
    sample = q(f"""SELECT s.formula, r.raw, r.temp, s.offset_value, evalparser_run(s.code, {V})
                   FROM readings r JOIN sensors s USING (sensor_id) WHERE r.t = 1 ORDER BY r.sensor_id;""").strip().split('\n')
    env = {'exp': math.exp, 'ln': math.log}
    maxrel = 0.0
    for line in sample:
        f, raw, temp, off, v = line.split('|')
        py = f.replace('^', '**')
        py = re.sub(r'if\((.*?) < (.*?), (.*?), (.*)\) \+ offset_value', r'((\3) if (\1) < (\2) else (\4)) + offset_value', py)
        ref = eval(py, env, {'raw': float(raw), 'temp': float(temp), 'offset_value': float(off)})
        maxrel = max(maxrel, abs(float(v) - ref) / max(1.0, abs(ref)))
    fams = q("SELECT fam, count(*), min(formula) FROM sensors GROUP BY fam ORDER BY fam;").strip().split('\n')
    save('sensors', {'sensors': 2000, 'readings': 1000000, 'join_only_ms': t_join, 'evaluate_ms': t_eval,
                     'evaluate_group_ms': t_group, 'evaluate_store_ms': t_store, 'compile_2000_ms': t_compile,
                     'checked': len(sample), 'max_rel_error_vs_python': maxrel, 'families': fams})

EXPS = {'rows': exp_rows, 'sizes': exp_sizes, 'variables': exp_variables, 'joins': exp_joins, 'wide': exp_wide,
        'arrays': exp_arrays, 'memory': exp_memory, 'concurrency': exp_concurrency, 'parallel': exp_parallel,
        'storage': exp_storage, 'updates': exp_updates, 'indexes': exp_indexes, 'sensors': exp_sensors}
if __name__ == '__main__':
    names = sys.argv[1:] or list(EXPS)
    info = q("SELECT version(); SHOW shared_buffers; SHOW work_mem; SHOW max_worker_processes; SHOW max_parallel_workers;")
    save('environment', {'server': info.strip().split('\n'), 'uname': list(os.uname()),
                         'cpu': subprocess.run(['sh', '-c', "lscpu | grep -E 'Model name|^CPU\\(s\\)'"], capture_output=True, text=True).stdout})
    for n in names:
        t0 = time.time(); EXPS[n](); print(f'== {n} done in {time.time() - t0:.0f} s', flush=True)
