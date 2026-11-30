-- ============================================================================
-- Migration: two cover-reading modes  ("basic" / "rich")
--
-- Run this ONCE in the Supabase SQL editor on a database that already has
-- schema.sql applied. schema.sql has been updated to match, so a fresh
-- project gets all of this from the start and does not need this file.
--
-- Safe to run twice: every statement is guarded.
--
-- What it adds
--   book.author / book.publisher     the two fields rich mode establishes
--   book.research                    the full sourced record, as JSONB
--   scan_event.research              the record for a copy not yet registered,
--                                    so the registration screen can show it
--                                    BEFORE anything is saved
--   app_setting                      operator settings; holds research_mode
--   set_research_mode()              the website's toggle
--   register_copy()                  re-created with the new fields
--
-- Why JSONB and not twelve columns: each field carries a value, a confidence,
-- a provenance tag and an evidence URL. Flattening that is 12 columns that
-- are null in basic mode and change shape the moment a field is added.
-- Nothing in SQL filters or joins on the inner values -- the web page renders
-- them -- so a document is the honest shape.
-- ============================================================================


-- ---------------------------------------------------------------- book -----
alter table book add column if not exists author     text;
alter table book add column if not exists publisher  text;
alter table book add column if not exists research   jsonb;

comment on column book.author is
  'Established at registration, human-confirmed. Null in basic mode.';
comment on column book.research is
  'Rich mode only: the full sourced record (per-field confidence, provenance, '
  'evidence URL) exactly as returned at registration. Kept so the librarian '
  'can see later WHY a field was accepted, and audit it.';


-- ---------------------------------------------------------- scan_event -----
-- The researched record exists before the copy does: the Pi scans an unknown
-- QR, researches the cover, and writes the record here. The registration
-- screen reads it from the scan, shows it for confirmation, and only then is
-- a book row created. Without this column the record would have nowhere to
-- live during the one step where a human is actually looking at it.
alter table scan_event add column if not exists research jsonb;

comment on column scan_event.research is
  'Rich mode: the researched record for a copy that is not registered yet.';


-- --------------------------------------------------------- app_setting -----
-- Operator settings the website can change at runtime. Key/value rather than
-- one column per setting, so adding the next one needs no migration.
create table if not exists app_setting (
  key        text primary key,
  value      text not null,
  updated_at timestamptz not null default now()
);

comment on table app_setting is
  'Runtime operator settings. research_mode = basic | rich.';

-- 'basic' is the right default: rich mode spends ~$0.19 and ~30s per
-- registration, so it must be opted into, never arrived at by accident.
insert into app_setting (key, value)
values ('research_mode', 'basic')
on conflict (key) do nothing;


-- --------------------------------------------- set_research_mode() RPC -----
-- SECURITY DEFINER, like every other write in this schema: the browser may
-- CALL this but has no UPDATE on app_setting, so the only reachable values
-- are the two this function accepts.
create or replace function set_research_mode(p_mode text)
returns text language plpgsql security definer set search_path = public as $$
begin
  if p_mode is null or p_mode not in ('basic', 'rich') then
    raise exception 'research_mode must be ''basic'' or ''rich'', got %',
      coalesce(p_mode, 'null') using errcode = '22023';
  end if;

  insert into app_setting (key, value, updated_at)
  values ('research_mode', p_mode, now())
  on conflict (key) do update set value = excluded.value, updated_at = now();

  return p_mode;
end;
$$;


-- ------------------------------------------------ register_copy() ----------
-- The old 4-argument version must be DROPPED, not replaced. Adding
-- parameters that have defaults produces an OVERLOAD: both
-- register_copy(text,text,real,text) and the 7-argument version would exist,
-- and a 4-argument call then fails with
--   PGRST203  "Could not choose the best candidate function"
-- which looks like a client bug and is really two functions answering to one
-- name. Dropping first keeps exactly one.
drop function if exists register_copy(text, text, real, text);

create or replace function register_copy(
  p_bookid     text,
  p_title      text,
  p_thickness  real    default null,
  p_copy_label text    default null,
  p_author     text    default null,
  p_publisher  text    default null,
  p_research   jsonb   default null
) returns book language plpgsql security definer set search_path = public as $$
declare v_row book;
begin
  if coalesce(trim(p_bookid), '') = '' then
    raise exception 'bookid (QR value) is required' using errcode = '22023';
  end if;

  insert into book (bookid, title, thickness_mm, copy_label,
                    author, publisher, research)
  values (trim(p_bookid),
          nullif(trim(p_title), ''),
          p_thickness,
          nullif(trim(p_copy_label), ''),
          nullif(trim(p_author), ''),
          nullif(trim(p_publisher), ''),
          p_research)
  returning * into v_row;

  return v_row;
end;
$$;


-- ------------------------------------------------- grants + RLS ------------
-- app_setting is readable by the browser (the toggle shows its current
-- state) but not writable -- set_research_mode() is the only way in.
grant select on app_setting to anon, authenticated;

alter table app_setting enable row level security;

drop policy if exists anon_read_setting on app_setting;
create policy anon_read_setting on app_setting
  for select to anon, authenticated using (true);


-- ------------------------------------------------- verify ------------------
-- Run this after the migration; every row should say 'ok'.
select 'book.author'        as item, case when exists (
         select 1 from information_schema.columns
         where table_name = 'book' and column_name = 'author')
       then 'ok' else 'MISSING' end as status
union all
select 'book.research', case when exists (
         select 1 from information_schema.columns
         where table_name = 'book' and column_name = 'research')
       then 'ok' else 'MISSING' end
union all
select 'scan_event.research', case when exists (
         select 1 from information_schema.columns
         where table_name = 'scan_event' and column_name = 'research')
       then 'ok' else 'MISSING' end
union all
select 'app_setting row', case when exists (
         select 1 from app_setting where key = 'research_mode')
       then 'ok' else 'MISSING' end
union all
-- The check that catches the overload trap above: exactly one register_copy.
select 'register_copy count', case when (
         select count(*) from pg_proc where proname = 'register_copy') = 1
       then 'ok' else 'DUPLICATED — drop the old signature' end
union all
select 'set_research_mode', case when exists (
         select 1 from pg_proc where proname = 'set_research_mode')
       then 'ok' else 'MISSING' end;
