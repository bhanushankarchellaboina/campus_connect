-- CampusConnect additions required by the React application.
-- Run once in Supabase SQL Editor after confirming the existing tables are
-- public.events(id, ...) and public.registrations(id, event_id, user_id, ...).
alter table public.events add column if not exists name text;
alter table public.events add column if not exists description text not null default '';
alter table public.events add column if not exists category text not null default 'Workshop';
alter table public.events add column if not exists event_date date;
alter table public.events add column if not exists time text not null default '';
alter table public.events add column if not exists venue text not null default '';
alter table public.events add column if not exists capacity integer not null default 50 check (capacity > 0);
alter table public.events add column if not exists organizer_id text;
alter table public.events add column if not exists organizer text not null default '';
alter table public.events add column if not exists status text not null default 'open';

alter table public.registrations add column if not exists student_name text;
alter table public.registrations add column if not exists student_id text;
alter table public.registrations add column if not exists email text;
alter table public.registrations add column if not exists department text;

-- This app intentionally has no Supabase Auth sign-in. The generated UUID in
-- registrations.user_id is an anonymous browser identity, so it cannot
-- reference auth.users. Remove the existing auth foreign key if present.
alter table public.registrations
  drop constraint if exists registrations_user_id_fkey;

create unique index if not exists registrations_event_user_unique
  on public.registrations (event_id, user_id);

-- The event row lock serializes all reservations for a given event. This is
-- what makes the final seat safe when multiple clients submit at once.
drop function if exists public.register_for_event(text, text, text, text, text, text);
create or replace function public.register_for_event(
  p_event_id text,
  p_user_id uuid,
  p_student_name text default null,
  p_student_id text default null,
  p_email text default null,
  p_department text default null
) returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  v_event public.events%rowtype;
  v_count bigint;
  v_registration public.registrations%rowtype;
begin
  select * into v_event from public.events where id::text = p_event_id for update;
  if not found then raise exception 'EVENT_NOT_FOUND'; end if;
  if lower(coalesce(v_event.status, 'open')) in ('closed', 'cancelled', 'canceled') then
    raise exception 'EVENT_CLOSED';
  end if;
  if exists (select 1 from public.registrations where event_id::text = p_event_id and user_id::text = p_user_id::text) then
    raise exception 'ALREADY_REGISTERED';
  end if;
  select count(*) into v_count from public.registrations where event_id::text = p_event_id;
  if v_count >= v_event.capacity then raise exception 'EVENT_FULL'; end if;
  insert into public.registrations(event_id, user_id, student_name, student_id, email, department)
  values (v_event.id, p_user_id, p_student_name, p_student_id, p_email, p_department)
  returning * into v_registration;
  return to_jsonb(v_registration);
end;
$$;

-- Cancel through the same event lock used by registration. This both bypasses
-- anonymous-client table RLS and serializes cancellation against new signups.
create or replace function public.cancel_event_registration(
  p_event_id text,
  p_user_id uuid
) returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  v_event public.events%rowtype;
  v_registration public.registrations%rowtype;
begin
  select * into v_event from public.events where id::text = p_event_id for update;
  if not found then raise exception 'EVENT_NOT_FOUND'; end if;
  delete from public.registrations
  where event_id::text = p_event_id and user_id::text = p_user_id::text
  returning * into v_registration;
  if not found then raise exception 'REGISTRATION_NOT_FOUND'; end if;
  return to_jsonb(v_registration);
end;
$$;

-- Keep capacity edits safe when reservations arrive at the same time.
create or replace function public.set_event_capacity(p_event_id text, p_capacity integer)
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  v_event public.events%rowtype;
  v_count bigint;
begin
  select * into v_event from public.events where id::text = p_event_id for update;
  if not found then raise exception 'EVENT_NOT_FOUND'; end if;
  if p_capacity < 1 then raise exception 'CAPACITY_INVALID'; end if;
  select count(*) into v_count from public.registrations where event_id::text = p_event_id;
  if p_capacity < v_count then raise exception 'CAPACITY_BELOW_REGISTRATIONS'; end if;
  update public.events set capacity = p_capacity where id = v_event.id returning * into v_event;
  return to_jsonb(v_event);
end;
$$;

-- Make PostgREST discover the RPC functions as soon as this migration commits.
notify pgrst, 'reload schema';
