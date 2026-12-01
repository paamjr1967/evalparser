import subprocess, math, random, json, csv, io, sys
PSQL=['psql','-h','/tmp','-U','postgres','-At','-q','-F','\t']
def q(sql):
    r=subprocess.run(PSQL,input=sql,capture_output=True,text=True)
    if r.returncode: print(r.stderr); sys.exit(1)
    return r.stdout
q("""CREATE OR REPLACE FUNCTION ep_test(expr text, vars jsonb DEFAULT '{}') RETURNS text
LANGUAGE plpgsql AS $$ BEGIN RETURN coalesce(evalparser(expr, vars)::text,'NULL');
EXCEPTION WHEN OTHERS THEN RETURN 'ERROR: '||SQLERRM; END $$;""")
def lit(s): return "'"+s.replace("'","''")+"'"
def run(cases):
    rows=",".join(f"({i},{lit(e)},{lit(json.dumps(v))}::jsonb)" for i,(e,v) in enumerate(cases))
    out=q(f"SELECT i, ep_test(e,v) FROM (VALUES {rows}) t(i,e,v) ORDER BY i;")
    return [l.split('\t',1)[1] for l in out.strip().split('\n')]

E=math.e; PI=math.pi
sd=lambda xs:(sum((x-sum(xs)/len(xs))**2 for x in xs)/(len(xs)-1))
edge=[
 # category, expression, vars, expected
 ('precedence','2^3^2',{},512),('precedence','-2^2',{},-4),('precedence','2^-1',{},0.5),
 ('precedence','2+3*4',{},14),('precedence','(2+3)*4',{},20),('precedence','10-4-3',{},3),
 ('precedence','100/10/5',{},2),('precedence','2**3',{},8),('precedence','--3',{},3),
 ('precedence','-(-3)',{},3),('precedence','1+2 > 2',{},1),('precedence','not 1 = 2',{},1),
 ('power','(-8)^(1/3)',{},-2),('power','(-8)^(2/3)',{},4),('power','(-32)^0.2',{},-2),
 ('power','pow(2,10)',{},1024),('power','power(2,0.5)',{},math.sqrt(2)),('power','intpower(3,4)',{},81),
 ('power','(-2)^3',{},-8),
 ('postfix','5!',{},120),('postfix','3!+1',{},7),('postfix','2^3!',{},40320),
 ('postfix','50%',{},0.5),('postfix','200*15%',{},30),
 ('integer','7 div 2',{},3),('integer','7 mod 3',{},1),('integer','mod(7,3)',{},1),('integer','-7 mod 3',{},-1),
 ('logical','3 > 2 and 1 = 1',{},1),('logical','not 0',{},1),('logical','!(1)',{},0),
 ('logical','1 <> 1',{},0),('logical','2 != 3',{},1),('logical','1 && 0',{},0),('logical','1 || 0',{},1),
 ('logical','1 xor 1',{},0),('logical','2 == 2',{},1),('logical','2 >= 2',{},1),('logical','2 <= 1',{},0),
 ('logical','if(2>1, 10, 20)',{},10),('logical','if(x<0, -x, x)',{'x':-4},4),
 ('constants','pi',{},PI),('constants','pi()',{},PI),('constants','e',{},E),('constants','$FF',{},255),
 ('constants','1.5e3',{},1500),('constants','.25',{},0.25),
 ('rounding','round(2.567,2)',{},2.57),('rounding','round(2.5)',{},2),('rounding','round(3.5)',{},4),
 ('rounding','trunc(2.567,2)',{},2.56),('rounding','truncate(-2.567,1)',{},-2.5),('rounding','trunc(-2.7)',{},-2),
 ('rounding','ceil(2.1)',{},3),('rounding','ceiling(-2.1)',{},-2),('rounding','floor(-2.1)',{},-3),
 ('basic','abs(-3)',{},3),('basic','fabs(-3.5)',{},3.5),('basic','sign(-3)',{},-1),('basic','sign(0)',{},0),
 ('basic','sqr(3)',{},9),('basic','hypot(3,4)',{},5),
 ('logarithm','log(100)',{},2),('logarithm','log(2,8)',{},3),('logarithm','log10(1000)',{},3),
 ('logarithm','log2(8)',{},3),('logarithm','ln(e)',{},1),('logarithm','logn(2,8)',{},3),('logarithm','exp(1)',{},E),
 ('roots','sqrt(16)',{},4),('roots','cbrt(-27)',{},-3),
 ('trigonometry','atan2(1,1)',{},PI/4),('trigonometry','asin(1)',{},PI/2),('trigonometry','acos(0)',{},PI/2),
 ('trigonometry','atan(1)',{},PI/4),('trigonometry','tan(pi/4)',{},1),('trigonometry','sin(pi/6)',{},0.5),
 ('trigonometry','radians(180)',{},PI),('trigonometry','degrees(pi)',{},180),('trigonometry','degtorad(90)',{},PI/2),
 ('trigonometry','sinh(1)',{},math.sinh(1)),('trigonometry','cosh(1)',{},math.cosh(1)),('trigonometry','tanh(1)',{},math.tanh(1)),
 ('trigonometry','asinh(1)',{},math.asinh(1)),('trigonometry','acosh(2)',{},math.acosh(2)),('trigonometry','atanh(0.5)',{},math.atanh(0.5)),
 ('aggregate','min(3,1,2)',{},1),('aggregate','max(3,1,2)',{},3),('aggregate','sum(1,2,3)',{},6),
 ('aggregate','avg(1,2,3)',{},2),('aggregate','count(1,2,3)',{},3),
 ('aggregate','stddev(2,4,4,4,5,5,7,9)',{},math.sqrt(sd([2,4,4,4,5,5,7,9]))),
 ('aggregate','variance(2,4,4,4,5,5,7,9)',{},sd([2,4,4,4,5,5,7,9])),
 ('aggregate','avg(x)+stddev(x)',{'x':[1,2,3,4]},2.5+math.sqrt(sd([1,2,3,4]))),
 ('aggregate','max(x)-min(x)',{'x':[5,-1,7]},8),('aggregate','count(x)',{'x':[1,None,3]},2),
 ('aggregate','sum(x)/count(x)',{'x':[2,4]},3),
 ('variables','CampoA*2',{'campoa':1.5},3),('variables','campoa*2',{'CampoA':1.5},3),
 ('variables','a+b',{'a':'2,5','b':1},3.5),('variables','flag*10',{'flag':True},10),
]
errors=[('2+','ends with an operator'),('(2+3','unbalanced'),('2+3)','unbalanced'),('foo(2)','unknown function'),
 ('sin 2','expected after function'),('sin(1,2)','expects 1 to 1'),('2 3','missing operator'),('2 # 3','invalid character'),
 ('x+1','unknown variable'),('sqrt(-1)','square root of a negative'),('1/0','division by zero'),
 ('ln(0)','logarithm of zero'),('(-8)^(1/2)','even root'),('*3','missing operand'),('()','missing operand'),
 ('min()','expects 1 to 64'),('1,2','outside a function')]
res=run([(e,v) for _,e,v,_ in edge])
passed=0; rows=[]
for (cat,e,v,exp),got in zip(edge,res):
    ok = not got.startswith('ERROR') and abs(float(got)-exp)<=1e-12*max(1,abs(exp))
    passed+=ok; rows.append((cat,e,v,exp,got,ok))
    if not ok: print('FAIL',cat,e,v,exp,got)
res2=run([(e,{}) for e,_ in errors])
ep=0; erows=[]
for (e,frag),got in zip(errors,res2):
    ok = got.startswith('ERROR') and frag in got
    ep+=ok; erows.append((e,got,ok))
    if not ok: print('ERRFAIL',e,got)
# NULL propagation
print('null:',run([('a+1',{'a':None})]))
# random
print('rand:',q("SELECT min(v)>=0 AND max(v)<1 AND count(DISTINCT v)>990 FROM (SELECT evalparser('random()') v FROM generate_series(1,1000)) s;").strip())
print(f'edge {passed}/{len(edge)}  errors {ep}/{len(errors)}')
json.dump({'edge':rows,'errors':erows},open('tests/results_edge.json','w'),default=str)

# ---------- random differential testing ----------
random.seed(2026)
FUN1=[('sin','math.sin'),('cos','math.cos'),('atan','math.atan'),('exp','math.exp'),('abs','abs'),('cbrt','np_cbrt'),('floor','math.floor'),('ceil','math.ceil')]
def np_cbrt(x): return math.copysign(abs(x)**(1/3),x)
def gen(d):
    r=random.random()
    if d==0 or r<0.25:
        c=random.random()
        if c<0.5:
            v=random.choice(['x','y','z']); return v,v
        k=round(random.uniform(0.1,9.9),random.choice([0,1,2,3]))
        return repr(k),repr(k)
    c=random.random()
    if c<0.55:
        op=random.choice(['+','-','*','/','^'])
        a,pa=gen(d-1); b,pb=gen(d-1)
        if op=='^':
            a,pa=f'abs({a})',f'abs({pa})'; b,pb=f'({b})/10',f'({pb})/10'
        if op=='/': b,pb=f'(1+abs({b}))',f'(1+abs({pb}))'
        po='**' if op=='^' else op
        return f'({a}) {op} ({b})' if random.random()<0.5 else f'{a} {op} {b}' if op in '+*' and d==1 else f'({a}){op}({b})', \
               f'({pa}) {po} ({pb})' if True else None
    if c<0.65:
        a,pa=gen(d-1); return f'-({a})',f'-({pa})'
    if c<0.8:
        a,pa=gen(d-1); b,pb=gen(d-1); f=random.choice(['min','max','atan2','hypot'])
        pf={'min':'min','max':'max','atan2':'math.atan2','hypot':'math.hypot'}[f]
        return f'{f}({a}, {b})',f'{pf}({pa}, {pb})'
    if c<0.88:
        a,pa=gen(d-1); return f'sqrt(abs({a}))',f'math.sqrt(abs({pa}))'
    if c<0.94:
        a,pa=gen(d-1); return f'ln(1+abs({a}))',f'math.log(1+abs({pa}))'
    f,pf=random.choice(FUN1); a,pa=gen(d-1)
    if f=='exp': a,pa=f'sin({a})',f'math.sin({pa})'
    return f'{f}({a})',f'{pf}({pa})'
cases=[]
while len(cases)<2000:
    s,p=gen(random.randint(1,6))
    vars_={k:round(random.uniform(-5,5),3) for k in 'xyz'}
    try:
        ref=eval(p,{'math':math,'abs':abs,'min':min,'max':max,'np_cbrt':np_cbrt},vars_)
        if isinstance(ref,complex) or not math.isfinite(ref) or abs(ref)>1e12: continue
    except Exception: continue
    cases.append((s,vars_,ref))
got=[]
for i in range(0,len(cases),250):
    got+=run([(s,v) for s,v,_ in cases[i:i+250]])
diffs=[]; bad=0; lens=[]
for (s,v,ref),g in zip(cases,got):
    if g.startswith('ERROR'): bad+=1; print('ERR',s,g); continue
    d=abs(float(g)-ref); rel=d/max(1,abs(ref)); diffs.append((ref,float(g),d,rel,len(s)))
    if rel>1e-9: bad+=1; print('MISMATCH',s,v,ref,g)
print('random cases',len(cases),'bad',bad,'max rel err',max(r[3] for r in diffs), 'mean len', sum(r[4] for r in diffs)/len(diffs), 'max len', max(r[4] for r in diffs))
json.dump(diffs,open('tests/results_random.json','w'))
json.dump([c[0] for c in cases[:5]],sys.stdout); print()
