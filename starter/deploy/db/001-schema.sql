-- Xunlu hydrology synthetic dataset: v3.3.2 baseline schema.
-- All data in this package is synthetic; no production, personal or station data is used.
CREATE TABLE schema_migrations (
  version text PRIMARY KEY,
  applied_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO schema_migrations(version) VALUES ('3.3.2');

CREATE TABLE duty_users (
  username text PRIMARY KEY,
  display_name text NOT NULL,
  role text NOT NULL,
  salt text NOT NULL,
  password_hash text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE sites (
  id integer PRIMARY KEY,
  code text NOT NULL UNIQUE,
  name text NOT NULL,
  basin text NOT NULL
);

CREATE TABLE rules (
  id integer PRIMARY KEY,
  code text NOT NULL UNIQUE,
  name text NOT NULL,
  metric text NOT NULL,
  threshold numeric(10,2) NOT NULL,
  severity text NOT NULL
);

CREATE TABLE telemetry (
  id bigserial PRIMARY KEY,
  site_id integer NOT NULL REFERENCES sites(id),
  metric text NOT NULL,
  value numeric(10,2) NOT NULL,
  ts timestamptz NOT NULL,
  source text NOT NULL DEFAULT 'synthetic'
);

CREATE TABLE alerts (
  id bigserial PRIMARY KEY,
  site_id integer NOT NULL REFERENCES sites(id),
  rule_id integer NOT NULL REFERENCES rules(id),
  status text NOT NULL DEFAULT 'open',
  severity text NOT NULL,
  metric text NOT NULL,
  value numeric(10,2) NOT NULL,
  message text NOT NULL,
  occurrences integer NOT NULL DEFAULT 1,
  raised_at timestamptz NOT NULL,
  last_seen timestamptz NOT NULL,
  acked_at timestamptz,
  acked_by text
);

CREATE TABLE bulletins (
  id bigserial PRIMARY KEY,
  alert_id bigint NOT NULL REFERENCES alerts(id),
  alert_version integer NOT NULL,
  title text NOT NULL,
  body jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE notifications (
  id bigserial PRIMARY KEY,
  alert_id bigint NOT NULL REFERENCES alerts(id),
  channel text NOT NULL,
  status text NOT NULL DEFAULT 'sent',
  sent_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (alert_id, channel)
);
