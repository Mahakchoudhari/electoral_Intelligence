--
-- PostgreSQL database dump
--


-- Dumped from database version 17.12 (Debian 17.12-1.pgdg13+1)
-- Dumped by pg_dump version 18.4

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

--
-- Name: public; Type: SCHEMA; Schema: -; Owner: -
--



--
-- Name: SCHEMA public; Type: COMMENT; Schema: -; Owner: -
--

COMMENT ON SCHEMA public IS 'standard public schema';


--
-- Name: rls_auto_enable(); Type: FUNCTION; Schema: public; Owner: -
--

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

--
-- Name: ac; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.ac (
    ac_no bigint NOT NULL,
    name text NOT NULL,
    gis_boundary public.geometry(MultiPolygon,4326),
    location public.geometry(Point,4326),
    district_code integer,
    geojson_name text,
    geojson_properties jsonb
);
ALTER TABLE ONLY public.ac ALTER COLUMN ac_no SET (pg_attver=101417648);
ALTER TABLE ONLY public.ac ALTER COLUMN name SET (pg_attver=101417648);
ALTER TABLE ONLY public.ac ALTER COLUMN gis_boundary SET (pg_attver=101417648);
ALTER TABLE ONLY public.ac ALTER COLUMN location SET (pg_attver=101417648);
ALTER TABLE ONLY public.ac ALTER COLUMN district_code SET (pg_attver=101417648);
ALTER TABLE ONLY public.ac ALTER COLUMN geojson_name SET (pg_attver=101417648);
ALTER TABLE ONLY public.ac ALTER COLUMN geojson_properties SET (pg_attver=101417648);


--
-- Name: booth_locality_assignments; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.booth_locality_assignments (
    booth_id bigint NOT NULL,
    locality_id bigint,
    alias_id bigint,
    verification_status text DEFAULT 'unresolved'::text NOT NULL,
    assignment_method text,
    evidence jsonb DEFAULT '{}'::jsonb NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT booth_locality_assignments_check CHECK (((locality_id IS NOT NULL) OR (alias_id IS NOT NULL) OR (verification_status = 'unresolved'::text))),
    CONSTRAINT booth_locality_assignments_check1 CHECK (((verification_status <> 'confirmed'::text) OR (locality_id IS NOT NULL))),
    CONSTRAINT booth_locality_assignments_verification_status_check CHECK ((verification_status = ANY (ARRAY['confirmed'::text, 'provisional'::text, 'ambiguous'::text, 'unresolved'::text])))
);
ALTER TABLE ONLY public.booth_locality_assignments ALTER COLUMN booth_id SET (pg_attver=313242312);
ALTER TABLE ONLY public.booth_locality_assignments ALTER COLUMN locality_id SET (pg_attver=313242312);
ALTER TABLE ONLY public.booth_locality_assignments ALTER COLUMN alias_id SET (pg_attver=313242312);
ALTER TABLE ONLY public.booth_locality_assignments ALTER COLUMN verification_status SET (pg_attver=313242312);
ALTER TABLE ONLY public.booth_locality_assignments ALTER COLUMN assignment_method SET (pg_attver=313242312);
ALTER TABLE ONLY public.booth_locality_assignments ALTER COLUMN evidence SET (pg_attver=313242312);
ALTER TABLE ONLY public.booth_locality_assignments ALTER COLUMN updated_at SET (pg_attver=313242312);


--
-- Name: booth_results; Type: TABLE; Schema: public; Owner: -
--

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
ALTER TABLE ONLY public.booth_results ALTER COLUMN booth_id SET (pg_attver=101430328);
ALTER TABLE ONLY public.booth_results ALTER COLUMN electors SET (pg_attver=101430328);
ALTER TABLE ONLY public.booth_results ALTER COLUMN votes_polled SET (pg_attver=101430328);
ALTER TABLE ONLY public.booth_results ALTER COLUMN valid_votes SET (pg_attver=101430328);
ALTER TABLE ONLY public.booth_results ALTER COLUMN votes_bjp SET (pg_attver=101430328);
ALTER TABLE ONLY public.booth_results ALTER COLUMN votes_rld SET (pg_attver=101430328);
ALTER TABLE ONLY public.booth_results ALTER COLUMN votes_samajwadi SET (pg_attver=101430328);
ALTER TABLE ONLY public.booth_results ALTER COLUMN votes_other_nota SET (pg_attver=101430328);
ALTER TABLE ONLY public.booth_results ALTER COLUMN share_bjp SET (pg_attver=101430328);
ALTER TABLE ONLY public.booth_results ALTER COLUMN share_rld SET (pg_attver=101430328);
ALTER TABLE ONLY public.booth_results ALTER COLUMN votes_bsp SET (pg_attver=101430328);
ALTER TABLE ONLY public.booth_results ALTER COLUMN share_bsp SET (pg_attver=101430328);
ALTER TABLE ONLY public.booth_results ALTER COLUMN votes_inc SET (pg_attver=101430328);
ALTER TABLE ONLY public.booth_results ALTER COLUMN share_inc SET (pg_attver=101430328);
ALTER TABLE ONLY public.booth_results ALTER COLUMN votes_aap SET (pg_attver=101430328);
ALTER TABLE ONLY public.booth_results ALTER COLUMN share_aap SET (pg_attver=101430328);
ALTER TABLE ONLY public.booth_results ALTER COLUMN votes_aimim SET (pg_attver=101430328);
ALTER TABLE ONLY public.booth_results ALTER COLUMN share_aimim SET (pg_attver=101430328);
ALTER TABLE ONLY public.booth_results ALTER COLUMN votes_ind SET (pg_attver=101430328);
ALTER TABLE ONLY public.booth_results ALTER COLUMN share_ind SET (pg_attver=101430328);
ALTER TABLE ONLY public.booth_results ALTER COLUMN votes_nota SET (pg_attver=101430328);
ALTER TABLE ONLY public.booth_results ALTER COLUMN share_nota SET (pg_attver=101430328);
ALTER TABLE ONLY public.booth_results ALTER COLUMN share_samajwadi SET (pg_attver=101430328);
ALTER TABLE ONLY public.booth_results ALTER COLUMN votes_asp SET (pg_attver=101430328);
ALTER TABLE ONLY public.booth_results ALTER COLUMN share_asp SET (pg_attver=101430328);


--
-- Name: call; Type: TABLE; Schema: public; Owner: -
--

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
ALTER TABLE ONLY public.call ALTER COLUMN cid SET (pg_attver=101466680);
ALTER TABLE ONLY public.call ALTER COLUMN sid SET (pg_attver=101466680);
ALTER TABLE ONLY public.call ALTER COLUMN ac_no SET (pg_attver=101466680);
ALTER TABLE ONLY public.call ALTER COLUMN summary SET (pg_attver=101466680);
ALTER TABLE ONLY public.call ALTER COLUMN category SET (pg_attver=101466680);
ALTER TABLE ONLY public.call ALTER COLUMN location SET (pg_attver=101466680);
ALTER TABLE ONLY public.call ALTER COLUMN flag SET (pg_attver=101466680);
ALTER TABLE ONLY public.call ALTER COLUMN created_at SET (pg_attver=101466680);
ALTER TABLE ONLY public.call ALTER COLUMN feedback SET (pg_attver=101466680);
ALTER TABLE ONLY public.call ALTER COLUMN provider SET (pg_attver=101466680);
ALTER TABLE ONLY public.call ALTER COLUMN provider_call_id SET (pg_attver=101466680);
ALTER TABLE ONLY public.call ALTER COLUMN village_id SET (pg_attver=101466680);
ALTER TABLE ONLY public.call ALTER COLUMN caller_pid SET (pg_attver=101466680);
ALTER TABLE ONLY public.call ALTER COLUMN response_status SET (pg_attver=101466680);


--
-- Name: call_centre_user; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.call_centre_user (
    pid bigint NOT NULL,
    username text,
    hashed_password text,
    salt text,
    role text DEFAULT 'caller'::text NOT NULL,
    CONSTRAINT call_centre_user_role_check CHECK ((role = ANY (ARRAY['caller'::text, 'admin'::text])))
);
ALTER TABLE ONLY public.call_centre_user ALTER COLUMN pid SET (pg_attver=101487464);
ALTER TABLE ONLY public.call_centre_user ALTER COLUMN username SET (pg_attver=101487464);
ALTER TABLE ONLY public.call_centre_user ALTER COLUMN hashed_password SET (pg_attver=101487464);
ALTER TABLE ONLY public.call_centre_user ALTER COLUMN salt SET (pg_attver=101487464);
ALTER TABLE ONLY public.call_centre_user ALTER COLUMN role SET (pg_attver=101487464);


--
-- Name: call_centre_user_pid_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.call_centre_user ALTER COLUMN pid ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.call_centre_user_pid_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: candidates; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.candidates (
    candidate_id bigint NOT NULL,
    name text NOT NULL,
    party_id bigint
);
ALTER TABLE ONLY public.candidates ALTER COLUMN candidate_id SET (pg_attver=101504928);
ALTER TABLE ONLY public.candidates ALTER COLUMN name SET (pg_attver=101504928);
ALTER TABLE ONLY public.candidates ALTER COLUMN party_id SET (pg_attver=101504928);


--
-- Name: candidates_candidate_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.candidates ALTER COLUMN candidate_id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.candidates_candidate_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: districts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.districts (
    district_code integer NOT NULL,
    district_lgd bigint,
    name text NOT NULL,
    state_code text,
    state_name text,
    gis_boundary public.geometry(MultiPolygon,4326) NOT NULL,
    source_properties jsonb NOT NULL
);
ALTER TABLE ONLY public.districts ALTER COLUMN district_code SET (pg_attver=101520136);
ALTER TABLE ONLY public.districts ALTER COLUMN district_lgd SET (pg_attver=101520136);
ALTER TABLE ONLY public.districts ALTER COLUMN name SET (pg_attver=101520136);
ALTER TABLE ONLY public.districts ALTER COLUMN state_code SET (pg_attver=101520136);
ALTER TABLE ONLY public.districts ALTER COLUMN state_name SET (pg_attver=101520136);
ALTER TABLE ONLY public.districts ALTER COLUMN gis_boundary SET (pg_attver=101520136);
ALTER TABLE ONLY public.districts ALTER COLUMN source_properties SET (pg_attver=101520136);


--
-- Name: election_booths; Type: TABLE; Schema: public; Owner: -
--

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
ALTER TABLE ONLY public.election_booths ALTER COLUMN booth_id SET (pg_attver=101535640);
ALTER TABLE ONLY public.election_booths ALTER COLUMN election_id SET (pg_attver=101535640);
ALTER TABLE ONLY public.election_booths ALTER COLUMN ac_no SET (pg_attver=101535640);
ALTER TABLE ONLY public.election_booths ALTER COLUMN booth_no SET (pg_attver=101535640);
ALTER TABLE ONLY public.election_booths ALTER COLUMN ps_id SET (pg_attver=101535640);
ALTER TABLE ONLY public.election_booths ALTER COLUMN village_id SET (pg_attver=101535640);
ALTER TABLE ONLY public.election_booths ALTER COLUMN source_file SET (pg_attver=101535640);
ALTER TABLE ONLY public.election_booths ALTER COLUMN source_line SET (pg_attver=101535640);


--
-- Name: election_booths_booth_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.election_booths ALTER COLUMN booth_id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.election_booths_booth_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: election_candidates; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.election_candidates (
    election_id bigint NOT NULL,
    ac_no bigint NOT NULL,
    candidate_id bigint NOT NULL,
    votes_received bigint,
    CONSTRAINT election_candidates_votes_received_check CHECK (((votes_received IS NULL) OR (votes_received >= 0)))
);
ALTER TABLE ONLY public.election_candidates ALTER COLUMN election_id SET (pg_attver=101552464);
ALTER TABLE ONLY public.election_candidates ALTER COLUMN ac_no SET (pg_attver=101552464);
ALTER TABLE ONLY public.election_candidates ALTER COLUMN candidate_id SET (pg_attver=101552464);
ALTER TABLE ONLY public.election_candidates ALTER COLUMN votes_received SET (pg_attver=101552464);


--
-- Name: elections; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.elections (
    election_id bigint NOT NULL,
    election_year integer NOT NULL,
    election_type text DEFAULT 'assembly'::text NOT NULL,
    election_name text
);
ALTER TABLE ONLY public.elections ALTER COLUMN election_id SET (pg_attver=101559080);
ALTER TABLE ONLY public.elections ALTER COLUMN election_year SET (pg_attver=101559080);
ALTER TABLE ONLY public.elections ALTER COLUMN election_type SET (pg_attver=101559080);
ALTER TABLE ONLY public.elections ALTER COLUMN election_name SET (pg_attver=101559080);


--
-- Name: elections_election_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.elections ALTER COLUMN election_id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.elections_election_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: import_batches; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.import_batches (
    batch_id bigint NOT NULL,
    election_id bigint,
    started_at timestamp with time zone DEFAULT now() NOT NULL,
    status text DEFAULT 'loading'::text NOT NULL,
    CONSTRAINT import_batches_status_check CHECK ((status = ANY (ARRAY['loading'::text, 'validated'::text, 'completed'::text, 'failed'::text])))
);
ALTER TABLE ONLY public.import_batches ALTER COLUMN batch_id SET (pg_attver=101574088);
ALTER TABLE ONLY public.import_batches ALTER COLUMN election_id SET (pg_attver=101574088);
ALTER TABLE ONLY public.import_batches ALTER COLUMN started_at SET (pg_attver=101574088);
ALTER TABLE ONLY public.import_batches ALTER COLUMN status SET (pg_attver=101574088);


--
-- Name: import_batches_batch_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.import_batches ALTER COLUMN batch_id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.import_batches_batch_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: localities; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.localities (
    locality_id bigint NOT NULL,
    ac_no bigint NOT NULL,
    legacy_village_id bigint,
    locality_type text,
    canonical_name text NOT NULL,
    resolution_status text DEFAULT 'legacy_unverified'::text NOT NULL,
    source_system text,
    source_key text,
    provenance jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT localities_check CHECK (((source_system IS NULL) = (source_key IS NULL))),
    CONSTRAINT localities_locality_type_check CHECK ((locality_type = ANY (ARRAY['village'::text, 'ward'::text, 'town'::text]))),
    CONSTRAINT localities_resolution_status_check CHECK ((resolution_status = ANY (ARRAY['confirmed'::text, 'provisional'::text, 'ambiguous'::text, 'unresolved'::text, 'legacy_unverified'::text])))
);
ALTER TABLE ONLY public.localities ALTER COLUMN locality_id SET (pg_attver=282981592);
ALTER TABLE ONLY public.localities ALTER COLUMN ac_no SET (pg_attver=282981592);
ALTER TABLE ONLY public.localities ALTER COLUMN legacy_village_id SET (pg_attver=282981592);
ALTER TABLE ONLY public.localities ALTER COLUMN locality_type SET (pg_attver=282981592);
ALTER TABLE ONLY public.localities ALTER COLUMN canonical_name SET (pg_attver=282981592);
ALTER TABLE ONLY public.localities ALTER COLUMN resolution_status SET (pg_attver=282981592);
ALTER TABLE ONLY public.localities ALTER COLUMN source_system SET (pg_attver=282981592);
ALTER TABLE ONLY public.localities ALTER COLUMN source_key SET (pg_attver=282981592);
ALTER TABLE ONLY public.localities ALTER COLUMN provenance SET (pg_attver=282981592);
ALTER TABLE ONLY public.localities ALTER COLUMN created_at SET (pg_attver=282981592);
ALTER TABLE ONLY public.localities ALTER COLUMN updated_at SET (pg_attver=282981592);


--
-- Name: localities_locality_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.localities ALTER COLUMN locality_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.localities_locality_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: locality_aliases; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.locality_aliases (
    alias_id bigint NOT NULL,
    ac_no bigint NOT NULL,
    locality_id bigint,
    raw_name text NOT NULL,
    source_system text NOT NULL,
    source_key text NOT NULL,
    village_code text,
    booth_no text,
    election_year integer,
    source_file text,
    evidence jsonb DEFAULT '{}'::jsonb NOT NULL,
    verification_status text DEFAULT 'unresolved'::text NOT NULL,
    CONSTRAINT locality_aliases_verification_status_check CHECK ((verification_status = ANY (ARRAY['confirmed'::text, 'provisional'::text, 'ambiguous'::text, 'unresolved'::text])))
);
ALTER TABLE ONLY public.locality_aliases ALTER COLUMN alias_id SET (pg_attver=313098952);
ALTER TABLE ONLY public.locality_aliases ALTER COLUMN ac_no SET (pg_attver=313098952);
ALTER TABLE ONLY public.locality_aliases ALTER COLUMN locality_id SET (pg_attver=313098952);
ALTER TABLE ONLY public.locality_aliases ALTER COLUMN raw_name SET (pg_attver=313098952);
ALTER TABLE ONLY public.locality_aliases ALTER COLUMN source_system SET (pg_attver=313098952);
ALTER TABLE ONLY public.locality_aliases ALTER COLUMN source_key SET (pg_attver=313098952);
ALTER TABLE ONLY public.locality_aliases ALTER COLUMN village_code SET (pg_attver=313098952);
ALTER TABLE ONLY public.locality_aliases ALTER COLUMN booth_no SET (pg_attver=313098952);
ALTER TABLE ONLY public.locality_aliases ALTER COLUMN election_year SET (pg_attver=313098952);
ALTER TABLE ONLY public.locality_aliases ALTER COLUMN source_file SET (pg_attver=313098952);
ALTER TABLE ONLY public.locality_aliases ALTER COLUMN evidence SET (pg_attver=313098952);
ALTER TABLE ONLY public.locality_aliases ALTER COLUMN verification_status SET (pg_attver=313098952);


--
-- Name: locality_aliases_alias_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.locality_aliases ALTER COLUMN alias_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.locality_aliases_alias_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: locality_boundary_matches; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.locality_boundary_matches (
    boundary_match_id bigint NOT NULL,
    locality_id bigint,
    alias_id bigint,
    boundary_source_id bigint NOT NULL,
    ac_no bigint NOT NULL,
    candidate_rank integer,
    match_method text NOT NULL,
    similarity_score double precision,
    ac_overlap_fraction double precision,
    verification_status text DEFAULT 'provisional'::text NOT NULL,
    evidence jsonb DEFAULT '{}'::jsonb NOT NULL,
    ac_clipped_geom public.geometry(MultiPolygon,4326),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT locality_boundary_matches_ac_overlap_fraction_check CHECK (((ac_overlap_fraction >= (0)::double precision) AND (ac_overlap_fraction <= (1)::double precision))),
    CONSTRAINT locality_boundary_matches_check CHECK (((locality_id IS NOT NULL) OR (alias_id IS NOT NULL))),
    CONSTRAINT locality_boundary_matches_similarity_score_check CHECK (((similarity_score >= (0)::double precision) AND (similarity_score <= (1)::double precision))),
    CONSTRAINT locality_boundary_matches_verification_status_check CHECK ((verification_status = ANY (ARRAY['confirmed'::text, 'provisional'::text, 'ambiguous'::text, 'rejected'::text, 'unresolved'::text])))
);
ALTER TABLE ONLY public.locality_boundary_matches ALTER COLUMN boundary_match_id SET (pg_attver=313177200);
ALTER TABLE ONLY public.locality_boundary_matches ALTER COLUMN locality_id SET (pg_attver=313177200);
ALTER TABLE ONLY public.locality_boundary_matches ALTER COLUMN alias_id SET (pg_attver=313177200);
ALTER TABLE ONLY public.locality_boundary_matches ALTER COLUMN boundary_source_id SET (pg_attver=313177200);
ALTER TABLE ONLY public.locality_boundary_matches ALTER COLUMN ac_no SET (pg_attver=313177200);
ALTER TABLE ONLY public.locality_boundary_matches ALTER COLUMN candidate_rank SET (pg_attver=313177200);
ALTER TABLE ONLY public.locality_boundary_matches ALTER COLUMN match_method SET (pg_attver=313177200);
ALTER TABLE ONLY public.locality_boundary_matches ALTER COLUMN similarity_score SET (pg_attver=313177200);
ALTER TABLE ONLY public.locality_boundary_matches ALTER COLUMN ac_overlap_fraction SET (pg_attver=313177200);
ALTER TABLE ONLY public.locality_boundary_matches ALTER COLUMN verification_status SET (pg_attver=313177200);
ALTER TABLE ONLY public.locality_boundary_matches ALTER COLUMN evidence SET (pg_attver=313177200);
ALTER TABLE ONLY public.locality_boundary_matches ALTER COLUMN ac_clipped_geom SET (pg_attver=313177200);
ALTER TABLE ONLY public.locality_boundary_matches ALTER COLUMN created_at SET (pg_attver=313177200);


--
-- Name: locality_boundary_matches_boundary_match_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.locality_boundary_matches ALTER COLUMN boundary_match_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.locality_boundary_matches_boundary_match_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: locality_boundary_sources; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.locality_boundary_sources (
    boundary_source_id bigint NOT NULL,
    source_dataset text NOT NULL,
    source_layer text NOT NULL,
    source_feature_id text NOT NULL,
    source_district text,
    source_dist_lgd text,
    source_name text,
    source_village_lgd text,
    source_category text,
    geometry_status text NOT NULL,
    source_crs text,
    source_properties jsonb DEFAULT '{}'::jsonb NOT NULL,
    geom public.geometry(MultiPolygon,4326),
    imported_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT locality_boundary_sources_geometry_status_check CHECK ((geometry_status = ANY (ARRAY['valid'::text, 'invalid'::text, 'empty'::text, 'missing'::text])))
);
ALTER TABLE ONLY public.locality_boundary_sources ALTER COLUMN boundary_source_id SET (pg_attver=313143704);
ALTER TABLE ONLY public.locality_boundary_sources ALTER COLUMN source_dataset SET (pg_attver=313143704);
ALTER TABLE ONLY public.locality_boundary_sources ALTER COLUMN source_layer SET (pg_attver=313143704);
ALTER TABLE ONLY public.locality_boundary_sources ALTER COLUMN source_feature_id SET (pg_attver=313143704);
ALTER TABLE ONLY public.locality_boundary_sources ALTER COLUMN source_district SET (pg_attver=313143704);
ALTER TABLE ONLY public.locality_boundary_sources ALTER COLUMN source_dist_lgd SET (pg_attver=313143704);
ALTER TABLE ONLY public.locality_boundary_sources ALTER COLUMN source_name SET (pg_attver=313143704);
ALTER TABLE ONLY public.locality_boundary_sources ALTER COLUMN source_village_lgd SET (pg_attver=313143704);
ALTER TABLE ONLY public.locality_boundary_sources ALTER COLUMN source_category SET (pg_attver=313143704);
ALTER TABLE ONLY public.locality_boundary_sources ALTER COLUMN geometry_status SET (pg_attver=313143704);
ALTER TABLE ONLY public.locality_boundary_sources ALTER COLUMN source_crs SET (pg_attver=313143704);
ALTER TABLE ONLY public.locality_boundary_sources ALTER COLUMN source_properties SET (pg_attver=313143704);
ALTER TABLE ONLY public.locality_boundary_sources ALTER COLUMN geom SET (pg_attver=313143704);
ALTER TABLE ONLY public.locality_boundary_sources ALTER COLUMN imported_at SET (pg_attver=313143704);


--
-- Name: locality_boundary_sources_boundary_source_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.locality_boundary_sources ALTER COLUMN boundary_source_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.locality_boundary_sources_boundary_source_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: locality_schema_migrations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.locality_schema_migrations (
    version text NOT NULL,
    description text NOT NULL,
    applied_at timestamp with time zone DEFAULT now() NOT NULL
);
ALTER TABLE ONLY public.locality_schema_migrations ALTER COLUMN version SET (pg_attver=282964528);
ALTER TABLE ONLY public.locality_schema_migrations ALTER COLUMN description SET (pg_attver=282964528);
ALTER TABLE ONLY public.locality_schema_migrations ALTER COLUMN applied_at SET (pg_attver=282964528);


--
-- Name: parties; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.parties (
    party_id bigint NOT NULL,
    name text NOT NULL,
    abbreviation text
);
ALTER TABLE ONLY public.parties ALTER COLUMN party_id SET (pg_attver=101593192);
ALTER TABLE ONLY public.parties ALTER COLUMN name SET (pg_attver=101593192);
ALTER TABLE ONLY public.parties ALTER COLUMN abbreviation SET (pg_attver=101593192);


--
-- Name: parties_party_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.parties ALTER COLUMN party_id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.parties_party_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: polling_stations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.polling_stations (
    ps_id bigint NOT NULL,
    ac_no bigint NOT NULL,
    name text NOT NULL,
    location public.geometry(Point,4326)
);
ALTER TABLE ONLY public.polling_stations ALTER COLUMN ps_id SET (pg_attver=101608664);
ALTER TABLE ONLY public.polling_stations ALTER COLUMN ac_no SET (pg_attver=101608664);
ALTER TABLE ONLY public.polling_stations ALTER COLUMN name SET (pg_attver=101608664);
ALTER TABLE ONLY public.polling_stations ALTER COLUMN location SET (pg_attver=101608664);


--
-- Name: polling_stations_ps_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.polling_stations ALTER COLUMN ps_id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.polling_stations_ps_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: problems_pid_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.call ALTER COLUMN cid ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.problems_pid_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: sampark_sutra; Type: TABLE; Schema: public; Owner: -
--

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
ALTER TABLE ONLY public.sampark_sutra ALTER COLUMN sid SET (pg_attver=101627352);
ALTER TABLE ONLY public.sampark_sutra ALTER COLUMN ac_no SET (pg_attver=101627352);
ALTER TABLE ONLY public.sampark_sutra ALTER COLUMN phone SET (pg_attver=101627352);
ALTER TABLE ONLY public.sampark_sutra ALTER COLUMN hashed_password SET (pg_attver=101627352);
ALTER TABLE ONLY public.sampark_sutra ALTER COLUMN salt SET (pg_attver=101627352);
ALTER TABLE ONLY public.sampark_sutra ALTER COLUMN name SET (pg_attver=101627352);
ALTER TABLE ONLY public.sampark_sutra ALTER COLUMN flag SET (pg_attver=101627352);
ALTER TABLE ONLY public.sampark_sutra ALTER COLUMN village_id SET (pg_attver=101627352);
ALTER TABLE ONLY public.sampark_sutra ALTER COLUMN fathers_name SET (pg_attver=101627352);
ALTER TABLE ONLY public.sampark_sutra ALTER COLUMN age SET (pg_attver=101627352);
ALTER TABLE ONLY public.sampark_sutra ALTER COLUMN "EPIC_ID" SET (pg_attver=101627352);
ALTER TABLE ONLY public.sampark_sutra ALTER COLUMN social_media SET (pg_attver=101627352);
ALTER TABLE ONLY public.sampark_sutra ALTER COLUMN caste SET (pg_attver=101627352);


--
-- Name: sampark_sutra_audit_log; Type: TABLE; Schema: public; Owner: -
--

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
ALTER TABLE ONLY public.sampark_sutra_audit_log ALTER COLUMN log_id SET (pg_attver=101640856);
ALTER TABLE ONLY public.sampark_sutra_audit_log ALTER COLUMN sid SET (pg_attver=101640856);
ALTER TABLE ONLY public.sampark_sutra_audit_log ALTER COLUMN action SET (pg_attver=101640856);
ALTER TABLE ONLY public.sampark_sutra_audit_log ALTER COLUMN caller_pid SET (pg_attver=101640856);
ALTER TABLE ONLY public.sampark_sutra_audit_log ALTER COLUMN username SET (pg_attver=101640856);
ALTER TABLE ONLY public.sampark_sutra_audit_log ALTER COLUMN contact_name SET (pg_attver=101640856);
ALTER TABLE ONLY public.sampark_sutra_audit_log ALTER COLUMN contact_phone SET (pg_attver=101640856);
ALTER TABLE ONLY public.sampark_sutra_audit_log ALTER COLUMN ac_no SET (pg_attver=101640856);
ALTER TABLE ONLY public.sampark_sutra_audit_log ALTER COLUMN village_id SET (pg_attver=101640856);
ALTER TABLE ONLY public.sampark_sutra_audit_log ALTER COLUMN details SET (pg_attver=101640856);
ALTER TABLE ONLY public.sampark_sutra_audit_log ALTER COLUMN created_at SET (pg_attver=101640856);


--
-- Name: sampark_sutra_audit_log_log_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.sampark_sutra_audit_log_log_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: sampark_sutra_audit_log_log_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.sampark_sutra_audit_log_log_id_seq OWNED BY public.sampark_sutra_audit_log.log_id;


--
-- Name: sampark_sutra_sid_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.sampark_sutra ALTER COLUMN sid ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.sampark_sutra_sid_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: staging_election_csv; Type: TABLE; Schema: public; Owner: -
--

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
ALTER TABLE ONLY public.staging_election_csv ALTER COLUMN staging_id SET (pg_attver=101662960);
ALTER TABLE ONLY public.staging_election_csv ALTER COLUMN batch_id SET (pg_attver=101662960);
ALTER TABLE ONLY public.staging_election_csv ALTER COLUMN source_file SET (pg_attver=101662960);
ALTER TABLE ONLY public.staging_election_csv ALTER COLUMN ac_no SET (pg_attver=101662960);
ALTER TABLE ONLY public.staging_election_csv ALTER COLUMN ac_name SET (pg_attver=101662960);
ALTER TABLE ONLY public.staging_election_csv ALTER COLUMN booth_no SET (pg_attver=101662960);
ALTER TABLE ONLY public.staging_election_csv ALTER COLUMN village SET (pg_attver=101662960);
ALTER TABLE ONLY public.staging_election_csv ALTER COLUMN station_name_raw SET (pg_attver=101662960);
ALTER TABLE ONLY public.staging_election_csv ALTER COLUMN station_name_norm SET (pg_attver=101662960);
ALTER TABLE ONLY public.staging_election_csv ALTER COLUMN village_confidence SET (pg_attver=101662960);
ALTER TABLE ONLY public.staging_election_csv ALTER COLUMN electors SET (pg_attver=101662960);
ALTER TABLE ONLY public.staging_election_csv ALTER COLUMN votes_polled SET (pg_attver=101662960);
ALTER TABLE ONLY public.staging_election_csv ALTER COLUMN valid_votes SET (pg_attver=101662960);
ALTER TABLE ONLY public.staging_election_csv ALTER COLUMN votes_bjp SET (pg_attver=101662960);
ALTER TABLE ONLY public.staging_election_csv ALTER COLUMN votes_rld SET (pg_attver=101662960);
ALTER TABLE ONLY public.staging_election_csv ALTER COLUMN votes_itemised SET (pg_attver=101662960);
ALTER TABLE ONLY public.staging_election_csv ALTER COLUMN votes_other_nota SET (pg_attver=101662960);
ALTER TABLE ONLY public.staging_election_csv ALTER COLUMN share_bjp SET (pg_attver=101662960);
ALTER TABLE ONLY public.staging_election_csv ALTER COLUMN share_rld SET (pg_attver=101662960);
ALTER TABLE ONLY public.staging_election_csv ALTER COLUMN source_line SET (pg_attver=101662960);


--
-- Name: staging_election_csv_staging_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.staging_election_csv ALTER COLUMN staging_id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.staging_election_csv_staging_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: village_boundaries; Type: TABLE; Schema: public; Owner: -
--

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
ALTER TABLE ONLY public.village_boundaries ALTER COLUMN objectid SET (pg_attver=101682568);
ALTER TABLE ONLY public.village_boundaries ALTER COLUMN village_id SET (pg_attver=101682568);
ALTER TABLE ONLY public.village_boundaries ALTER COLUMN ac_no SET (pg_attver=101682568);
ALTER TABLE ONLY public.village_boundaries ALTER COLUMN district_code SET (pg_attver=101682568);
ALTER TABLE ONLY public.village_boundaries ALTER COLUMN vil_lgd SET (pg_attver=101682568);
ALTER TABLE ONLY public.village_boundaries ALTER COLUMN name SET (pg_attver=101682568);
ALTER TABLE ONLY public.village_boundaries ALTER COLUMN alternate_name SET (pg_attver=101682568);
ALTER TABLE ONLY public.village_boundaries ALTER COLUMN gis_object SET (pg_attver=101682568);
ALTER TABLE ONLY public.village_boundaries ALTER COLUMN source_properties SET (pg_attver=101682568);


--
-- Name: village_boundary_csv_match_review; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.village_boundary_csv_match_review (
    boundary_objectid bigint NOT NULL,
    village_id bigint NOT NULL,
    ac_no bigint NOT NULL,
    boundary_name text NOT NULL,
    alternate_name text,
    vil_lgd bigint,
    source_csv_labels text[] DEFAULT '{}'::text[] NOT NULL,
    source_election_years integer[] DEFAULT '{}'::integer[] NOT NULL,
    booth_count bigint DEFAULT 0 NOT NULL,
    result_booth_count bigint DEFAULT 0 NOT NULL,
    candidate_score real NOT NULL,
    candidate_margin real NOT NULL,
    review_status text DEFAULT 'pending'::text NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);
ALTER TABLE ONLY public.village_boundary_csv_match_review ALTER COLUMN boundary_objectid SET (pg_attver=101694832);
ALTER TABLE ONLY public.village_boundary_csv_match_review ALTER COLUMN village_id SET (pg_attver=101694832);
ALTER TABLE ONLY public.village_boundary_csv_match_review ALTER COLUMN ac_no SET (pg_attver=101694832);
ALTER TABLE ONLY public.village_boundary_csv_match_review ALTER COLUMN boundary_name SET (pg_attver=101694832);
ALTER TABLE ONLY public.village_boundary_csv_match_review ALTER COLUMN alternate_name SET (pg_attver=101694832);
ALTER TABLE ONLY public.village_boundary_csv_match_review ALTER COLUMN vil_lgd SET (pg_attver=101694832);
ALTER TABLE ONLY public.village_boundary_csv_match_review ALTER COLUMN source_csv_labels SET (pg_attver=101694832);
ALTER TABLE ONLY public.village_boundary_csv_match_review ALTER COLUMN source_election_years SET (pg_attver=101694832);
ALTER TABLE ONLY public.village_boundary_csv_match_review ALTER COLUMN booth_count SET (pg_attver=101694832);
ALTER TABLE ONLY public.village_boundary_csv_match_review ALTER COLUMN result_booth_count SET (pg_attver=101694832);
ALTER TABLE ONLY public.village_boundary_csv_match_review ALTER COLUMN candidate_score SET (pg_attver=101694832);
ALTER TABLE ONLY public.village_boundary_csv_match_review ALTER COLUMN candidate_margin SET (pg_attver=101694832);
ALTER TABLE ONLY public.village_boundary_csv_match_review ALTER COLUMN review_status SET (pg_attver=101694832);
ALTER TABLE ONLY public.village_boundary_csv_match_review ALTER COLUMN updated_at SET (pg_attver=101694832);


--
-- Name: village_boundary_village_links; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.village_boundary_village_links (
    boundary_objectid bigint NOT NULL,
    village_id bigint NOT NULL,
    source_csv_labels text[] DEFAULT '{}'::text[] NOT NULL,
    source_election_years integer[] DEFAULT '{}'::integer[] NOT NULL,
    match_method text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);
ALTER TABLE ONLY public.village_boundary_village_links ALTER COLUMN boundary_objectid SET (pg_attver=101715232);
ALTER TABLE ONLY public.village_boundary_village_links ALTER COLUMN village_id SET (pg_attver=101715232);
ALTER TABLE ONLY public.village_boundary_village_links ALTER COLUMN source_csv_labels SET (pg_attver=101715232);
ALTER TABLE ONLY public.village_boundary_village_links ALTER COLUMN source_election_years SET (pg_attver=101715232);
ALTER TABLE ONLY public.village_boundary_village_links ALTER COLUMN match_method SET (pg_attver=101715232);
ALTER TABLE ONLY public.village_boundary_village_links ALTER COLUMN created_at SET (pg_attver=101715232);


--
-- Name: villages; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.villages (
    village_id bigint NOT NULL,
    ac_no bigint NOT NULL,
    name text NOT NULL,
    gis_object public.geometry(MultiPolygon,4326),
    sentiment text,
    village_code text,
    location public.geometry(Point,4326)
);
ALTER TABLE ONLY public.villages ALTER COLUMN village_id SET (pg_attver=101732280);
ALTER TABLE ONLY public.villages ALTER COLUMN ac_no SET (pg_attver=101732280);
ALTER TABLE ONLY public.villages ALTER COLUMN name SET (pg_attver=101732280);
ALTER TABLE ONLY public.villages ALTER COLUMN gis_object SET (pg_attver=101732280);
ALTER TABLE ONLY public.villages ALTER COLUMN sentiment SET (pg_attver=101732280);
ALTER TABLE ONLY public.villages ALTER COLUMN village_code SET (pg_attver=101732280);
ALTER TABLE ONLY public.villages ALTER COLUMN location SET (pg_attver=101732280);


--
-- Name: villages_village_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.villages ALTER COLUMN village_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.villages_village_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: sampark_sutra_audit_log log_id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sampark_sutra_audit_log ALTER COLUMN log_id SET DEFAULT nextval('public.sampark_sutra_audit_log_log_id_seq'::regclass);


--
-- Name: ac ac_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ac
    ADD CONSTRAINT ac_pkey PRIMARY KEY (ac_no);


--
-- Name: booth_locality_assignments booth_locality_assignments_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.booth_locality_assignments
    ADD CONSTRAINT booth_locality_assignments_pkey PRIMARY KEY (booth_id);


--
-- Name: booth_results booth_results_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.booth_results
    ADD CONSTRAINT booth_results_pkey PRIMARY KEY (booth_id);


--
-- Name: call_centre_user call_centre_user_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.call_centre_user
    ADD CONSTRAINT call_centre_user_pkey PRIMARY KEY (pid);


--
-- Name: call_centre_user call_centre_user_username_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.call_centre_user
    ADD CONSTRAINT call_centre_user_username_key UNIQUE (username);


--
-- Name: call call_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.call
    ADD CONSTRAINT call_pkey PRIMARY KEY (cid);


--
-- Name: candidates candidates_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.candidates
    ADD CONSTRAINT candidates_pkey PRIMARY KEY (candidate_id);


--
-- Name: districts districts_district_lgd_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.districts
    ADD CONSTRAINT districts_district_lgd_key UNIQUE (district_lgd);


--
-- Name: districts districts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.districts
    ADD CONSTRAINT districts_pkey PRIMARY KEY (district_code);


--
-- Name: election_booths election_booths_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.election_booths
    ADD CONSTRAINT election_booths_pkey PRIMARY KEY (booth_id);


--
-- Name: election_candidates election_candidates_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.election_candidates
    ADD CONSTRAINT election_candidates_pkey PRIMARY KEY (election_id, ac_no, candidate_id);


--
-- Name: elections elections_election_year_election_type_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.elections
    ADD CONSTRAINT elections_election_year_election_type_key UNIQUE (election_year, election_type);


--
-- Name: elections elections_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.elections
    ADD CONSTRAINT elections_pkey PRIMARY KEY (election_id);


--
-- Name: import_batches import_batches_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.import_batches
    ADD CONSTRAINT import_batches_pkey PRIMARY KEY (batch_id);


--
-- Name: localities localities_legacy_village_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.localities
    ADD CONSTRAINT localities_legacy_village_id_key UNIQUE (legacy_village_id);


--
-- Name: localities localities_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.localities
    ADD CONSTRAINT localities_pkey PRIMARY KEY (locality_id);


--
-- Name: localities localities_source_system_source_key_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.localities
    ADD CONSTRAINT localities_source_system_source_key_key UNIQUE (source_system, source_key);


--
-- Name: locality_aliases locality_aliases_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.locality_aliases
    ADD CONSTRAINT locality_aliases_pkey PRIMARY KEY (alias_id);


--
-- Name: locality_aliases locality_aliases_source_system_source_key_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.locality_aliases
    ADD CONSTRAINT locality_aliases_source_system_source_key_key UNIQUE (source_system, source_key);


--
-- Name: locality_boundary_matches locality_boundary_matches_locality_id_boundary_source_id_ac_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.locality_boundary_matches
    ADD CONSTRAINT locality_boundary_matches_locality_id_boundary_source_id_ac_key UNIQUE (locality_id, boundary_source_id, ac_no, match_method);


--
-- Name: locality_boundary_matches locality_boundary_matches_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.locality_boundary_matches
    ADD CONSTRAINT locality_boundary_matches_pkey PRIMARY KEY (boundary_match_id);


--
-- Name: locality_boundary_sources locality_boundary_sources_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.locality_boundary_sources
    ADD CONSTRAINT locality_boundary_sources_pkey PRIMARY KEY (boundary_source_id);


--
-- Name: locality_boundary_sources locality_boundary_sources_source_dataset_source_layer_sourc_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.locality_boundary_sources
    ADD CONSTRAINT locality_boundary_sources_source_dataset_source_layer_sourc_key UNIQUE (source_dataset, source_layer, source_feature_id);


--
-- Name: locality_schema_migrations locality_schema_migrations_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.locality_schema_migrations
    ADD CONSTRAINT locality_schema_migrations_pkey PRIMARY KEY (version);


--
-- Name: parties parties_abbreviation_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.parties
    ADD CONSTRAINT parties_abbreviation_key UNIQUE (abbreviation);


--
-- Name: parties parties_name_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.parties
    ADD CONSTRAINT parties_name_key UNIQUE (name);


--
-- Name: parties parties_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.parties
    ADD CONSTRAINT parties_pkey PRIMARY KEY (party_id);


--
-- Name: polling_stations polling_stations_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.polling_stations
    ADD CONSTRAINT polling_stations_pkey PRIMARY KEY (ps_id);


--
-- Name: sampark_sutra_audit_log sampark_sutra_audit_log_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sampark_sutra_audit_log
    ADD CONSTRAINT sampark_sutra_audit_log_pkey PRIMARY KEY (log_id);


--
-- Name: sampark_sutra sampark_sutra_phone_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sampark_sutra
    ADD CONSTRAINT sampark_sutra_phone_key UNIQUE (phone);


--
-- Name: sampark_sutra sampark_sutra_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sampark_sutra
    ADD CONSTRAINT sampark_sutra_pkey PRIMARY KEY (sid);


--
-- Name: staging_election_csv staging_election_csv_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.staging_election_csv
    ADD CONSTRAINT staging_election_csv_pkey PRIMARY KEY (staging_id);


--
-- Name: polling_stations uq_polling_station_ac_name; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.polling_stations
    ADD CONSTRAINT uq_polling_station_ac_name UNIQUE (ac_no, name);


--
-- Name: villages uq_village_ac_name; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.villages
    ADD CONSTRAINT uq_village_ac_name UNIQUE (ac_no, name);


--
-- Name: village_boundaries village_boundaries_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.village_boundaries
    ADD CONSTRAINT village_boundaries_pkey PRIMARY KEY (objectid);


--
-- Name: village_boundary_csv_match_review village_boundary_csv_match_review_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.village_boundary_csv_match_review
    ADD CONSTRAINT village_boundary_csv_match_review_pkey PRIMARY KEY (boundary_objectid, village_id);


--
-- Name: village_boundary_village_links village_boundary_village_links_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.village_boundary_village_links
    ADD CONSTRAINT village_boundary_village_links_pkey PRIMARY KEY (boundary_objectid, village_id);


--
-- Name: villages villages_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.villages
    ADD CONSTRAINT villages_pkey PRIMARY KEY (village_id);


--
-- Name: ac_gis_boundary_gix; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ac_gis_boundary_gix ON public.ac USING gist (gis_boundary);


--
-- Name: booth_locality_assignments_locality_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX booth_locality_assignments_locality_idx ON public.booth_locality_assignments USING btree (locality_id, verification_status);


--
-- Name: call_area_date_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX call_area_date_idx ON public.call USING btree (ac_no, created_at DESC);


--
-- Name: call_provider_call_id_key; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX call_provider_call_id_key ON public.call USING btree (provider, provider_call_id) WHERE (provider_call_id IS NOT NULL);


--
-- Name: call_village_date_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX call_village_date_idx ON public.call USING btree (village_id, created_at DESC) WHERE (village_id IS NOT NULL);


--
-- Name: districts_gis_boundary_gix; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX districts_gis_boundary_gix ON public.districts USING gist (gis_boundary);


--
-- Name: idx_ac_boundary; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_ac_boundary ON public.ac USING gist (gis_boundary);


--
-- Name: idx_booths_election_ac; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_booths_election_ac ON public.election_booths USING btree (election_id, ac_no);


--
-- Name: idx_call_caller_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_call_caller_created_at ON public.call USING btree (caller_pid, created_at DESC) WHERE (caller_pid IS NOT NULL);


--
-- Name: idx_call_response_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_call_response_status ON public.call USING btree (response_status) WHERE (response_status IS NOT NULL);


--
-- Name: idx_call_sid_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_call_sid_created_at ON public.call USING btree (sid, created_at DESC, cid DESC);


--
-- Name: idx_problems_ac; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_problems_ac ON public.call USING btree (ac_no);


--
-- Name: idx_problems_location; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_problems_location ON public.call USING gist (location);


--
-- Name: idx_ss_audit_action; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_ss_audit_action ON public.sampark_sutra_audit_log USING btree (action);


--
-- Name: idx_ss_audit_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_ss_audit_created ON public.sampark_sutra_audit_log USING btree (created_at DESC);


--
-- Name: idx_ss_audit_sid; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_ss_audit_sid ON public.sampark_sutra_audit_log USING btree (sid);


--
-- Name: idx_stations_ac; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_stations_ac ON public.polling_stations USING btree (ac_no);


--
-- Name: idx_village_boundary_village_links_village; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_village_boundary_village_links_village ON public.village_boundary_village_links USING btree (village_id);


--
-- Name: idx_villages_ac; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_villages_ac ON public.villages USING btree (ac_no);


--
-- Name: idx_villages_geometry; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_villages_geometry ON public.villages USING gist (gis_object);


--
-- Name: idx_villages_location; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_villages_location ON public.villages USING gist (location);


--
-- Name: localities_ac_type_status_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX localities_ac_type_status_idx ON public.localities USING btree (ac_no, locality_type, resolution_status);


--
-- Name: localities_name_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX localities_name_idx ON public.localities USING btree (lower(canonical_name));


--
-- Name: locality_aliases_ac_raw_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX locality_aliases_ac_raw_idx ON public.locality_aliases USING btree (ac_no, lower(raw_name));


--
-- Name: locality_aliases_locality_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX locality_aliases_locality_idx ON public.locality_aliases USING btree (locality_id);


--
-- Name: locality_boundary_matches_ac_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX locality_boundary_matches_ac_idx ON public.locality_boundary_matches USING btree (ac_no, verification_status);


--
-- Name: locality_boundary_matches_clip_gix; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX locality_boundary_matches_clip_gix ON public.locality_boundary_matches USING gist (ac_clipped_geom);


--
-- Name: locality_boundary_matches_locality_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX locality_boundary_matches_locality_idx ON public.locality_boundary_matches USING btree (locality_id, verification_status);


--
-- Name: locality_boundary_sources_geom_gix; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX locality_boundary_sources_geom_gix ON public.locality_boundary_sources USING gist (geom);


--
-- Name: locality_boundary_sources_name_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX locality_boundary_sources_name_idx ON public.locality_boundary_sources USING btree (lower(source_name));


--
-- Name: uq_election_booth_source_row; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_election_booth_source_row ON public.election_booths USING btree (election_id, ac_no, source_file, source_line) WHERE ((source_file IS NOT NULL) AND (source_line IS NOT NULL));


--
-- Name: uq_villages_village_code; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_villages_village_code ON public.villages USING btree (village_code) WHERE (village_code IS NOT NULL);


--
-- Name: village_boundaries_ac_no_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX village_boundaries_ac_no_idx ON public.village_boundaries USING btree (ac_no);


--
-- Name: village_boundaries_district_code_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX village_boundaries_district_code_idx ON public.village_boundaries USING btree (district_code);


--
-- Name: village_boundaries_gis_object_gix; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX village_boundaries_gis_object_gix ON public.village_boundaries USING gist (gis_object);


--
-- Name: ac ac_district_code_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ac
    ADD CONSTRAINT ac_district_code_fkey FOREIGN KEY (district_code) REFERENCES public.districts(district_code);


--
-- Name: booth_locality_assignments booth_locality_assignments_alias_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.booth_locality_assignments
    ADD CONSTRAINT booth_locality_assignments_alias_id_fkey FOREIGN KEY (alias_id) REFERENCES public.locality_aliases(alias_id) ON DELETE RESTRICT;


--
-- Name: booth_locality_assignments booth_locality_assignments_booth_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.booth_locality_assignments
    ADD CONSTRAINT booth_locality_assignments_booth_id_fkey FOREIGN KEY (booth_id) REFERENCES public.election_booths(booth_id) ON DELETE RESTRICT;


--
-- Name: booth_locality_assignments booth_locality_assignments_locality_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.booth_locality_assignments
    ADD CONSTRAINT booth_locality_assignments_locality_id_fkey FOREIGN KEY (locality_id) REFERENCES public.localities(locality_id) ON DELETE RESTRICT;


--
-- Name: booth_results booth_results_booth_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.booth_results
    ADD CONSTRAINT booth_results_booth_id_fkey FOREIGN KEY (booth_id) REFERENCES public.election_booths(booth_id);


--
-- Name: call call_caller_pid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.call
    ADD CONSTRAINT call_caller_pid_fkey FOREIGN KEY (caller_pid) REFERENCES public.call_centre_user(pid);


--
-- Name: call call_village_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.call
    ADD CONSTRAINT call_village_id_fkey FOREIGN KEY (village_id) REFERENCES public.villages(village_id);


--
-- Name: candidates candidates_party_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.candidates
    ADD CONSTRAINT candidates_party_id_fkey FOREIGN KEY (party_id) REFERENCES public.parties(party_id);


--
-- Name: election_booths election_booths_ac_no_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.election_booths
    ADD CONSTRAINT election_booths_ac_no_fkey FOREIGN KEY (ac_no) REFERENCES public.ac(ac_no);


--
-- Name: election_booths election_booths_election_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.election_booths
    ADD CONSTRAINT election_booths_election_id_fkey FOREIGN KEY (election_id) REFERENCES public.elections(election_id);


--
-- Name: election_booths election_booths_ps_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.election_booths
    ADD CONSTRAINT election_booths_ps_id_fkey FOREIGN KEY (ps_id) REFERENCES public.polling_stations(ps_id);


--
-- Name: election_booths election_booths_village_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.election_booths
    ADD CONSTRAINT election_booths_village_id_fkey FOREIGN KEY (village_id) REFERENCES public.villages(village_id);


--
-- Name: election_candidates election_candidates_ac_no_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.election_candidates
    ADD CONSTRAINT election_candidates_ac_no_fkey FOREIGN KEY (ac_no) REFERENCES public.ac(ac_no);


--
-- Name: election_candidates election_candidates_candidate_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.election_candidates
    ADD CONSTRAINT election_candidates_candidate_id_fkey FOREIGN KEY (candidate_id) REFERENCES public.candidates(candidate_id);


--
-- Name: election_candidates election_candidates_election_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.election_candidates
    ADD CONSTRAINT election_candidates_election_id_fkey FOREIGN KEY (election_id) REFERENCES public.elections(election_id);


--
-- Name: import_batches import_batches_election_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.import_batches
    ADD CONSTRAINT import_batches_election_id_fkey FOREIGN KEY (election_id) REFERENCES public.elections(election_id);


--
-- Name: localities localities_ac_no_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.localities
    ADD CONSTRAINT localities_ac_no_fkey FOREIGN KEY (ac_no) REFERENCES public.ac(ac_no) ON DELETE RESTRICT;


--
-- Name: localities localities_legacy_village_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.localities
    ADD CONSTRAINT localities_legacy_village_id_fkey FOREIGN KEY (legacy_village_id) REFERENCES public.villages(village_id) ON DELETE RESTRICT;


--
-- Name: locality_aliases locality_aliases_ac_no_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.locality_aliases
    ADD CONSTRAINT locality_aliases_ac_no_fkey FOREIGN KEY (ac_no) REFERENCES public.ac(ac_no) ON DELETE RESTRICT;


--
-- Name: locality_aliases locality_aliases_locality_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.locality_aliases
    ADD CONSTRAINT locality_aliases_locality_id_fkey FOREIGN KEY (locality_id) REFERENCES public.localities(locality_id) ON DELETE RESTRICT;


--
-- Name: locality_boundary_matches locality_boundary_matches_ac_no_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.locality_boundary_matches
    ADD CONSTRAINT locality_boundary_matches_ac_no_fkey FOREIGN KEY (ac_no) REFERENCES public.ac(ac_no) ON DELETE RESTRICT;


--
-- Name: locality_boundary_matches locality_boundary_matches_alias_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.locality_boundary_matches
    ADD CONSTRAINT locality_boundary_matches_alias_id_fkey FOREIGN KEY (alias_id) REFERENCES public.locality_aliases(alias_id) ON DELETE RESTRICT;


--
-- Name: locality_boundary_matches locality_boundary_matches_boundary_source_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.locality_boundary_matches
    ADD CONSTRAINT locality_boundary_matches_boundary_source_id_fkey FOREIGN KEY (boundary_source_id) REFERENCES public.locality_boundary_sources(boundary_source_id) ON DELETE RESTRICT;


--
-- Name: locality_boundary_matches locality_boundary_matches_locality_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.locality_boundary_matches
    ADD CONSTRAINT locality_boundary_matches_locality_id_fkey FOREIGN KEY (locality_id) REFERENCES public.localities(locality_id) ON DELETE RESTRICT;


--
-- Name: polling_stations polling_stations_ac_no_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.polling_stations
    ADD CONSTRAINT polling_stations_ac_no_fkey FOREIGN KEY (ac_no) REFERENCES public.ac(ac_no);


--
-- Name: call problems_ac_no_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.call
    ADD CONSTRAINT problems_ac_no_fkey FOREIGN KEY (ac_no) REFERENCES public.ac(ac_no);


--
-- Name: call problems_sid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.call
    ADD CONSTRAINT problems_sid_fkey FOREIGN KEY (sid) REFERENCES public.sampark_sutra(sid) ON DELETE SET NULL;


--
-- Name: sampark_sutra sampark_sutra_ac_no_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sampark_sutra
    ADD CONSTRAINT sampark_sutra_ac_no_fkey FOREIGN KEY (ac_no) REFERENCES public.ac(ac_no);


--
-- Name: staging_election_csv staging_election_csv_batch_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.staging_election_csv
    ADD CONSTRAINT staging_election_csv_batch_id_fkey FOREIGN KEY (batch_id) REFERENCES public.import_batches(batch_id);


--
-- Name: village_boundaries village_boundaries_ac_no_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.village_boundaries
    ADD CONSTRAINT village_boundaries_ac_no_fkey FOREIGN KEY (ac_no) REFERENCES public.ac(ac_no);


--
-- Name: village_boundaries village_boundaries_district_code_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.village_boundaries
    ADD CONSTRAINT village_boundaries_district_code_fkey FOREIGN KEY (district_code) REFERENCES public.districts(district_code);


--
-- Name: village_boundaries village_boundaries_village_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.village_boundaries
    ADD CONSTRAINT village_boundaries_village_id_fkey FOREIGN KEY (village_id) REFERENCES public.villages(village_id);


--
-- Name: village_boundary_csv_match_review village_boundary_csv_match_review_boundary_objectid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.village_boundary_csv_match_review
    ADD CONSTRAINT village_boundary_csv_match_review_boundary_objectid_fkey FOREIGN KEY (boundary_objectid) REFERENCES public.village_boundaries(objectid) ON DELETE CASCADE;


--
-- Name: village_boundary_csv_match_review village_boundary_csv_match_review_village_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.village_boundary_csv_match_review
    ADD CONSTRAINT village_boundary_csv_match_review_village_id_fkey FOREIGN KEY (village_id) REFERENCES public.villages(village_id) ON DELETE CASCADE;


--
-- Name: village_boundary_village_links village_boundary_village_links_boundary_objectid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.village_boundary_village_links
    ADD CONSTRAINT village_boundary_village_links_boundary_objectid_fkey FOREIGN KEY (boundary_objectid) REFERENCES public.village_boundaries(objectid) ON DELETE CASCADE;


--
-- Name: village_boundary_village_links village_boundary_village_links_village_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.village_boundary_village_links
    ADD CONSTRAINT village_boundary_village_links_village_id_fkey FOREIGN KEY (village_id) REFERENCES public.villages(village_id) ON DELETE CASCADE;


--
-- Name: sampark_sutra village_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sampark_sutra
    ADD CONSTRAINT village_id FOREIGN KEY (village_id) REFERENCES public.villages(village_id);


--
-- Name: villages villages_ac_no_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.villages
    ADD CONSTRAINT villages_ac_no_fkey FOREIGN KEY (ac_no) REFERENCES public.ac(ac_no);


--
-- Name: ac; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.ac ENABLE ROW LEVEL SECURITY;

--
-- Name: booth_locality_assignments; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.booth_locality_assignments ENABLE ROW LEVEL SECURITY;

--
-- Name: booth_results; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.booth_results ENABLE ROW LEVEL SECURITY;

--
-- Name: call; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.call ENABLE ROW LEVEL SECURITY;

--
-- Name: call_centre_user; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.call_centre_user ENABLE ROW LEVEL SECURITY;

--
-- Name: candidates; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.candidates ENABLE ROW LEVEL SECURITY;

--
-- Name: districts; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.districts ENABLE ROW LEVEL SECURITY;

--
-- Name: election_booths; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.election_booths ENABLE ROW LEVEL SECURITY;

--
-- Name: election_candidates; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.election_candidates ENABLE ROW LEVEL SECURITY;

--
-- Name: elections; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.elections ENABLE ROW LEVEL SECURITY;

--
-- Name: import_batches; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.import_batches ENABLE ROW LEVEL SECURITY;

--
-- Name: localities; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.localities ENABLE ROW LEVEL SECURITY;

--
-- Name: locality_aliases; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.locality_aliases ENABLE ROW LEVEL SECURITY;

--
-- Name: locality_boundary_matches; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.locality_boundary_matches ENABLE ROW LEVEL SECURITY;

--
-- Name: locality_boundary_sources; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.locality_boundary_sources ENABLE ROW LEVEL SECURITY;

--
-- Name: locality_schema_migrations; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.locality_schema_migrations ENABLE ROW LEVEL SECURITY;

--
-- Name: parties; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.parties ENABLE ROW LEVEL SECURITY;

--
-- Name: polling_stations; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.polling_stations ENABLE ROW LEVEL SECURITY;

--
-- Name: sampark_sutra; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.sampark_sutra ENABLE ROW LEVEL SECURITY;

--
-- Name: sampark_sutra_audit_log; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.sampark_sutra_audit_log ENABLE ROW LEVEL SECURITY;

--
-- Name: staging_election_csv; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.staging_election_csv ENABLE ROW LEVEL SECURITY;

--
-- Name: village_boundaries; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.village_boundaries ENABLE ROW LEVEL SECURITY;

--
-- Name: village_boundary_csv_match_review; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.village_boundary_csv_match_review ENABLE ROW LEVEL SECURITY;

--
-- Name: village_boundary_village_links; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.village_boundary_village_links ENABLE ROW LEVEL SECURITY;

--
-- Name: villages; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public.villages ENABLE ROW LEVEL SECURITY;

--
-- PostgreSQL database dump complete
--


