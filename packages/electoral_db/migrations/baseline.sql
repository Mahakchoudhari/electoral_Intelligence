SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET transaction_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;










CREATE FUNCTION public.rls_auto_enable() RETURNS event_trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog'
    AS $$
DECLARE
  cmd record;
BEGIN
  FOR cmd IN
    SELECT *
    FROM pg_event_trigger_ddl_commands()
    WHERE command_tag IN ('CREATE TABLE', 'CREATE TABLE AS', 'SELECT INTO')
      AND object_type IN ('table','partitioned table')
  LOOP
     IF cmd.schema_name IS NOT NULL AND cmd.schema_name IN ('public') AND cmd.schema_name NOT IN ('pg_catalog','information_schema') AND cmd.schema_name NOT LIKE 'pg_toast%' AND cmd.schema_name NOT LIKE 'pg_temp%' THEN
      BEGIN
        EXECUTE format('alter table if exists %s enable row level security', cmd.object_identity);
        RAISE LOG 'rls_auto_enable: enabled RLS on %', cmd.object_identity;
      EXCEPTION
        WHEN OTHERS THEN
          RAISE LOG 'rls_auto_enable: failed to enable RLS on %', cmd.object_identity;
      END;
     ELSE
        RAISE LOG 'rls_auto_enable: skip % (either system schema or not in enforced list: %.)', cmd.object_identity, cmd.schema_name;
     END IF;
  END LOOP;
END;
$$;


SET default_tablespace = '';

SET default_table_access_method = heap;


CREATE TABLE public.ac (
    ac_no bigint NOT NULL,
    name text NOT NULL,
    gis_boundary public.geometry(MultiPolygon,4326),
    location public.geometry(Point,4326),
    district_code integer,
    geojson_name text,
    geojson_properties jsonb
);



CREATE TABLE public.booth_results (
    booth_id bigint NOT NULL,
    electors bigint,
    votes_polled bigint,
    valid_votes bigint,
    votes_bjp bigint,
    votes_rld bigint,
    votes_samajwadi bigint,
    votes_other_nota bigint,
    share_bjp numeric(7,4),
    share_rld numeric(7,4),
    votes_bsp bigint DEFAULT 0,
    share_bsp numeric,
    votes_inc bigint DEFAULT 0,
    share_inc numeric,
    votes_aap bigint DEFAULT 0,
    share_aap numeric,
    votes_aimim bigint DEFAULT 0,
    share_aimim numeric,
    votes_ind bigint DEFAULT 0,
    share_ind numeric,
    votes_nota bigint DEFAULT 0,
    share_nota numeric,
    share_samajwadi numeric,
    votes_asp bigint DEFAULT 0,
    share_asp numeric,
    CONSTRAINT booth_results_electors_check CHECK (((electors IS NULL) OR (electors >= 0))),
    CONSTRAINT booth_results_valid_votes_check CHECK (((valid_votes IS NULL) OR (valid_votes >= 0))),
    CONSTRAINT booth_results_votes_bjp_check CHECK (((votes_bjp IS NULL) OR (votes_bjp >= 0))),
    CONSTRAINT booth_results_votes_other_nota_check CHECK (((votes_other_nota IS NULL) OR (votes_other_nota >= 0))),
    CONSTRAINT booth_results_votes_polled_check CHECK (((votes_polled IS NULL) OR (votes_polled >= 0))),
    CONSTRAINT booth_results_votes_rld_check CHECK (((votes_rld IS NULL) OR (votes_rld >= 0))),
    CONSTRAINT booth_results_votes_samajwadi_check CHECK (((votes_samajwadi IS NULL) OR (votes_samajwadi >= 0)))
);



CREATE TABLE public.call (
    cid bigint NOT NULL,
    sid bigint,
    ac_no bigint NOT NULL,
    summary text,
    category text DEFAULT ''::text NOT NULL,
    location public.geometry(Point,4326),
    flag text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    feedback text NOT NULL,
    provider text,
    provider_call_id text,
    village_id bigint,
    caller_pid bigint,
    response_status text,
    CONSTRAINT call_response_status_check CHECK (((response_status IS NULL) OR (response_status = ANY (ARRAY['NOT RECEIVE'::text, 'CALL BACK'::text, 'DETAIL NOT SHARE'::text, 'EPIC ID NEEDED'::text, 'INVALID NUMBER'::text, 'WRONG NUMBER'::text, 'VERIFIED'::text, 'NOT INTERESTED'::text]))))
);



CREATE TABLE public.call_centre_user (
    pid bigint NOT NULL,
    username text,
    hashed_password text,
    salt text,
    role text DEFAULT 'caller'::text NOT NULL,
    CONSTRAINT call_centre_user_role_check CHECK ((role = ANY (ARRAY['caller'::text, 'admin'::text])))
);



ALTER TABLE public.call_centre_user ALTER COLUMN pid ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.call_centre_user_pid_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);



CREATE TABLE public.candidates (
    candidate_id bigint NOT NULL,
    name text NOT NULL,
    party_id bigint
);



ALTER TABLE public.candidates ALTER COLUMN candidate_id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.candidates_candidate_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);



CREATE TABLE public.districts (
    district_code integer NOT NULL,
    district_lgd bigint,
    name text NOT NULL,
    state_code text,
    state_name text,
    gis_boundary public.geometry(MultiPolygon,4326) NOT NULL,
    source_properties jsonb NOT NULL
);



CREATE TABLE public.election_booths (
    booth_id bigint NOT NULL,
    election_id bigint NOT NULL,
    ac_no bigint NOT NULL,
    booth_no text NOT NULL,
    ps_id bigint,
    village_id bigint,
    source_file text,
    source_line integer
);



ALTER TABLE public.election_booths ALTER COLUMN booth_id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.election_booths_booth_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);



CREATE TABLE public.election_candidates (
    election_id bigint NOT NULL,
    ac_no bigint NOT NULL,
    candidate_id bigint NOT NULL,
    votes_received bigint,
    CONSTRAINT election_candidates_votes_received_check CHECK (((votes_received IS NULL) OR (votes_received >= 0)))
);



CREATE TABLE public.elections (
    election_id bigint NOT NULL,
    election_year integer NOT NULL,
    election_type text DEFAULT 'assembly'::text NOT NULL,
    election_name text
);



ALTER TABLE public.elections ALTER COLUMN election_id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.elections_election_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);



CREATE TABLE public.import_batches (
    batch_id bigint NOT NULL,
    election_id bigint,
    started_at timestamp with time zone DEFAULT now() NOT NULL,
    status text DEFAULT 'loading'::text NOT NULL,
    CONSTRAINT import_batches_status_check CHECK ((status = ANY (ARRAY['loading'::text, 'validated'::text, 'completed'::text, 'failed'::text])))
);



ALTER TABLE public.import_batches ALTER COLUMN batch_id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.import_batches_batch_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);



CREATE TABLE public.parties (
    party_id bigint NOT NULL,
    name text NOT NULL,
    abbreviation text
);



ALTER TABLE public.parties ALTER COLUMN party_id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.parties_party_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);



CREATE TABLE public.polling_stations (
    ps_id bigint NOT NULL,
    ac_no bigint NOT NULL,
    name text NOT NULL,
    location public.geometry(Point,4326)
);



ALTER TABLE public.polling_stations ALTER COLUMN ps_id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.polling_stations_ps_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);



ALTER TABLE public.call ALTER COLUMN cid ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.problems_pid_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);



CREATE TABLE public.sampark_sutra (
    sid bigint NOT NULL,
    ac_no bigint,
    phone text,
    hashed_password text,
    salt text,
    name text,
    flag text,
    village_id bigint,
    fathers_name text,
    age smallint,
    "EPIC_ID" text,
    social_media text,
    caste text
);



CREATE TABLE public.sampark_sutra_audit_log (
    log_id bigint NOT NULL,
    sid bigint,
    action text NOT NULL,
    caller_pid bigint,
    username text,
    contact_name text,
    contact_phone text,
    ac_no bigint,
    village_id bigint,
    details jsonb,
    created_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL
);



CREATE SEQUENCE public.sampark_sutra_audit_log_log_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;



ALTER SEQUENCE public.sampark_sutra_audit_log_log_id_seq OWNED BY public.sampark_sutra_audit_log.log_id;



ALTER TABLE public.sampark_sutra ALTER COLUMN sid ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.sampark_sutra_sid_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);



CREATE TABLE public.staging_election_csv (
    staging_id bigint NOT NULL,
    batch_id bigint NOT NULL,
    source_file text NOT NULL,
    ac_no text,
    ac_name text,
    booth_no text,
    village text,
    station_name_raw text,
    station_name_norm text,
    village_confidence text,
    electors text,
    votes_polled text,
    valid_votes text,
    votes_bjp text,
    votes_rld text,
    votes_itemised text,
    votes_other_nota text,
    share_bjp text,
    share_rld text,
    source_line integer
);



ALTER TABLE public.staging_election_csv ALTER COLUMN staging_id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.staging_election_csv_staging_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);



CREATE TABLE public.village_boundaries (
    objectid bigint NOT NULL,
    village_id bigint,
    ac_no bigint NOT NULL,
    district_code integer NOT NULL,
    vil_lgd bigint,
    name text NOT NULL,
    alternate_name text,
    gis_object public.geometry(MultiPolygon,4326) NOT NULL,
    source_properties jsonb NOT NULL
);



CREATE TABLE public.village_boundary_csv_match_review (
    boundary_objectid bigint NOT NULL,
    village_id bigint NOT NULL,
    ac_no bigint NOT NULL,
    boundary_name text NOT NULL,
    alternate_name text,
    vil_lgd bigint,
    source_csv_labels text[] DEFAULT '{}'::text[] NOT NULL,
    source_election_years integer[] DEFAULT '{}'::integer[] CONSTRAINT village_boundary_csv_match_revie_source_election_years_not_null NOT NULL,
    booth_count bigint DEFAULT 0 NOT NULL,
    result_booth_count bigint DEFAULT 0 NOT NULL,
    candidate_score real NOT NULL,
    candidate_margin real NOT NULL,
    review_status text DEFAULT 'pending'::text NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);



CREATE TABLE public.village_boundary_village_links (
    boundary_objectid bigint NOT NULL,
    village_id bigint NOT NULL,
    source_csv_labels text[] DEFAULT '{}'::text[] NOT NULL,
    source_election_years integer[] DEFAULT '{}'::integer[] NOT NULL,
    match_method text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);



CREATE TABLE public.villages (
    village_id bigint NOT NULL,
    ac_no bigint NOT NULL,
    name text NOT NULL,
    gis_object public.geometry(MultiPolygon,4326),
    sentiment text,
    village_code text,
    location public.geometry(Point,4326)
);



ALTER TABLE public.villages ALTER COLUMN village_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.villages_village_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);



ALTER TABLE ONLY public.sampark_sutra_audit_log ALTER COLUMN log_id SET DEFAULT nextval('public.sampark_sutra_audit_log_log_id_seq'::regclass);



ALTER TABLE ONLY public.ac
    ADD CONSTRAINT ac_pkey PRIMARY KEY (ac_no);



ALTER TABLE ONLY public.booth_results
    ADD CONSTRAINT booth_results_pkey PRIMARY KEY (booth_id);



ALTER TABLE ONLY public.call_centre_user
    ADD CONSTRAINT call_centre_user_pkey PRIMARY KEY (pid);



ALTER TABLE ONLY public.call_centre_user
    ADD CONSTRAINT call_centre_user_username_key UNIQUE (username);



ALTER TABLE ONLY public.call
    ADD CONSTRAINT call_pkey PRIMARY KEY (cid);



ALTER TABLE ONLY public.candidates
    ADD CONSTRAINT candidates_pkey PRIMARY KEY (candidate_id);



ALTER TABLE ONLY public.districts
    ADD CONSTRAINT districts_district_lgd_key UNIQUE (district_lgd);



ALTER TABLE ONLY public.districts
    ADD CONSTRAINT districts_pkey PRIMARY KEY (district_code);



ALTER TABLE ONLY public.election_booths
    ADD CONSTRAINT election_booths_pkey PRIMARY KEY (booth_id);



ALTER TABLE ONLY public.election_candidates
    ADD CONSTRAINT election_candidates_pkey PRIMARY KEY (election_id, ac_no, candidate_id);



ALTER TABLE ONLY public.elections
    ADD CONSTRAINT elections_election_year_election_type_key UNIQUE (election_year, election_type);



ALTER TABLE ONLY public.elections
    ADD CONSTRAINT elections_pkey PRIMARY KEY (election_id);



ALTER TABLE ONLY public.import_batches
    ADD CONSTRAINT import_batches_pkey PRIMARY KEY (batch_id);



ALTER TABLE ONLY public.parties
    ADD CONSTRAINT parties_abbreviation_key UNIQUE (abbreviation);



ALTER TABLE ONLY public.parties
    ADD CONSTRAINT parties_name_key UNIQUE (name);



ALTER TABLE ONLY public.parties
    ADD CONSTRAINT parties_pkey PRIMARY KEY (party_id);



ALTER TABLE ONLY public.polling_stations
    ADD CONSTRAINT polling_stations_pkey PRIMARY KEY (ps_id);



ALTER TABLE ONLY public.sampark_sutra_audit_log
    ADD CONSTRAINT sampark_sutra_audit_log_pkey PRIMARY KEY (log_id);



ALTER TABLE ONLY public.sampark_sutra
    ADD CONSTRAINT sampark_sutra_phone_key UNIQUE (phone);



ALTER TABLE ONLY public.sampark_sutra
    ADD CONSTRAINT sampark_sutra_pkey PRIMARY KEY (sid);



ALTER TABLE ONLY public.staging_election_csv
    ADD CONSTRAINT staging_election_csv_pkey PRIMARY KEY (staging_id);



ALTER TABLE ONLY public.polling_stations
    ADD CONSTRAINT uq_polling_station_ac_name UNIQUE (ac_no, name);



ALTER TABLE ONLY public.villages
    ADD CONSTRAINT uq_village_ac_name UNIQUE (ac_no, name);



ALTER TABLE ONLY public.village_boundaries
    ADD CONSTRAINT village_boundaries_pkey PRIMARY KEY (objectid);



ALTER TABLE ONLY public.village_boundary_csv_match_review
    ADD CONSTRAINT village_boundary_csv_match_review_pkey PRIMARY KEY (boundary_objectid, village_id);



ALTER TABLE ONLY public.village_boundary_village_links
    ADD CONSTRAINT village_boundary_village_links_pkey PRIMARY KEY (boundary_objectid, village_id);



ALTER TABLE ONLY public.villages
    ADD CONSTRAINT villages_pkey PRIMARY KEY (village_id);



CREATE INDEX ac_gis_boundary_gix ON public.ac USING gist (gis_boundary);



CREATE INDEX call_area_date_idx ON public.call USING btree (ac_no, created_at DESC);



CREATE UNIQUE INDEX call_provider_call_id_key ON public.call USING btree (provider, provider_call_id) WHERE (provider_call_id IS NOT NULL);



CREATE INDEX call_village_date_idx ON public.call USING btree (village_id, created_at DESC) WHERE (village_id IS NOT NULL);



CREATE INDEX districts_gis_boundary_gix ON public.districts USING gist (gis_boundary);



CREATE INDEX idx_ac_boundary ON public.ac USING gist (gis_boundary);



CREATE INDEX idx_booths_election_ac ON public.election_booths USING btree (election_id, ac_no);



CREATE INDEX idx_call_caller_created_at ON public.call USING btree (caller_pid, created_at DESC) WHERE (caller_pid IS NOT NULL);



CREATE INDEX idx_call_response_status ON public.call USING btree (response_status) WHERE (response_status IS NOT NULL);



CREATE INDEX idx_call_sid_created_at ON public.call USING btree (sid, created_at DESC, cid DESC);



CREATE INDEX idx_problems_ac ON public.call USING btree (ac_no);



CREATE INDEX idx_problems_location ON public.call USING gist (location);



CREATE INDEX idx_ss_audit_action ON public.sampark_sutra_audit_log USING btree (action);



CREATE INDEX idx_ss_audit_created ON public.sampark_sutra_audit_log USING btree (created_at DESC);



CREATE INDEX idx_ss_audit_sid ON public.sampark_sutra_audit_log USING btree (sid);



CREATE INDEX idx_stations_ac ON public.polling_stations USING btree (ac_no);



CREATE INDEX idx_village_boundary_village_links_village ON public.village_boundary_village_links USING btree (village_id);



CREATE INDEX idx_villages_ac ON public.villages USING btree (ac_no);



CREATE INDEX idx_villages_geometry ON public.villages USING gist (gis_object);



CREATE INDEX idx_villages_location ON public.villages USING gist (location);



CREATE UNIQUE INDEX uq_election_booth_source_row ON public.election_booths USING btree (election_id, ac_no, source_file, source_line) WHERE ((source_file IS NOT NULL) AND (source_line IS NOT NULL));



CREATE UNIQUE INDEX uq_villages_village_code ON public.villages USING btree (village_code) WHERE (village_code IS NOT NULL);



CREATE INDEX village_boundaries_ac_no_idx ON public.village_boundaries USING btree (ac_no);



CREATE INDEX village_boundaries_district_code_idx ON public.village_boundaries USING btree (district_code);



CREATE INDEX village_boundaries_gis_object_gix ON public.village_boundaries USING gist (gis_object);



ALTER TABLE ONLY public.ac
    ADD CONSTRAINT ac_district_code_fkey FOREIGN KEY (district_code) REFERENCES public.districts(district_code);



ALTER TABLE ONLY public.booth_results
    ADD CONSTRAINT booth_results_booth_id_fkey FOREIGN KEY (booth_id) REFERENCES public.election_booths(booth_id);



ALTER TABLE ONLY public.call
    ADD CONSTRAINT call_caller_pid_fkey FOREIGN KEY (caller_pid) REFERENCES public.call_centre_user(pid);



ALTER TABLE ONLY public.call
    ADD CONSTRAINT call_village_id_fkey FOREIGN KEY (village_id) REFERENCES public.villages(village_id);



ALTER TABLE ONLY public.candidates
    ADD CONSTRAINT candidates_party_id_fkey FOREIGN KEY (party_id) REFERENCES public.parties(party_id);



ALTER TABLE ONLY public.election_booths
    ADD CONSTRAINT election_booths_ac_no_fkey FOREIGN KEY (ac_no) REFERENCES public.ac(ac_no);



ALTER TABLE ONLY public.election_booths
    ADD CONSTRAINT election_booths_election_id_fkey FOREIGN KEY (election_id) REFERENCES public.elections(election_id);



ALTER TABLE ONLY public.election_booths
    ADD CONSTRAINT election_booths_ps_id_fkey FOREIGN KEY (ps_id) REFERENCES public.polling_stations(ps_id);



ALTER TABLE ONLY public.election_booths
    ADD CONSTRAINT election_booths_village_id_fkey FOREIGN KEY (village_id) REFERENCES public.villages(village_id);



ALTER TABLE ONLY public.election_candidates
    ADD CONSTRAINT election_candidates_ac_no_fkey FOREIGN KEY (ac_no) REFERENCES public.ac(ac_no);



ALTER TABLE ONLY public.election_candidates
    ADD CONSTRAINT election_candidates_candidate_id_fkey FOREIGN KEY (candidate_id) REFERENCES public.candidates(candidate_id);



ALTER TABLE ONLY public.election_candidates
    ADD CONSTRAINT election_candidates_election_id_fkey FOREIGN KEY (election_id) REFERENCES public.elections(election_id);



ALTER TABLE ONLY public.import_batches
    ADD CONSTRAINT import_batches_election_id_fkey FOREIGN KEY (election_id) REFERENCES public.elections(election_id);



ALTER TABLE ONLY public.polling_stations
    ADD CONSTRAINT polling_stations_ac_no_fkey FOREIGN KEY (ac_no) REFERENCES public.ac(ac_no);



ALTER TABLE ONLY public.call
    ADD CONSTRAINT problems_ac_no_fkey FOREIGN KEY (ac_no) REFERENCES public.ac(ac_no);



ALTER TABLE ONLY public.call
    ADD CONSTRAINT problems_sid_fkey FOREIGN KEY (sid) REFERENCES public.sampark_sutra(sid) ON DELETE SET NULL;



ALTER TABLE ONLY public.sampark_sutra
    ADD CONSTRAINT sampark_sutra_ac_no_fkey FOREIGN KEY (ac_no) REFERENCES public.ac(ac_no);



ALTER TABLE ONLY public.staging_election_csv
    ADD CONSTRAINT staging_election_csv_batch_id_fkey FOREIGN KEY (batch_id) REFERENCES public.import_batches(batch_id);



ALTER TABLE ONLY public.village_boundaries
    ADD CONSTRAINT village_boundaries_ac_no_fkey FOREIGN KEY (ac_no) REFERENCES public.ac(ac_no);



ALTER TABLE ONLY public.village_boundaries
    ADD CONSTRAINT village_boundaries_district_code_fkey FOREIGN KEY (district_code) REFERENCES public.districts(district_code);



ALTER TABLE ONLY public.village_boundaries
    ADD CONSTRAINT village_boundaries_village_id_fkey FOREIGN KEY (village_id) REFERENCES public.villages(village_id);



ALTER TABLE ONLY public.village_boundary_csv_match_review
    ADD CONSTRAINT village_boundary_csv_match_review_boundary_objectid_fkey FOREIGN KEY (boundary_objectid) REFERENCES public.village_boundaries(objectid) ON DELETE CASCADE;



ALTER TABLE ONLY public.village_boundary_csv_match_review
    ADD CONSTRAINT village_boundary_csv_match_review_village_id_fkey FOREIGN KEY (village_id) REFERENCES public.villages(village_id) ON DELETE CASCADE;



ALTER TABLE ONLY public.village_boundary_village_links
    ADD CONSTRAINT village_boundary_village_links_boundary_objectid_fkey FOREIGN KEY (boundary_objectid) REFERENCES public.village_boundaries(objectid) ON DELETE CASCADE;



ALTER TABLE ONLY public.village_boundary_village_links
    ADD CONSTRAINT village_boundary_village_links_village_id_fkey FOREIGN KEY (village_id) REFERENCES public.villages(village_id) ON DELETE CASCADE;



ALTER TABLE ONLY public.sampark_sutra
    ADD CONSTRAINT village_id FOREIGN KEY (village_id) REFERENCES public.villages(village_id);



ALTER TABLE ONLY public.villages
    ADD CONSTRAINT villages_ac_no_fkey FOREIGN KEY (ac_no) REFERENCES public.ac(ac_no);



ALTER TABLE public.ac ENABLE ROW LEVEL SECURITY;


ALTER TABLE public.booth_results ENABLE ROW LEVEL SECURITY;


ALTER TABLE public.call ENABLE ROW LEVEL SECURITY;


ALTER TABLE public.call_centre_user ENABLE ROW LEVEL SECURITY;


ALTER TABLE public.candidates ENABLE ROW LEVEL SECURITY;


ALTER TABLE public.districts ENABLE ROW LEVEL SECURITY;


ALTER TABLE public.election_booths ENABLE ROW LEVEL SECURITY;


ALTER TABLE public.election_candidates ENABLE ROW LEVEL SECURITY;


ALTER TABLE public.elections ENABLE ROW LEVEL SECURITY;


ALTER TABLE public.import_batches ENABLE ROW LEVEL SECURITY;


ALTER TABLE public.parties ENABLE ROW LEVEL SECURITY;


ALTER TABLE public.polling_stations ENABLE ROW LEVEL SECURITY;


ALTER TABLE public.sampark_sutra ENABLE ROW LEVEL SECURITY;


ALTER TABLE public.sampark_sutra_audit_log ENABLE ROW LEVEL SECURITY;


ALTER TABLE public.staging_election_csv ENABLE ROW LEVEL SECURITY;


ALTER TABLE public.village_boundaries ENABLE ROW LEVEL SECURITY;


ALTER TABLE public.village_boundary_csv_match_review ENABLE ROW LEVEL SECURITY;


ALTER TABLE public.village_boundary_village_links ENABLE ROW LEVEL SECURITY;


ALTER TABLE public.villages ENABLE ROW LEVEL SECURITY;
