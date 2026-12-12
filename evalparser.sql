-- =====================================================================
--  evalparser 1.1  --  run-time evaluator of mathematical expressions
--  stored in PostgreSQL tables, written in PL/pgSQL (no compiled
--  extension, no dynamic SQL).
--
--  Pipeline:  ep_tokenize -> ep_compile (shunting-yard + checks)
--             -> ep_fold (constant folding, lazy if) -> evalparser_run
--
--  Public API
--    evalparser(expr text, vars jsonb DEFAULT '{}')            -> float8
--    evalparser_try(expr text, vars jsonb DEFAULT '{}')        -> float8 (NULL on error)
--    evalparser_immutable(expr text, vars jsonb DEFAULT '{}')  -> float8 (no random)
--    evalparser_compile(expr text)                             -> ep_instr[]
--    evalparser_run(code ep_instr[], vars jsonb)               -> float8
--    evalparser_run_immutable(code ep_instr[], vars jsonb)     -> float8 (no random)
--    each evaluation function also accepts (..., names text[], vals float8[])
--    instead of vars jsonb: selective binding, usable in index expressions
--    evalparser_variables(expr text)                           -> text[]
--    evalparser_rpn(expr text)                                 -> text
--    evalparser_version()                                      -> text
--
--  Resource limits (raise an error when exceeded)
--    expression length            10 000 characters
--    nesting depth of brackets       256
--    arguments of one call            64
--    factorial argument          0 .. 170
--    digits of round / trunc   -308 .. 308
--    elements of a JSON array  1 000 000
--    denominator of a negative-base exponent  10 000
--
--  Semantics
--    * a value is true when it is non-zero; comparisons return 1 or 0
--    * NULL propagates through arithmetic, functions and comparisons;
--      and / or / xor / not follow Kleene three-valued logic, as SQL does
--    * if(c, a, b) evaluates only the selected branch; a NULL condition
--      selects b, as CASE WHEN does
--    * aggregates ignore NULL elements, as SQL aggregates do
--
--  License: MIT
-- =====================================================================

-- Types are created only once, so that reinstalling or upgrading the library
-- keeps the generated columns and indexes that depend on them.
DO $$ BEGIN
  IF to_regtype('ep_token') IS NULL THEN
    -- Lexical token: k = 'n' number | 'i' identifier | 'o' operator | '(' | ')' | ','
    CREATE TYPE ep_token AS (k text, s text, v float8);
  END IF;
  IF to_regtype('ep_instr') IS NULL THEN
    -- Compiled instruction:
    --   k = 'n'  push the constant v
    --       'v'  push variable s (v = default value of pi and e)
    --       'a'  push aggregate 'func:variable' over a JSON array
    --       'f'  call operator or function s with n arguments
    --       'z'  pop a value; when it is 0 or NULL skip the next n instructions
    --       'g'  skip the next n instructions
    CREATE TYPE ep_instr AS (k "char", s text, v float8, n int);
  END IF;
END $$;

CREATE OR REPLACE FUNCTION evalparser_version() RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$ SELECT '1.1.0'::text $$;

-- ---------------------------------------------------------------------
-- 1. Function catalogue (name -> minimum/maximum arity) and precedence
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION ep_arity(fname text, OUT amin int, OUT amax int)
LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE AS $$
BEGIN
  IF fname IN ('abs', 'fabs', 'sign', 'sqr', 'sqrt', 'cbrt', 'exp', 'ln', 'log10', 'log2',
               'floor', 'ceil', 'ceiling', 'sin', 'cos', 'tan', 'asin', 'acos', 'atan',
               'arcsin', 'arccos', 'arctan', 'sinh', 'cosh', 'tanh', 'asinh', 'acosh', 'atanh',
               'arcsinh', 'arccosh', 'arctanh', 'degtorad', 'radians', 'radtodeg', 'degrees',
               'isnull') THEN
    amin := 1; amax := 1;
  ELSIF fname IN ('log', 'round', 'trunc', 'truncate') THEN
    amin := 1; amax := 2;
  ELSIF fname IN ('logn', 'pow', 'power', 'intpower', 'hypot', 'atan2', 'arctan2', 'mod') THEN
    amin := 2; amax := 2;
  ELSIF fname IN ('pi', 'rand', 'random') THEN
    amin := 0; amax := 0;
  ELSIF fname IN ('min', 'max', 'sum', 'avg', 'mean', 'count', 'stddev', 'stdev',
                  'variance', 'var', 'coalesce') THEN
    amin := 1; amax := 64;
  ELSIF fname = 'if' THEN
    amin := 3; amax := 3;
  END IF;      -- unknown name: amin and amax stay NULL
END $$;

-- Operator precedence (higher binds tighter).
CREATE OR REPLACE FUNCTION ep_prec(op text) RETURNS int
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT CASE op
    WHEN 'or'  THEN 1 WHEN 'and' THEN 1 WHEN 'xor' THEN 1
    WHEN 'not' THEN 2
    WHEN '='   THEN 3 WHEN '<>' THEN 3 WHEN '<' THEN 3 WHEN '>' THEN 3
    WHEN '<='  THEN 3 WHEN '>=' THEN 3
    WHEN '+'   THEN 4 WHEN '-'  THEN 4
    WHEN '*'   THEN 5 WHEN '/'  THEN 5 WHEN 'div' THEN 5 WHEN 'mod' THEN 5
    WHEN 'neg' THEN 6 WHEN 'pos' THEN 6
    WHEN '^'   THEN 7
    WHEN '%'   THEN 8 WHEN '!'  THEN 8          -- postfix operators bind tightest
  END
$$;

-- ---------------------------------------------------------------------
-- 2. Real power of a negative base.  The exponent y is accepted only when
--    it equals a fraction p/q with q <= 10 000 to within 4 units in the
--    last place; p/q is found among the convergents of the continued
--    fraction of |y|.  The result is real only for odd q.
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION ep_power(a float8, b float8) RETURNS float8
LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE AS $$
DECLARE
  y float8 := abs(b); x float8 := abs(b);
  h0 float8 := 0; h1 float8 := 1; k0 float8 := 1; k1 float8 := 0;
  t float8; ai float8; tol float8 := 4 * 2.220446049250313e-16 * abs(b);
  qmax CONSTANT float8 := 10000;
BEGIN
  IF a >= 0 OR b = trunc(b) THEN
    RETURN power(a, b);
  END IF;
  LOOP
    ai := floor(x);
    t := ai*h1 + h0; h0 := h1; h1 := t;
    t := ai*k1 + k0; k0 := k1; k1 := t;
    EXIT WHEN k1 > qmax OR abs(y - h1/k1) <= tol;
    x := 1.0 / (x - ai);
  END LOOP;
  IF k1 > qmax THEN
    RAISE EXCEPTION 'evalparser: (%) ^ % has no real value (the exponent is not a fraction p/q with q <= 10000)', a, b;
  END IF;
  IF k1::bigint % 2 = 0 THEN
    RAISE EXCEPTION 'evalparser: even root of a negative number ((%) ^ %)', a, b;
  END IF;
  IF h1::bigint % 2 = 0 THEN
    RETURN power(abs(a), b);          -- even numerator: positive result
  END IF;
  RETURN -power(abs(a), b);           -- odd numerator: negative real root
END $$;

-- ---------------------------------------------------------------------
-- 3. Aggregates over an argument list or a JSON array (sample statistics,
--    as the SQL aggregates STDDEV and VARIANCE); NULL elements ignored.
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION ep_aggregate(f text, a float8[]) RETURNS float8
LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE AS $$
DECLARE n bigint := 0; s float8 := 0; s2 float8 := 0; mn float8; mx float8; x float8; m float8;
BEGIN
  FOREACH x IN ARRAY coalesce(a, '{}') LOOP
    CONTINUE WHEN x IS NULL;
    n := n + 1; s := s + x;
    IF mn IS NULL OR x < mn THEN mn := x; END IF;
    IF mx IS NULL OR x > mx THEN mx := x; END IF;
  END LOOP;
  IF f = 'count' THEN RETURN n; END IF;
  IF n = 0 THEN RETURN NULL; END IF;
  CASE f
    WHEN 'sum' THEN RETURN s;
    WHEN 'avg', 'mean' THEN RETURN s / n;
    WHEN 'min' THEN RETURN mn;
    WHEN 'max' THEN RETURN mx;
    ELSE                                          -- stddev, stdev, variance, var
      IF n < 2 THEN RETURN NULL; END IF;
      m := s / n;
      FOREACH x IN ARRAY a LOOP
        CONTINUE WHEN x IS NULL; s2 := s2 + (x - m) * (x - m);
      END LOOP;
      IF f IN ('variance', 'var') THEN RETURN s2 / (n - 1); END IF;
      RETURN sqrt(s2 / (n - 1));
  END CASE;
END $$;

-- ---------------------------------------------------------------------
-- 4. Apply an operator or function to its argument vector
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION ep_apply(f text, a float8[]) RETURNS float8
LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE AS $$
DECLARE r float8; i int; m float8;
BEGIN
  -- strict functions: a NULL argument gives a NULL result
  IF array_position(a, NULL) IS NOT NULL AND f NOT IN
     ('and', 'or', 'isnull', 'coalesce', 'min', 'max', 'sum', 'avg', 'mean', 'count',
      'stddev', 'stdev', 'variance', 'var') THEN
    RETURN NULL;
  END IF;
  CASE f
    WHEN '+'   THEN RETURN a[1] + a[2];
    WHEN '-'   THEN RETURN a[1] - a[2];
    WHEN '*'   THEN RETURN a[1] * a[2];
    WHEN '/'   THEN RETURN a[1] / a[2];
    WHEN '^', 'pow', 'power' THEN RETURN ep_power(a[1], a[2]);
    WHEN 'intpower' THEN RETURN power(a[1], round(a[2]));
    WHEN 'neg' THEN RETURN -a[1];
    WHEN 'pos' THEN RETURN a[1];
    WHEN '%'   THEN RETURN a[1] * 0.01;
    WHEN '!'   THEN
      IF round(a[1]) NOT BETWEEN 0 AND 170 THEN
        RAISE EXCEPTION 'evalparser: factorial argument % outside 0 .. 170', a[1];
      END IF;
      r := 1;
      FOR i IN 2 .. round(a[1])::int LOOP r := r * i; END LOOP;
      RETURN r;
    WHEN 'div' THEN RETURN trunc(round(a[1]) / round(a[2]));
    WHEN 'mod' THEN RETURN mod(round(a[1])::bigint, round(a[2])::bigint);
    WHEN 'pi'  THEN RETURN pi();
    WHEN '='   THEN RETURN (a[1] =  a[2])::int;
    WHEN '<>'  THEN RETURN (a[1] <> a[2])::int;
    WHEN '<'   THEN RETURN (a[1] <  a[2])::int;
    WHEN '>'   THEN RETURN (a[1] >  a[2])::int;
    WHEN '<='  THEN RETURN (a[1] <= a[2])::int;
    WHEN '>='  THEN RETURN (a[1] >= a[2])::int;
    WHEN 'and' THEN                                 -- Kleene conjunction
      IF a[1] = 0 OR a[2] = 0 THEN RETURN 0; END IF;
      IF a[1] IS NULL OR a[2] IS NULL THEN RETURN NULL; END IF;
      RETURN 1;
    WHEN 'or'  THEN                                 -- Kleene disjunction
      IF a[1] <> 0 OR a[2] <> 0 THEN RETURN 1; END IF;
      IF a[1] IS NULL OR a[2] IS NULL THEN RETURN NULL; END IF;
      RETURN 0;
    WHEN 'xor' THEN RETURN ((a[1] <> 0) <> (a[2] <> 0))::int;
    WHEN 'not' THEN RETURN (a[1] = 0)::int;
    WHEN 'isnull' THEN RETURN (a[1] IS NULL)::int;
    WHEN 'coalesce' THEN
      FOR i IN 1 .. cardinality(a) LOOP
        IF a[i] IS NOT NULL THEN RETURN a[i]; END IF;
      END LOOP;
      RETURN NULL;
    WHEN 'abs', 'fabs' THEN RETURN abs(a[1]);
    WHEN 'sign' THEN RETURN sign(a[1]);
    WHEN 'sqr'  THEN RETURN a[1] * a[1];
    WHEN 'sqrt' THEN RETURN sqrt(a[1]);
    WHEN 'cbrt' THEN RETURN cbrt(a[1]);
    WHEN 'exp'  THEN RETURN exp(a[1]);
    WHEN 'ln'   THEN RETURN ln(a[1]);
    WHEN 'log'  THEN                                -- SQL convention
      IF cardinality(a) = 2 THEN RETURN ln(a[2]) / ln(a[1]); END IF;
      RETURN log(a[1]);
    WHEN 'log10' THEN RETURN log(a[1]);
    WHEN 'log2'  THEN RETURN ln(a[1]) / ln(2.0::float8);
    WHEN 'logn'  THEN RETURN ln(a[2]) / ln(a[1]);
    WHEN 'hypot' THEN                               -- scaled to avoid overflow
      m := greatest(abs(a[1]), abs(a[2]));
      IF m = 0 THEN RETURN 0; END IF;
      RETURN m * sqrt((a[1]/m)*(a[1]/m) + (a[2]/m)*(a[2]/m));
    WHEN 'round', 'trunc', 'truncate' THEN
      IF cardinality(a) = 2 THEN
        IF round(a[2]) NOT BETWEEN -308 AND 308 THEN
          RAISE EXCEPTION 'evalparser: number of digits % outside -308 .. 308', a[2];
        END IF;
        IF f = 'round' THEN RETURN round(a[1]::numeric, round(a[2])::int)::float8; END IF;
        RETURN trunc(a[1]::numeric, round(a[2])::int)::float8;
      END IF;
      IF f = 'round' THEN RETURN round(a[1]); END IF;
      RETURN trunc(a[1]);
    WHEN 'floor' THEN RETURN floor(a[1]);
    WHEN 'ceil', 'ceiling' THEN RETURN ceil(a[1]);
    WHEN 'sin' THEN RETURN sin(a[1]);
    WHEN 'cos' THEN RETURN cos(a[1]);
    WHEN 'tan' THEN RETURN tan(a[1]);
    WHEN 'asin', 'arcsin' THEN RETURN asin(a[1]);
    WHEN 'acos', 'arccos' THEN RETURN acos(a[1]);
    WHEN 'atan', 'arctan' THEN RETURN atan(a[1]);
    WHEN 'atan2', 'arctan2' THEN RETURN atan2(a[1], a[2]);
    WHEN 'sinh' THEN RETURN sinh(a[1]);
    WHEN 'cosh' THEN RETURN cosh(a[1]);
    WHEN 'tanh' THEN RETURN tanh(a[1]);
    WHEN 'asinh', 'arcsinh' THEN RETURN asinh(a[1]);
    WHEN 'acosh', 'arccosh' THEN RETURN acosh(a[1]);
    WHEN 'atanh', 'arctanh' THEN RETURN atanh(a[1]);
    WHEN 'degtorad', 'radians' THEN RETURN radians(a[1]);
    WHEN 'radtodeg', 'degrees' THEN RETURN degrees(a[1]);
    WHEN 'min', 'max', 'sum', 'avg', 'mean', 'count', 'stddev', 'stdev', 'variance', 'var' THEN
      RETURN ep_aggregate(f, a);
    WHEN 'if' THEN                                  -- only reached by ep_fold
      IF a[1] <> 0 THEN RETURN a[2]; END IF;
      RETURN a[3];
    ELSE RAISE EXCEPTION 'evalparser: unknown function "%"', f;
  END CASE;
END $$;

-- ---------------------------------------------------------------------
-- 5. Lexical analysis (single regular expression)
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION ep_tokenize(expr text) RETURNS ep_token[]
LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE AS $$
DECLARE
  m text[]; toks ep_token[] := '{}';
BEGIN
  IF length(expr) > 10000 THEN
    RAISE EXCEPTION 'evalparser: expression longer than 10000 characters (%)', length(expr);
  END IF;
  FOR m IN
    SELECT regexp_matches(lower(expr),
      '(\$[0-9a-f]+)'                                                  -- 1 hexadecimal
      '|([0-9]+\.?[0-9]*(?:e[+-]?[0-9]+)?|\.[0-9]+(?:e[+-]?[0-9]+)?)'  -- 2 decimal
      '|([a-z_][a-z0-9_]*)'                                            -- 3 identifier
      '|(\*\*|<=|>=|<>|!=|==|&&|\|\||[-+*/^%!<>=])'                    -- 4 operator
      '|([(),])'                                                       -- 5 punctuation
      '|(\S)', 'g')                                                    -- 6 invalid
  LOOP
    IF m[1] IS NOT NULL THEN
      IF length(m[1]) > 14 THEN
        RAISE EXCEPTION 'evalparser: hexadecimal constant % too long', m[1];
      END IF;
      toks := toks || ROW('n', m[1], ('x' || lpad(substr(m[1], 2), 16, '0'))::bit(64)::bigint::float8)::ep_token;
    ELSIF m[2] IS NOT NULL THEN
      toks := toks || ROW('n', m[2], m[2]::float8)::ep_token;
    ELSIF m[3] IS NOT NULL THEN
      IF m[3] IN ('div', 'mod', 'and', 'or', 'xor', 'not') THEN
        toks := toks || ROW('o', m[3], NULL)::ep_token;
      ELSE
        toks := toks || ROW('i', m[3], NULL)::ep_token;
      END IF;
    ELSIF m[4] IS NOT NULL THEN
      toks := toks || ROW('o', CASE m[4] WHEN '**' THEN '^' WHEN '!=' THEN '<>'
                                         WHEN '==' THEN '=' WHEN '&&' THEN 'and'
                                         WHEN '||' THEN 'or' ELSE m[4] END, NULL)::ep_token;
    ELSIF m[5] IS NOT NULL THEN
      toks := toks || ROW(m[5], m[5], NULL)::ep_token;
    ELSE
      RAISE EXCEPTION 'evalparser: invalid character "%" in "%"', m[6], expr;
    END IF;
  END LOOP;
  RETURN toks;
END $$;

-- ---------------------------------------------------------------------
-- 6. Syntax analysis: shunting-yard to postfix code, with syntax, arity
--    and nesting checks
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION ep_compile(expr text) RETURNS ep_instr[]
LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE COST 4000 AS $$
DECLARE
  toks ep_token[] := ep_tokenize(expr);
  t ep_token;
  outq ep_instr[] := '{}';
  ops  text[] := '{}';   -- operator stack: operator names, '(' or 'f:<name>'
  argc int[]  := '{}';   -- argument counters of open function calls
  expect_operand boolean := true;
  top text; p int; ar record; i int; nt int := coalesce(array_length(toks, 1), 0);
  depth int := 0;
BEGIN
  IF nt = 0 THEN RAISE EXCEPTION 'evalparser: empty expression'; END IF;
  FOR i IN 1 .. nt LOOP
    t := toks[i];
    IF t.k = 'o' AND t.s = 'mod' AND expect_operand AND i < nt AND toks[i+1].k = '(' THEN
      t.k := 'i';                                 -- MOD(x, y) written as a function
    END IF;
    IF t.k = 'n' THEN
      IF NOT expect_operand THEN RAISE EXCEPTION 'evalparser: missing operator before "%"', t.s; END IF;
      outq := outq || ROW('n', NULL, t.v, 0)::ep_instr;
      expect_operand := false;
    ELSIF t.k = 'i' THEN
      IF NOT expect_operand THEN RAISE EXCEPTION 'evalparser: missing operator before "%"', t.s; END IF;
      IF i < nt AND toks[i+1].k = '(' THEN                       -- function call
        IF (ep_arity(t.s)).amin IS NULL THEN
          RAISE EXCEPTION 'evalparser: unknown function "%"', t.s;
        END IF;
        ops := ops || ('f:' || t.s);
      ELSIF t.s IN ('pi', 'e') THEN               -- named constants that a variable
        outq := outq || ROW('v', t.s,               -- of the same name shadows
                 CASE t.s WHEN 'pi' THEN pi() ELSE exp(1.0::float8) END, 0)::ep_instr;
        expect_operand := false;
      ELSE
        IF (ep_arity(t.s)).amin IS NOT NULL THEN
          RAISE EXCEPTION 'evalparser: "(" expected after function "%"', t.s;
        END IF;
        outq := outq || ROW('v', t.s, NULL, 0)::ep_instr;
        expect_operand := false;
      END IF;
    ELSIF t.k = '(' THEN
      IF NOT expect_operand THEN RAISE EXCEPTION 'evalparser: missing operator before "("'; END IF;
      IF cardinality(ops) > 0 AND left(ops[cardinality(ops)], 2) = 'f:' AND i > 1
         AND (toks[i-1].k = 'i' OR toks[i-1].s = 'mod') THEN
        argc := argc || 1;
        IF toks[i+1].k = ')' THEN argc[cardinality(argc)] := 0; END IF;
      END IF;
      ops := ops || '('::text;
      depth := depth + 1;
      IF depth > 256 THEN RAISE EXCEPTION 'evalparser: brackets nested deeper than 256'; END IF;
    ELSIF t.k = ',' OR t.k = ')' THEN
      IF expect_operand AND NOT (t.k = ')' AND toks[i-1].k = '(' AND cardinality(ops) > 1
                                 AND left(ops[cardinality(ops)-1], 2) = 'f:') THEN
        RAISE EXCEPTION 'evalparser: missing operand before "%"', t.s;
      END IF;
      LOOP                                       -- pop until the matching '('
        IF cardinality(ops) = 0 THEN
          IF t.k = ',' THEN RAISE EXCEPTION 'evalparser: "," outside a function call'; END IF;
          RAISE EXCEPTION 'evalparser: unbalanced parentheses';
        END IF;
        top := ops[cardinality(ops)];
        EXIT WHEN top = '(';
        outq := outq || ROW('f', top, NULL, CASE WHEN top IN ('neg','pos','not') THEN 1 ELSE 2 END)::ep_instr;
        ops := ops[1:cardinality(ops)-1];
      END LOOP;
      IF t.k = ',' THEN
        IF cardinality(argc) = 0 OR cardinality(ops) < 2 OR left(ops[cardinality(ops)-1], 2) <> 'f:' THEN
          RAISE EXCEPTION 'evalparser: "," outside a function call';
        END IF;
        argc[cardinality(argc)] := argc[cardinality(argc)] + 1;
        expect_operand := true;
      ELSE
        ops := ops[1:cardinality(ops)-1];        -- discard '('
        depth := depth - 1;
        IF cardinality(ops) > 0 AND left(ops[cardinality(ops)], 2) = 'f:' THEN
          top := substr(ops[cardinality(ops)], 3);
          ar := ep_arity(top);
          IF argc[cardinality(argc)] NOT BETWEEN ar.amin AND ar.amax THEN
            RAISE EXCEPTION 'evalparser: function "%" expects % to % arguments, got %',
              top, ar.amin, ar.amax, argc[cardinality(argc)];
          END IF;
          IF argc[cardinality(argc)] = 1 AND outq[cardinality(outq)].k = 'v'
             AND outq[cardinality(outq)].v IS NULL
             AND top IN ('min','max','sum','avg','mean','count','stddev','stdev','variance','var') THEN
            -- aggregate of one variable: the variable may hold a JSON array of values
            outq[cardinality(outq)] := ROW('a', top || ':' || outq[cardinality(outq)].s, NULL, 0)::ep_instr;
          ELSE
            outq := outq || ROW('f', top, NULL, argc[cardinality(argc)])::ep_instr;
          END IF;
          ops := ops[1:cardinality(ops)-1];
          argc := argc[1:cardinality(argc)-1];
        END IF;
        expect_operand := false;
      END IF;
    ELSE                                          -- operator
      top := t.s;
      IF expect_operand THEN                      -- prefix position
        top := CASE top WHEN '-' THEN 'neg' WHEN '+' THEN 'pos' WHEN '!' THEN 'not'
                        WHEN 'not' THEN 'not' ELSE NULL END;
        IF top IS NULL THEN RAISE EXCEPTION 'evalparser: missing operand before "%"', t.s; END IF;
        ops := ops || top;                        -- prefix operators never pop
      ELSIF top IN ('%', '!') THEN                -- postfix operators: highest precedence,
        outq := outq || ROW('f', top, NULL, 1)::ep_instr;   -- applied to the last operand
      ELSIF top = 'not' THEN
        RAISE EXCEPTION 'evalparser: "not" cannot follow an operand';
      ELSE                                        -- binary infix operator
        p := ep_prec(top);
        WHILE cardinality(ops) > 0 AND ops[cardinality(ops)] <> '(' AND left(ops[cardinality(ops)],2) <> 'f:'
              AND (ep_prec(ops[cardinality(ops)]) > p
                   OR (ep_prec(ops[cardinality(ops)]) = p AND top <> '^')) LOOP
          outq := outq || ROW('f', ops[cardinality(ops)], NULL,
                  CASE WHEN ops[cardinality(ops)] IN ('neg','pos','not') THEN 1 ELSE 2 END)::ep_instr;
          ops := ops[1:cardinality(ops)-1];
        END LOOP;
        ops := ops || top;
        expect_operand := true;
      END IF;
    END IF;
  END LOOP;
  IF expect_operand THEN RAISE EXCEPTION 'evalparser: expression ends with an operator'; END IF;
  WHILE cardinality(ops) > 0 LOOP
    top := ops[cardinality(ops)];
    IF top = '(' OR left(top, 2) = 'f:' THEN RAISE EXCEPTION 'evalparser: unbalanced parentheses'; END IF;
    outq := outq || ROW('f', top, NULL, CASE WHEN top IN ('neg','pos','not') THEN 1 ELSE 2 END)::ep_instr;
    ops := ops[1:cardinality(ops)-1];
  END LOOP;
  RETURN ep_fold(outq);
END $$;

-- ---------------------------------------------------------------------
-- 7. Constant folding and lazy if.  Every sub-expression without
--    variables is evaluated once; a folding error is left to run time.
--    if(c, a, b) becomes  c  z(|a|+1)  a  g(|b|)  b, or only the selected
--    branch when c is constant.  rand() and random() are never folded.
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION ep_fold(code ep_instr[]) RETURNS ep_instr[]
LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE AS $$
DECLARE
  seg_start int[] := '{}';      -- start index (in res) of each stack segment
  isconst boolean[] := '{}';
  res ep_instr[] := '{}';
  c ep_instr; k int; j int; args float8[]; allc boolean; s int; v float8;
  s1 int; s2 int; s3 int; nb int; cond float8; folded boolean;
BEGIN
  FOREACH c IN ARRAY code LOOP
    IF c.k IN ('n', 'v', 'a') OR (c.n = 0 AND c.s IN ('rand', 'random')) THEN
      res := res || c;
      seg_start := seg_start || cardinality(res);
      isconst := isconst || (c.k = 'n');
      CONTINUE;
    END IF;
    k := c.n;
    s := CASE WHEN k = 0 THEN cardinality(res) + 1 ELSE seg_start[cardinality(seg_start) - k + 1] END;
    allc := true;
    FOR j IN cardinality(isconst) - k + 1 .. cardinality(isconst) LOOP
      allc := allc AND isconst[j];
    END LOOP;
    IF c.s = 'if' AND k = 3 THEN
      s1 := seg_start[cardinality(seg_start) - 2];
      s2 := seg_start[cardinality(seg_start) - 1];
      s3 := seg_start[cardinality(seg_start)];
      IF isconst[cardinality(isconst) - 2] THEN              -- constant condition
        cond := res[s1].v;
        IF cond <> 0 THEN
          res := res[1:s1-1] || res[s2:s3-1]; allc := isconst[cardinality(isconst) - 1];
        ELSE
          res := res[1:s1-1] || res[s3:cardinality(res)]; allc := isconst[cardinality(isconst)];
        END IF;
      ELSE                                                    -- jump code
        nb := cardinality(res) - s3 + 1;
        res := res[1:s2-1] || ROW('z', NULL, NULL, (s3 - s2) + 1)::ep_instr
               || res[s2:s3-1] || ROW('g', NULL, NULL, nb)::ep_instr
               || res[s3:cardinality(res)];
        allc := false;
      END IF;
    ELSE
      folded := false;
      IF allc THEN
        args := '{}';
        FOR j IN s .. cardinality(res) LOOP args := args || res[j].v; END LOOP;
        BEGIN
          v := ep_apply(c.s, args);
          res := res[1:s-1] || ROW('n', NULL, v, 0)::ep_instr;
          folded := true;
        EXCEPTION WHEN OTHERS THEN
          folded := false;                    -- e.g. ln(0): reported at run time
        END;
      END IF;
      IF NOT folded THEN
        res := res || c;
        allc := false;
      END IF;
    END IF;
    seg_start := seg_start[1:cardinality(seg_start)-k] || s;
    isconst := isconst[1:cardinality(isconst)-k] || allc;
  END LOOP;
  RETURN res;
END $$;

-- ---------------------------------------------------------------------
-- 8. Evaluation of postfix code on a value stack.  The body is created
--    twice: evalparser_run (VOLATILE, allows random) and
--    evalparser_run_immutable (IMMUTABLE, PARALLEL SAFE, rejects random),
--    the latter usable in indexes, generated columns and parallel plans.
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION ep_random_forbidden() RETURNS float8
LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE AS $$
BEGIN
  RAISE EXCEPTION 'evalparser: random() is not allowed in an immutable evaluation';
END $$;

DO $do$
DECLARE
  body text := $body$
DECLARE
  st float8[] := '{}'; sp int := 0; c ep_instr; j jsonb; a float8; b float8; skip int := 0; pos int;
BEGIN
  IF code IS NULL THEN RETURN NULL; END IF;
  FOREACH c IN ARRAY code LOOP
    IF skip > 0 THEN skip := skip - 1; CONTINUE; END IF;
    IF c.k = 'n' THEN
      sp := sp + 1; st[sp] := c.v;
    ELSIF c.k = 'v' THEN
@VLOOKUP@
      sp := sp + 1; st[sp] := a;
    ELSIF c.k = 'f' AND c.n = 2 THEN                    -- inline fast path
      a := st[sp-1]; b := st[sp]; sp := sp - 1;
      st[sp] := CASE c.s WHEN '+' THEN a + b WHEN '-' THEN a - b
                         WHEN '*' THEN a * b WHEN '/' THEN a / b
                         ELSE ep_apply(c.s, ARRAY[a, b]) END;
    ELSIF c.k = 'f' AND c.n = 1 THEN
      st[sp] := CASE c.s WHEN 'neg' THEN -st[sp] WHEN 'sin' THEN sin(st[sp])
                         WHEN 'cos' THEN cos(st[sp]) ELSE ep_apply(c.s, ARRAY[st[sp]]) END;
    ELSIF c.k = 'z' THEN                                -- conditional skip
      IF st[sp] IS NULL OR st[sp] = 0 THEN skip := c.n; END IF;
      sp := sp - 1;
    ELSIF c.k = 'g' THEN                                -- unconditional skip
      skip := c.n;
    ELSIF c.k = 'a' THEN                                -- aggregate over variable
@ALOOKUP@
    ELSIF c.n = 0 THEN                                  -- rand(), random(), pi()
      sp := sp + 1;
      st[sp] := CASE WHEN c.s IN ('rand', 'random') THEN @RANDOM@ ELSE ep_apply(c.s, '{}') END;
    ELSE
      sp := sp - c.n + 1;
      st[sp] := ep_apply(c.s, st[sp : sp + c.n - 1]);
    END IF;
  END LOOP;
  RETURN st[1];
END
$body$;
  -- variables bound by a JSONB object
  vj text := $v$
      j := vars -> c.s;
      IF j IS NULL AND c.v IS NOT NULL THEN
        j := to_jsonb(c.v);                            -- default of pi and e
      END IF;
      IF j IS NULL THEN
        RAISE EXCEPTION 'evalparser: unknown variable "%"', c.s;
      ELSIF jsonb_typeof(j) = 'null' THEN
        a := NULL;
      ELSIF jsonb_typeof(j) = 'boolean' THEN
        a := (j::text = 'true')::int;
      ELSE
        a := replace(j #>> '{}', ',', '.')::float8;    -- accepts '2,68' as text
        IF a IN ('Infinity', '-Infinity', 'NaN') THEN
          RAISE EXCEPTION 'evalparser: non-finite value for variable "%"', c.s;
        END IF;
      END IF;$v$;
  aj text := $a$
      j := vars -> split_part(c.s, ':', 2);
      IF j IS NULL THEN
        RAISE EXCEPTION 'evalparser: unknown variable "%"', split_part(c.s, ':', 2);
      END IF;
      IF jsonb_typeof(j) <> 'array' THEN j := jsonb_build_array(j); END IF;
      IF jsonb_array_length(j) > 1000000 THEN
        RAISE EXCEPTION 'evalparser: JSON array "%" longer than 1000000 elements', split_part(c.s, ':', 2);
      END IF;
      sp := sp + 1;
      st[sp] := ep_aggregate(split_part(c.s, ':', 1),
                  ARRAY(SELECT replace(e #>> '{}', ',', '.')::float8
                        FROM jsonb_array_elements(j) e));$a$;
  -- variables bound by two parallel arrays of names and values
  va text := $v$
      pos := array_position(names, c.s);
      IF pos IS NULL THEN
        IF c.v IS NULL THEN RAISE EXCEPTION 'evalparser: unknown variable "%"', c.s; END IF;
        a := c.v;                                      -- default of pi and e
      ELSE
        a := vals[pos];
        IF a IN ('Infinity', '-Infinity', 'NaN') THEN
          RAISE EXCEPTION 'evalparser: non-finite value for variable "%"', c.s;
        END IF;
      END IF;$v$;
  aa text := $a$
      pos := array_position(names, split_part(c.s, ':', 2));
      IF pos IS NULL THEN
        RAISE EXCEPTION 'evalparser: unknown variable "%"', split_part(c.s, ':', 2);
      END IF;
      sp := sp + 1;
      st[sp] := ep_aggregate(split_part(c.s, ':', 1), ARRAY[vals[pos]]);$a$;
  f record;
BEGIN
  FOR f IN SELECT * FROM (VALUES
      ('evalparser_run',           'vars jsonb DEFAULT ''{}''',   'VOLATILE PARALLEL RESTRICTED', 'random()',              'j'),
      ('evalparser_run_immutable', 'vars jsonb DEFAULT ''{}''',   'IMMUTABLE PARALLEL SAFE',      'ep_random_forbidden()', 'j'),
      ('evalparser_run',           'names text[], vals float8[]', 'VOLATILE PARALLEL RESTRICTED', 'random()',              'a'),
      ('evalparser_run_immutable', 'names text[], vals float8[]', 'IMMUTABLE PARALLEL SAFE',      'ep_random_forbidden()', 'a'))
      AS t(name, args, attrs, rnd, bind)
  LOOP
    EXECUTE format('CREATE OR REPLACE FUNCTION %I(code ep_instr[], %s) RETURNS float8 LANGUAGE plpgsql %s COST 500 AS %L',
                   f.name, f.args, f.attrs,
                   replace(replace(replace(body, '@RANDOM@', f.rnd),
                           '@VLOOKUP@', CASE f.bind WHEN 'j' THEN vj ELSE va END),
                           '@ALOOKUP@', CASE f.bind WHEN 'j' THEN aj ELSE aa END));
  END LOOP;
END
$do$;

-- ---------------------------------------------------------------------
-- 9. Public interface
-- ---------------------------------------------------------------------
-- Lower-case the keys of the variables object; keys that differ only in
-- case are rejected because they would bind the same variable.
CREATE OR REPLACE FUNCTION ep_lower_keys(vars jsonb) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE AS $$
DECLARE r jsonb; n int; nd int;
BEGIN
  IF vars IS NULL THEN RETURN '{}'::jsonb; END IF;
  IF vars::text = lower(vars::text) THEN RETURN vars; END IF;
  SELECT coalesce(jsonb_object_agg(lower(key), value), '{}'), count(*), count(DISTINCT lower(key))
    INTO r, n, nd FROM jsonb_each(vars);
  IF nd < n THEN
    RAISE EXCEPTION 'evalparser: variable names differ only in letter case in %', vars;
  END IF;
  RETURN r;
END $$;

CREATE OR REPLACE FUNCTION evalparser_compile(expr text) RETURNS ep_instr[]
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE COST 4000 AS $$ SELECT ep_compile(expr) $$;

CREATE OR REPLACE FUNCTION evalparser(expr text, vars jsonb DEFAULT '{}')
RETURNS float8 LANGUAGE sql VOLATILE PARALLEL RESTRICTED COST 5000 AS $$
  SELECT evalparser_run(ep_compile(expr), ep_lower_keys(vars))
$$;

CREATE OR REPLACE FUNCTION evalparser_immutable(expr text, vars jsonb DEFAULT '{}')
RETURNS float8 LANGUAGE sql IMMUTABLE PARALLEL SAFE COST 5000 AS $$
  SELECT evalparser_run_immutable(ep_compile(expr), ep_lower_keys(vars))
$$;

-- variables bound by parallel arrays: evalparser(expr, ARRAY['a','b'], ARRAY[a, b])
CREATE OR REPLACE FUNCTION evalparser(expr text, names text[], vals float8[])
RETURNS float8 LANGUAGE sql VOLATILE PARALLEL RESTRICTED COST 5000 AS $$
  SELECT evalparser_run(ep_compile(expr), lower(names::text)::text[], vals)
$$;

CREATE OR REPLACE FUNCTION evalparser_immutable(expr text, names text[], vals float8[])
RETURNS float8 LANGUAGE sql IMMUTABLE PARALLEL SAFE COST 5000 AS $$
  SELECT evalparser_run_immutable(ep_compile(expr), lower(names::text)::text[], vals)
$$;

CREATE OR REPLACE FUNCTION evalparser_try(expr text, vars jsonb DEFAULT '{}')
RETURNS float8 LANGUAGE plpgsql VOLATILE PARALLEL RESTRICTED COST 5000 AS $$
BEGIN
  RETURN evalparser(expr, vars);
EXCEPTION WHEN OTHERS THEN
  RETURN NULL;
END $$;

-- Names that must be bound in vars (pi and e are optional and omitted)
CREATE OR REPLACE FUNCTION evalparser_variables(expr text) RETURNS text[]
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE AS $$
  SELECT coalesce(array_agg(DISTINCT CASE c.k WHEN 'a' THEN split_part(c.s, ':', 2) ELSE c.s END
                            ORDER BY CASE c.k WHEN 'a' THEN split_part(c.s, ':', 2) ELSE c.s END),
                  '{}')
  FROM unnest(ep_compile(expr)) AS c
  WHERE c.k = 'a' OR (c.k = 'v' AND c.v IS NULL)
$$;

-- Human-readable postfix listing, e.g. 'field_a 2 field_b * + field_c sin -'
CREATE OR REPLACE FUNCTION evalparser_rpn(expr text) RETURNS text
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE AS $$
  SELECT string_agg(CASE c.k WHEN 'n' THEN (c.v)::text WHEN 'v' THEN c.s
                    WHEN 'a' THEN split_part(c.s, ':', 1) || '[' || split_part(c.s, ':', 2) || ']'
                    WHEN 'z' THEN 'jz+' || c.n WHEN 'g' THEN 'jmp+' || c.n
                    ELSE c.s || CASE WHEN c.n > 2 OR c.s ~ '^[a-z]' AND c.s NOT IN
                      ('neg','pos','not','div','mod','and','or','xor')
                      THEN '/' || c.n ELSE '' END END, ' ' ORDER BY o)
  FROM unnest(ep_compile(expr)) WITH ORDINALITY AS c(k, s, v, n, o)
$$;

-- Schema-qualify every internal reference.  PostgreSQL 17 and later run
-- maintenance operations (CREATE INDEX, REINDEX, ANALYZE, VACUUM, CLUSTER,
-- REFRESH MATERIALIZED VIEW) with search_path = pg_catalog, pg_temp, so a
-- function used in an index expression or a materialized view must not rely
-- on search_path.  Qualifying the names at install time keeps the functions
-- independent of search_path at no run-time cost.  Idempotent.
DO $qualify$
DECLARE
  s   text := quote_ident(current_schema());
  f   oid;
  def text;
  q   text;
BEGIN
  FOR f IN SELECT p.oid FROM pg_proc p
           WHERE p.pronamespace = current_schema()::regnamespace
             AND p.proname ~ '^(ep_|evalparser)'
  LOOP
    def := pg_get_functiondef(f);
    q := regexp_replace(def, '(?<![.\w"])(ep_[a-z_]+|evalparser(_[a-z_]+)?)(\s*\()', s || '.\1\3', 'g');
    q := regexp_replace(q, '(?<![.\w"])(ep_instr|ep_token)(?![\w"])', s || '.\1', 'g');
    IF q <> def THEN
      EXECUTE q;
    END IF;
  END LOOP;
END $qualify$;
