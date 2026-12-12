-- Example 5: the IMMUTABLE variant in an index expression and in a stored
-- generated column.  Run after example 1.
DROP INDEX IF EXISTS measurements_value;
CREATE INDEX measurements_value ON measurements
  ((evalparser_immutable(expression, ARRAY['field_a', 'field_b', 'field_c'],
                                     ARRAY[field_a, field_b, field_c])));
ANALYZE measurements;
SET enable_seqscan = off;               -- the table is tiny; force the index to show its use
EXPLAIN (COSTS OFF)
SELECT id FROM measurements
WHERE evalparser_immutable(expression, ARRAY['field_a', 'field_b', 'field_c'],
                                       ARRAY[field_a, field_b, field_c]) > 4;
SELECT id FROM measurements
WHERE evalparser_immutable(expression, ARRAY['field_a', 'field_b', 'field_c'],
                                       ARRAY[field_a, field_b, field_c]) > 4 ORDER BY id;
RESET enable_seqscan;

-- a stored result that follows every change of the row
ALTER TABLE measurements DROP COLUMN IF EXISTS stored_value;
ALTER TABLE measurements ADD COLUMN stored_value float8 GENERATED ALWAYS AS
  (evalparser_immutable(expression, ARRAY['field_a', 'field_b', 'field_c'],
                                    ARRAY[field_a, field_b, field_c])) STORED;
UPDATE measurements SET field_b = field_b + 1 WHERE id = 4;
SELECT id, round(stored_value::numeric, 6) AS stored_value FROM measurements WHERE id IN (3, 4) ORDER BY id;

-- random() is refused by the immutable variant
SELECT evalparser_try('random()') IS NOT NULL AS volatile_ok;
DO $$ BEGIN PERFORM evalparser_immutable('random()');
EXCEPTION WHEN OTHERS THEN RAISE NOTICE 'refused as expected: %', SQLERRM; END $$;
