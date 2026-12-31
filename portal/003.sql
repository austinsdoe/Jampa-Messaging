BEGIN;
CREATE SCHEMA desk;
REVOKE ALL ON SCHEMA desk FROM PUBLIC;
GRANT USAGE ON SCHEMA desk TO desk_svc;
SET LOCAL search_path=desk,pg_catalog;
CREATE TABLE members (
 login text primary key,tenant text not null, role text not null, password text, seed text,
 active boolean default true, version int default 1, last_step bigint default -1,
 failures int default 0, locked_until timestamptz, invite text, deadline timestamptz,
 recovery text, check ((tenant='platform')=(role in ('admin','support')))
);
CREATE TABLE sessions (token text primary key, login text references members,version int, touched timestamptz default now(),created timestamptz default now());
CREATE TABLE changes(id uuid primary key default gen_random_uuid(),tenant text,kind text,target text,requested text,reason text,reviewer text,decision text default 'pending',created timestamptz default now());
CREATE UNIQUE INDEX pending_permission ON changes(tenant,target) WHERE kind='permission' AND decision='pending';
CREATE TABLE events(id bigint generated always as identity,tenant text,actor text,action text,subject text,stamp timestamptz default now());
GRANT SELECT,INSERT,UPDATE ON members,changes TO desk_svc;
GRANT SELECT,INSERT,UPDATE,DELETE ON sessions TO desk_svc;
GRANT SELECT,INSERT ON events TO desk_svc;
GRANT USAGE ON SCHEMA jampa TO desk_svc;
GRANT SELECT(tenant,enabled),UPDATE(enabled) ON jampa.tenants TO desk_svc;
GRANT SELECT(tenant,code,version,healthy,approved,valid_until),UPDATE(healthy) ON jampa.routes TO desk_svc;
GRANT SELECT(tenant,destination,suppressed),INSERT,UPDATE(suppressed) ON jampa.permissions TO desk_svc;
CREATE POLICY control ON jampa.tenants TO desk_svc USING(true) WITH CHECK(true);
CREATE POLICY control ON jampa.routes TO desk_svc USING(true) WITH CHECK(true);
CREATE POLICY control ON jampa.permissions TO desk_svc USING(true) WITH CHECK(true);
SET LOCAL search_path=jampa,pg_catalog;
CREATE TABLE contacts(tenant name default session_user references tenants, phone text, label text,category text, evidence text,primary key(tenant,phone));
CREATE TABLE drafts(tenant name default session_user references tenants,id uuid default gen_random_uuid(),title text, body bytea,author text, reviewer text, status text, snapshot jsonb, created timestamptz default now(),due timestamptz,expires timestamptz, note text default '', primary key(tenant,id));
CREATE TABLE cases(tenant name default session_user references tenants,id uuid default gen_random_uuid(),kind text,subject text,notes text,opened_by text,owner text,priority text,due timestamptz,status text default 'open',response text,created timestamptz default now(),primary key(tenant,id));
CREATE TABLE imports(tenant name default session_user references tenants,id uuid default gen_random_uuid(),actor text, records jsonb,expires timestamptz default now()+interval '15 minutes',primary key(tenant,id));
CREATE TABLE snippets(tenant name default session_user references tenants,title text,body bytea,primary key(tenant,title));
DO $$
DECLARE t text;
BEGIN
 FOREACH t IN ARRAY ARRAY['contacts','drafts','cases','imports','snippets'] LOOP
 EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',t);
 EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',t);
 EXECUTE format('CREATE POLICY isolated ON %I USING(tenant=session_user) WITH CHECK(tenant=session_user)',t);
 EXECUTE format('GRANT SELECT,INSERT,UPDATE,DELETE ON %I TO jampa_runtime',t);
 END LOOP;
END $$;
GRANT SELECT(tenant,phone,evidence) ON contacts TO desk_svc;
CREATE POLICY check_evidence ON contacts FOR SELECT TO desk_svc USING(true);
COMMIT;
