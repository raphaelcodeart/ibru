-- IBRU: struttura del database (solo schema, nessun dato).
-- Generato da scripts/dump-schema.sh il 2026-12-02T23:48Z, migrazione Alembic: 0004
-- Riferimento/modello: in un'installazione normale lo schema lo crea Alembic all'avvio.
-- Uso manuale su database VUOTO: psql -U ibru -d ibru -f db/schema.sql

--
-- PostgreSQL database dump
--


-- Dumped from database version 16.16
-- Dumped by pg_dump version 16.16

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: alembic_version; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.alembic_version (
    version_num character varying(32) NOT NULL
);


--
-- Name: audit_log; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.audit_log (
    id bigint NOT NULL,
    user_id integer,
    action character varying(64) NOT NULL,
    entity character varying(32) NOT NULL,
    entity_id character varying(64) NOT NULL,
    detail jsonb NOT NULL,
    ip character varying(64) NOT NULL,
    created_at timestamp with time zone NOT NULL
);


--
-- Name: audit_log_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.audit_log_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: audit_log_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.audit_log_id_seq OWNED BY public.audit_log.id;


--
-- Name: clients; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.clients (
    id integer NOT NULL,
    code character varying(16) NOT NULL,
    first_name character varying(100) NOT NULL,
    last_name character varying(100) NOT NULL,
    company_name character varying(200) NOT NULL,
    tax_code character varying(32) NOT NULL,
    email character varying(254) NOT NULL,
    phone character varying(40) NOT NULL,
    iban character varying(34) NOT NULL,
    loss_cents bigint NOT NULL,
    tentrade_ref character varying(100) NOT NULL,
    notes text NOT NULL,
    active boolean NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    password_hash character varying(255),
    registered_at timestamp with time zone,
    last_login_at timestamp with time zone,
    session_epoch integer DEFAULT 0 NOT NULL,
    failed_logins integer DEFAULT 0 NOT NULL,
    locked_until timestamp with time zone,
    mamify_id character varying(64),
    mamify_invite_code character varying(64) DEFAULT ''::character varying NOT NULL,
    mamify_email_verified boolean DEFAULT false NOT NULL,
    CONSTRAINT ck_clients_loss_non_negative CHECK ((loss_cents >= 0))
);


--
-- Name: clients_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.clients_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: clients_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.clients_id_seq OWNED BY public.clients.id;


--
-- Name: distribution_lines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.distribution_lines (
    id integer NOT NULL,
    distribution_id integer NOT NULL,
    client_id integer NOT NULL,
    units integer NOT NULL,
    amount_cents bigint NOT NULL
);


--
-- Name: distribution_lines_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.distribution_lines_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: distribution_lines_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.distribution_lines_id_seq OWNED BY public.distribution_lines.id;


--
-- Name: distributions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.distributions (
    id integer NOT NULL,
    period date NOT NULL,
    profit_cents bigint NOT NULL,
    carry_in_cents bigint NOT NULL,
    distributable_cents bigint NOT NULL,
    total_units integer NOT NULL,
    unit_value numeric(20,6) NOT NULL,
    distributed_cents bigint NOT NULL,
    residual_cents bigint NOT NULL,
    status character varying(16) NOT NULL,
    note text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    created_by integer,
    confirmed_at timestamp with time zone,
    confirmed_by integer,
    cancelled_at timestamp with time zone,
    cancelled_by integer,
    cancel_reason text NOT NULL,
    CONSTRAINT ck_distributions_profit_positive CHECK ((profit_cents > 0)),
    CONSTRAINT ck_distributions_status CHECK (((status)::text = ANY (ARRAY[('BOZZA'::character varying)::text, ('CONFERMATA'::character varying)::text, ('ANNULLATA'::character varying)::text])))
);


--
-- Name: distributions_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.distributions_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: distributions_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.distributions_id_seq OWNED BY public.distributions.id;


--
-- Name: ledger_entries; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.ledger_entries (
    id integer NOT NULL,
    client_id integer NOT NULL,
    kind character varying(16) NOT NULL,
    amount_cents bigint NOT NULL,
    distribution_id integer,
    payout_id integer,
    description text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    created_by integer,
    CONSTRAINT ck_ledger_entries_amount_non_zero CHECK ((amount_cents <> 0)),
    CONSTRAINT ck_ledger_entries_kind CHECK (((kind)::text = ANY (ARRAY[('ACCREDITO'::character varying)::text, ('PAGAMENTO'::character varying)::text, ('STORNO'::character varying)::text, ('RETTIFICA'::character varying)::text])))
);


--
-- Name: ledger_entries_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.ledger_entries_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: ledger_entries_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.ledger_entries_id_seq OWNED BY public.ledger_entries.id;


--
-- Name: payouts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.payouts (
    id integer NOT NULL,
    client_id integer NOT NULL,
    amount_cents bigint NOT NULL,
    paid_on date NOT NULL,
    method character varying(16) NOT NULL,
    reference character varying(140) NOT NULL,
    iban character varying(34) NOT NULL,
    note text NOT NULL,
    status character varying(16) NOT NULL,
    created_at timestamp with time zone NOT NULL,
    created_by integer,
    cancelled_at timestamp with time zone,
    cancel_reason text NOT NULL,
    CONSTRAINT ck_payouts_amount_positive CHECK ((amount_cents > 0)),
    CONSTRAINT ck_payouts_method CHECK (((method)::text = ANY (ARRAY[('BONIFICO'::character varying)::text, ('ALTRO'::character varying)::text]))),
    CONSTRAINT ck_payouts_status CHECK (((status)::text = ANY (ARRAY[('ESEGUITO'::character varying)::text, ('ANNULLATO'::character varying)::text])))
);


--
-- Name: payouts_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.payouts_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: payouts_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.payouts_id_seq OWNED BY public.payouts.id;


--
-- Name: settings; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.settings (
    key character varying(64) NOT NULL,
    value text NOT NULL
);


--
-- Name: unit_assignments; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.unit_assignments (
    id integer NOT NULL,
    client_id integer NOT NULL,
    units integer NOT NULL,
    kind character varying(16) NOT NULL,
    reason text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    created_by integer,
    CONSTRAINT ck_unit_assignments_kind CHECK (((kind)::text = ANY (ARRAY[('ASSEGNAZIONE'::character varying)::text, ('RETTIFICA'::character varying)::text, ('REVOCA'::character varying)::text]))),
    CONSTRAINT ck_unit_assignments_units_non_zero CHECK ((units <> 0))
);


--
-- Name: unit_assignments_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.unit_assignments_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: unit_assignments_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.unit_assignments_id_seq OWNED BY public.unit_assignments.id;


--
-- Name: users; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.users (
    id integer NOT NULL,
    email character varying(254) NOT NULL,
    name character varying(120) NOT NULL,
    password_hash character varying(255) NOT NULL,
    role character varying(16) NOT NULL,
    active boolean NOT NULL,
    failed_logins integer NOT NULL,
    locked_until timestamp with time zone,
    last_login_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL,
    session_epoch integer DEFAULT 0 NOT NULL,
    CONSTRAINT ck_users_role CHECK (((role)::text = ANY (ARRAY[('admin'::character varying)::text, ('viewer'::character varying)::text])))
);


--
-- Name: users_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.users_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: users_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.users_id_seq OWNED BY public.users.id;


--
-- Name: audit_log id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.audit_log ALTER COLUMN id SET DEFAULT nextval('public.audit_log_id_seq'::regclass);


--
-- Name: clients id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.clients ALTER COLUMN id SET DEFAULT nextval('public.clients_id_seq'::regclass);


--
-- Name: distribution_lines id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.distribution_lines ALTER COLUMN id SET DEFAULT nextval('public.distribution_lines_id_seq'::regclass);


--
-- Name: distributions id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.distributions ALTER COLUMN id SET DEFAULT nextval('public.distributions_id_seq'::regclass);


--
-- Name: ledger_entries id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ledger_entries ALTER COLUMN id SET DEFAULT nextval('public.ledger_entries_id_seq'::regclass);


--
-- Name: payouts id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.payouts ALTER COLUMN id SET DEFAULT nextval('public.payouts_id_seq'::regclass);


--
-- Name: unit_assignments id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.unit_assignments ALTER COLUMN id SET DEFAULT nextval('public.unit_assignments_id_seq'::regclass);


--
-- Name: users id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.users ALTER COLUMN id SET DEFAULT nextval('public.users_id_seq'::regclass);


--
-- Name: alembic_version alembic_version_pkc; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.alembic_version
    ADD CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num);


--
-- Name: audit_log pk_audit_log; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.audit_log
    ADD CONSTRAINT pk_audit_log PRIMARY KEY (id);


--
-- Name: clients pk_clients; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.clients
    ADD CONSTRAINT pk_clients PRIMARY KEY (id);


--
-- Name: distribution_lines pk_distribution_lines; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.distribution_lines
    ADD CONSTRAINT pk_distribution_lines PRIMARY KEY (id);


--
-- Name: distributions pk_distributions; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.distributions
    ADD CONSTRAINT pk_distributions PRIMARY KEY (id);


--
-- Name: ledger_entries pk_ledger_entries; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ledger_entries
    ADD CONSTRAINT pk_ledger_entries PRIMARY KEY (id);


--
-- Name: payouts pk_payouts; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.payouts
    ADD CONSTRAINT pk_payouts PRIMARY KEY (id);


--
-- Name: settings pk_settings; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.settings
    ADD CONSTRAINT pk_settings PRIMARY KEY (key);


--
-- Name: unit_assignments pk_unit_assignments; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.unit_assignments
    ADD CONSTRAINT pk_unit_assignments PRIMARY KEY (id);


--
-- Name: users pk_users; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT pk_users PRIMARY KEY (id);


--
-- Name: clients uq_clients_code; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.clients
    ADD CONSTRAINT uq_clients_code UNIQUE (code);


--
-- Name: distribution_lines uq_distribution_lines_dist_client; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.distribution_lines
    ADD CONSTRAINT uq_distribution_lines_dist_client UNIQUE (distribution_id, client_id);


--
-- Name: users uq_users_email; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT uq_users_email UNIQUE (email);


--
-- Name: ix_audit_log_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_audit_log_created_at ON public.audit_log USING btree (created_at);


--
-- Name: ix_clients_email; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_clients_email ON public.clients USING btree (email);


--
-- Name: ix_clients_tax_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_clients_tax_code ON public.clients USING btree (tax_code);


--
-- Name: ix_distribution_lines_client_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_distribution_lines_client_id ON public.distribution_lines USING btree (client_id);


--
-- Name: ix_distribution_lines_distribution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_distribution_lines_distribution_id ON public.distribution_lines USING btree (distribution_id);


--
-- Name: ix_ledger_entries_client_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ledger_entries_client_id ON public.ledger_entries USING btree (client_id);


--
-- Name: ix_ledger_entries_distribution_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ledger_entries_distribution_id ON public.ledger_entries USING btree (distribution_id);


--
-- Name: ix_ledger_entries_payout_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ledger_entries_payout_id ON public.ledger_entries USING btree (payout_id);


--
-- Name: ix_payouts_client_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_payouts_client_id ON public.payouts USING btree (client_id);


--
-- Name: ix_unit_assignments_client_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_unit_assignments_client_id ON public.unit_assignments USING btree (client_id);


--
-- Name: uq_clients_login_email; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_clients_login_email ON public.clients USING btree (lower((email)::text)) WHERE (password_hash IS NOT NULL);


--
-- Name: uq_clients_mamify_id; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_clients_mamify_id ON public.clients USING btree (mamify_id) WHERE (mamify_id IS NOT NULL);


--
-- Name: uq_distributions_period_live; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_distributions_period_live ON public.distributions USING btree (period) WHERE ((status)::text <> 'ANNULLATA'::text);


--
-- Name: uq_ledger_credit_once; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_ledger_credit_once ON public.ledger_entries USING btree (distribution_id, client_id) WHERE ((kind)::text = 'ACCREDITO'::text);


--
-- Name: uq_ledger_payout_once; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_ledger_payout_once ON public.ledger_entries USING btree (payout_id) WHERE ((kind)::text = 'PAGAMENTO'::text);


--
-- Name: audit_log fk_audit_log_user_id_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.audit_log
    ADD CONSTRAINT fk_audit_log_user_id_users FOREIGN KEY (user_id) REFERENCES public.users(id);


--
-- Name: distribution_lines fk_distribution_lines_client_id_clients; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.distribution_lines
    ADD CONSTRAINT fk_distribution_lines_client_id_clients FOREIGN KEY (client_id) REFERENCES public.clients(id) ON DELETE RESTRICT;


--
-- Name: distribution_lines fk_distribution_lines_distribution_id_distributions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.distribution_lines
    ADD CONSTRAINT fk_distribution_lines_distribution_id_distributions FOREIGN KEY (distribution_id) REFERENCES public.distributions(id) ON DELETE CASCADE;


--
-- Name: distributions fk_distributions_cancelled_by_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.distributions
    ADD CONSTRAINT fk_distributions_cancelled_by_users FOREIGN KEY (cancelled_by) REFERENCES public.users(id);


--
-- Name: distributions fk_distributions_confirmed_by_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.distributions
    ADD CONSTRAINT fk_distributions_confirmed_by_users FOREIGN KEY (confirmed_by) REFERENCES public.users(id);


--
-- Name: distributions fk_distributions_created_by_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.distributions
    ADD CONSTRAINT fk_distributions_created_by_users FOREIGN KEY (created_by) REFERENCES public.users(id);


--
-- Name: ledger_entries fk_ledger_entries_client_id_clients; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ledger_entries
    ADD CONSTRAINT fk_ledger_entries_client_id_clients FOREIGN KEY (client_id) REFERENCES public.clients(id) ON DELETE RESTRICT;


--
-- Name: ledger_entries fk_ledger_entries_created_by_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ledger_entries
    ADD CONSTRAINT fk_ledger_entries_created_by_users FOREIGN KEY (created_by) REFERENCES public.users(id);


--
-- Name: ledger_entries fk_ledger_entries_distribution_id_distributions; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ledger_entries
    ADD CONSTRAINT fk_ledger_entries_distribution_id_distributions FOREIGN KEY (distribution_id) REFERENCES public.distributions(id);


--
-- Name: ledger_entries fk_ledger_entries_payout_id_payouts; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ledger_entries
    ADD CONSTRAINT fk_ledger_entries_payout_id_payouts FOREIGN KEY (payout_id) REFERENCES public.payouts(id);


--
-- Name: payouts fk_payouts_client_id_clients; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.payouts
    ADD CONSTRAINT fk_payouts_client_id_clients FOREIGN KEY (client_id) REFERENCES public.clients(id) ON DELETE RESTRICT;


--
-- Name: payouts fk_payouts_created_by_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.payouts
    ADD CONSTRAINT fk_payouts_created_by_users FOREIGN KEY (created_by) REFERENCES public.users(id);


--
-- Name: unit_assignments fk_unit_assignments_client_id_clients; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.unit_assignments
    ADD CONSTRAINT fk_unit_assignments_client_id_clients FOREIGN KEY (client_id) REFERENCES public.clients(id) ON DELETE RESTRICT;


--
-- Name: unit_assignments fk_unit_assignments_created_by_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.unit_assignments
    ADD CONSTRAINT fk_unit_assignments_created_by_users FOREIGN KEY (created_by) REFERENCES public.users(id);


--
-- PostgreSQL database dump complete
--



-- Versione Alembic, così l'app non prova a ricreare le tabelle all'avvio.
INSERT INTO public.alembic_version (version_num) VALUES ('0004');
