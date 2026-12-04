-- The app role must NOT be a superuser: superusers ignore row-level security.
CREATE ROLE ledgerax LOGIN PASSWORD 'ledgerax' NOSUPERUSER CREATEDB;
CREATE DATABASE ledgerax OWNER ledgerax;
