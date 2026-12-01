DROP TABLE IF EXISTS vigas, materiais, formulas;
CREATE TABLE materiais (material_id int PRIMARY KEY, material text, e float8, fy float8);
CREATE TABLE vigas (viga_id int PRIMARY KEY, material_id int REFERENCES materiais, p float8, l float8, b float8, h float8);
CREATE TABLE formulas (formula_id int PRIMARY KEY, grandeza text, expressao text,
                       codigo ep_instr[] GENERATED ALWAYS AS (evalparser_compile(expressao)) STORED);
INSERT INTO materiais VALUES (1,'Steel S275',210000,275),(2,'Aluminium 6061-T6',69000,240),(3,'Glulam GL24h',11500,24);
INSERT INTO vigas VALUES (1,1,12000,3000,100,200),(2,2,8000,2500,80,160),(3,3,5000,4000,120,240),(4,1,300000,5000,120,240),
 (5,2,6000,2000,60,150),(6,3,7000,3500,140,280);
INSERT INTO formulas VALUES
 (1,'I (mm4)',       'b*h^3/12'),
 (2,'delta (mm)',    'P*L^3/(48*E*b*h^3/12)'),
 (3,'sigma (MPa)',   '(P*L/4)*(h/2)/(b*h^3/12)'),
 (4,'utilization',   '((P*L/4)*(h/2)/(b*h^3/12))/fy'),
 (5,'safe (1/0)',    'if((P*L/4)*(h/2)/(b*h^3/12) <= fy and P*L^3/(48*E*b*h^3/12) <= L/250, 1, 0)');
\echo === multi-table join ===
SELECT v.viga_id, m.material, f.grandeza,
       round(evalparser_run(f.codigo, to_jsonb(v) || to_jsonb(m))::numeric, 4) AS valor
FROM vigas v JOIN materiais m USING (material_id) CROSS JOIN formulas f
ORDER BY v.viga_id, f.formula_id;
\echo === aggregate of results with GROUP BY ===
SELECT f.grandeza, round(avg(evalparser_run(f.codigo, to_jsonb(v)||to_jsonb(m)))::numeric,4) AS media,
       round(max(evalparser_run(f.codigo, to_jsonb(v)||to_jsonb(m)))::numeric,4) AS maximo
FROM vigas v JOIN materiais m USING (material_id) CROSS JOIN formulas f
WHERE f.formula_id IN (2,3,4) GROUP BY f.formula_id, f.grandeza ORDER BY f.formula_id;
\echo === aggregate functions inside the expression (JSON arrays) ===
SELECT m.material,
       round(evalparser('avg(p) + 2*stddev(p)', jsonb_build_object('p', jsonb_agg(v.p)))::numeric,2) AS p_k,
       evalparser('count(l)', jsonb_build_object('l', jsonb_agg(v.l))) AS n
FROM vigas v JOIN materiais m USING (material_id) GROUP BY m.material ORDER BY 1;
\echo === UPDATE storing results ===
ALTER TABLE medicoes ADD COLUMN IF NOT EXISTS resultado float8;
UPDATE medicoes m SET resultado = evalparser(expressao, to_jsonb(m));
SELECT id, round(resultado::numeric,6) FROM medicoes ORDER BY id LIMIT 3;
