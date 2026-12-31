BEGIN;
SET LOCAL search_path=jampa,pg_catalog;
CREATE TABLE api_keys(tenant name default session_user references tenants,id uuid default gen_random_uuid(),family uuid not null,label text not null,hash text not null unique,hint text,scopes text[],network cidr,active boolean default true,created timestamptz default now(),primary key(tenant,id));
CREATE UNIQUE INDEX live_family ON api_keys(tenant,family) WHERE active;
CREATE TABLE api_log(tenant name default session_user,seq bigint generated always as identity,actor text,action text,resource text,stamp timestamptz default clock_timestamp(),primary key(tenant,seq));
CREATE INDEX api_rates ON api_log(tenant,stamp);
CREATE TABLE api_retry(tenant name default session_user,family uuid,op text,token text,hash text,status int,result jsonb,created timestamptz default now(),primary key(tenant,family,op,token));
CREATE TABLE api_quotes(tenant name default session_user,id uuid default gen_random_uuid(),family uuid,payload bytea,pricing jsonb,expires timestamptz default now()+interval '5 minutes',used boolean default false,primary key(tenant,id));
CREATE TABLE api_jobs(tenant name default session_user,job uuid,family uuid,correlation text,seq bigint generated always as identity,primary key(tenant,job),foreign key(tenant,job) references messages);
CREATE TABLE challenges(tenant name default session_user,id uuid,family uuid,destination text,purpose text,device text,network text,country text,session_hash text,verifier text,job uuid,usd numeric,created timestamptz default clock_timestamp(),expires timestamptz default clock_timestamp()+interval '5 minutes',attempts int default 0,consumed boolean default false,primary key(tenant,id),foreign key(tenant,job) references messages);
CREATE TABLE subscriptions(tenant name default session_user,id uuid default gen_random_uuid(),family uuid,url text,kid uuid default gen_random_uuid(),secret bytea,active boolean default true,removed boolean default false,failures int default 0,primary key(tenant,id));
CREATE TABLE deliveries(tenant name default session_user,id uuid default gen_random_uuid(),subscription uuid,seq bigint generated always as identity,job uuid,status text,correlation text,created timestamptz default clock_timestamp(),due timestamptz default clock_timestamp(),state text default 'pending',tries int default 0,history jsonb default '[]',primary key(tenant,id),foreign key(tenant,subscription) references subscriptions);
CREATE INDEX delivery_due ON deliveries(tenant,state,due);
CREATE TABLE inbound(tenant name default session_user,id uuid,subscription uuid,body jsonb,received timestamptz default clock_timestamp(),primary key(tenant,id));
DO $$
DECLARE n text;
BEGIN
 FOREACH n IN ARRAY ARRAY['api_keys','api_log','api_retry','api_quotes','api_jobs','challenges','subscriptions','deliveries','inbound'] LOOP
 EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',n);
 EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',n);
 EXECUTE format('CREATE POLICY isolated ON %I USING(tenant=session_user) WITH CHECK(tenant=session_user)',n);
 EXECUTE format('GRANT SELECT,INSERT ON %I TO jampa_runtime',n);
 END LOOP;
END $$;
GRANT UPDATE(active) ON api_keys TO jampa_runtime;
GRANT UPDATE(used) ON api_quotes TO jampa_runtime;
GRANT UPDATE(attempts,consumed) ON challenges TO jampa_runtime;
GRANT UPDATE ON subscriptions,deliveries TO jampa_runtime;
-- An explicit OTP grant for the fictional lab fixtures only.
INSERT INTO permissions(tenant,destination,country,network,sender,purpose,template,valid_until,suppressed,wire)
 SELECT tenant,destination,country,network,sender,purpose,'verification',valid_until,suppressed,wire
 FROM permissions WHERE template='notice' AND sender='JAMPA' AND network='fixture'
 AND destination IN ('+231000000001','+231000000002','+231000000003','+12025550123');
COMMIT;
