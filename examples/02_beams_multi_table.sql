-- Example 2: variables taken from several tables of one query.
--
-- Simply supported beams with a point load P (N) at mid-span L (mm) and a
-- rectangular cross-section b x h (mm).  The material gives Young's
-- modulus E (MPa) and the yield strength fy (MPa).  The design equations
-- are stored as text in a third table and compiled once.
--   I     = b h^3 / 12                 second moment of area (mm^4)
--   delta = P L^3 / (48 E I)           mid-span deflection (mm)
--   sigma = (P L / 4) (h / 2) / I      maximum bending stress (MPa)
--   safe  = 1 when sigma <= fy and delta <= L / 250
DROP TABLE IF EXISTS beams, materials, formulas;
CREATE TABLE materials (material_id int PRIMARY KEY, material text, e float8, fy float8);
CREATE TABLE beams (beam_id int PRIMARY KEY, material_id int REFERENCES materials,
                    p float8, l float8, b float8, h float8);
CREATE TABLE formulas (formula_id int PRIMARY KEY, quantity text, expression text,
                       code ep_instr[] GENERATED ALWAYS AS (evalparser_compile(expression)) STORED);

INSERT INTO materials VALUES
  (1, 'Steel S275',        210000, 275),
  (2, 'Aluminium 6061-T6',  69000, 240),
  (3, 'Glulam GL24h',       11500,  24);
INSERT INTO beams VALUES
  (1, 1,  12000, 3000, 100, 200),
  (2, 2,   8000, 2500,  80, 160),
  (3, 3,   5000, 4000, 120, 240),
  (4, 1, 300000, 5000, 120, 240),
  (5, 2,   6000, 2000,  60, 150),
  (6, 3,   7000, 3500, 140, 280);
INSERT INTO formulas (formula_id, quantity, expression) VALUES
  (1, 'I (mm4)',     'b*h^3/12'),
  (2, 'delta (mm)',  'P*L^3/(48*E*b*h^3/12)'),
  (3, 'sigma (MPa)', '(P*L/4)*(h/2)/(b*h^3/12)'),
  (4, 'utilisation', '((P*L/4)*(h/2)/(b*h^3/12))/fy'),
  (5, 'safe (1/0)',  'if((P*L/4)*(h/2)/(b*h^3/12) <= fy and P*L^3/(48*E*b*h^3/12) <= L/250, 1, 0)');

-- the variables object of beam 1: the two rows merged into one JSON object
SELECT jsonb_pretty(to_jsonb(v) || to_jsonb(m)) AS variables_of_beam_1
FROM beams v JOIN materials m USING (material_id) WHERE beam_id = 1;

-- the compiled code of the deflection formula
SELECT formula_id, evalparser_rpn(expression) AS postfix_code, cardinality(code) AS instructions
FROM formulas ORDER BY formula_id;

-- every formula for every beam
SELECT v.beam_id, m.material, f.quantity,
       round(evalparser_run(f.code, to_jsonb(v) || to_jsonb(m))::numeric, 4) AS value
FROM beams v JOIN materials m USING (material_id) CROSS JOIN formulas f
ORDER BY v.beam_id, f.formula_id;

-- the same with selective binding of only the variables that the formulas need
SELECT v.beam_id,
       round(evalparser_run(f.code, ARRAY['p','l','b','h','e','fy'],
                            ARRAY[v.p, v.l, v.b, v.h, m.e, m.fy])::numeric, 4) AS utilisation
FROM beams v JOIN materials m USING (material_id) JOIN formulas f ON f.formula_id = 4
ORDER BY v.beam_id;
