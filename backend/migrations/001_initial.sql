CREATE EXTENSION IF NOT EXISTS timescaledb;
CREATE TABLE provinces (id SERIAL PRIMARY KEY, name TEXT UNIQUE NOT NULL, geojson JSONB, region_size_rank SMALLINT);
CREATE TABLE turbines (id SERIAL PRIMARY KEY, name TEXT NOT NULL, province_id INTEGER REFERENCES provinces(id), lat DOUBLE PRECISION NOT NULL, lon DOUBLE PRECISION NOT NULL, install_date DATE, capacity_kw INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'operational', metadata JSONB DEFAULT '{}');
CREATE TABLE readings (turbine_id INTEGER REFERENCES turbines(id), timestamp TIMESTAMPTZ NOT NULL, wind_speed REAL NOT NULL, power_output REAL NOT NULL, rpm REAL, temperature REAL, PRIMARY KEY(turbine_id, timestamp));
SELECT create_hypertable('readings', by_range('timestamp'), if_not_exists => TRUE);
CREATE TABLE predictions (id BIGSERIAL PRIMARY KEY, turbine_id INTEGER REFERENCES turbines(id), generated_at TIMESTAMPTZ NOT NULL, forecast_date DATE NOT NULL, predicted_wind_speed REAL, predicted_power_output REAL, confidence_interval JSONB, model_version TEXT NOT NULL);
CREATE TABLE users (ec_number TEXT PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin','viewer')), last_login TIMESTAMPTZ);
CREATE TABLE reports (id BIGSERIAL PRIMARY KEY, title TEXT NOT NULL, created_by TEXT REFERENCES users(ec_number), config JSONB NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW());
CREATE TABLE alert_recipients (
    id UUID PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT,
    phone TEXT,
    email_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    sms_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (email_enabled OR sms_enabled),
    CHECK (NOT email_enabled OR email IS NOT NULL),
    CHECK (NOT sms_enabled OR phone IS NOT NULL)
);
CREATE TABLE push_subscriptions (
    id UUID PRIMARY KEY,
    name TEXT NOT NULL,
    endpoint TEXT UNIQUE NOT NULL,
    p256dh TEXT NOT NULL,
    auth TEXT NOT NULL,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE alert_deliveries (
    id UUID PRIMARY KEY,
    event_id UUID NOT NULL,
    recipient_id UUID,
    turbine_id INTEGER REFERENCES turbines(id),
    channel TEXT NOT NULL CHECK(channel IN ('email', 'push', 'sms')),
    destination TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending', 'sent', 'failed', 'simulated')),
    outage_reason TEXT NOT NULL,
    outage_at TIMESTAMPTZ NOT NULL,
    error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE asset_operational_states (
    turbine_id INTEGER PRIMARY KEY REFERENCES turbines(id),
    status TEXT NOT NULL CHECK(status IN ('operational', 'offline', 'maintenance')),
    reason TEXT,
    changed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
