BEGIN;
SET LOCAL search_path=jampa,pg_catalog;
ALTER TABLE contacts ADD COLUMN profile jsonb NOT NULL DEFAULT '{}';
CREATE TABLE content_versions(
 tenant name DEFAULT session_user REFERENCES tenants, id uuid DEFAULT gen_random_uuid(),
 title text NOT NULL, pricing text NOT NULL, revision int NOT NULL, body bytea NOT NULL, keyword text,
 author text NOT NULL, reviewer text, state text DEFAULT 'pending', note text DEFAULT '',
 created timestamptz DEFAULT clock_timestamp(), PRIMARY KEY(tenant,id), UNIQUE(tenant,title,revision));
CREATE UNIQUE INDEX one_keyword ON content_versions(tenant,keyword) WHERE state='approved' AND keyword IS NOT NULL;
CREATE TABLE series(
 tenant name DEFAULT session_user REFERENCES tenants, id uuid DEFAULT gen_random_uuid(),
 title text NOT NULL, version uuid, author text NOT NULL, policy jsonb NOT NULL,
 state text DEFAULT 'active', created timestamptz DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant,id),FOREIGN KEY(tenant,version) REFERENCES content_versions);
CREATE TABLE waves(
 tenant name DEFAULT session_user, id uuid DEFAULT gen_random_uuid(), parent uuid NOT NULL, occurrence int,
 due timestamptz NOT NULL, expires timestamptz NOT NULL, state text NOT NULL,
 currency text NOT NULL, terms text NOT NULL, reviewer text, reviewer_version int,
 note text DEFAULT '', created timestamptz DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant,id), UNIQUE(tenant,parent,occurrence),FOREIGN KEY(tenant,parent) REFERENCES series);
CREATE TABLE targets(
 tenant name DEFAULT session_user, wave uuid, phone text, snapshot jsonb NOT NULL,
 state text NOT NULL, reason text DEFAULT '',job uuid, processed timestamptz,
 PRIMARY KEY(tenant,wave,phone),UNIQUE(tenant,job),FOREIGN KEY(tenant,wave) REFERENCES waves,
 FOREIGN KEY(tenant,job) REFERENCES messages);
CREATE INDEX pending_send ON targets(tenant,wave,state);
CREATE INDEX recent_targets ON targets(tenant,phone,processed);
CREATE TABLE inbox_sms(
 tenant name DEFAULT session_user REFERENCES tenants, id uuid DEFAULT gen_random_uuid(), external_id text,
 phone text, keyword text, body bytea, fingerprint text, received timestamptz DEFAULT clock_timestamp(),
 status text, agent text, notes text DEFAULT '', replied timestamptz, reply uuid, evidence text,
 PRIMARY KEY(tenant,id), UNIQUE(tenant,external_id),FOREIGN KEY(tenant,reply) REFERENCES messages);
CREATE TABLE optouts(
 tenant name DEFAULT session_user REFERENCES tenants,phone text,active boolean NOT NULL,changed timestamptz DEFAULT clock_timestamp(),PRIMARY KEY(tenant,phone));
DO $$
DECLARE n text;
BEGIN
 FOREACH n IN ARRAY ARRAY['content_versions','series','waves','targets','inbox_sms','optouts'] LOOP
 EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',n);
 EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',n);
 EXECUTE format('CREATE POLICY isolated ON %I USING(tenant=session_user) WITH CHECK(tenant=session_user)',n);
 EXECUTE format('GRANT SELECT,INSERT,UPDATE ON %I TO jampa_runtime',n);
 END LOOP;
END $$;
-- Keep prior STOP decisions even for numbers that had no grant at receipt.
CREATE FUNCTION block_renewal() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,jampa AS $$
BEGIN
 IF NOT NEW.suppressed AND EXISTS(SELECT FROM optouts WHERE tenant=NEW.tenant AND phone=NEW.destination AND active) THEN
 NEW.suppressed=true;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER respect_stop BEFORE INSERT OR UPDATE ON permissions FOR EACH ROW EXECUTE FUNCTION block_renewal();
CREATE FUNCTION consent_event(event uuid,proof text) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,jampa AS $$
DECLARE r inbox_sms%ROWTYPE;
BEGIN
 SELECT * INTO STRICT r FROM inbox_sms WHERE tenant=session_user AND id=event;
 IF r.keyword='STOP' THEN
 INSERT INTO optouts(phone,active) VALUES(r.phone,true)
 ON CONFLICT(tenant,phone) DO UPDATE SET active=true,changed=clock_timestamp();
 UPDATE permissions SET suppressed=true WHERE tenant=session_user AND destination=r.phone;
 ELSIF r.keyword='START' AND length(trim(proof))>=5 AND r.evidence IS NULL THEN
 UPDATE optouts SET active=false,changed=clock_timestamp() WHERE tenant=session_user AND phone=r.phone AND active AND changed<=r.received;
 IF NOT FOUND THEN RAISE EXCEPTION 'stale renewal'; END IF;
 UPDATE permissions SET suppressed=false WHERE tenant=session_user AND destination=r.phone AND valid_until>clock_timestamp() AND template='notice' AND sender='JAMPA' AND purpose='service';
 UPDATE inbox_sms SET evidence=proof,status='closed' WHERE tenant=session_user AND id=event;
 ELSE RAISE EXCEPTION 'invalid consent event';
 END IF;
END $$;
REVOKE ALL ON FUNCTION consent_event(uuid,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION consent_event(uuid,text) TO jampa_runtime;
COMMIT;
