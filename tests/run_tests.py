#!/usr/bin/env python3
"""evalparser 1.1 test suite.

Runs against a PostgreSQL server with evalparser.sql installed.
Connection: the usual libpq variables (PGHOST, PGPORT, PGUSER, PGDATABASE).

  python3 tests/run_tests.py            # all suites
  python3 tests/run_tests.py --quick    # without the 10 000-case differential test

Writes tests/results/summary.json and prints one line per suite.
"""
import json, math, os, random, re, subprocess, sys, statistics
from decimal import Decimal, ROUND_HALF_UP, ROUND_DOWN
from fractions import Fraction

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'results'); os.makedirs(OUT, exist_ok=True)
PSQL = ['psql', '-X', '-At', '-q', '-F', '\t', '-v', 'ON_ERROR_STOP=1']

def q(sql):
    r = subprocess.run(PSQL, input=sql, capture_output=True, text=True)
    if r.returncode:
        sys.exit(r.stderr)
    return r.stdout

q("""CREATE OR REPLACE FUNCTION ep_test(expr text, vars jsonb DEFAULT '{}') RETURNS text
LANGUAGE plpgsql AS $$ BEGIN RETURN coalesce(evalparser(expr, vars)::text, 'NULL');
EXCEPTION WHEN OTHERS THEN RETURN 'ERROR: ' || SQLERRM; END $$;""")

def lit(s):
    return "'" + s.replace("'", "''") + "'"

def run(cases):
    """cases: list of (expr, vars) -> list of result strings"""
    out = []
    for i in range(0, len(cases), 400):
        part = cases[i:i + 400]
        rows = ",".join(f"({k},{lit(e)},{lit(json.dumps(v))}::jsonb)" for k, (e, v) in enumerate(part))
        res = q(f"SELECT i, ep_test(e, v) FROM (VALUES {rows}) t(i, e, v) ORDER BY i;")
        out += [l.split('\t', 1)[1] for l in res.strip().split('\n')]
    return out

ERR = 'ERROR'
NULL = 'NULL'

def check(expected, got, rtol=1e-15):
    if isinstance(expected, str) and expected.startswith(ERR):
        frag = expected[len(ERR):].lstrip(':').strip()
        return got.startswith('ERROR') and frag.lower() in got.lower()
    if expected is None:
        return got == NULL
    if got.startswith('ERROR') or got == NULL:
        return False
    g = float(got)
    return g == expected or abs(g - expected) <= rtol * max(1.0, abs(expected))

# ---------------------------------------------------------------- reference
PI, E = math.pi, math.e
def kleene_and(a, b):
    if a == 0 or b == 0: return 0
    if a is None or b is None: return None
    return 1
def kleene_or(a, b):
    if (a is not None and a != 0) or (b is not None and b != 0): return 1
    if a is None or b is None: return None
    return 0
def pg_round(x, d=None):
    if d is None: return float(round(x))                    # half to even, as rint()
    q = Decimal(1).scaleb(-d)
    return float(Decimal(format(x, '.15g')).quantize(q, rounding=ROUND_HALF_UP))
def pg_trunc(x, d=None):
    if d is None: return float(math.trunc(x))
    q = Decimal(1).scaleb(-d)
    return float(Decimal(format(x, '.15g')).quantize(q, rounding=ROUND_DOWN))
def sd(xs):
    m = sum(xs) / len(xs); return math.sqrt(sum((x - m) * (x - m) for x in xs) / (len(xs) - 1))
def var(xs):
    m = sum(xs) / len(xs); return sum((x - m) * (x - m) for x in xs) / (len(xs) - 1)
def neg_pow(x, y):
    fr = Fraction(abs(y)).limit_denominator(10000)
    s = -1.0 if fr.numerator % 2 else 1.0
    return s * abs(x) ** y

# ------------------------------------------------------------ suite 1: catalogue
C = []   # (category, expr, vars, expected)
def add(cat, e, exp, v=None):
    C.append((cat, e, v or {}, exp))

# arithmetic and operators
for a, b in [(7, 2), (-3.5, 1.25), (1e10, 3e-5)]:
    add('arithmetic', f'{a}+{b}', a + b); add('arithmetic', f'{a}-{b}', a - b)
    add('arithmetic', f'{a}*{b}', a * b); add('arithmetic', f'{a}/{b}', a / b)
for e, x in [('2^10', 1024), ('2**10', 1024), ('2^0.5', 2 ** 0.5), ('9^-0.5', 9 ** -0.5), ('0^0', 1.0)]:
    add('power', e, x)
for e, x in [('7 div 2', 3), ('-7 div 2', -3), ('7.6 div 2', 4), ('7 mod 3', 1), ('-7 mod 3', -1), ('mod(7,3)', 1), ('mod(-7.4,3)', -1)]:
    add('integer', e, x)
for e, x in [('5!', 120), ('0!', 1), ('20!', float(math.factorial(20))), ('170!', float(math.factorial(170))), ('2.6!', 6),
             ('50%', 0.5), ('200*15%', 30.0), ('-5%', -0.05)]:
    add('postfix', e, x)
for e, x in [('3>2', 1), ('2>3', 0), ('2<3', 1), ('3<2', 0), ('2>=2', 1), ('1>=2', 0), ('2<=2', 1), ('3<=2', 0),
             ('2=2', 1), ('2==3', 0), ('2<>3', 1), ('2!=2', 0), ('0.1+0.2 = 0.3', 0)]:
    add('comparison', e, x)
for a in (0, 1, None):
    for b in (0, 1, None):
        add('logic-kleene', 'a and b', kleene_and(a, b), {'a': a, 'b': b})
        add('logic-kleene', 'a or b', kleene_or(a, b), {'a': a, 'b': b})
        add('logic-kleene', 'a && b', kleene_and(a, b), {'a': a, 'b': b})
        add('logic-kleene', 'a || b', kleene_or(a, b), {'a': a, 'b': b})
        add('logic-kleene', 'a xor b', None if a is None or b is None else int((a != 0) != (b != 0)), {'a': a, 'b': b})
    add('logic-kleene', 'not a', None if a is None else int(a == 0), {'a': a})
    add('logic-kleene', '!a', None if a is None else int(a == 0), {'a': a})
for e, x in [('2 and 3', 1), ('0.5 or 0', 1), ('-1 and 1', 1), ('not 2', 0), ('3>2 and 1=1', 1), ('(2>1) + (3>1)', 2)]:
    add('logic-mixed', e, x)

# functions, three or more cases each
F = {
 'abs': [(-3, 3), (0, 0), (2.5, 2.5)], 'fabs': [(-3.5, 3.5), (4, 4), (-0.0, 0)],
 'sign': [(-3, -1), (0, 0), (9, 1)], 'sqr': [(3, 9), (-1.5, 2.25), (0, 0)],
 'sqrt': [(16, 4), (2, math.sqrt(2)), (0, 0), (-1, ERR + 'square root of a negative')],
 'cbrt': [(27, 3), (-27, -3), (2, math.cbrt(2))],
 'exp': [(0, 1), (1, E), (-2, math.exp(-2)), (710, ERR + 'out of range')],
 'ln': [(E, 1), (10, math.log(10)), (0, ERR + 'logarithm of zero'), (-1, ERR + 'logarithm of a negative')],
 'log10': [(1000, 3), (2, math.log10(2)), (0.001, -3)],
 'log2': [(8, 3), (10, math.log(10) / math.log(2)), (1, 0)],
 'floor': [(-2.1, -3), (2.9, 2), (5, 5)], 'ceil': [(2.1, 3), (-2.9, -2), (5, 5)], 'ceiling': [(-2.1, -2), (0.2, 1), (3, 3)],
 'sin': [(0, 0), (PI / 6, math.sin(PI / 6)), (1e6, math.sin(1e6))], 'cos': [(0, 1), (PI, -1), (2, math.cos(2))],
 'tan': [(PI / 4, math.tan(PI / 4)), (0, 0), (-1, math.tan(-1))],
 'asin': [(1, PI / 2), (0, 0), (2, ERR + 'out of range')], 'arcsin': [(0.5, math.asin(0.5)), (-1, -PI / 2), (0, 0)],
 'acos': [(0, PI / 2), (1, 0), (-2, ERR + 'out of range')], 'arccos': [(-1, PI), (0.5, math.acos(0.5)), (1, 0)],
 'atan': [(1, PI / 4), (0, 0), (-1e9, math.atan(-1e9))], 'arctan': [(1, PI / 4), (2, math.atan(2)), (0, 0)],
 'sinh': [(1, math.sinh(1)), (0, 0), (-2, math.sinh(-2))], 'cosh': [(1, math.cosh(1)), (0, 1), (-2, math.cosh(-2))],
 'tanh': [(1, math.tanh(1)), (0, 0), (50, 1)], 'asinh': [(1, math.asinh(1)), (0, 0), (-3, math.asinh(-3))],
 'acosh': [(2, math.acosh(2)), (1, 0), (0.5, ERR + 'out of range')], 'atanh': [(0.5, math.atanh(0.5)), (0, 0), (2, ERR + 'out of range')],
 'arcsinh': [(2, math.asinh(2)), (0, 0), (-1, math.asinh(-1))], 'arccosh': [(3, math.acosh(3)), (1, 0), (10, math.acosh(10))],
 'arctanh': [(0.25, math.atanh(0.25)), (0, 0), (-0.5, math.atanh(-0.5))],
 'radians': [(180, PI), (90, PI / 2), (0, 0)], 'degtorad': [(180, PI), (45, PI / 4), (-90, -PI / 2)],
 'degrees': [(PI, 180), (1, math.degrees(1)), (0, 0)], 'radtodeg': [(PI / 2, 90), (-PI, -180), (0, 0)],
}
for f, cases in F.items():
    for x, y in cases:
        add('function', f'{f}({x!r})', y)
for e, x in [('log(100)', 2), ('log(2,8)', 3), ('log(10,0.01)', -2), ('logn(2,8)', 3), ('logn(3,81)', math.log(81) / math.log(3)),
             ('logn(10,1000)', math.log(1000) / math.log(10)),
             ('pow(2,10)', 1024), ('pow(-8,1/3)', -2), ('power(2,0.5)', 2 ** 0.5), ('power(9,0.5)', 3), ('power(-2,3)', -8),
             ('intpower(3,4)', 81), ('intpower(2,-2)', 0.25), ('intpower(-2,3)', -8),
             ('hypot(3,4)', 5), ('hypot(1e200,1e200)', math.hypot(1e200, 1e200)), ('hypot(0,0)', 0),
             ('atan2(1,1)', PI / 4), ('atan2(1,-1)', 3 * PI / 4), ('arctan2(-1,0)', -PI / 2),
             ('round(2.5)', 2), ('round(3.5)', 4), ('round(-2.5)', -2), ('round(2.567,2)', 2.57), ('round(1234.5,-2)', 1200),
             ('trunc(2.567,2)', 2.56), ('trunc(-2.7)', -2), ('truncate(-2.567,1)', -2.5), ('truncate(9.99)', 9),
             ('pi', PI), ('pi()', PI), ('e', E), ('2*pi()', 2 * PI),
             ('if(1,10,20)', 10), ('if(0,10,20)', 20), ('if(2>1, 3, 1/0)', 3),
             ('min(3,1,2)', 1), ('max(3,1,2)', 3), ('min(5)', 5),
             ('sum(1,2,3)', 6), ('avg(1,2,3)', 2), ('mean(2,4)', 3), ('count(1,2,3)', 3),
             ('stddev(2,4,4,4,5,5,7,9)', sd([2, 4, 4, 4, 5, 5, 7, 9])), ('stdev(1,2,3,4)', sd([1, 2, 3, 4])),
             ('variance(2,4,4,4,5,5,7,9)', var([2, 4, 4, 4, 5, 5, 7, 9])), ('var(1,2,3,4)', var([1, 2, 3, 4])),
             ('isnull(1)', 0), ('coalesce(3,4)', 3)]:
    add('function-n', e, x)
add('function-n', 'isnull(x)', 1, {'x': None}); add('function-n', 'coalesce(x,y,7)', 7, {'x': None, 'y': None})
add('function-n', 'coalesce(x,y,7)', 2, {'x': None, 'y': 2})
for e in ('rand()', 'random()'):
    add('random', f'{e} >= 0 and {e} < 1', 1)

# additional cases so that every name has at least three
for e, x in [('pow(9,0.5)', 3), ('trunc(3.99,1)', 3.9), ('truncate(5.55,1)', 5.5), ('truncate(-1.5)', -1), ('atan2(0,1)', 0),
             ('arctan2(1,1)', PI / 4), ('arctan2(0,-1)', PI), ('mean(1,2,3,6)', 3), ('mean(5)', 5), ('stdev(2,4)', sd([2, 4])),
             ('stdev(1,1,1)', 0), ('variance(1,3)', 2), ('var(2,4)', 2), ('var(1,1,4)', 3), ('2**-1', 0.5), ('(-2)**2', 4),
             ('3==3', 1), ('3 == 3.0', 1), ('3<>4', 1), ('3<>3', 0), ('3!=4', 1), ('4!=4', 0), ('3<=4', 1), ('-1 <= -2', 0)]:
    add('function-n', e, x)
for e in ('rand()', 'random()'):
    add('random', f'floor({e})', 0); add('random', f'{e} <> {e}', 1)

# precedence and associativity (minor comment 4)
for e, x in [('-2^2', -4), ('(-2)^2', 4), ('2^-2', 0.25), ('2^3^2', 512), ('(2^3)^2', 64), ('-3!', -6), ('3!^2', 36),
             ('2^3!', 64), ('50%^2', 0.25), ('2*-3', -6), ('--3', 3), ('-(-3)', 3), ('+3', 3), ('10-4-3', 3), ('100/10/5', 2),
             ('2+3*4', 14), ('(2+3)*4', 20), ('1+2 > 2', 1), ('not 1 = 2', 1), ('2*3%', 0.06), ('-x^2', -9), ('x^-1', 1 / 3)]:
    add('precedence', e, x, {'x': 3})

# NULL propagation and lazy if (comment 7, reviewer 1)
for e, x in [('x+1', None), ('sin(x)', None), ('x>0', None), ('-x', None), ('x!', None), ('if(x>0,1,2)', 2),
             ('if(isnull(x),0,x)', 0), ('coalesce(x,0)+1', 1), ('max(x,3)', 3), ('count(x,3)', 1),
             ('if(1, 5, x)', 5), ('if(y>0, ln(y), ln(0))', math.log(2)), ('if(y<0, ln(0), y)', 2),
             ('if(y>0, y, 1/0)', 2), ('y > 0 and x > 0', None), ('y < 0 and x > 0', 0), ('y > 0 or x > 0', 1)]:
    add('null-if', e, x, {'x': None, 'y': 2})

# tokenizer (minor comment 3)
for e, x in [('1.5e3', 1500), ('1E3', 1000), ('1e-3', 0.001), ('2.5E+2', 250), ('.25', 0.25), ('5.', 5), ('$FF', 255), ('$ff+1', 256),
             ('\t1 +\n 2 ', 3), ('((((x))))', 3), ('x', 3), ('2 ** 3', 8),
             ('1.2.3', ERR + 'missing operator'), ('1e', ERR + 'missing operator'), ('1e+', ERR + 'missing operator'),
             ('1e5x', ERR + 'missing operator'), ('$', ERR + 'invalid character'), ('$fg', ERR + 'missing operator'),
             ('2 − 1', ERR + 'invalid character'), ('2 × 3', ERR + 'invalid character'), ('2 => 1', ERR + 'missing operand'),
             ('1 << 2', ERR + 'missing operand'), ('x;', ERR + 'invalid character'), ("'a'", ERR + 'invalid character'),
             ('$FFFFFFFFFFFFFF', ERR + 'too long')]:
    add('tokenizer', e, x, {'x': 3})

# boundaries, overflow, underflow, domains (comment 4)
for e, x in [('1e308*10', ERR + 'overflow'), ('1e-308/1e300', ERR + 'underflow'), ('exp(-1000)', ERR + 'underflow'),
             ('1e308+1e308', ERR + 'overflow'), ('1/0', ERR + 'division by zero'), ('0/0', ERR + 'division by zero'),
             ('5 div 0', ERR + 'division by zero'), ('mod(5,0)', ERR + 'division by zero'), ('171!', ERR + 'outside 0 .. 170'),
             ('(-1)!', ERR + 'outside 0 .. 170'), ('1.7976931348623157e308', 1.7976931348623157e308), ('2.2250738585072014e-308', 2.2250738585072014e-308),
             ('9007199254740993', 9007199254740992.0), ('tan(pi/2)', math.tan(PI / 2)), ('0^-1', ERR + 'zero raised to a negative'),
             ('(-8)^(1/2)', ERR + 'even root'), ('(-8)^sqrt(2)', ERR + 'no real value'), ('round(1.5,309)', ERR + 'outside -308 .. 308'),
             ('x+1', ERR + 'non-finite'), ('y+1', ERR + 'non-finite'), ('z+1', ERR + 'non-finite')]:
    add('boundary', e, x, {'x': 'NaN', 'y': 'Infinity', 'z': '-Infinity'})

# aggregates with NULL, empty and large arrays (comment 4)
for e, v, x in [('avg(a)', {'a': [1, None, 3]}, 2), ('count(a)', {'a': [1, None, 3]}, 2), ('count(a)', {'a': []}, 0),
                ('avg(a)', {'a': []}, None), ('sum(a)', {'a': [None, None]}, None), ('stddev(a)', {'a': [5]}, None),
                ('min(a)', {'a': ['2,5', '1,5']}, 1.5), ('max(a)-min(a)', {'a': [5, -1, 7]}, 8), ('avg(a)', {'a': 4}, 4),
                ('avg(a)+2*stddev(a)', {'a': [1, 2, 3, 4]}, 2.5 + 2 * sd([1, 2, 3, 4])), ('variance(a)', {'a': [1, 2, 3, 4]}, var([1, 2, 3, 4])),
                ('sum(a)', {'a': [1e308, 1e308]}, ERR + 'overflow')]:
    add('aggregate', e, x, v)

# variables: case, special names, shadowing (comment 4, reviewer 2)
for e, v, x in [('FieldA*2', {'fielda': 1.5}, 3), ('fielda*2', {'FieldA': 1.5}, 3), ('x+1', {'x': 1, 'X': 2}, ERR + 'differ only in letter case'),
                ('_x + x_1 + select', {'_x': 1, 'x_1': 2, 'select': 3}, 6), ('e1 + pi2', {'e1': 1, 'pi2': 2}, 3),
                ('e*2', {'e': 10}, 20), ('e*2', {}, 2 * E), ('pi()*1', {'pi': 3}, PI), ('pi*1', {'pi': 3}, 3),
                ('a+b', {'a': '2,5', 'b': 1}, 3.5), ('flag*10', {'flag': True}, 10), ('x+1', {}, ERR + 'unknown variable'),
                ('sin + 1', {'sin': 1}, ERR + 'expected after function'), ('ação + 1', {'ação': 1}, ERR + 'invalid character'),
                ('a', {'a': 'abc'}, ERR + 'invalid input syntax')]:
    add('variables', e, x, v)

# limits (comment 5)
deep = '(' * 257 + '1' + ')' * 257
for e, x in [('1' + '+1' * 4999, 5000), ('1' + '+1' * 5000, ERR + 'longer than 10000'), ('(' * 256 + '1' + ')' * 256, 1),
             (deep, ERR + 'deeper than 256'), ('max(' + ','.join(['1'] * 64) + ')', 1), ('max(' + ','.join(['1'] * 65) + ')', ERR + 'expects 1 to 64')]:
    add('limits', e, x)

# syntax errors
for e, x in [('2+', 'ends with an operator'), ('(2+3', 'unbalanced'), ('2+3)', 'unbalanced'), ('foo(2)', 'unknown function'),
             ('sin(1,2)', 'expects 1 to 1'), ('2 3', 'missing operator'), ('*3', 'missing operand'), ('()', 'missing operand'),
             ('min()', 'expects 1 to 64'), ('1,2', 'outside a function'), ('', 'empty expression'), ('x not y', 'cannot follow'),
             ('if(1,2)', 'expects 3 to 3'), ('pi(1)', 'expects 0 to 0')]:
    add('syntax', e, ERR + x, {'x': 1, 'y': 1})

res = run([(e, v) for _, e, v, _ in C])
rows = []
for (cat, e, v, x), g in zip(C, res):
    ok = check(x, g)
    rows.append({'category': cat, 'expr': e if len(e) < 80 else e[:60] + '...', 'vars': v, 'expected': x, 'got': g, 'ok': ok})
    if not ok:
        print('FAIL', cat, repr(e[:80]), v, x, g)
cats = {}
for r in rows:
    c = cats.setdefault(r['category'], [0, 0]); c[0] += 1; c[1] += r['ok']
print('suite 1 (catalogue, semantics, boundaries):', sum(r['ok'] for r in rows), '/', len(rows))
for c, (n, ok) in cats.items():
    print(f'   {c:16s} {ok}/{n}')

# coverage of names
FUNCS = ['abs', 'fabs', 'sign', 'sqr', 'sqrt', 'cbrt', 'exp', 'ln', 'log', 'log10', 'log2', 'logn', 'pow', 'power', 'intpower',
         'hypot', 'round', 'trunc', 'truncate', 'floor', 'ceil', 'ceiling', 'sin', 'cos', 'tan', 'asin', 'acos', 'atan', 'atan2',
         'arcsin', 'arccos', 'arctan', 'arctan2', 'sinh', 'cosh', 'tanh', 'asinh', 'acosh', 'atanh', 'arcsinh', 'arccosh', 'arctanh',
         'degtorad', 'radians', 'radtodeg', 'degrees', 'mod', 'pi', 'rand', 'random', 'min', 'max', 'sum', 'avg', 'mean', 'count',
         'stddev', 'stdev', 'variance', 'var', 'coalesce', 'isnull', 'if']
OPS = ['+', '-', '*', '/', '^', '**', 'div', 'mod', '!', '%', '=', '==', '<>', '!=', '<', '>', '<=', '>=', 'and', 'or', 'xor', 'not', '&&', '||']
def names_in(e):
    return set(re.findall(r'[a-z_][a-z0-9_]*(?=\s*\()', e.lower()))
cov_f = {f: sum(1 for r in C if f in names_in(r[1])) for f in FUNCS}
def op_count(op):
    if op.isalpha():
        return sum(1 for r in C if re.search(rf'\b{op}\b', r[1].lower()))
    return sum(1 for r in C if op in r[1])
cov_o = {o: op_count(o) for o in OPS}
print('functions covered:', sum(1 for f in FUNCS if cov_f[f] >= 3), '/', len(FUNCS), ' min cases', min(cov_f.values()))
print('operators covered:', sum(1 for o in OPS if cov_o[o] >= 3), '/', len(OPS), ' min cases', min(cov_o.values()))

# ------------------------------------------------ suite 2: negative-base powers
random.seed(7)
NP = []
irr = [('sqrt(%d)' % k, math.sqrt(k)) for k in range(2, 201) if int(math.isqrt(k)) ** 2 != k]
irr += [('pi', PI), ('e', E), ('ln(2)', math.log(2)), ('(1+sqrt(5))/2', (1 + 5 ** 0.5) / 2), ('cbrt(2)', math.cbrt(2))]
for name, y in irr:
    NP.append(('irrational', f'(-8)^({name})', ERR + 'no real value'))
for _ in range(3000):                                  # random doubles in (0, 3)
    y = random.uniform(0, 3)
    fr = Fraction(y).limit_denominator(10000)
    exact = abs(y - fr.numerator / fr.denominator) <= 4 * 2.220446049250313e-16 * y
    NP.append(('random-double', f'(-2.5)^{y!r}', (neg_pow(-2.5, y) if fr.denominator % 2 else ERR + 'even root') if exact else ERR + 'no real value'))
pq = set()
while len(pq) < 2000:
    qd = random.choice([3, 5, 7, 9, 11, 99, 101, 999, 1001, 2187, 3125, 9973, 9999]) if random.random() < 0.5 else random.randrange(1, 10001)
    p = random.randrange(1, 3 * qd)
    if math.gcd(p, qd) == 1: pq.add((p, qd))
for p, qd in sorted(pq):
    y = p / qd
    if y == int(y):
        continue
    NP.append(('rational', f'(-1.7)^({p}/{qd})', neg_pow(-1.7, y) if qd % 2 else ERR + 'even root'))
for p, qd in [(1, 10001), (3, 20011), (2, 30001)]:
    NP.append(('rational q>10000', f'(-8)^({p}/{qd})', ERR + 'no real value'))
res = run([(e, {}) for _, e, _ in NP])
np_stats = {}
for (cat, e, x), g in zip(NP, res):
    s = np_stats.setdefault(cat, {'n': 0, 'ok': 0, 'accepted': 0})
    s['n'] += 1; s['ok'] += check(x, g, 1e-14); s['accepted'] += not g.startswith('ERROR')
    if not check(x, g, 1e-14):
        print('FAIL negpow', e, x, g)
print('suite 2 (negative bases):', {k: v for k, v in np_stats.items()})

# --------------------------------------------- suite 3: random differential test
def gen(d, nvars):
    """returns (sql_expr, python_expr) using the conventions of evalparser"""
    r = random.random()
    if d == 0 or r < 0.2:
        if random.random() < 0.55:
            v = random.choice(nvars); return v, v
        k = round(random.uniform(0.1, 9.9), random.choice([0, 1, 2, 3])); return repr(k), repr(k)
    c = random.random()
    if c < 0.30:
        op = random.choice(['+', '-', '*', '/'])
        a, pa = gen(d - 1, nvars); b, pb = gen(d - 1, nvars)
        if op == '/': b, pb = f'(1+abs({b}))', f'(1+abs({pb}))'
        return f'({a}){op}({b})', f'({pa}){op}({pb})'
    if c < 0.36:
        a, pa = gen(d - 1, nvars); b, pb = gen(d - 1, nvars)
        return f'(1+abs({a}))^(sin({b}))', f'(1+abs({pa}))**(math.sin({pb}))'
    if c < 0.40:
        a, pa = gen(d - 1, nvars); return f'-({a})', f'-({pa})'
    if c < 0.48:
        a, pa = gen(d - 1, nvars); b, pb = gen(d - 1, nvars); op = random.choice(['<', '>', '<=', '>=', '=', '<>'])
        cnd, pc = f'({a}) {op} ({b})', f'int(({pa}) {"==" if op == "=" else "!=" if op == "<>" else op} ({pb}))'
        x, px = gen(d - 1, nvars); y, py = gen(d - 1, nvars)
        return f'if({cnd}, {x}, {y})', f'(({px}) if {pc} else ({py}))'
    if c < 0.52:
        a, pa = gen(d - 1, nvars); b, pb = gen(d - 1, nvars); op = random.choice(['and', 'or', 'xor'])
        fn = {'and': 'kand', 'or': 'kor', 'xor': 'kxor'}[op]
        return f'(({a}) > 1) {op} (({b}) < 2)', f'{fn}(int(({pa}) > 1), int(({pb}) < 2))'
    if c < 0.62:
        a, pa = gen(d - 1, nvars); b, pb = gen(d - 1, nvars)
        f, pf = random.choice([('min', 'min'), ('max', 'max'), ('atan2', 'math.atan2'), ('hypot', 'hyp'), ('logn', 'logn'),
                               ('log', 'logn'), ('sum', 'add2'), ('avg', 'avg2'), ('stddev', 'sd2'), ('variance', 'var2')])
        if f in ('logn', 'log'):
            a, pa = f'(2+abs({a}))', f'(2+abs({pa}))'; b, pb = f'(1+abs({b}))', f'(1+abs({pb}))'
        return f'{f}({a}, {b})', f'{pf}({pa}, {pb})'
    if c < 0.68:
        a, pa = gen(d - 1, nvars)
        f, pf = random.choice([('round', 'pround'), ('trunc', 'ptrunc'), ('floor', 'math.floor'), ('ceil', 'math.ceil'), ('sign', 'sgn')])
        if f in ('round', 'trunc') and random.random() < 0.5:
            dd = random.randint(0, 4); return f'{f}({a}, {dd})', f'{pf}({pa}, {dd})'
        return f'{f}({a})', f'{pf}({pa})'
    if c < 0.76:
        a, pa = gen(d - 1, nvars)
        f, pf = random.choice([('sqrt', 'math.sqrt'), ('ln', 'math.log'), ('log10', 'math.log10'), ('log2', 'plog2'), ('log', 'math.log10')])
        return f'{f}(1+abs({a}))', f'{pf}(1+abs({pa}))'
    if c < 0.80:
        a, pa = gen(d - 1, nvars); qd = random.choice([3, 5, 7, 9]); p = random.choice([1, 2, 4, 5])
        return f'(-1-abs({a}))^({p}/{qd})', f'negp(-1-abs({pa}), {p}/{qd})'
    if c < 0.84:
        a, pa = gen(d - 1, nvars)
        f, pf = random.choice([('asin', 'math.asin'), ('acos', 'math.acos'), ('atanh', 'math.atanh')])
        return f'{f}(sin({a})*0.99)', f'{pf}(math.sin({pa})*0.99)'
    if c < 0.88:
        a, pa = gen(d - 1, nvars)
        f, pf = random.choice([('sinh', 'math.sinh'), ('cosh', 'math.cosh'), ('tanh', 'math.tanh'), ('asinh', 'math.asinh')])
        return f'{f}(sin({a}))', f'{pf}(math.sin({pa}))'
    if c < 0.92:
        a, pa = gen(d - 1, nvars)
        f, pf = random.choice([('acosh', 'math.acosh')])
        return f'{f}(1+abs({a}))', f'{pf}(1+abs({pa}))'
    a, pa = gen(d - 1, nvars)
    f, pf = random.choice([('sin', 'math.sin'), ('cos', 'math.cos'), ('tan', 'math.tan'), ('atan', 'math.atan'), ('exp', 'pexp'),
                           ('abs', 'abs'), ('cbrt', 'math.cbrt'), ('sqr', 'psqr'), ('radians', 'prad'), ('degrees', 'pdeg')])
    if f == 'exp': a, pa = f'sin({a})', f'math.sin({pa})'
    if f == 'tan': a, pa = f'sin({a})', f'math.sin({pa})'
    return f'{f}({a})', f'{pf}({pa})'

def hyp(a, b):
    m = max(abs(a), abs(b))
    return 0.0 if m == 0 else m * math.sqrt((a / m) * (a / m) + (b / m) * (b / m))
ENV = {'math': math, 'abs': abs, 'min': min, 'max': max, 'hyp': hyp, 'pround': pg_round, 'ptrunc': pg_trunc,
       'sgn': lambda x: float((x > 0) - (x < 0)), 'logn': lambda b, x: math.log(x) / math.log(b),
       'plog2': lambda x: math.log(x) / math.log(2.0), 'negp': neg_pow, 'pexp': math.exp, 'psqr': lambda x: x * x,
       'prad': lambda x: x * (PI / 180.0), 'pdeg': lambda x: x / (PI / 180.0),
       'add2': lambda a, b: a + b, 'avg2': lambda a, b: (a + b) / 2, 'sd2': lambda a, b: sd([a, b]), 'var2': lambda a, b: var([a, b]),
       'kand': kleene_and, 'kor': kleene_or, 'kxor': lambda a, b: int((a != 0) != (b != 0))}
if '--quick' not in sys.argv:
    random.seed(2027)
    D = []
    while len(D) < 10000:
        nv = random.randint(1, 6); names = [f'v{i}' for i in range(nv)]
        s, p = gen(random.randint(1, 7), names)
        if len(s) > 2000:
            continue
        vals = {k: round(random.uniform(-5, 5), 3) for k in names}
        try:
            ref = eval(p, ENV, dict(vals))
            if isinstance(ref, complex) or not math.isfinite(ref) or abs(ref) > 1e12:
                continue
        except Exception:
            continue
        D.append((s, vals, float(ref)))
    got = run([(s, v) for s, v, _ in D])
    rel, bad, nfun = [], 0, {}
    for (s, v, ref), g in zip(D, got):
        if g.startswith('ERROR') or g == NULL:
            bad += 1; print('DIFF-ERR', s[:100], g[:100]); continue
        e = abs(float(g) - ref) / max(1.0, abs(ref)); rel.append(e)
        if e > 1e-9:
            bad += 1; print('DIFF', s[:100], v, ref, g)
        for f in names_in(s):
            nfun[f] = nfun.get(f, 0) + 1
    zero = sum(1 for e in rel if e == 0)
    print(f'suite 3 (differential): {len(D)} expressions, {bad} failures, {zero} bit-identical, max rel err {max(rel):.2e}, '
          f'mean length {sum(len(s) for s, _, _ in D) / len(D):.1f}, max length {max(len(s) for s, _, _ in D)}, '
          f'functions used {len(nfun)}')
    json.dump({'n': len(D), 'bad': bad, 'zero': zero, 'max_rel': max(rel), 'rel': rel,
               'lengths': [len(s) for s, _, _ in D], 'functions': nfun}, open(os.path.join(OUT, 'differential.json'), 'w'))

# reproducibility of random() under setseed
r1 = q("SELECT setseed(0.42); SELECT string_agg(evalparser('random()')::text, ',') FROM generate_series(1,5);").strip().split('\n')[-1]
r2 = q("SELECT setseed(0.42); SELECT string_agg(evalparser('random()')::text, ',') FROM generate_series(1,5);").strip().split('\n')[-1]
folded = q("SELECT evalparser_rpn('random()*(2+3)');").strip()
print('random(): reproducible with setseed =', r1 == r2, '; compiled as', folded)

json.dump({'suite1': rows, 'categories': cats, 'coverage_functions': cov_f, 'coverage_operators': cov_o,
           'negative_powers': np_stats, 'random_reproducible': r1 == r2}, open(os.path.join(OUT, 'summary.json'), 'w'), default=str, indent=1)

# exit status for scripts and continuous integration: non-zero on any failure or coverage gap
failed = [r for r in rows if not r['ok']]
gaps = [f for f in FUNCS if cov_f[f] < 3] + [o for o in OPS if cov_o[o] < 3]
np_bad = sum(v['n'] - v['ok'] for v in np_stats.values())
diff_bad = bad if '--quick' not in sys.argv else 0
if failed or gaps or np_bad or diff_bad or r1 != r2:
    print('FAILED:', len(failed), 'cases,', len(gaps), 'coverage gaps,', np_bad, 'negative-base,', diff_bad, 'differential')
    sys.exit(1)
print('ALL PASSED')
