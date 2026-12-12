# Reproducible environment: PostgreSQL 16 with Python 3 for the test suites.
#   docker build -t evalparser .
#   docker run --rm evalparser
FROM postgres:16
RUN apt-get update && apt-get install -y --no-install-recommends python3 && rm -rf /var/lib/apt/lists/*
COPY . /evalparser
WORKDIR /evalparser
ENV POSTGRES_HOST_AUTH_METHOD=trust PGUSER=postgres PGDATABASE=postgres PGHOST=/var/run/postgresql
CMD ["sh", "-c", "docker-entrypoint.sh postgres & until pg_isready -q; do sleep 1; done; sleep 2; sh run_all.sh"]
