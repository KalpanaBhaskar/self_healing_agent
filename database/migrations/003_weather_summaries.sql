BEGIN;
-- Derive summaries from unique readings so replays and corrections stay consistent.
CREATE OR REPLACE VIEW processed.weather_aggregates AS
SELECT city, period, date_trunc(period, source_time, 'UTC') AS bucket_start,
       count(*) AS sample_count, min(temperature_c) AS min_temperature_c,
       round(avg(temperature_c)::numeric, 2) AS avg_temperature_c,
       max(temperature_c) AS max_temperature_c,
       round(avg(humidity_pct)::numeric, 2) AS avg_humidity_pct,
       max(source_time) AS latest_observation
FROM processed.weather_readings
CROSS JOIN (VALUES ('hour'), ('day')) buckets(period)
GROUP BY city, period, date_trunc(period, source_time, 'UTC');
CREATE OR REPLACE VIEW processed.weather_hourly AS
SELECT * FROM processed.weather_aggregates WHERE period='hour';
CREATE OR REPLACE VIEW processed.weather_daily AS
SELECT * FROM processed.weather_aggregates WHERE period='day';
GRANT SELECT ON processed.weather_aggregates, processed.weather_hourly,
  processed.weather_daily TO pipeline_writer;
DO $$
BEGIN
  IF EXISTS (SELECT FROM pg_roles WHERE rolname='platform_viewer') THEN
    GRANT SELECT ON processed.weather_aggregates, processed.weather_hourly,
      processed.weather_daily TO platform_viewer;
  END IF;
END $$;
COMMIT;
