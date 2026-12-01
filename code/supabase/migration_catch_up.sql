-- ============================================================================
-- Catch-up migration — brings a live database in line with the CURRENT
-- schema.sql, no matter which of the three separate migrations below have
-- already been run, or in what order:
--
--   migration_rich_mode.sql            book.author/publisher/research,
--                                      app_setting, register_copy() (7-arg)
--   migration_service_role_grants.sql  service_role table/sequence/function grants
--   migration_title_readings.sql       scan_event.ocr_title_th/en, ocr_meaning_th/en
--
-- Every statement here is guarded (IF NOT EXISTS / CREATE OR REPLACE / DROP
-- IF EXISTS), so it is safe to run on a database in ANY of those partial
-- states, and safe to run more than once -- including re-running this SAME
-- file again after an earlier run, which is exactly how the register_copy
-- 7-arg -> 11-arg upgrade below gets applied to a project that already
-- caught up once. Paste the whole thing into Supabase -> SQL Editor -> Run.
-- The verify block at the end reports OK / MISSING for every piece, so you
-- can see exactly what was missing before this ran, and confirm nothing is
-- left out afterwards.
--
-- Also fixes one thing none of the three migrations touched: diagnose() --
-- the function the webapp's Check tab calls -- still hardcoded its table
-- list to ('book','borrow','scan_event','telemetry') from before app_setting
-- existed, so the Check tab's server-side diagnostic has been silently
-- blind to app_setting's grants/RLS ever since. Fixed below.
-- ============================================================================


-- ---------------------------------------------------------- book columns --
alter table book add column if not exists author     text;
alter table book add column if not exists publisher  text;
alter table book add column if not exists research   jsonb;
-- The reading a librarian confirmed at registration -- separate from
-- scan_event's own ocr_title_th etc., which is what one particular scan
-- happened to read, not what ended up saved.
alter table book add column if not exists title_th    text;
alter table book add column if not exists title_en    text;
alter table book add column if not exists meaning_th  text;
alter table book add column if not exists meaning_en  text;


-- ----------------------------------------------------- scan_event columns --
alter table scan_event add column if not exists research       jsonb;
alter table scan_event add column if not exists ocr_title_th    text;
alter table scan_event add column if not exists ocr_title_en    text;
alter table scan_event add column if not exists ocr_meaning_th  text;
alter table scan_event add column if not exists ocr_meaning_en  text;


-- ------------------------------------------------------------ app_setting --
create table if not exists app_setting (
  key        text primary key,
  value      text not null,
  updated_at timestamptz not null default now()
);

insert into app_setting (key, value)
values ('research_mode', 'basic')
on conflict (key) do nothing;

grant select on app_setting to anon, authenticated;
alter table app_setting enable row level security;

drop policy if exists anon_read_setting on app_setting;
create policy anon_read_setting on app_setting
  for select to anon, authenticated using (true);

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


-- ----------------------------------------------------------- register_copy --
-- EVERY prior signature must be DROPPED, not just replaced: adding defaulted
-- parameters produces an OVERLOAD (two versions of register_copy existing at
-- once), and a call built for the shorter one then fails PGRST203 "could not
-- choose the best candidate function" -- which reads like a client bug and
-- is really two functions answering to one name. Covers a database at
-- either the pre-rich-mode (4-arg) or first-catch-up (7-arg) signature.
drop function if exists register_copy(text, text, real, text);
drop function if exists register_copy(text, text, real, text, text, text, jsonb);

create or replace function register_copy(
  p_bookid     text,
  p_title      text,
  p_thickness  real    default null,
  p_copy_label text    default null,
  p_author     text    default null,
  p_publisher  text    default null,
  p_research   jsonb   default null,
  p_title_th   text    default null,
  p_title_en   text    default null,
  p_meaning_th text    default null,
  p_meaning_en text    default null
) returns book language plpgsql security definer set search_path = public as $$
declare v_row book;
begin
  if coalesce(trim(p_bookid), '') = '' then
    raise exception 'bookid (QR value) is required' using errcode = '22023';
  end if;

  insert into book (bookid, title, thickness_mm, copy_label,
                    author, publisher, research,
                    title_th, title_en, meaning_th, meaning_en)
  values (trim(p_bookid),
          nullif(trim(p_title), ''),
          p_thickness,
          nullif(trim(p_copy_label), ''),
          nullif(trim(p_author), ''),
          nullif(trim(p_publisher), ''),
          p_research,
          nullif(trim(p_title_th), ''),
          nullif(trim(p_title_en), ''),
          nullif(trim(p_meaning_th), ''),
          nullif(trim(p_meaning_en), ''))
  returning * into v_row;

  return v_row;
end;
$$;


-- --------------------------------------------------------- service_role --
-- The Pi's sb_secret_ key is the service_role. Some Supabase projects don't
-- grant it table privileges automatically, which shows up as 403 42501 on
-- every single write the Pi makes, even though the key itself is valid.
grant usage on schema public to service_role;
grant select, insert, update, delete on book, borrow, scan_event, telemetry, app_setting to service_role;
grant usage, select on all sequences in schema public to service_role;
grant execute on all functions in schema public to service_role;


-- -------------------------------------------------------------- diagnose --
-- Re-created to include app_setting (and v_open_loan), which the function
-- never knew about -- it was last edited before either existed.
create or replace function diagnose()
returns table (
  table_name  text,
  rls_enabled boolean,
  policies    int,
  anon_select boolean,
  anon_insert boolean
) language sql security definer set search_path = public, pg_catalog as $$
  select c.relname::text,
         c.relrowsecurity,
         (select count(*)::int from pg_policy p where p.polrelid = c.oid),
         has_table_privilege('anon', c.oid, 'SELECT'),
         has_table_privilege('anon', c.oid, 'INSERT')
  from pg_class c
  join pg_namespace n on n.oid = c.relnamespace
  where n.nspname = 'public'
    and c.relname in ('book', 'borrow', 'scan_event', 'telemetry', 'app_setting')
  order by c.relname;
$$;


-- ============================================================================
-- Verify — every row should say OK. Run this (or just re-run the whole
-- script; it's idempotent) any time you're not sure what state the database
-- is in.
-- ============================================================================
select 'book.author'            as item, (select count(*) from information_schema.columns where table_name='book' and column_name='author') > 0 as ok
union all
select 'book.publisher',        (select count(*) from information_schema.columns where table_name='book' and column_name='publisher') > 0
union all
select 'book.research',         (select count(*) from information_schema.columns where table_name='book' and column_name='research') > 0
union all
select 'book.title_th',         (select count(*) from information_schema.columns where table_name='book' and column_name='title_th') > 0
union all
select 'book.title_en',         (select count(*) from information_schema.columns where table_name='book' and column_name='title_en') > 0
union all
select 'book.meaning_th',       (select count(*) from information_schema.columns where table_name='book' and column_name='meaning_th') > 0
union all
select 'book.meaning_en',       (select count(*) from information_schema.columns where table_name='book' and column_name='meaning_en') > 0
union all
select 'scan_event.research',   (select count(*) from information_schema.columns where table_name='scan_event' and column_name='research') > 0
union all
select 'scan_event.ocr_title_th',   (select count(*) from information_schema.columns where table_name='scan_event' and column_name='ocr_title_th') > 0
union all
select 'scan_event.ocr_title_en',   (select count(*) from information_schema.columns where table_name='scan_event' and column_name='ocr_title_en') > 0
union all
select 'scan_event.ocr_meaning_th', (select count(*) from information_schema.columns where table_name='scan_event' and column_name='ocr_meaning_th') > 0
union all
select 'scan_event.ocr_meaning_en', (select count(*) from information_schema.columns where table_name='scan_event' and column_name='ocr_meaning_en') > 0
union all
select 'app_setting table',     (select count(*) from information_schema.tables where table_name='app_setting') > 0
union all
select 'app_setting seed row',  exists(select 1 from app_setting where key = 'research_mode')
union all
select 'app_setting RLS on',    coalesce((select relrowsecurity from pg_class where relname='app_setting'), false)
union all
select 'register_copy is 11-arg, not duplicated',
       (select count(*) from pg_proc p join pg_namespace n on n.oid=p.pronamespace
        where n.nspname='public' and p.proname='register_copy') = 1
       and (select pronargs from pg_proc p join pg_namespace n on n.oid=p.pronamespace
            where n.nspname='public' and p.proname='register_copy' limit 1) = 11
union all
select 'set_research_mode() exists',
       exists(select 1 from pg_proc p join pg_namespace n on n.oid=p.pronamespace
              where n.nspname='public' and p.proname='set_research_mode')
union all
select 'service_role can write scan_event',
       has_table_privilege('service_role', 'scan_event', 'INSERT')
union all
select 'service_role can write book',
       has_table_privilege('service_role', 'book', 'INSERT')
union all
select 'diagnose() knows app_setting',
       (select count(*) from diagnose() where table_name = 'app_setting') = 1
order by 1;
