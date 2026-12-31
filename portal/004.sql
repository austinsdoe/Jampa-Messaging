BEGIN;
SET LOCAL search_path=jampa,pg_catalog;
-- One row is one indivisible debit and equal credit in a single currency.
CREATE TABLE journal(
 tenant name DEFAULT session_user REFERENCES tenants, seq bigint GENERATED ALWAYS AS IDENTITY,
 ref text NOT NULL, currency text NOT NULL CHECK(currency IN ('USD','LRD')),
 debit text NOT NULL, credit text NOT NULL, amount numeric(26,8) NOT NULL CHECK(amount>0 AND amount<'Infinity'),
 actor text NOT NULL, posted timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant,ref), UNIQUE(tenant,seq), CHECK(debit<>credit)
);
CREATE TABLE finance_events(
 tenant name DEFAULT session_user REFERENCES tenants, seq bigint GENERATED ALWAYS AS IDENTITY,
 kind text NOT NULL, ref text NOT NULL, actor text NOT NULL, data jsonb NOT NULL,
 posted timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant,kind,ref), UNIQUE(tenant,seq)
);
-- Posting time is controlled by PostgreSQL. Historic balances cannot be
-- silently changed by backdating application writes.
CREATE FUNCTION stamp_post() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
 NEW.posted=clock_timestamp();
 RETURN NEW;
END $$;
CREATE TRIGGER stamp_journal BEFORE INSERT ON journal FOR EACH ROW EXECUTE FUNCTION stamp_post();
CREATE TRIGGER stamp_events BEFORE INSERT ON finance_events FOR EACH ROW EXECUTE FUNCTION stamp_post();
CREATE INDEX finance_feed ON finance_events(tenant,kind,seq);
CREATE UNIQUE INDEX unique_provider ON finance_events((data->>'source'),(data->>'merchant'),(data->>'transaction')) WHERE kind='confirmed';
CREATE TABLE billing_queue(tenant name DEFAULT session_user, job uuid,PRIMARY KEY(tenant,job), FOREIGN KEY(tenant,job) REFERENCES messages);
DO $$
DECLARE t text;
BEGIN
 FOREACH t IN ARRAY ARRAY['journal','finance_events','billing_queue'] LOOP
 EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',t);
 EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',t);
 EXECUTE format('CREATE POLICY isolated ON %I USING(tenant=session_user) WITH CHECK(tenant=session_user)',t);
 EXECUTE format('GRANT SELECT,INSERT ON %I TO jampa_runtime',t);
 END LOOP;
END $$;
GRANT DELETE ON billing_queue TO jampa_runtime;
CREATE FUNCTION bill_change() RETURNS trigger LANGUAGE plpgsql SET search_path=jampa,pg_catalog AS $$
BEGIN
 INSERT INTO billing_queue(tenant,job) VALUES(NEW.tenant,NEW.job) ON CONFLICT DO NOTHING;
 RETURN NEW;
END $$;
CREATE TRIGGER amount_changed AFTER INSERT OR UPDATE ON exposure FOR EACH ROW EXECUTE FUNCTION bill_change();
CREATE TRIGGER delivery_changed AFTER UPDATE ON parts FOR EACH ROW EXECUTE FUNCTION bill_change();
CREATE TRIGGER handoff_changed AFTER INSERT OR UPDATE ON attempts FOR EACH ROW EXECUTE FUNCTION bill_change();
INSERT INTO finance_events(tenant,kind,ref,actor,data)
 SELECT tenant,'terms','initial','fixture',jsonb_build_object('currency','USD','limit','0','rate','190','fx_source','synthetic','expires',now()+interval '30 days','tax','0','fee','0','commission','0.05','partner','Demo reseller','quota','20000','cap','100','floor','0.20','buyer','accepted','supplier','accepted','markup','0','mode','prepaid','agreement','Lab contract')
 FROM tenants;
INSERT INTO journal(tenant,ref,currency,debit,credit,amount,actor)
 SELECT tenant,'demo-opening','USD','fixture','wallet',10,'fixture' FROM tenants;
-- Only return an authorization decision. Serialize concurrent child workspaces
-- and apply the lowest active limit across contracts for the same reseller.
CREATE FUNCTION partner_room(partner text,amount numeric,cap numeric) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,jampa AS $$
DECLARE ceiling numeric; used numeric;
BEGIN
 PERFORM pg_advisory_xact_lock(hashtextextended('reseller:'||partner,1));
 SELECT min((data->>'cap')::numeric) INTO ceiling FROM
 (SELECT DISTINCT ON (tenant) data FROM finance_events WHERE kind='terms' ORDER BY tenant,seq DESC) t
 WHERE data->>'partner'=partner;
 SELECT coalesce(sum((data->>'usd')::numeric),0) INTO used FROM finance_events
 WHERE kind='quote' AND data->'terms'->>'partner'=partner
 AND posted>=date_trunc('day',now() at time zone 'UTC') at time zone 'UTC';
 RETURN amount>0 AND ceiling IS NOT NULL AND used+amount<=least(ceiling,cap);
END $$;
REVOKE ALL ON FUNCTION partner_room(text,numeric,numeric) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION partner_room(text,numeric,numeric) TO jampa_runtime;
COMMIT;
