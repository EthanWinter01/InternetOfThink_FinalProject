-- ============================================================================
-- Book Check-In — Supabase (Postgres) schema
--
-- Paste into the Supabase SQL Editor and run. Safe to re-run during
-- development: the drops at the top reset everything.
--
-- KEY IDEA: one row in `book` = ONE PHYSICAL COPY, identified by the value
-- printed in the QR code taped to (or resting on) that copy. Three copies of
-- the same title are three rows that happen to share a `title`.
-- ============================================================================

-- ---------------------------------------------------------------- reset ----
drop view     if exists v_open_loan       cascade;
drop function if exists prune_telemetry   (int)                   cascade;
drop function if exists demo_make_overdue (text, int)             cascade;
drop function if exists demo_reset        ()                      cascade;
drop function if exists diagnose          ()                      cascade;
drop table    if exists telemetry         cascade;
drop function if exists borrow_copy       (text, text)            cascade;
drop function if exists return_copy       (text, boolean)         cascade;
drop function if exists set_research_mode (text)                  cascade;
-- BOTH register_copy signatures. The four-argument one is the pre-rich-mode
-- version; leaving it behind alongside the seven-argument one makes a
-- four-argument call ambiguous (PGRST203), which reads like a client bug.
drop function if exists register_copy     (text, text, real, text) cascade;
drop function if exists register_copy     (text, text, real, text, text, text, jsonb) cascade;
drop function if exists register_copy     (text, text, real, text, text, text, jsonb, text, text, text, text) cascade;
drop function if exists fine_for          (timestamptz)           cascade;
drop function if exists days_overdue      (timestamptz)           cascade;
drop table    if exists app_setting       cascade;
drop table    if exists scan_event        cascade;
drop table    if exists borrow            cascade;
drop table    if exists book              cascade;


-- ============================================================================
-- book — ONE ROW PER PHYSICAL COPY
-- ============================================================================
create table book (
  bookid        text primary key,            -- the QR value, e.g. 'CU-IS-0042'
  title         text,                        -- shared across copies; OCR-filled, human-confirmed
  author        text,                        -- rich mode only; null in basic mode
  publisher     text,                        -- rich mode only; null in basic mode
  research      jsonb,                       -- rich mode: the full sourced record
  copy_label    text,                        -- 'Copy 1' / 'ฉ.1' — display only, never identity
  thickness_mm  real,                        -- measured at registration; used as a sanity check
  book_status   text not null default 'available'
                check (book_status in ('available', 'checkout')),
  registered_at timestamptz not null default now(),
  -- Both modes compute these (claude_ocr.py's title_th/title_en/meaning_th/
  -- meaning_en), shown editable on the registration screen and confirmed by
  -- the person registering, same as title/author/publisher. Separate from
  -- scan_event's own ocr_title_th etc. columns on purpose: those are what
  -- THIS SCAN read, a historical record; these are what the librarian
  -- actually confirmed, which may differ and is what the catalog shows.
  title_th      text,                        -- the title read aloud, in Thai script
  title_en      text,                        -- the title read aloud, in English letters
  meaning_th    text,                        -- what the title means, in Thai
  meaning_en    text                         -- what the title means, in English
);

comment on table  book is
  'One row per PHYSICAL COPY. bookid is the value printed in that copy''s QR code.';
comment on column book.title is
  'Deliberately denormalised: copies of one work repeat the title. Keeps borrow/return join-free.';
comment on column book.research is
  'Rich mode only: the full sourced record (per-field confidence, provenance, '
  'evidence URL) exactly as returned at registration. Kept so the librarian can '
  'see later WHY a field was accepted, and audit it. JSONB rather than twelve '
  'flat columns because nothing in SQL filters on the inner values -- the web '
  'page renders them -- and the shape changes whenever a field is added.';
comment on column book.title_th is
  'Thai-script reading of the title, confirmed at registration -- not the raw '
  'scan_event.ocr_title_th, which is what one particular scan happened to read.';


-- ============================================================================
-- borrow — one row per loan; a copy may have many over time
-- ============================================================================
create table borrow (
  borrow_id     bigint generated always as identity primary key,
  bookid        text not null references book(bookid) on delete restrict,
  borrower_name text not null,
  borrowed_at   timestamptz not null default now(),
  due_at        timestamptz not null,
  returned_at   timestamptz,                 -- null while open
  fine_thb      numeric(8,2) not null default 0,
  borrow_status text not null default 'open'
                check (borrow_status in ('open', 'close'))
);

-- A copy can have AT MOST ONE open loan, enforced by the database itself.
-- This is the invariant the old SQLite design relied on application code to
-- maintain; here no bug, race, or manual edit can violate it.
create unique index borrow_one_open_per_copy
  on borrow (bookid)
  where borrow_status = 'open';

create index borrow_bookid_idx     on borrow (bookid);
create index borrow_open_idx       on borrow (borrow_status) where borrow_status = 'open';


-- ============================================================================
-- scan_event — the kiosk -> website handoff
--
-- The Pi writes one row per camera trigger describing WHAT IT SAW. It makes no
-- borrow/return decision. The website subscribes via Supabase Realtime, reads
-- the newest unhandled row, and decides which screen to show.
-- ============================================================================
create table scan_event (
  id             bigint generated always as identity primary key,
  bookid         text references book(bookid),  -- null = QR unreadable, or a QR we don't know yet
  raw_qr         text,                          -- exactly what the decoder returned
  ocr_title      text,                          -- Claude's cover read (may arrive later)
  ocr_confidence real,
  ocr_title_th   text,                          -- the title read aloud, in Thai script
  ocr_title_en   text,                          -- the title read aloud, in English letters
  ocr_meaning_th text,                          -- what the title means, in Thai
  ocr_meaning_en text,                          -- what the title means, in English
  research       jsonb,                         -- rich mode: see comment below
  thickness_mm   real,
  note           text,                          -- e.g. 'qr_unreadable', 'title_mismatch'
  handled        boolean not null default false,
  created_at     timestamptz not null default now()
);

-- The researched record exists before the copy does: the Pi scans an unknown
-- QR, researches the cover, and writes the record here. The registration
-- screen reads it from the scan, shows it for confirmation, and only then is
-- a book row created. Without this column the record would have nowhere to
-- live during the one step where a human is actually looking at it.
comment on column scan_event.research is
  'Rich mode: the researched record for a copy that is not registered yet.';

create index scan_event_recent_idx on scan_event (created_at desc);

-- Let the website subscribe to inserts.
alter publication supabase_realtime add table scan_event;


-- ============================================================================
-- telemetry — a small rolling window for the dashboard's history charts
--
-- NOT a replacement for InfluxDB, which remains the time-series store (and
-- the answer to requirement 12). This exists because the dashboard is a
-- plain browser app with no backend: InfluxDB 2.x OSS doesn't serve CORS
-- headers, so a page cannot query it directly. ingest_worker.py writes a
-- downsampled copy here purely so the charts have something to read.
-- ============================================================================
create table telemetry (
  id     bigint generated always as identity primary key,
  at     timestamptz      not null default now(),
  metric text             not null,   -- 'lux' | 'vibration' | 'thickness_mm' | 'distance_mm' | 'tilt_deg'
  value  double precision not null
);

create index telemetry_recent_idx on telemetry (metric, at desc);

-- Keeps the table from growing without bound on a kiosk left running.
create or replace function prune_telemetry(p_keep_days int default 7)
returns integer language plpgsql as $$
declare n integer;
begin
  delete from telemetry where at < now() - make_interval(days => p_keep_days);
  get diagnostics n = row_count;
  return n;
end;
$$;


-- ============================================================================
-- Fine rules — change the rate in ONE place
-- ============================================================================
create or replace function days_overdue(p_due_at timestamptz)
returns integer language sql stable as $$
  select greatest(
    0,
    ((now()    at time zone 'Asia/Bangkok')::date
   - (p_due_at at time zone 'Asia/Bangkok')::date)
  )::int;
$$;

create or replace function fine_for(p_due_at timestamptz)
returns numeric language sql stable as $$
  select days_overdue(p_due_at) * 10::numeric;   -- 10 THB per day overdue
$$;


-- ============================================================================
-- v_open_loan — everything the kiosk and dashboard need about live loans
-- ============================================================================
create view v_open_loan as
select
  b.borrow_id,
  b.bookid,
  bk.title,
  bk.copy_label,
  b.borrower_name,
  b.borrowed_at,
  b.due_at,
  days_overdue(b.due_at) as days_overdue,
  fine_for(b.due_at)     as fine_due_thb
from borrow b
join book bk using (bookid)
where b.borrow_status = 'open';


-- ============================================================================
-- register_copy — first time a QR is seen
-- ============================================================================
-- SECURITY DEFINER throughout: the function runs with its OWNER's rights,
-- so the browser needs permission to call it but never needs INSERT or
-- UPDATE on the tables themselves. That is the point of putting the logic
-- here -- the only way a client can change a loan is through a function
-- that enforces the rules, and `set search_path` stops the usual
-- definer-function hijack.
--
-- Every argument past p_title is defaulted, so basic mode's original 4-arg
-- call still works unchanged. If you are upgrading an existing database,
-- DROP every prior signature first -- adding defaulted parameters produces
-- an OVERLOAD rather than a replacement, and an old call then fails
-- PGRST203 "could not choose the best candidate function".
-- migration_catch_up.sql does this for you.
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


-- ============================================================================
-- borrow_copy — available -> checkout, atomically
-- ============================================================================
create or replace function borrow_copy(
  p_bookid   text,
  p_borrower text
) returns borrow language plpgsql security definer set search_path = public as $$
declare
  v_book book;
  v_row  borrow;
begin
  if coalesce(trim(p_borrower), '') = '' then
    raise exception 'borrower name is required' using errcode = '22023';
  end if;

  -- Lock the copy so two kiosks (or a double-tap) can't both read 'available'.
  select * into v_book from book where bookid = p_bookid for update;
  if not found then
    raise exception 'unknown copy %', p_bookid using errcode = 'P0002';
  end if;
  if v_book.book_status <> 'available' then
    raise exception 'copy % is already checked out', p_bookid using errcode = 'P0001';
  end if;

  insert into borrow (bookid, borrower_name, due_at)
  values (p_bookid, trim(p_borrower), now() + interval '7 days')
  returning * into v_row;

  update book set book_status = 'checkout' where bookid = p_bookid;
  return v_row;
end;
$$;


-- ============================================================================
-- return_copy — checkout -> available, atomically
--
-- Refuses to close an overdue loan unless the caller confirms the fine was
-- paid. Keeps the safety property from the original decision engine: a direct
-- API call cannot force a loan closed and skip the fine.
-- ============================================================================
create or replace function return_copy(
  p_bookid    text,
  p_fine_paid boolean default false
) returns borrow language plpgsql security definer set search_path = public as $$
declare
  v_row  borrow;
  v_fine numeric;
begin
  select * into v_row
    from borrow
   where bookid = p_bookid and borrow_status = 'open'
   for update;
  if not found then
    raise exception 'no open loan for copy %', p_bookid using errcode = 'P0002';
  end if;

  v_fine := fine_for(v_row.due_at);

  if v_fine > 0 and not p_fine_paid then
    raise exception 'copy % is % THB overdue — confirm payment first', p_bookid, v_fine
      using errcode = 'P0001';
  end if;

  update borrow
     set borrow_status = 'close',
         returned_at   = now(),
         fine_thb      = v_fine
   where borrow_id = v_row.borrow_id
  returning * into v_row;

  update book set book_status = 'available' where bookid = p_bookid;
  return v_row;
end;
$$;


-- ============================================================================
-- Demo helpers — used only by the webapp's "Check" tab
--
-- Both refuse to touch anything whose bookid doesn't start with DEMO-, so a
-- development convenience can never delete real holdings. SECURITY DEFINER
-- for the same reason as above: the browser calls them without holding
-- DELETE or UPDATE on the tables.
-- ============================================================================
create or replace function demo_make_overdue(p_bookid text, p_days int default 3)
returns integer language plpgsql security definer set search_path = public as $$
declare n integer;
begin
  if p_bookid not like 'DEMO-%' then
    raise exception 'demo_make_overdue only works on DEMO- copies' using errcode = '22023';
  end if;
  update borrow
     set due_at = now() - make_interval(days => p_days)
   where bookid = p_bookid and borrow_status = 'open';
  get diagnostics n = row_count;
  return n;
end;
$$;

create or replace function demo_reset()
returns void language plpgsql security definer set search_path = public as $$
begin
  delete from scan_event where bookid like 'DEMO-%' or raw_qr like 'DEMO-%';
  delete from borrow     where bookid like 'DEMO-%';
  delete from book       where bookid like 'DEMO-%';
end;
$$;


-- ============================================================================
-- app_setting — runtime operator settings
--
-- Key/value rather than one column per setting, so adding the next one needs
-- no migration. Currently holds exactly one: which cover-reading path a
-- registration uses.
--
--   basic  Claude reads the title off the cover.  ~3s,  ~$0.01
--   rich   Claude reads it AND corroborates online, returning author,
--          publisher, a per-field confidence and a source URL. ~31s, ~$0.19
--
-- Measured over 20 random covers (code/eval/batch_research.py): rich raised
-- title confidence +0.12 on average, never lowered it, sourced 20/20 records,
-- and recovered 3 covers basic mode could not name at all.
-- ============================================================================
create table app_setting (
  key        text primary key,
  value      text not null,
  updated_at timestamptz not null default now()
);

-- 'basic' is the right default: rich mode costs real money per registration,
-- so it must be opted into, never arrived at by accident.
insert into app_setting (key, value) values ('research_mode', 'basic');


-- SECURITY DEFINER like every other write here: the browser may CALL this,
-- but has no UPDATE on app_setting, so the only reachable values are the two
-- this function accepts.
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


-- ============================================================================
-- GRANTS — required, and easy to miss
--
-- Newer Supabase projects (the ones issuing sb_publishable_/sb_secret_ keys)
-- do NOT give the public roles privileges on tables you create. Without the
-- grants below every request from the browser fails with
--   401  42501  "permission denied for table book"
-- even though RLS is off and the key is correct. EXECUTE on functions is
-- granted to PUBLIC by default, which is why RPC calls can succeed while
-- every table read fails -- a confusing half-working state.
--
-- SELECT only. No INSERT/UPDATE/DELETE on book or borrow: every state change
-- goes through the SECURITY DEFINER functions above, so the browser cannot
-- write a loan directly even if someone takes the key out of the page.
-- ============================================================================
grant usage on schema public to anon, authenticated;

grant select on book, borrow, telemetry, v_open_loan, app_setting to anon, authenticated;

-- app_setting is readable (the toggle shows its current state) but not
-- writable: set_research_mode() is the only way in.

-- scan_event is the one exception: the Pi inserts (with the secret key), the
-- kiosk marks rows handled, and the Check tab simulates scans.
grant select, insert, update on scan_event to anon, authenticated;

-- The Pi's sb_secret_ key is the service_role. Some projects don't grant it
-- table privileges automatically (403 42501 on every Pi write), so say so
-- explicitly. See also migration_service_role_grants.sql.
grant usage on schema public to service_role;
grant select, insert, update, delete on book, borrow, scan_event, telemetry, app_setting to service_role;
grant usage, select on all sequences in schema public to service_role;
grant execute on all functions in schema public to service_role;


-- ============================================================================
-- Row Level Security
--
-- Supabase enables RLS automatically on tables created in `public`, and an
-- RLS-enabled table with NO policy is not an error — it is simply empty.
-- Reads quietly return zero rows while writes fail with "new row violates
-- row-level security policy", which reads like two unrelated faults and is
-- really one missing policy. So the policies are declared here rather than
-- left as an optional extra.
--
-- These are permissive on purpose: the kiosk has no login, so every visitor
-- IS anon. The protection that matters isn't hiding rows, it's that anon
-- cannot write `book` or `borrow` at all — state changes only happen through
-- the SECURITY DEFINER functions above, which enforce the fine rule and the
-- one-open-loan invariant.
-- ============================================================================
alter table book       enable row level security;
alter table borrow     enable row level security;
alter table scan_event enable row level security;
alter table telemetry  enable row level security;
alter table app_setting enable row level security;

drop policy if exists anon_read_book     on book;
drop policy if exists anon_read_borrow   on borrow;
drop policy if exists anon_read_telem    on telemetry;
drop policy if exists anon_read_scan     on scan_event;
drop policy if exists anon_insert_scan   on scan_event;
drop policy if exists anon_update_scan   on scan_event;
drop policy if exists anon_read_setting  on app_setting;

create policy anon_read_book   on book      for select to anon, authenticated using (true);
create policy anon_read_borrow on borrow    for select to anon, authenticated using (true);
create policy anon_read_telem  on telemetry for select to anon, authenticated using (true);
create policy anon_read_setting on app_setting for select to anon, authenticated using (true);

-- scan_event is the only table a browser may write: the kiosk marks rows
-- handled, and the Check tab simulates scans the camera would otherwise make.
create policy anon_read_scan   on scan_event for select to anon, authenticated using (true);
create policy anon_insert_scan on scan_event for insert to anon, authenticated with check (true);
create policy anon_update_scan on scan_event for update to anon, authenticated using (true) with check (true);


-- ============================================================================
-- diagnose() — what the webapp's Check tab reads
--
-- Exists because the failure above is invisible from the client: a blocked
-- SELECT and an empty table look exactly the same over the API. This reports
-- the actual grant and policy state so a green check means something.
-- ============================================================================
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
-- Demo seed — three copies of one title, which is the case that broke the
-- old design. Comment out before any real use.
--
-- Titles here are deliberately TRANSLITERATED, not written in Arabic.
-- Pasting a line that mixes right-to-left text with left-to-right SQL
-- reorders the quotes and commas around it — the neutral characters take
-- their direction from their surroundings — and the statement arrives
-- scrambled ("syntax error at or near ..." with the title reversed).
-- Real Arabic titles are safe to enter through the web app's registration
-- form, where the browser handles the directionality; it is only
-- copy-pasted SQL that breaks. To write one in SQL anyway, use an escaped
-- literal: U&'\0635\062D\064A\062D' is صحيح.
-- ============================================================================
-- select register_copy('CU-IS-0001', 'Sahih al-Bukhari', 42.0, 'Copy 1');
-- select register_copy('CU-IS-0002', 'Sahih al-Bukhari', 41.5, 'Copy 2');
-- select register_copy('CU-IS-0003', 'Sahih al-Bukhari', 42.3, 'Copy 3');
-- select register_copy('CU-IS-0004', 'Al-Umm (vol. 1)',  28.0, null);
--
-- select borrow_copy('CU-IS-0001', 'Ali');     -- copy 1 out, copies 2 and 3 still available
