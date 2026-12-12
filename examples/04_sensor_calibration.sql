-- Example 4: per-sensor calibration formulas (a small version of the
-- benchmark scenario: 12 sensors with 100 readings each).
DROP TABLE IF EXISTS sensor_readings, sensor_catalogue;
CREATE TABLE sensor_catalogue (
  sensor_id    int PRIMARY KEY,
  kind         text,
  offset_value float8,
  formula      text,
  code         ep_instr[] GENERATED ALWAYS AS (evalparser_compile(formula)) STORED
);
INSERT INTO sensor_catalogue (sensor_id, kind, offset_value, formula) VALUES
 ( 1, 'linear',        0.010, '0.25 + 1.512*raw + offset_value'),
 ( 2, 'linear',       -0.020, '0.10 + 1.498*raw + offset_value'),
 ( 3, 'quadratic',     0.000, '0.05 + 1.10*raw + 0.021*raw^2 + offset_value'),
 ( 4, 'quadratic',     0.030, '0.02 + 0.95*raw + 0.034*raw^2 + offset_value'),
 ( 5, 'cubic + temp',  0.000, '(0.1 + 1.2*raw + 0.01*raw^2 + 0.001*raw^3)*(1 + 0.002*(temp - 20)) + offset_value'),
 ( 6, 'cubic + temp',  0.015, '(0.2 + 1.1*raw + 0.02*raw^2 + 0.002*raw^3)*(1 + 0.003*(temp - 20)) + offset_value'),
 ( 7, 'exponential',   0.000, '0.5*exp(0.21*raw) + 0.3 + offset_value'),
 ( 8, 'exponential',  -0.010, '0.4*exp(0.25*raw) + 0.1 + offset_value'),
 ( 9, 'thermistor',    0.000, '1/(0.001129148 + 0.000234125*ln(1000*raw) + 0.0000000876741*ln(1000*raw)^3) - 273.15 + offset_value'),
 (10, 'thermistor',    0.200, '1/(0.001129148 + 0.000234125*ln(1000*raw) + 0.0000000876741*ln(1000*raw)^3) - 273.15 + offset_value'),
 (11, 'piecewise',     0.000, 'if(raw < 3, 1.5*raw, 1.5*3 + 0.8*(raw - 3)) + offset_value'),
 (12, 'piecewise',     0.050, 'if(raw < 4, 1.2*raw, 1.2*4 + 0.6*(raw - 4)) + offset_value');
CREATE TABLE sensor_readings AS
SELECT s AS sensor_id, t, 0.5 + 9.5 * ((s * 7919 + t * 104729) % 1000) / 1000.0 AS raw,
       10 + 20 * ((s * 31 + t * 17) % 100) / 100.0 AS temp
FROM generate_series(1, 12) s, generate_series(1, 100) t;

SELECT c.sensor_id, c.kind, count(*) AS readings,
       round(avg(v)::numeric, 4) AS mean_value, round(stddev(v)::numeric, 4) AS sd_value,
       round(min(v)::numeric, 4) AS min_value, round(max(v)::numeric, 4) AS max_value
FROM (SELECT r.sensor_id,
             evalparser_run(c.code, jsonb_build_object('raw', r.raw, 'temp', r.temp,
                                                       'offset_value', c.offset_value)) AS v
      FROM sensor_readings r JOIN sensor_catalogue c USING (sensor_id)) e
JOIN sensor_catalogue c USING (sensor_id)
GROUP BY c.sensor_id, c.kind ORDER BY c.sensor_id;
