-- ============================================================================
-- Thai + English reading and translation of the title the camera read.
--
-- The cover is usually Arabic. For each scan the OCR call also returns:
--   ocr_title_th    how the title is read aloud, in Thai script
--   ocr_title_en    how the title is read aloud, in English letters
--   ocr_meaning_th  what the title means, in Thai
--   ocr_meaning_en  what the title means, in English
--
-- Run once in Supabase -> SQL Editor. Safe to run more than once.
-- Until it is run the Pi still saves every scan, just without these four fields.
-- ============================================================================
alter table scan_event
  add column if not exists ocr_title_th   text,
  add column if not exists ocr_title_en   text,
  add column if not exists ocr_meaning_th text,
  add column if not exists ocr_meaning_en text;

-- scan_event is already readable/writable by the roles that need it (see schema.sql
-- GRANTS); new columns inherit table-level grants, so nothing else is needed.
