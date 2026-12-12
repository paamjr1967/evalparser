-- Example 1: a table in which every row carries its own formula.
-- The variables of each formula are the fields of the same row.
DROP TABLE IF EXISTS measurements;
CREATE TABLE measurements (
  id         int PRIMARY KEY,
  field_a    float8,
  field_b    float8,
  field_c    float8,
  expression text,
  result     float8
);
INSERT INTO measurements (id, field_a, field_b, field_c, expression) VALUES
 ( 1, 0.54, 2.68, 2.52, ' field_a + 2 * field_b - sin( field_c) '),
 ( 2, 1.26, 2.22, 1.20, ' field_a / 52 * field_b - cos( field_c) '),
 ( 3, 2.75, 2.22, 2.28, ' ln(field_a) + 2 * field_b - sin( field_c) '),
 ( 4, 1.28, 2.77, 2.13, ' field_a +  field_b  +  field_c '),
 ( 5, 1.79, 0.99, 0.83, 'cos( field_a ) + 2 * field_b - sin( field_c) '),
 ( 6, 0.62, 1.95, 2.90, ' arctan (field_a) '),
 ( 7, 2.90, 1.75, 0.63, '  sin( field_c) '),
 ( 8, 2.20, 1.53, 1.94, ' field_a +  sin( field_c) '),
 ( 9, 1.04, 2.42, 2.45, ' field_a - 20 * field_b - sin( field_c) '),
 (10, 1.49, 0.39, 0.38, ' field_a + 2.8765 * field_b - sin( field_c) '),
 (11, 1.83, 2.35, 1.99, ' field_a + (2 * field_b - sin( field_c))*4 - field_a * 7 ');

-- evaluate every row: to_jsonb(m) turns the row into {"id": 1, "field_a": 0.54, ...}
SELECT id, round(evalparser(expression, to_jsonb(m))::numeric, 6) AS value,
       evalparser_rpn(expression) AS postfix_code
FROM measurements m ORDER BY id;

-- store the results
UPDATE measurements m SET result = evalparser(expression, to_jsonb(m));
SELECT id, round(result::numeric, 6) AS result FROM measurements ORDER BY id;
