BEGIN;
SET LOCAL search_path=jampa,pg_catalog;
CREATE TABLE protection (
 tenant name PRIMARY KEY REFERENCES tenants, revision int NOT NULL DEFAULT 1,
 frozen boolean NOT NULL DEFAULT false, countries text[] NOT NULL DEFAULT '{LR,US}',
 blocked text[] NOT NULL DEFAULT '{}', daily numeric(12,2) NOT NULL DEFAULT 100 CHECK(daily>0),
 per_number int NOT NULL DEFAULT 25 CHECK(per_number BETWEEN 1 AND 100),
 per_prefix int NOT NULL DEFAULT 1500 CHECK(per_prefix BETWEEN 1 AND 10000),
 otp int NOT NULL DEFAULT 8 CHECK(otp BETWEEN 1 AND 60));
INSERT INTO protection(tenant) SELECT tenant FROM tenants;
CREATE TABLE safety_cases (
 tenant name DEFAULT session_user REFERENCES tenants, id uuid DEFAULT gen_random_uuid(),
 rule text NOT NULL, severity int NOT NULL CHECK(severity BETWEEN 1 AND 100),
 hits int NOT NULL DEFAULT 1, opened timestamptz DEFAULT clock_timestamp(), touched timestamptz DEFAULT clock_timestamp(),
 status text NOT NULL DEFAULT 'open' CHECK(status IN ('open','investigating','contained','resolved')),
 assignee text, PRIMARY KEY(tenant,id));
CREATE UNIQUE INDEX active_issue ON safety_cases(tenant,rule) WHERE status!='resolved';
CREATE TABLE safety_log (
 tenant name DEFAULT session_user REFERENCES tenants, seq bigint GENERATED ALWAYS AS IDENTITY,
 stamp timestamptz DEFAULT clock_timestamp(), actor text NOT NULL, kind text NOT NULL,
 subject text NOT NULL, note text NOT NULL DEFAULT '', PRIMARY KEY(tenant,seq));
CREATE INDEX recent_safety ON safety_log(tenant,stamp);
CREATE TABLE safety_changes (
 tenant name DEFAULT session_user REFERENCES tenants,id uuid DEFAULT gen_random_uuid(),author text NOT NULL, author_version int NOT NULL,
 revision int NOT NULL, payload jsonb NOT NULL, reason text NOT NULL, created timestamptz DEFAULT clock_timestamp(),
 decision text DEFAULT 'pending', reviewer text, PRIMARY KEY(tenant,id));
CREATE INDEX risk_period ON messages(tenant,created);
DO $$
DECLARE n text;
BEGIN
 FOREACH n IN ARRAY ARRAY['protection','safety_cases','safety_log','safety_changes'] LOOP
 EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',n);
 EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',n);
 EXECUTE format('CREATE POLICY isolated ON %I USING(tenant=session_user) WITH CHECK(tenant=session_user)',n);
 EXECUTE format('GRANT SELECT ON %I TO jampa_runtime',n);
 END LOOP;
END $$;
GRANT UPDATE ON protection TO jampa_runtime;
GRANT INSERT,UPDATE ON safety_cases,safety_changes TO jampa_runtime;
GRANT INSERT ON safety_log TO jampa_runtime;
ALTER TABLE desk.sessions ADD COLUMN binding text;
DELETE FROM desk.sessions;
ALTER TABLE desk.sessions ALTER COLUMN binding SET NOT NULL;
CREATE TABLE desk.signals(tenant text,login text,source text,kind text,stamp timestamptz DEFAULT clock_timestamp());
CREATE INDEX recent_source ON desk.signals(source,stamp);
GRANT SELECT,INSERT ON desk.signals TO desk_svc;
COMMIT;
