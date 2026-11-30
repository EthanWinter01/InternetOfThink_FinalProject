-- ============================================================================
-- Let the Raspberry Pi's secret key (role service_role) read and write.
--
-- Symptom without this: every Pi write fails with
--   403  42501  "permission denied for table scan_event"
-- even though the sb_secret_ key is valid (it authenticates fine). Some Supabase
-- projects do not hand service_role privileges on tables you create yourself.
--
-- Safe to run more than once. Paste into Supabase -> SQL Editor -> Run.
-- The Pi only ever uses: book (read), app_setting (read), scan_event (insert,
-- read, update), telemetry (insert) and prune_telemetry().
-- ============================================================================
grant usage on schema public to service_role;

grant select, insert, update, delete on book, borrow, scan_event, telemetry, app_setting to service_role;

grant usage, select on all sequences in schema public to service_role;
grant execute on all functions in schema public to service_role;
