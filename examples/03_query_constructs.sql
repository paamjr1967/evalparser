-- Example 3: evalparser inside SQL query constructs, and NULL semantics.
-- Run after examples 1 and 2.

-- window function: running average of the evaluated values
SELECT id, round(v::numeric, 4) AS value,
       round(avg(v) OVER (ORDER BY id ROWS BETWEEN 2 PRECEDING AND CURRENT ROW)::numeric, 4) AS moving_avg_3,
       rank() OVER (ORDER BY v DESC) AS rank_by_value
FROM (SELECT id, evalparser(expression, to_jsonb(m)) AS v FROM measurements m) s ORDER BY id;

-- recursive common table expression: Newton iteration whose update rule is
-- stored as text, here x(k+1) = x(k) - (x(k)^2 - 2) / (2 x(k))
WITH RECURSIVE newton(k, x) AS (
  SELECT 0, 1.0::float8
  UNION ALL
  SELECT k + 1, evalparser('x - (x^2 - 2)/(2*x)', jsonb_build_object('x', x))
  FROM newton WHERE k < 5
)
SELECT k, x, abs(x - sqrt(2)) AS error FROM newton;

-- GROUP BY with HAVING on an aggregate of evaluated values
SELECT m.material, count(*) AS beams,
       round(max(evalparser_run(f.code, to_jsonb(v) || to_jsonb(m)))::numeric, 3) AS max_utilisation
FROM beams v JOIN materials m USING (material_id) JOIN formulas f ON f.formula_id = 4
GROUP BY m.material
HAVING max(evalparser_run(f.code, to_jsonb(v) || to_jsonb(m))) > 0.1
ORDER BY 1;

-- ROLLUP and CUBE
SELECT m.material, f.quantity, round(sum(evalparser_run(f.code, to_jsonb(v) || to_jsonb(m)))::numeric, 3) AS total
FROM beams v JOIN materials m USING (material_id) JOIN formulas f ON f.formula_id IN (2, 4)
GROUP BY ROLLUP (m.material, f.quantity) ORDER BY 1 NULLS LAST, 2 NULLS LAST;

SELECT m.material, f.quantity, count(*) AS n
FROM beams v JOIN materials m USING (material_id) JOIN formulas f ON f.formula_id IN (2, 4)
GROUP BY CUBE (m.material, f.quantity) ORDER BY 1 NULLS LAST, 2 NULLS LAST;

-- LATERAL join, FILTER clause and the value used in WHERE
SELECT v.beam_id, r.delta, r.limit_mm
FROM beams v JOIN materials m USING (material_id),
     LATERAL (SELECT round(evalparser('P*L^3/(48*E*b*h^3/12)', to_jsonb(v) || to_jsonb(m))::numeric, 3) AS delta,
                     v.l / 250 AS limit_mm) r
WHERE r.delta > 1 ORDER BY v.beam_id;

SELECT count(*) FILTER (WHERE evalparser_run(f.code, to_jsonb(v) || to_jsonb(m)) = 1) AS safe_beams,
       count(*) AS all_beams
FROM beams v JOIN materials m USING (material_id) JOIN formulas f ON f.formula_id = 5;

-- three-valued logic: x is unknown (SQL NULL)
SELECT e AS expression, evalparser(e, '{"x": null, "y": 2}') AS value
FROM (VALUES ('x > 0'), ('x > 0 and y > 5'), ('x > 0 or y > 1'), ('not (x > 0)'),
             ('if(x > 0, 1, 2)'), ('if(isnull(x), -1, x)'), ('coalesce(x, 0) + y'), ('max(x, y)')) t(e);
