-- Serialize policy changes with tenant dispatch. Roles are provisioned by the operator.
BEGIN;
SET LOCAL search_path=jampa,pg_catalog;
CREATE FUNCTION policy_lock() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
 IF TG_OP='UPDATE' AND NEW.tenant<>OLD.tenant THEN RAISE EXCEPTION 'tenant cannot change'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(coalesce(NEW.tenant,OLD.tenant)::text,0));
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 IF TG_TABLE_NAME='tenants' AND TG_OP='UPDATE' THEN
    IF NEW.currency<>OLD.currency OR NEW.origin<>OLD.origin THEN
        RAISE EXCEPTION 'currency and origin locked for this tenant';
    END IF;
    NEW.revision:=OLD.revision+1;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER tenant_lock BEFORE UPDATE OR DELETE ON tenants FOR EACH ROW EXECUTE FUNCTION policy_lock();
CREATE TRIGGER permission_lock BEFORE INSERT OR UPDATE OR DELETE ON permissions FOR EACH ROW EXECUTE FUNCTION policy_lock();
CREATE TRIGGER route_lock BEFORE INSERT OR UPDATE OR DELETE ON routes FOR EACH ROW EXECUTE FUNCTION policy_lock();

-- Tenant-visible rate buckets. Each account is dedicated to a single tenant.
CREATE TABLE capacity (
 tenant name REFERENCES tenants, account text, per_second integer NOT NULL CHECK(per_second>0),
 destination_per_second integer NOT NULL CHECK(destination_per_second>0), PRIMARY KEY(tenant,account), UNIQUE(account)
);
ALTER TABLE capacity ENABLE ROW LEVEL SECURITY;
ALTER TABLE capacity FORCE ROW LEVEL SECURITY;
CREATE POLICY isolation ON capacity USING(tenant=session_user) WITH CHECK(tenant=session_user);
GRANT SELECT ON capacity TO jampa_runtime;
ALTER TABLE routes ADD CONSTRAINT dedicated_account FOREIGN KEY(tenant,account) REFERENCES capacity(tenant,account);
CREATE TRIGGER capacity_lock BEFORE INSERT OR UPDATE OR DELETE ON capacity FOR EACH ROW EXECUTE FUNCTION policy_lock();
CREATE INDEX recent_attempts ON attempts(tenant,started);
CREATE INDEX by_state ON messages(tenant,state);
CREATE INDEX audit_job ON history(tenant,job,seq);
CREATE INDEX unsettled ON attempts(tenant,outcome,started);
CREATE TABLE backoff (
 tenant name DEFAULT session_user, account text, resume_at timestamptz NOT NULL,
 PRIMARY KEY(tenant,account), FOREIGN KEY(tenant,account) REFERENCES capacity
);
ALTER TABLE backoff ENABLE ROW LEVEL SECURITY;
ALTER TABLE backoff FORCE ROW LEVEL SECURITY;
CREATE POLICY isolation ON backoff USING(tenant=session_user) WITH CHECK(tenant=session_user);
GRANT INSERT,SELECT,UPDATE(resume_at) ON backoff TO jampa_runtime;
COMMIT;
