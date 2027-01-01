-- Allow a new user to choose student or organizer during signup.
-- Admin accounts remain administrator-managed and cannot be self-assigned.

create or replace function public.create_campusconnect_profile()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
declare
  requested_role text;
begin
  requested_role := case
    when new.raw_user_meta_data->>'account_type' = 'organizer' then 'organizer'
    else 'student'
  end;

  insert into public.profiles(user_id, role, display_name, student_id, department)
  values (
    new.id,
    requested_role,
    coalesce(new.raw_user_meta_data->>'display_name', ''),
    case when requested_role = 'student' then coalesce(new.raw_user_meta_data->>'student_id', '') else '' end,
    coalesce(new.raw_user_meta_data->>'department', '')
  )
  on conflict (user_id) do nothing;

  return new;
end;
$$;
