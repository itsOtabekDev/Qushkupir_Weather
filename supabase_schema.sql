create table public.weather_subscribers (
    chat_id bigint primary key,
    city text not null default 'Кушкупир',
    created_at timestamptz not null default now()
);

alter table public.weather_subscribers enable row level security;
