import subprocess, json, time, statistics, re
PSQL=['psql','-h','/tmp','-U','postgres','-At','-q']
def q(sql):
    r=subprocess.run(PSQL,input=sql,capture_output=True,text=True)
    if r.returncode: raise SystemExit(r.stderr)
    return r.stdout
def timed(sql,reps=5):
    ts=[]
    for _ in range(reps):
        out=q("SET max_parallel_workers_per_gather=0;\n\\timing on\n"+sql)
        ts.append(float(re.findall(r'Time: ([\d.]+) ms',out)[-1]))
    return statistics.median(ts)
EXPRS=[' CampoA + 2 * CampoB - sin( CampoC) ',' CampoA / 52 * CampoB - cos( CampoC) ',' ln(CampoA) + 2 * CampoB - sin( CampoC) ',
 ' CampoA +  CampoB  +  CampoC ','cos( CampoA ) + 2 * CampoB - sin( CampoC) ',' arctan (CampoA) ','  sin( CampoC) ',
 ' CampoA +  sin( CampoC) ',' CampoA - 20 * CampoB - sin( CampoC) ',' CampoA + 2.8765 * CampoB - sin( CampoC) ',
 ' CampoA + (2 * CampoB - sin( CampoC))*4 - CampoA * 7 ']
NATIVE="""CASE k WHEN 0 THEN a+2*b-sin(c) WHEN 1 THEN a/52*b-cos(c) WHEN 2 THEN ln(a)+2*b-sin(c) WHEN 3 THEN a+b+c
 WHEN 4 THEN cos(a)+2*b-sin(c) WHEN 5 THEN atan(a) WHEN 6 THEN sin(c) WHEN 7 THEN a+sin(c) WHEN 8 THEN a-20*b-sin(c)
 WHEN 9 THEN a+2.8765*b-sin(c) ELSE a+(2*b-sin(c))*4-a*7 END"""
arr="ARRAY["+",".join("'"+e+"'" for e in EXPRS)+"]"
res={}
for n in [1000,3000,10000,30000,100000]:
    q(f"""DROP TABLE IF EXISTS bench; CREATE TABLE bench AS
      SELECT g AS id, (g%11) AS k, 0.1+random()*3 AS a, 0.1+random()*3 AS b, 0.1+random()*3 AS c,
             ({arr})[(g%11)+1] AS expressao FROM generate_series(1,{n}) g;
      ALTER TABLE bench ADD COLUMN codigo ep_instr[] GENERATED ALWAYS AS (evalparser_compile(expressao)) STORED;
      ANALYZE bench;""")
    V="jsonb_build_object('campoa',a,'campob',b,'campoc',c)"
    r={'native':timed(f"SELECT sum({NATIVE}) FROM bench;"),
       'evalparser':timed(f"SELECT sum(evalparser(expressao,{V})) FROM bench;"),
       'precompiled':timed(f"SELECT sum(evalparser_run(codigo,{V})) FROM bench;"),
       'distinct_cte':timed(f"""WITH c AS MATERIALIZED (SELECT expressao e, evalparser_compile(expressao) code FROM (SELECT DISTINCT expressao FROM bench) d)
          SELECT sum(evalparser_run(c.code,{V})) FROM bench JOIN c ON c.e=bench.expressao;"""),
       'jsonb_only':timed(f"SELECT count({V}) FROM bench;")}
    chk=q(f"SELECT max(abs(evalparser(expressao,{V})-({NATIVE}))) FROM bench;").strip()
    r['maxdiff']=float(chk)
    # storage/compile cost of generated column
    t0=timed(f"CREATE TEMP TABLE tmp AS SELECT evalparser_compile(expressao) FROM bench; ",1)
    r['compile_all']=t0
    res[n]=r; print(n,r,flush=True)
json.dump(res,open('tests/bench.json','w'),indent=1)
# per-stage micro benchmark on expression 11 and 1
st={}
for idx in [6,0,10]:
    e=EXPRS[idx].replace("'","''")
    M=5000
    st[idx]={'tokens':int(q(f"SELECT cardinality(ep_tokenize('{e}'))").strip()),
     'instr':int(q(f"SELECT cardinality(ep_compile('{e}'))").strip()),
     'tokenize':timed(f"SELECT count(ep_tokenize('{e}'||repeat(' ',g%2))) FROM generate_series(1,{M}) g;")/M*1000,
     'compile':timed(f"SELECT count(ep_compile('{e}'||repeat(' ',g%2))) FROM generate_series(1,{M}) g;")/M*1000,
     'run':timed(f"SELECT sum(evalparser_run(ep_compile('{e}'), jsonb_build_object('campoa',g*1e-4,'campob',2,'campoc',1))) FROM generate_series(1,{M}) g;")/M*1000}
    st[idx]['run']-=0  # includes one constant-folded compile (planner evaluates once)
    print(idx,st[idx],flush=True)
json.dump(st,open('tests/stages.json','w'),indent=1)
