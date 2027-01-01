-- Authenticated CampusConnect accounts and database-enforced access.
-- Run after 001_event_capacity_and_profiles.sql in Supabase SQL Editor.

create table if not exists public.profiles (
  user_id uuid primary key references auth.users(id) on delete cascade,
  role text not null default 'student' check (role in ('student', 'organizer', 'admin')),
  display_name text not null default '',
  student_id text not null default '',
  department text not null default '',
  created_at timestamptz not null default now()
);

alter table public.events add column if not exists owner_id uuid references auth.users(id) on delete set null;

create or replace function public.create_campusconnect_profile()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
begin
  insert into public.profiles(user_id, role, display_name, student_id, department)
  values (
    new.id,
    'student',
    coalesce(new.raw_user_meta_data->>'display_name', ''),
    coalesce(new.raw_user_meta_data->>'student_id', ''),
    coalesce(new.raw_user_meta_data->>'department', '')
  )
  on conflict (user_id) do nothing;
  return new;
end;
$$;

drop trigger if exists on_campusconnect_user_created on auth.users;
create trigger on_campusconnect_user_created
after insert on auth.users
for each row execute function public.create_campusconnect_profile();

insert into public.profiles(user_id, role, display_name, student_id, department)
select u.id, 'student',
  coalesce(u.raw_user_meta_data->>'display_name', ''),
  coalesce(u.raw_user_meta_data->>'student_id', ''),
  coalesce(u.raw_user_meta_data->>'department', '')
from auth.users u
on conflict (user_id) do nothing;

create or replace function public.prevent_self_role_change()
returns trigger
language plpgsql
set search_path = public
as $$
begin
  if auth.uid() is not null and new.role is distinct from old.role then
    raise exception 'PROFILE_ROLE_IS_ADMIN_MANAGED';
  end if;
  return new;
end;
$$;

drop trigger if exists profiles_prevent_self_role_change on public.profiles;
create trigger profiles_prevent_self_role_change
before update on public.profiles
for each row execute function public.prevent_self_role_change();

-- Remove any older broad policies before installing the restrictive policies below.
do $$
declare policy_row record;
begin
  for policy_row in
    select schemaname, tablename, policyname from pg_policies
    where schemaname = 'public' and tablename in ('profiles', 'events', 'registrations')
  loop
    execute format('drop policy if exists %I on %I.%I', policy_row.policyname, policy_row.schemaname, policy_row.tablename);
  end loop;
end;
$$;

alter table public.profiles enable row level security;
drop policy if exists profiles_read_own on public.profiles;
create policy profiles_read_own on public.profiles
  for select to authenticated using (user_id = auth.uid());
drop policy if exists profiles_update_own on public.profiles;
create policy profiles_update_own on public.profiles
  for update to authenticated using (user_id = auth.uid()) with check (user_id = auth.uid());
revoke all on public.profiles from anon, authenticated;
grant select on public.profiles to authenticated;
grant update (display_name, student_id, department) on public.profiles to authenticated;

alter table public.events enable row level security;
drop policy if exists events_public_read on public.events;
create policy events_public_read on public.events
  for select to anon, authenticated using (true);
drop policy if exists events_organizer_insert on public.events;
create policy events_organizer_insert on public.events
  for insert to authenticated with check (
    owner_id = auth.uid() and exists (
      select 1 from public.profiles p where p.user_id = auth.uid() and p.role in ('organizer', 'admin')
    )
  );
drop policy if exists events_owner_update on public.events;
create policy events_owner_update on public.events
  for update to authenticated using (
    owner_id = auth.uid() or exists (select 1 from public.profiles p where p.user_id = auth.uid() and p.role = 'admin')
  ) with check (
    owner_id = auth.uid() or exists (select 1 from public.profiles p where p.user_id = auth.uid() and p.role = 'admin')
  );
drop policy if exists events_owner_delete on public.events;
create policy events_owner_delete on public.events
  for delete to authenticated using (
    owner_id = auth.uid() or exists (select 1 from public.profiles p where p.user_id = auth.uid() and p.role = 'admin')
  );
revoke all on public.events from anon, authenticated;
grant select on public.events to anon, authenticated;
grant insert, update, delete on public.events to authenticated;

alter table public.registrations enable row level security;
drop policy if exists registrations_read_self_or_event_owner on public.registrations;
create policy registrations_read_self_or_event_owner on public.registrations
  for select to authenticated using (
    user_id = auth.uid() or exists (
      select 1 from public.events e
      where e.id = registrations.event_id and (
        e.owner_id = auth.uid() or exists (select 1 from public.profiles p where p.user_id = auth.uid() and p.role = 'admin')
      )
    )
  );
revoke all on public.registrations from anon, authenticated;
grant select on public.registrations to authenticated;

do $$
begin
  if not exists (
    select 1 from pg_constraint
    where conrelid = 'public.registrations'::regclass and conname = 'registrations_user_id_fkey'
  ) then
    alter table public.registrations
      add constraint registrations_user_id_fkey
      foreign key (user_id) references auth.users(id) on delete cascade not valid;
  end if;
end;
$$;

drop function if exists public.register_for_event(text, uuid, text, text, text, text);
create function public.register_for_event(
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
  v_profile public.profiles%rowtype;
begin
  if auth.uid() is null or auth.uid() <> p_user_id then raise exception 'AUTH_REQUIRED'; end if;
  select * into v_profile from public.profiles where user_id = p_user_id;
  select * into v_event from public.events where id::text = p_event_id for update;
  if not found then raise exception 'EVENT_NOT_FOUND'; end if;
  if lower(coalesce(v_event.status, 'open')) in ('closed', 'cancelled', 'canceled') then raise exception 'EVENT_CLOSED'; end if;
  if exists (select 1 from public.registrations where event_id::text = p_event_id and user_id = p_user_id) then raise exception 'ALREADY_REGISTERED'; end if;
  select count(*) into v_count from public.registrations where event_id::text = p_event_id;
  if v_count >= v_event.capacity then raise exception 'EVENT_FULL'; end if;
  insert into public.registrations(event_id, user_id, student_name, student_id, email, department)
  values (v_event.id, p_user_id, v_profile.display_name, v_profile.student_id, auth.jwt()->>'email', v_profile.department)
  returning * into v_registration;
  return to_jsonb(v_registration);
end;
$$;
revoke all on function public.register_for_event(text, uuid, text, text, text, text) from public, anon;
grant execute on function public.register_for_event(text, uuid, text, text, text, text) to authenticated;

create or replace function public.cancel_event_registration(p_event_id text, p_user_id uuid)
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  v_event public.events%rowtype;
  v_registration public.registrations%rowtype;
begin
  if auth.uid() is null or auth.uid() <> p_user_id then raise exception 'AUTH_REQUIRED'; end if;
  select * into v_event from public.events where id::text = p_event_id for update;
  if not found then raise exception 'EVENT_NOT_FOUND'; end if;
  delete from public.registrations where event_id::text = p_event_id and user_id = p_user_id returning * into v_registration;
  if not found then raise exception 'REGISTRATION_NOT_FOUND'; end if;
  return to_jsonb(v_registration);
end;
$$;
revoke all on function public.cancel_event_registration(text, uuid) from public, anon;
grant execute on function public.cancel_event_registration(text, uuid) to authenticated;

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
  if not exists (
    select 1 from public.profiles p where p.user_id = auth.uid() and p.role in ('organizer', 'admin')
      and (p.role = 'admin' or v_event.owner_id = auth.uid())
  ) then raise exception 'FORBIDDEN'; end if;
  if p_capacity < 1 then raise exception 'CAPACITY_INVALID'; end if;
  select count(*) into v_count from public.registrations where event_id::text = p_event_id;
  if p_capacity < v_count then raise exception 'CAPACITY_BELOW_REGISTRATIONS'; end if;
  update public.events set capacity = p_capacity where id = v_event.id returning * into v_event;
  return to_jsonb(v_event);
end;
$$;
revoke all on function public.set_event_capacity(text, integer) from public, anon;
grant execute on function public.set_event_capacity(text, integer) to authenticated;

create or replace function public.delete_event(p_event_id text)
returns void
language plpgsql
security definer
set search_path = public
as $$
declare
  v_event public.events%rowtype;
begin
  select * into v_event from public.events where id::text = p_event_id for update;
  if not found then raise exception 'EVENT_NOT_FOUND'; end if;
  if not exists (
    select 1 from public.profiles p where p.user_id = auth.uid() and p.role in ('organizer', 'admin')
      and (p.role = 'admin' or v_event.owner_id = auth.uid())
  ) then raise exception 'FORBIDDEN'; end if;
  delete from public.registrations where event_id = v_event.id;
  delete from public.events where id = v_event.id;
end;
$$;
revoke all on function public.delete_event(text) from public, anon;
grant execute on function public.delete_event(text) to authenticated;

create or replace function public.get_event_counts()
returns table(event_id text, registration_count bigint)
language sql
stable
security definer
set search_path = public
as $$
  select r.event_id::text, count(*)
  from public.registrations r
  group by r.event_id
$$;
revoke all on function public.get_event_counts() from public;
grant execute on function public.get_event_counts() to anon, authenticated;

notify pgrst, 'reload schema';
