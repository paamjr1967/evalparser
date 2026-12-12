# evalparser 1.1 — reference of functions, operators and semantics

All arguments and results are `float8` (IEEE 754 double precision). A value is
*true* when it is non-zero; comparisons and logical operators return `1` or `0`.
A NULL argument gives a NULL result unless the table says otherwise. Domain
errors are raised with the message of PostgreSQL or of evalparser.

## Functions (63 names)

| Name | Arity | Returns | Domain and errors | Notes |
|---|---|---|---|---|
| `abs(x)`, `fabs(x)` | 1 | \|x\| | all x | `fabs` is an alias |
| `sign(x)` | 1 | −1, 0 or 1 | all x | |
| `sqr(x)` | 1 | x·x | overflow raises | |
| `sqrt(x)` | 1 | √x | x ≥ 0 | |
| `cbrt(x)` | 1 | ∛x | all x | real cube root, negative for x < 0 |
| `exp(x)` | 1 | eˣ | overflow and underflow raise | |
| `ln(x)` | 1 | natural logarithm | x > 0 | |
| `log(x)` | 1 | base-10 logarithm | x > 0 | SQL convention |
| `log(b, x)` | 2 | logarithm of x in base b | b > 0, b ≠ 1, x > 0 | computed as ln x / ln b |
| `log10(x)` | 1 | base-10 logarithm | x > 0 | |
| `log2(x)` | 1 | base-2 logarithm | x > 0 | computed as ln x / ln 2 |
| `logn(b, x)` | 2 | logarithm of x in base b | as `log(b, x)` | |
| `pow(x, y)`, `power(x, y)` | 2 | xʸ | x < 0 only with y integer or y = p/q, q odd, q ≤ 10 000 | see "Powers of negative bases" |
| `intpower(x, n)` | 2 | xⁿ with n rounded to an integer | 0 to a negative power raises | |
| `hypot(x, y)` | 2 | √(x² + y²) | all x, y | scaled, no intermediate overflow |
| `round(x)` | 1 | nearest integer | all x | half to even: `round(2.5)` = 2 |
| `round(x, d)` | 2 | x rounded to d decimals | −308 ≤ d ≤ 308 | half away from zero, through `numeric` (15 significant digits) |
| `trunc(x)`, `truncate(x)` | 1 | integer part | all x | |
| `trunc(x, d)`, `truncate(x, d)` | 2 | x truncated to d decimals | −308 ≤ d ≤ 308 | through `numeric` |
| `floor(x)` | 1 | ⌊x⌋ | all x | |
| `ceil(x)`, `ceiling(x)` | 1 | ⌈x⌉ | all x | |
| `mod(x, y)` | 2 | remainder of round(x) / round(y) | round(y) ≠ 0 | sign of the dividend; also operator `mod` |
| `sin`, `cos`, `tan` | 1 | trigonometric functions | x in radians | |
| `asin(x)`, `arcsin(x)` | 1 | arc sine | −1 ≤ x ≤ 1 | radians |
| `acos(x)`, `arccos(x)` | 1 | arc cosine | −1 ≤ x ≤ 1 | radians |
| `atan(x)`, `arctan(x)` | 1 | arc tangent | all x | radians |
| `atan2(y, x)`, `arctan2(y, x)` | 2 | angle of (x, y) | all | radians, (−π, π] |
| `sinh`, `cosh`, `tanh` | 1 | hyperbolic functions | overflow raises | |
| `asinh(x)`, `arcsinh(x)` | 1 | inverse hyperbolic sine | all x | |
| `acosh(x)`, `arccosh(x)` | 1 | inverse hyperbolic cosine | x ≥ 1 | |
| `atanh(x)`, `arctanh(x)` | 1 | inverse hyperbolic tangent | −1 < x < 1 | |
| `radians(x)`, `degtorad(x)` | 1 | degrees to radians | all x | |
| `degrees(x)`, `radtodeg(x)` | 1 | radians to degrees | all x | |
| `pi()` | 0 | π | | always π |
| `rand()`, `random()` | 0 | uniform in [0, 1) | | never folded; refused by the immutable functions; reproducible with `setseed` |
| `if(c, a, b)` | 3 | a when c is true, else b | | only the selected branch is evaluated; NULL c selects b |
| `isnull(x)` | 1 | 1 when x is NULL, else 0 | | never NULL |
| `coalesce(x1, …, xn)` | 1–64 | first non-NULL argument | | NULL when all are NULL |
| `min(…)`, `max(…)` | 1–64 | smallest, largest argument | | NULL arguments ignored |
| `sum(…)` | 1–64 | sum | | NULL ignored; NULL when all are NULL |
| `avg(…)`, `mean(…)` | 1–64 | arithmetic mean | | NULL ignored |
| `count(…)` | 1–64 | number of non-NULL arguments | | 0 for an empty array |
| `stddev(…)`, `stdev(…)` | 1–64 | sample standard deviation | | NULL with fewer than two values |
| `variance(…)`, `var(…)` | 1–64 | sample variance | | NULL with fewer than two values |

An aggregate whose only argument is a variable bound to a JSON array is
computed over the array, which may hold up to 1 000 000 elements.

## Constants

`pi` and `e` are constants that a variable of the same name shadows (a column
`E` for Young's modulus is read as the column). `pi()` always denotes π.

## Operators (24 symbols), highest precedence first

| Precedence | Operators | Associativity |
|---|---|---|
| 8 | postfix `!` (factorial, 0 ≤ n ≤ 170), postfix `%` (× 0.01) | postfix |
| 7 | `^`, `**` | right |
| 6 | unary `-`, `+` | prefix |
| 5 | `*`, `/`, `div` (integer division of rounded operands), `mod` | left |
| 4 | `+`, `-` | left |
| 3 | `=`, `==`, `<>`, `!=`, `<`, `>`, `<=`, `>=` | left |
| 2 | `not`, prefix `!` | prefix |
| 1 | `and`, `or`, `xor`, `&&`, `\|\|` | left |

Examples: `-2^2` = −4, `2^-2` = 0.25, `2^3^2` = 512, `-3!` = −6, `2^3!` = 64,
`3!^2` = 36, `50%^2` = 0.25, `2*3%` = 0.06.

## Logic and NULL (Kleene three-valued logic, as in SQL)

| a | b | a and b | a or b | a xor b | not a |
|---|---|---|---|---|---|
| 1 | 1 | 1 | 1 | 0 | 0 |
| 1 | 0 | 0 | 1 | 1 | 0 |
| 1 | NULL | NULL | 1 | NULL | 0 |
| 0 | 0 | 0 | 0 | 0 | 1 |
| 0 | NULL | 0 | NULL | NULL | 1 |
| NULL | NULL | NULL | NULL | NULL | NULL |

Both operands of `and`, `or` and `xor` are evaluated. Use `if` to guard an
operand that could raise an error.

## Lexical rules

* numbers: `12`, `12.5`, `.5`, `5.`, `1e-3`, `2.5E+2`; hexadecimal `$FF` (at most 13 digits)
* names: `[a-z_][a-z0-9_]*`, case-insensitive; names of functions and the words
  `div mod and or xor not` cannot be variables
* white space (spaces, tabs, new lines) is ignored; any other character raises
  `invalid character`
* malformed numbers split into tokens and raise `missing operator`
  (`1.2.3`, `1e`, `1e5x`)

## Powers of negative bases

For x < 0 and a non-integer y, the exponent is accepted only when it equals a
fraction p/q, in lowest terms, with q ≤ 10 000, to within four units in the last
place. The fraction is found among the convergents of the continued fraction
of |y|. The result is |x|ʸ for even p and −|x|ʸ for odd p; an even q raises
`even root of a negative number`; any other exponent raises `no real value`.

## Resource limits

| Limit | Value |
|---|---|
| expression length | 10 000 characters |
| nesting depth of brackets | 256 |
| arguments of one call | 64 |
| factorial argument | 0 … 170 |
| digits of `round` / `trunc` | −308 … 308 |
| elements of a JSON array | 1 000 000 |
| denominator of a negative-base exponent | 10 000 |

Time per statement is bounded by the server setting `statement_timeout`.

## Variable binding

* `vars jsonb`: keys are names; values are numbers, numeric strings (a decimal
  comma is accepted), booleans or `null`; `NaN` and infinities are refused.
  `evalparser()` lower-cases the keys and refuses two keys that differ only in
  case; `evalparser_run()` expects lower-case keys, as `to_jsonb(row)` produces
  for unquoted column names. `to_jsonb(a) || to_jsonb(b)` keeps the value of `b`
  when both rows have a column of the same name: rename with
  `jsonb_build_object` when that matters.
* `names text[], vals float8[]`: parallel arrays; faster than JSONB and usable in
  index expressions with the immutable functions.
* `evalparser_variables(expr)` lists the names that must be bound.
