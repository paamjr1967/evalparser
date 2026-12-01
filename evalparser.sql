-- =====================================================================
--  evalparser 1.0  --  run-time mathematical expression evaluator for
--  PostgreSQL (PL/pgSQL), ported from the Delphi TExpressionParser
--  (units ParseClass.pas / ParseExpr.pas).
--
--  Pipeline:  ep_tokenize -> ep_compile (shunting-yard + checks)
--             -> ep_fold (constant folding) -> ep_eval (RPN stack machine)
--
--  Public API
--    evalparser(expr text, vars jsonb DEFAULT '{}')        -> float8
--    evalparser_try(expr text, vars jsonb DEFAULT '{}')    -> float8 (NULL on error)
--    evalparser_compile(expr text)                         -> ep_instr[]
--    evalparser_run(code ep_instr[], vars jsonb)           -> float8
--    evalparser_rpn(expr text)                             -> text   (readable RPN)
--  Note: rand()/random() make evaluation volatile; evalparser_run is
--  therefore VOLATILE, while the compiler ep_compile is IMMUTABLE and can
--  feed a STORED generated column.
--  License: MIT
-- =====================================================================

DROP TYPE IF EXISTS ep_token CASCADE;
DROP TYPE IF EXISTS ep_instr CASCADE;

-- Lexical token: k = 'n' number | 'i' identifier | 'o' operator | '(' | ')' | ','
CREATE TYPE ep_token AS (k text, s text, v float8);

-- Compiled instruction: k = 'n' push constant | 'v' push variable
--                          | 'f' call operator/function with n arguments
CREATE TYPE ep_instr AS (k "char", s text, v float8, n int);

-- ---------------------------------------------------------------------
-- 1. Function / operator catalogue (name -> minimum/maximum arity)
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION ep_arity(fname text, OUT amin int, OUT amax int)
LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE AS $$
BEGIN
  IF fname IN ('abs', 'fabs', 'sign', 'sqr', 'sqrt', 'cbrt', 'exp', 'ln', 'log10', 'log2', 'floor', 'ceil', 'ceiling', 'sin', 'cos', 'tan', 'asin', 'acos', 'atan', 'arcsin', 'arccos', 'arctan', 'sinh', 'cosh', 'tanh', 'asinh', 'acosh', 'atanh', 'arcsinh', 'arccosh', 'arctanh', 'degtorad', 'radians', 'radtodeg', 'degrees') THEN
    amin := 1; amax := 1;
  ELSIF fname IN ('log', 'round', 'trunc', 'truncate') THEN
    amin := 1; amax := 2;
  ELSIF fname IN ('logn', 'pow', 'power', 'intpower', 'hypot', 'atan2', 'arctan2', 'mod') THEN
    amin := 2; amax := 2;
  ELSIF fname IN ('pi', 'rand', 'random') THEN
    amin := 0; amax := 0;
  ELSIF fname IN ('min', 'max', 'sum', 'avg', 'mean', 'count', 'stddev', 'stdev', 'variance', 'var') THEN
    amin := 1; amax := 64;
  ELSIF fname IN ('if') THEN
    amin := 3; amax := 3;
  END IF;      -- unknown name: amin and amax stay NULL
END $$;

-- Binary/unary operator precedence (higher binds tighter) and associativity.
-- Same ordering as the Delphi FillExpressList (where lower numbers bind tighter).
CREATE OR REPLACE FUNCTION ep_prec(op text) RETURNS int
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT CASE op
    WHEN 'or'  THEN 1 WHEN 'and' THEN 1 WHEN 'xor' THEN 1
    WHEN 'not' THEN 2
    WHEN '='   THEN 3 WHEN '<>' THEN 3 WHEN '<' THEN 3 WHEN '>' THEN 3
    WHEN '<='  THEN 3 WHEN '>=' THEN 3
    WHEN '+'   THEN 4 WHEN '-'  THEN 4
    WHEN '*'   THEN 5 WHEN '/'  THEN 5 WHEN 'div' THEN 5 WHEN 'mod' THEN 5
    WHEN 'neg' THEN 6 WHEN 'pos' THEN 6 WHEN '%' THEN 6 WHEN '!' THEN 6
    WHEN '^'   THEN 7
  END
$$;

-- ---------------------------------------------------------------------
-- 2. Real-valued power with odd-denominator roots of negative bases
--    (port of _Power / EFracao: continued-fraction approximation)
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION ep_power(a float8, b float8) RETURNS float8
LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE AS $$
DECLARE
  x float8 := abs(b); h0 float8 := 0; h1 float8 := 1; k0 float8 := 1; k1 float8 := 0;
  t float8; ai float8; i int := 0; p bigint; q bigint;
BEGIN
  IF a >= 0 OR b = trunc(b) THEN
    RETURN power(a, b);
  END IF;
  -- convergents h/k of |b| (at most 40 terms, denominator <= 1e9)
  LOOP
    ai := floor(x);
    t := ai*h1 + h0; h0 := h1; h1 := t;
    t := ai*k1 + k0; k0 := k1; k1 := t;
    i := i + 1;
    EXIT WHEN abs(abs(b) - h1/k1) < 1e-12 * greatest(1, abs(b)) OR i >= 40 OR k1 > 1e9;
    x := 1.0 / (x - ai);
  END LOOP;
  IF abs(abs(b) - h1/k1) >= 1e-12 * greatest(1, abs(b)) THEN
    RAISE EXCEPTION 'evalparser: % ^ % is not a real number', a, b;
  END IF;
  p := h1::bigint; q := k1::bigint;
  IF q % 2 = 0 THEN
    RAISE EXCEPTION 'evalparser: even root of negative number (% ^ %)', a, b;
  END IF;
  IF p % 2 = 0 THEN
    RETURN power(abs(a), b);          -- even numerator: positive result
  ELSE
    RETURN -power(abs(a), b);         -- odd numerator: negative real root
  END IF;
END $$;

-- ---------------------------------------------------------------------
-- 2b. Aggregate functions over an argument list or a JSON array
--     (sample statistics, as the SQL aggregates STDDEV and VARIANCE)
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION ep_aggregate(f text, a float8[]) RETURNS float8
LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE AS $$
DECLARE n int := 0; s float8 := 0; s2 float8 := 0; mn float8; mx float8; x float8; m float8;
BEGIN
  FOREACH x IN ARRAY coalesce(a, '{}') LOOP
    CONTINUE WHEN x IS NULL;                     -- NULLs ignored, as in SQL aggregates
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
-- 3. Apply an operator or function to its argument vector
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION ep_apply(f text, a float8[]) RETURNS float8
LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE AS $$
DECLARE r float8; i int;
BEGIN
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
      r := 1;
      FOR i IN 2 .. round(a[1])::int LOOP r := r * i; END LOOP;
      RETURN r;
    WHEN 'div' THEN RETURN trunc(round(a[1]) / round(a[2]));
    WHEN 'pi' THEN RETURN pi();
    WHEN 'mod' THEN RETURN mod(round(a[1])::bigint, round(a[2])::bigint);
    WHEN '='   THEN RETURN (abs(a[1] - a[2]) < 1e-30)::int;
    WHEN '<>'  THEN RETURN (abs(a[1] - a[2]) > 1e-30)::int;
    WHEN '<'   THEN RETURN (a[1] <  a[2])::int;
    WHEN '>'   THEN RETURN (a[1] >  a[2])::int;
    WHEN '<='  THEN RETURN (a[1] <= a[2] + 1e-30)::int;
    WHEN '>='  THEN RETURN (a[1] + 1e-30 >= a[2])::int;
    WHEN 'and' THEN RETURN (round(a[1])::bigint & round(a[2])::bigint);
    WHEN 'or'  THEN RETURN (round(a[1])::bigint | round(a[2])::bigint);
    WHEN 'xor' THEN RETURN (round(a[1])::bigint # round(a[2])::bigint);
    WHEN 'not' THEN RETURN (round(a[1]) = 0)::int;
    WHEN 'abs', 'fabs' THEN RETURN abs(a[1]);
    WHEN 'sign' THEN RETURN sign(a[1]);
    WHEN 'sqr'  THEN RETURN a[1] * a[1];
    WHEN 'sqrt' THEN RETURN sqrt(a[1]);
    WHEN 'cbrt' THEN RETURN cbrt(a[1]);
    WHEN 'exp'  THEN RETURN exp(a[1]);
    WHEN 'ln' THEN RETURN ln(a[1]);
    WHEN 'log' THEN                                 -- SQL convention
      IF array_length(a, 1) = 2 THEN RETURN ln(a[2]) / ln(a[1]); END IF;
      RETURN log(a[1]);
    WHEN 'log10' THEN RETURN log(a[1]);
    WHEN 'log2'  THEN RETURN ln(a[1]) / ln(2.0::float8);
    WHEN 'logn'  THEN RETURN ln(a[2]) / ln(a[1]);
    WHEN 'hypot' THEN RETURN sqrt(a[1]*a[1] + a[2]*a[2]);
    WHEN 'round' THEN
      IF array_length(a, 1) = 2 THEN RETURN round(a[1]::numeric, round(a[2])::int)::float8; END IF;
      RETURN round(a[1]);
    WHEN 'trunc', 'truncate' THEN
      IF array_length(a, 1) = 2 THEN RETURN trunc(a[1]::numeric, round(a[2])::int)::float8; END IF;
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
    WHEN 'if'  THEN IF round(a[1]) <> 0 THEN RETURN a[2]; ELSE RETURN a[3]; END IF;
    ELSE RAISE EXCEPTION 'evalparser: unknown function "%"', f;
  END CASE;
END $$;

-- ---------------------------------------------------------------------
-- 4. Lexical analysis (port of ParseString/ReadWord)
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION ep_tokenize(expr text) RETURNS ep_token[]
LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE AS $$
DECLARE
  m text[]; toks ep_token[] := '{}';
BEGIN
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
-- 5. Syntax analysis: shunting-yard to postfix code (replaces MakeTree,
--    TExprCollection.Check and CheckArguments of the Delphi unit)
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION ep_compile(expr text) RETURNS ep_instr[]
LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE AS $$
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
      ELSIF t.s IN ('pi', 'e') THEN               -- named constants: a variable of the
        outq := outq || ROW('v', t.s,               -- same name supplied at run time
                 CASE t.s WHEN 'pi' THEN pi() ELSE exp(1.0::float8) END, 0)::ep_instr;
        expect_operand := false;                    -- shadows them (e.g. a column E)
      ELSE
        IF (ep_arity(t.s)).amin IS NOT NULL THEN
          RAISE EXCEPTION 'evalparser: "(" expected after function "%"', t.s;
        END IF;
        outq := outq || ROW('v', t.s, NULL, 0)::ep_instr;
        expect_operand := false;
      END IF;
    ELSIF t.k = '(' THEN
      IF NOT expect_operand THEN RAISE EXCEPTION 'evalparser: missing operator before "("'; END IF;
      IF cardinality(ops) > 0 AND left(ops[cardinality(ops)], 2) = 'f:' AND i > 1 AND (toks[i-1].k = 'i' OR toks[i-1].s = 'mod') THEN
        argc := argc || 1;
        IF toks[i+1].k = ')' THEN argc[cardinality(argc)] := 0; END IF;
      END IF;
      ops := ops || '('::text;
      depth := depth + 1;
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
        outq := outq || ROW('f', top, NULL, CASE WHEN top IN ('neg','pos','not','%','!') THEN 1 ELSE 2 END)::ep_instr;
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
      ELSIF top IN ('%', '!') THEN                -- postfix operators
        p := ep_prec(top);
        WHILE cardinality(ops) > 0 AND ops[cardinality(ops)] <> '(' AND left(ops[cardinality(ops)],2) <> 'f:'
              AND ep_prec(ops[cardinality(ops)]) > p LOOP
          outq := outq || ROW('f', ops[cardinality(ops)], NULL,
                  CASE WHEN ops[cardinality(ops)] IN ('neg','pos','not') THEN 1 ELSE 2 END)::ep_instr;
          ops := ops[1:cardinality(ops)-1];
        END LOOP;
        outq := outq || ROW('f', top, NULL, 1)::ep_instr;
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
-- 6. Constant folding (port of RemoveConstants): every sub-expression
--    without variables is evaluated once at compile time.
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION ep_fold(code ep_instr[]) RETURNS ep_instr[]
LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE AS $$
DECLARE
  seg_start int[] := '{}';      -- start index (in res) of each stack segment
  isconst boolean[] := '{}';
  res ep_instr[] := '{}';
  c ep_instr; k int; j int; args float8[]; allc boolean; s int;
BEGIN
  FOREACH c IN ARRAY code LOOP
    IF c.k IN ('n', 'v', 'a') THEN
      res := res || c;
      seg_start := seg_start || cardinality(res);
      isconst := isconst || (c.k = 'n');
    ELSIF c.n = 0 AND c.s IN ('rand', 'random') THEN   -- volatile: never folded
      res := res || c;
      seg_start := seg_start || cardinality(res);
      isconst := isconst || false;
    ELSE
      k := c.n;
      allc := true; args := '{}';
      FOR j IN cardinality(isconst) - k + 1 .. cardinality(isconst) LOOP
        allc := allc AND isconst[j];
      END LOOP;
      s := CASE WHEN k = 0 THEN cardinality(res) + 1 ELSE seg_start[cardinality(seg_start) - k + 1] END;
      IF allc THEN
        FOR j IN s .. cardinality(res) LOOP args := args || res[j].v; END LOOP;
        res := res[1:s-1] || ROW('n', NULL, ep_apply(c.s, args), 0)::ep_instr;
      ELSE
        res := res || c;
      END IF;
      seg_start := seg_start[1:cardinality(seg_start)-k] || s;
      isconst := isconst[1:cardinality(isconst)-k] || allc;
    END IF;
  END LOOP;
  RETURN res;
END $$;

-- ---------------------------------------------------------------------
-- 7. Evaluation of postfix code on a value stack (port of EvaluateList)
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION evalparser_run(code ep_instr[], vars jsonb DEFAULT '{}')
RETURNS float8 LANGUAGE plpgsql VOLATILE PARALLEL RESTRICTED AS $$
DECLARE
  st float8[] := '{}'; sp int := 0; c ep_instr; j jsonb; a float8; b float8;
BEGIN
  IF code IS NULL THEN RETURN NULL; END IF;
  FOREACH c IN ARRAY code LOOP
    IF c.k = 'n' THEN
      sp := sp + 1; st[sp] := c.v;
    ELSIF c.k = 'v' THEN
      j := vars -> c.s;
      IF j IS NULL AND c.v IS NOT NULL THEN
        j := to_jsonb(c.v);                            -- default of pi / e
      END IF;
      IF j IS NULL THEN
        RAISE EXCEPTION 'evalparser: unknown variable "%"', c.s;
      ELSIF jsonb_typeof(j) = 'null' THEN
        RETURN NULL;                                   -- SQL NULL propagation
      ELSIF jsonb_typeof(j) = 'boolean' THEN
        a := (j::text = 'true')::int;
      ELSE
        a := replace(j #>> '{}', ',', '.')::float8;    -- accepts '2,68' as text
      END IF;
      sp := sp + 1; st[sp] := a;
    ELSIF c.k = 'a' THEN                                -- aggregate over variable
      j := vars -> split_part(c.s, ':', 2);
      IF j IS NULL THEN
        RAISE EXCEPTION 'evalparser: unknown variable "%"', split_part(c.s, ':', 2);
      END IF;
      IF jsonb_typeof(j) <> 'array' THEN j := jsonb_build_array(j); END IF;
      sp := sp + 1;
      st[sp] := ep_aggregate(split_part(c.s, ':', 1),
                  ARRAY(SELECT replace(e #>> '{}', ',', '.')::float8
                        FROM jsonb_array_elements(j) e));
    ELSIF c.n = 0 THEN                                  -- rand(), random(), pi()
      sp := sp + 1;
      st[sp] := CASE WHEN c.s IN ('rand', 'random') THEN random() ELSE ep_apply(c.s, '{}') END;
    ELSIF c.n = 2 THEN                                  -- inline fast path
      a := st[sp-1]; b := st[sp]; sp := sp - 1;
      st[sp] := CASE c.s WHEN '+' THEN a + b WHEN '-' THEN a - b
                         WHEN '*' THEN a * b WHEN '/' THEN a / b
                         ELSE ep_apply(c.s, ARRAY[a, b]) END;
    ELSIF c.n = 1 THEN
      st[sp] := CASE c.s WHEN 'neg' THEN -st[sp] WHEN 'sin' THEN sin(st[sp])
                         WHEN 'cos' THEN cos(st[sp]) ELSE ep_apply(c.s, ARRAY[st[sp]]) END;
    ELSE
      sp := sp - c.n + 1;
      st[sp] := ep_apply(c.s, st[sp : sp + c.n - 1]);
    END IF;
  END LOOP;
  RETURN st[1];
END $$;

-- ---------------------------------------------------------------------
-- 8. Public interface
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION ep_lower_keys(vars jsonb) RETURNS jsonb
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT CASE WHEN vars IS NULL THEN '{}'::jsonb
              WHEN vars::text = lower(vars::text) THEN vars
              ELSE (SELECT coalesce(jsonb_object_agg(lower(key), value), '{}')
                    FROM jsonb_each(vars)) END
$$;

CREATE OR REPLACE FUNCTION evalparser_compile(expr text) RETURNS ep_instr[]
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE AS $$ SELECT ep_compile(expr) $$;

CREATE OR REPLACE FUNCTION evalparser(expr text, vars jsonb DEFAULT '{}')
RETURNS float8 LANGUAGE sql VOLATILE PARALLEL RESTRICTED AS $$
  SELECT evalparser_run(ep_compile(expr), ep_lower_keys(vars))
$$;

CREATE OR REPLACE FUNCTION evalparser_try(expr text, vars jsonb DEFAULT '{}')
RETURNS float8 LANGUAGE plpgsql VOLATILE PARALLEL RESTRICTED AS $$
BEGIN
  RETURN evalparser(expr, vars);
EXCEPTION WHEN OTHERS THEN
  RETURN NULL;
END $$;

-- Human-readable postfix listing, e.g. 'campoa 2 campob * + campoc sin -'
CREATE OR REPLACE FUNCTION evalparser_rpn(expr text) RETURNS text
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE AS $$
  SELECT string_agg(CASE c.k WHEN 'n' THEN (c.v)::text WHEN 'v' THEN c.s
                    WHEN 'a' THEN split_part(c.s, ':', 1) || '[' || split_part(c.s, ':', 2) || ']'
                    ELSE c.s || CASE WHEN c.n > 2 OR c.s ~ '^[a-z]' AND c.s NOT IN
                      ('neg','pos','not','div','mod','and','or','xor')
                      THEN '/' || c.n ELSE '' END END, ' ' ORDER BY o)
  FROM unnest(ep_compile(expr)) WITH ORDINALITY AS c(k, s, v, n, o)
$$;
