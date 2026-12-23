-- COLLECTOR для Supabase + GitHub Pages
-- Выполните весь файл один раз в Supabase → SQL Editor → New query.
create extension if not exists pgcrypto;

create table if not exists public.profiles (
  id uuid primary key references auth.users(id) on delete cascade,
  username text not null default 'Пользователь',
  role text not null default 'guest' check (role in ('owner','guest','admin','archivist')),
  created_at timestamptz not null default now()
);
create table if not exists public.categories (
  id uuid primary key default gen_random_uuid(),
  category_name varchar(100) not null unique,
  description text,
  created_at timestamptz not null default now()
);
create table if not exists public.items (
  id uuid primary key default gen_random_uuid(),
  category_id uuid not null references public.categories(id) on delete restrict,
  title varchar(180) not null,
  year integer check (year is null or year between 0 and 2100),
  description text,
  status text not null default 'В коллекции' check (status in ('В коллекции','Продан','Обменян')),
  created_by uuid references auth.users(id) on delete set null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create table if not exists public.photos (
  id uuid primary key default gen_random_uuid(),
  item_id uuid not null references public.items(id) on delete cascade,
  storage_path text not null unique,
  file_name text not null,
  created_at timestamptz not null default now()
);
create table if not exists public.change_history (
  id uuid primary key default gen_random_uuid(),
  item_id uuid references public.items(id) on delete set null,
  user_id uuid references auth.users(id) on delete set null,
  change_description varchar(300) not null,
  field_name varchar(80),
  old_value text,
  new_value text,
  changed_at timestamptz not null default now()
);

create or replace function public.collector_role()
returns text language sql stable security definer
set search_path = public
as $$ select coalesce((select role from public.profiles where id = auth.uid()), 'guest') $$;

create or replace function public.collector_has_role(allowed text[])
returns boolean language sql stable security definer
set search_path = public
as $$ select public.collector_role() = any(allowed) $$;

-- При регистрации создаётся профиль с ролью Гость. Роль нельзя задать через metadata.
create or replace function public.handle_new_collector_user()
returns trigger language plpgsql security definer
set search_path = public
as $$
begin
  insert into public.profiles(id, username, role)
  values (new.id, coalesce(nullif(new.raw_user_meta_data->>'username',''), split_part(new.email,'@',1)), 'guest')
  on conflict (id) do nothing;
  return new;
end;
$$;
drop trigger if exists on_auth_user_created_collector on auth.users;
create trigger on_auth_user_created_collector after insert on auth.users
for each row execute procedure public.handle_new_collector_user();

-- Только администратор может менять роли через RPC. Самоповышение невозможно.
create or replace function public.set_collector_role(target_user_id uuid, new_role text)
returns void language plpgsql security definer
set search_path = public
as $$
begin
  if auth.uid() is null or public.collector_role() <> 'admin' then
    raise exception 'Недостаточно прав';
  end if;
  if new_role not in ('owner','guest','admin','archivist') then
    raise exception 'Неизвестная роль';
  end if;
  if target_user_id = auth.uid() and new_role <> 'admin' then
    raise exception 'Нельзя снять роль администратора с самого себя';
  end if;
  insert into public.change_history(user_id,change_description,field_name,old_value,new_value)
  select auth.uid(),'Изменена роль пользователя '||coalesce(username,'Пользователь'),'Роль',role,new_role
  from public.profiles where id=target_user_id;
  update public.profiles set role = new_role where id = target_user_id;
  if not found then raise exception 'Пользователь не найден'; end if;
end;
$$;
revoke all on function public.set_collector_role(uuid,text) from public;
grant execute on function public.set_collector_role(uuid,text) to authenticated;

create or replace function public.collector_touch_updated_at()
returns trigger language plpgsql
as $$ begin new.updated_at = now(); return new; end; $$;
drop trigger if exists collector_items_touch_updated_at on public.items;
create trigger collector_items_touch_updated_at before update on public.items
for each row execute procedure public.collector_touch_updated_at();

-- Автоматический журнал изменений карточек и категорий.
create or replace function public.collector_audit_item()
returns trigger language plpgsql security definer
set search_path = public
as $$
begin
  if tg_op = 'INSERT' then
    insert into public.change_history(item_id,user_id,change_description,field_name,new_value)
    values(new.id,auth.uid(),'Создана карточка предмета','Название',new.title);
    return new;
  elsif tg_op = 'DELETE' then
    insert into public.change_history(item_id,user_id,change_description,field_name,old_value)
    values(null,auth.uid(),'Удалена карточка «'||old.title||'»','Название',old.title);
    return old;
  else
    if old.title is distinct from new.title then
      insert into public.change_history(item_id,user_id,change_description,field_name,old_value,new_value) values(new.id,auth.uid(),'Изменено поле «Название»','Название',old.title,new.title);
    end if;
    if old.category_id is distinct from new.category_id then
      insert into public.change_history(item_id,user_id,change_description,field_name,old_value,new_value) values(new.id,auth.uid(),'Изменена категория','Категория',old.category_id::text,new.category_id::text);
    end if;
    if old.year is distinct from new.year then
      insert into public.change_history(item_id,user_id,change_description,field_name,old_value,new_value) values(new.id,auth.uid(),'Изменено поле «Год»','Год',old.year::text,new.year::text);
    end if;
    if old.description is distinct from new.description then
      insert into public.change_history(item_id,user_id,change_description,field_name,old_value,new_value) values(new.id,auth.uid(),'Изменено поле «Описание»','Описание',old.description,new.description);
    end if;
    if old.status is distinct from new.status then
      insert into public.change_history(item_id,user_id,change_description,field_name,old_value,new_value) values(new.id,auth.uid(),'Изменено поле «Статус»','Статус',old.status,new.status);
    end if;
    new.updated_at = now();
    return new;
  end if;
end;
$$;
drop trigger if exists collector_item_audit on public.items;
create trigger collector_item_audit after insert or update or delete on public.items
for each row execute procedure public.collector_audit_item();

create or replace function public.collector_audit_category()
returns trigger language plpgsql security definer
set search_path = public
as $$
begin
 if tg_op='INSERT' then
   insert into public.change_history(user_id,change_description,field_name,new_value) values(auth.uid(),'Создана категория «'||new.category_name||'»','Категория',new.category_name); return new;
 elsif tg_op='DELETE' then
   insert into public.change_history(user_id,change_description,field_name,old_value) values(auth.uid(),'Удалена категория «'||old.category_name||'»','Категория',old.category_name); return old;
 elsif old.category_name is distinct from new.category_name then
   insert into public.change_history(user_id,change_description,field_name,old_value,new_value) values(auth.uid(),'Переименована категория','Категория',old.category_name,new.category_name); return new;
 end if;
 return new;
end;
$$;
drop trigger if exists collector_category_audit on public.categories;
create trigger collector_category_audit after insert or update or delete on public.categories
for each row execute procedure public.collector_audit_category();

alter table public.profiles enable row level security;
alter table public.categories enable row level security;
alter table public.items enable row level security;
alter table public.photos enable row level security;
alter table public.change_history enable row level security;

drop policy if exists "profiles read self or admin" on public.profiles;
create policy "profiles read self or admin" on public.profiles for select to authenticated
using (id = auth.uid() or public.collector_has_role(array['admin']));
-- Нет политики UPDATE/INSERT для profiles: роль меняется только защищённой RPC-функцией.

drop policy if exists "categories public read" on public.categories;
create policy "categories public read" on public.categories for select to anon, authenticated using (true);
drop policy if exists "categories owner admin insert" on public.categories;
create policy "categories owner admin insert" on public.categories for insert to authenticated with check (public.collector_has_role(array['owner','admin']));
drop policy if exists "categories owner admin update" on public.categories;
create policy "categories owner admin update" on public.categories for update to authenticated using (public.collector_has_role(array['owner','admin'])) with check (public.collector_has_role(array['owner','admin']));
drop policy if exists "categories owner admin delete" on public.categories;
create policy "categories owner admin delete" on public.categories for delete to authenticated using (public.collector_has_role(array['owner','admin']));

drop policy if exists "items public read" on public.items;
create policy "items public read" on public.items for select to anon, authenticated using (true);
drop policy if exists "owner insert items" on public.items;
create policy "owner insert items" on public.items for insert to authenticated with check (public.collector_role()='owner' and created_by=auth.uid());
drop policy if exists "owner archivist update items" on public.items;
create policy "owner archivist update items" on public.items for update to authenticated using (public.collector_has_role(array['owner','archivist'])) with check (public.collector_has_role(array['owner','archivist']));
drop policy if exists "admin delete items" on public.items;
create policy "admin delete items" on public.items for delete to authenticated using (public.collector_role()='admin');

drop policy if exists "photos public read" on public.photos;
create policy "photos public read" on public.photos for select to anon, authenticated using (true);
drop policy if exists "owner archivist insert photos" on public.photos;
create policy "owner archivist insert photos" on public.photos for insert to authenticated with check (public.collector_has_role(array['owner','archivist']));
drop policy if exists "owner archivist delete photos" on public.photos;
create policy "owner archivist delete photos" on public.photos for delete to authenticated using (public.collector_has_role(array['owner','archivist']));

drop policy if exists "history role read" on public.change_history;
create policy "history role read" on public.change_history for select to authenticated using (public.collector_has_role(array['owner','archivist','admin']));
-- Вставка/изменение истории с клиента запрещены: журнал ведут триггеры БД.

-- Публичное чтение фото, загрузка только владельцем или архивариусом.
insert into storage.buckets(id,name,public,file_size_limit,allowed_mime_types)
values('collector-photos','collector-photos',true,5242880,array['image/jpeg','image/png','image/webp'])
on conflict(id) do update set public=true,file_size_limit=5242880,allowed_mime_types=array['image/jpeg','image/png','image/webp'];
drop policy if exists "collector photo public read" on storage.objects;
create policy "collector photo public read" on storage.objects for select to anon,authenticated using(bucket_id='collector-photos');
drop policy if exists "collector photo upload" on storage.objects;
create policy "collector photo upload" on storage.objects for insert to authenticated
with check(bucket_id='collector-photos' and public.collector_has_role(array['owner','archivist']));
drop policy if exists "collector photo delete" on storage.objects;
create policy "collector photo delete" on storage.objects for delete to authenticated
using(bucket_id='collector-photos' and public.collector_has_role(array['owner','archivist']));

-- Стартовые категории, если таблица пустая.
insert into public.categories(category_name,description)
select v.name, v.description from (values
 ('Книги','Книги и печатные издания'),
 ('Монеты','Монеты и денежные знаки'),
 ('Виниловые диски','Музыкальные пластинки')
) as v(name,description)
where not exists(select 1 from public.categories);
