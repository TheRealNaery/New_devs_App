-- Row-level security: defence in depth behind the WHERE tenant_id filters in the code.
--
-- The app connects as app_user, which is neither a superuser nor the tables' owner, so the
-- policies apply to it (the postgres superuser bypasses RLS, which is why enabling RLS in
-- schema.sql alone did nothing). Each request sets app.tenant_id for its own transaction with
-- set_config('app.tenant_id', <tenant>, true); with no tenant set, no rows are visible.
--
-- Dev-only password, like the postgres one in docker-compose.yml; use a secret in production.
CREATE ROLE app_user LOGIN PASSWORD 'app_user' NOSUPERUSER NOBYPASSRLS;

GRANT CONNECT ON DATABASE propertyflow TO app_user;
GRANT USAGE ON SCHEMA public TO app_user;
-- The dashboard only reads.
GRANT SELECT ON properties, reservations TO app_user;

CREATE POLICY tenant_isolation ON properties
    FOR ALL TO app_user
    USING (tenant_id = current_setting('app.tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true));

CREATE POLICY tenant_isolation ON reservations
    FOR ALL TO app_user
    USING (tenant_id = current_setting('app.tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true));
