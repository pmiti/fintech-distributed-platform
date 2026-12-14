-- Script de inicialización de ledger-db (entorno: base de datos).
--
-- RESPONSABILIDAD
-- Crear la base descartable de tests (ledger_test) la primera vez que arranca el
-- contenedor. La base "ledger" ya la crea la imagen vía POSTGRES_DB.
--
-- POO/SOLID: no aplica. Es SQL de infraestructura.
--
-- LIMITACIONES
-- - La imagen de Postgres solo ejecuta /docker-entrypoint-initdb.d con el volumen de
--   datos vacío. Si ledger-db ya existía, hay que crear la base a mano:
--     docker compose exec ledger-db createdb -U ledger ledger_test
-- - Este script solo crea la base; las tablas las crea Alembic al correr los tests de
--   integración (tests/integration/conftest.py) o con make migrate-test.
--
-- Entrevista: "los tests de integración insertan filas, así que corren en una base
-- aparte; el contenedor la crea solo y nadie apunta los tests a la base de desarrollo".

CREATE DATABASE ledger_test OWNER ledger;
