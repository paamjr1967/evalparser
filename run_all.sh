#!/bin/sh
# Install evalparser, run the examples against their expected output and the
# test suites.  Uses the libpq variables PGHOST, PGPORT, PGUSER, PGDATABASE.
set -e
cd "$(dirname "$0")"
psql -X -q -v ON_ERROR_STOP=1 -f evalparser.sql
psql -X -At -c "SELECT 'evalparser ' || evalparser_version();"
status=0
for f in examples/0*.sql; do
  name=$(basename "$f" .sql)
  psql -X -f "$f" > "/tmp/$name.out" 2>&1
  if diff -q "/tmp/$name.out" "examples/expected/$name.out" > /dev/null; then
    echo "example $name: output as expected"
  else
    echo "example $name: output differs from examples/expected/$name.out"; status=1
  fi
done
python3 tests/run_tests.py
exit $status
