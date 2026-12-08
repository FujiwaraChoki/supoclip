FROM postgres:15-alpine
COPY init.sql /docker-entrypoint-initdb.d/10-supoclip.sql
