create table public.weather_subscribers (
    chat_id bigint primary key,
    city text not null default 'Кушкупир',
    created_at timestamptz not null default now()
);

alter table public.weather_subscribers enable row level security;

grant usage on schema public to service_role;
grant select, insert, update, delete on table public.weather_subscribers to service_role;
