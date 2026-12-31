-- Fresh isolated PostgreSQL 17 database. Apply as the lab administrator.
BEGIN;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
CREATE ROLE jampa_runtime NOLOGIN NOSUPERUSER NOBYPASSRLS;
CREATE SCHEMA jampa;
REVOKE ALL ON SCHEMA jampa FROM PUBLIC;
GRANT USAGE ON SCHEMA jampa TO jampa_runtime;
SET LOCAL search_path=jampa,pg_catalog;

CREATE TABLE tenants (
 tenant name PRIMARY KEY, origin text NOT NULL CHECK(origin ~ '^[A-Z]{2}$'),
 enabled boolean NOT NULL DEFAULT false, revision bigint NOT NULL DEFAULT 1,
 currency text NOT NULL CHECK(currency IN ('USD','LRD')),
 cap numeric(22,8) NOT NULL CHECK(cap>=0),
 daily_parts int NOT NULL CHECK(daily_parts>0),
 tps int NOT NULL CHECK(tps>0)
);
CREATE TABLE permissions (
 tenant name REFERENCES tenants, destination text CHECK(destination ~ '^[+]([1-9][0-9]{6,14})$'),
 country text NOT NULL, network text NOT NULL, sender text, purpose text,
 template text, valid_until timestamptz NOT NULL, suppressed boolean NOT NULL DEFAULT false,
 wire text NOT NULL CHECK(wire ~ '^999[0-9]{5,11}$'),
 PRIMARY KEY(tenant,destination,sender,purpose,template)
);
CREATE TABLE routes (
 tenant name REFERENCES tenants, code text, version int CHECK(version>0),
 origin text NOT NULL, country text NOT NULL, network text NOT NULL,
 traffic text NOT NULL CHECK(traffic IN ('domestic','inbound','outbound')),
 sender text NOT NULL, purpose text NOT NULL, account text NOT NULL,
 adapter text NOT NULL CHECK(adapter IN ('sim','jasmin_lab')),
 contract text NOT NULL CHECK(length(trim(contract))>0), approved boolean NOT NULL DEFAULT false,
 healthy boolean NOT NULL DEFAULT false, valid_from timestamptz NOT NULL,
 valid_until timestamptz NOT NULL CHECK(valid_until>valid_from),
 currency text NOT NULL CHECK(currency IN ('USD','LRD')),
 buy numeric(18,8) NOT NULL CHECK(buy>=0), sell numeric(18,8) NOT NULL CHECK(sell>0),
 max_parts int NOT NULL CHECK(max_parts BETWEEN 1 AND 3),
 priority int NOT NULL CHECK(priority>=0),
 PRIMARY KEY(tenant,code,version)
);
CREATE UNIQUE INDEX active_version ON routes(tenant,code) WHERE approved;
CREATE TABLE messages (
 tenant name DEFAULT session_user REFERENCES tenants, id uuid,
 family text NOT NULL, request_key text NOT NULL, fingerprint bytea NOT NULL,
 destination text NOT NULL, sender text NOT NULL, purpose text NOT NULL, template text NOT NULL,
 payload bytea NOT NULL, encoding text NOT NULL, parts smallint NOT NULL CHECK(parts BETWEEN 1 AND 3),
 revision bigint NOT NULL, route text NOT NULL, version int NOT NULL, snapshot jsonb NOT NULL,
 currency text NOT NULL, ceiling numeric(22,8) NOT NULL CHECK(ceiling>0),
 created timestamptz NOT NULL DEFAULT clock_timestamp(), expires timestamptz NOT NULL,
 state text NOT NULL CHECK(state IN ('queued','leased','submitting','gateway_queued','accepted','delivered',
 'partial','failed','expired','cancelled','unknown','rejected','held')),
 PRIMARY KEY(tenant,id), UNIQUE(tenant,family,request_key),
 FOREIGN KEY(tenant,route,version) REFERENCES routes(tenant,code,version)
);
CREATE INDEX window_usage ON messages(tenant,created);
CREATE TABLE parts (
 tenant name DEFAULT session_user, job uuid, part int CHECK(part>0), units int NOT NULL,
 status text NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','delivered','failed')),
 PRIMARY KEY(tenant,job,part), FOREIGN KEY(tenant,job) REFERENCES messages
);
CREATE TABLE outbox (
 tenant name DEFAULT session_user, job uuid, due timestamptz NOT NULL DEFAULT clock_timestamp(),
 generation int NOT NULL DEFAULT 0, owner uuid, lease_until timestamptz,
 PRIMARY KEY(tenant,job), FOREIGN KEY(tenant,job) REFERENCES messages,
 CHECK((owner IS NULL)=(lease_until IS NULL))
);
CREATE INDEX next_job ON outbox(tenant,due,job);
CREATE TABLE attempts (
 tenant name DEFAULT session_user, job uuid, attempt uuid, ordinal int NOT NULL,
 generation int NOT NULL, account text NOT NULL, started timestamptz NOT NULL DEFAULT clock_timestamp(),
 outcome text NOT NULL DEFAULT 'submitting' CHECK(outcome IN ('submitting','unknown','gateway_queued','accepted','temporary','rejected')),
 gateway_id text, carrier_id text, PRIMARY KEY(tenant,attempt), UNIQUE(tenant,job,ordinal),
 UNIQUE(tenant,account,gateway_id), UNIQUE(tenant,account,carrier_id),
 FOREIGN KEY(tenant,job) REFERENCES messages
);
CREATE TABLE exposure (
 tenant name DEFAULT session_user, job uuid, amount numeric(22,8) NOT NULL CHECK(amount>0),
 status text NOT NULL CHECK(status IN ('reserved','committed','released')),
 PRIMARY KEY(tenant,job), FOREIGN KEY(tenant,job) REFERENCES messages
);
CREATE TABLE history (
 tenant name DEFAULT session_user, seq bigint GENERATED ALWAYS AS IDENTITY,
 job uuid, event text NOT NULL, details jsonb NOT NULL DEFAULT '{}', stamp timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant,seq), FOREIGN KEY(tenant,job) REFERENCES messages
);
CREATE TABLE review (
 tenant name DEFAULT session_user, job uuid, reason text, owner text NOT NULL DEFAULT 'operations',
 deadline timestamptz NOT NULL DEFAULT clock_timestamp()+interval '1 hour', closed timestamptz,
 PRIMARY KEY(tenant,job,reason), FOREIGN KEY(tenant,job) REFERENCES messages
);
CREATE TABLE receipts (
 tenant name DEFAULT session_user, account text, event_id text, carrier_id text NOT NULL,
 part int NOT NULL CHECK(part>0), result text NOT NULL CHECK(result IN ('delivered','failed')),
 arrived timestamptz DEFAULT clock_timestamp(), disposition text NOT NULL DEFAULT 'unmatched',
 PRIMARY KEY(tenant,account,event_id)
);
CREATE INDEX receipt_lookup ON receipts(tenant,account,carrier_id,arrived);
DO $$
DECLARE tbl text;
BEGIN
 FOREACH tbl IN ARRAY ARRAY['tenants','permissions','routes','messages','parts','outbox','attempts','exposure','history','review','receipts'] LOOP
  EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',tbl);
  EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',tbl);
  EXECUTE format('CREATE POLICY isolation ON %I USING (tenant=session_user) WITH CHECK (tenant=session_user)',tbl);
 END LOOP;
END $$;
GRANT SELECT ON ALL TABLES IN SCHEMA jampa TO jampa_runtime;
GRANT INSERT ON messages,parts,outbox,attempts,exposure,history,review,receipts TO jampa_runtime;
GRANT UPDATE(state) ON messages TO jampa_runtime;
GRANT UPDATE(status) ON parts,exposure TO jampa_runtime;
GRANT UPDATE(disposition) ON receipts TO jampa_runtime;
GRANT UPDATE(closed) ON review TO jampa_runtime;
GRANT UPDATE(outcome,gateway_id,carrier_id) ON attempts TO jampa_runtime;
GRANT UPDATE,DELETE ON outbox TO jampa_runtime;
COMMIT;
