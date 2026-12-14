-- Script de inicialización de payments-db (entorno: base de datos).
--
-- RESPONSABILIDAD
-- Crear la base descartable de tests (payments_test) la primera vez que arranca el
-- contenedor. La base "payments" ya la crea la imagen vía POSTGRES_DB.
--
-- POO/SOLID: no aplica. Es SQL de infraestructura.
--
-- LIMITACIONES
-- - La imagen de Postgres solo ejecuta /docker-entrypoint-initdb.d con el volumen de
--   datos vacío. Si payments-db ya existía, hay que crear la base a mano:
--     docker compose exec payments-db createdb -U payments payments_test
-- - Este script solo crea la base; las tablas las crea Alembic al correr los tests de
--   integración (tests/integration/conftest.py) o con make migrate-test.
--
-- Entrevista: "los tests de integración insertan filas, así que corren en una base
-- aparte; el contenedor la crea solo y nadie apunta los tests a la base de desarrollo".

CREATE DATABASE payments_test OWNER payments;
