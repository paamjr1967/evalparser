DROP TABLE IF EXISTS medicoes;
CREATE TABLE medicoes (id int, campoa float8, campob float8, campoc float8, expressao text);
INSERT INTO medicoes VALUES
 (1, 0.54,2.68,2.52,' CampoA + 2 * CampoB - sin( CampoC) '),
 (2, 1.26,2.22,1.2 ,' CampoA / 52 * CampoB - cos( CampoC) '),
 (3, 2.75,2.22,2.28,' ln(CampoA) + 2 * CampoB - sin( CampoC) '),
 (4, 1.28,2.77,2.13,' CampoA +  CampoB  +  CampoC '),
 (5, 1.79,0.99,0.83,'cos( CampoA ) + 2 * CampoB - sin( CampoC) '),
 (6, 0.62,1.95,2.9 ,' arctan (CampoA) '),
 (7, 2.9 ,1.75,0.63,'  sin( CampoC) '),
 (8, 2.2 ,1.53,1.94,' CampoA +  sin( CampoC) '),
 (9, 1.04,2.42,2.45,' CampoA - 20 * CampoB - sin( CampoC) '),
 (10,1.49,0.39,0.38,' CampoA + 2.8765 * CampoB - sin( CampoC) '),
 (11,1.83,2.35,1.99,' CampoA + (2 * CampoB - sin( CampoC))*4 - CampoA * 7 ');
SELECT id, expressao, round(evalparser(expressao, to_jsonb(m))::numeric, 6) AS valor,
       evalparser_rpn(expressao) AS rpn
FROM medicoes m ORDER BY id;
