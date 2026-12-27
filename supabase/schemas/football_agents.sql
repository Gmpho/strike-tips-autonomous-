-- Strike Tips AI Football Copy-Agents Schema (v1).
-- Matches supabase/schemas/football.sql & rls.sql conventions:
--   - (select auth.uid()) evaluated once per query.
--   - Public read on agent personas, slips, and legs; service_role writes.
--   - Owner-scoped read/write on user_copied_slips.

create table if not exists public.ai_agents (
    id uuid primary key default gen_random_uuid(),
    slug text not null unique,
    name text not null,
    description text not null default '',
    risk_profile text not null default 'MODERATE',
    kelly_multiplier numeric not null default 0.25,
    max_legs int not null default 1,
    max_stake_pct numeric not null default 2.5,
    edge_min_pct numeric not null default 3.5,
    edge_max_pct numeric not null default 12.0,
    bankroll_balance numeric not null default 10000.0,
    total_roi_pct numeric not null default 0.0,
    avg_clv_pct numeric not null default 0.0,
    win_streak int not null default 0,
    active boolean not null default true,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table if not exists public.agent_slips (
    id uuid primary key default gen_random_uuid(),
    agent_id uuid not null references public.ai_agents(id) on delete cascade,
    status text not null default 'OPEN'
        check (status in ('OPEN', 'LOCKED_LIVE', 'SETTLED', 'VOID')),
    slip_type text not null
        check (slip_type in ('SINGLE', 'ACCUMULATOR', 'SGP')),
    combined_book_odds numeric not null check (combined_book_odds > 1.0),
    combined_fair_odds numeric not null check (combined_fair_odds > 1.0),
    net_ev_pct numeric not null,
    recommended_kelly_pct numeric not null check (recommended_kelly_pct >= 0),
    agent_stake_zar numeric not null check (agent_stake_zar >= 0),
    reasoning_tags jsonb not null default '[]'::jsonb,
    locks_at timestamptz not null,
    settled_at timestamptz,
    pnl_zar numeric,
    created_at timestamptz not null default now()
);

create table if not exists public.agent_slip_legs (
    id uuid primary key default gen_random_uuid(),
    slip_id uuid not null references public.agent_slips(id) on delete cascade,
    fixture_id text not null,
    league text not null,
    home_team text not null,
    away_team text not null,
    market_code text not null,
    market_key text not null,
    selection_label text not null,
    book_odds numeric not null check (book_odds > 1.0),
    fair_odds numeric not null check (fair_odds > 1.0),
    edge_pct numeric not null,
    kickoff_iso timestamptz not null,
    result text not null default 'PENDING'
        check (result in ('PENDING', 'WON', 'LOST', 'VOID'))
);

create table if not exists public.user_copied_slips (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references auth.users(id) on delete cascade,
    agent_slip_id uuid not null references public.agent_slips(id) on delete cascade,
    user_bankroll_zar numeric not null check (user_bankroll_zar > 0),
    scaled_stake_zar numeric not null check (scaled_stake_zar >= 0),
    created_at timestamptz not null default now()
);

-- Row Level Security
alter table public.ai_agents enable row level security;
alter table public.agent_slips enable row level security;
alter table public.agent_slip_legs enable row level security;
alter table public.user_copied_slips enable row level security;

-- ai_agents: public read; service_role writes.
create policy ai_agents_public_read on public.ai_agents for select
    using (true);
create policy ai_agents_service_all on public.ai_agents for all
    to service_role using (true) with check (true);

-- agent_slips: public read; service_role writes.
create policy agent_slips_public_read on public.agent_slips for select
    using (true);
create policy agent_slips_service_all on public.agent_slips for all
    to service_role using (true) with check (true);

-- agent_slip_legs: public read; service_role writes.
create policy agent_slip_legs_public_read on public.agent_slip_legs for select
    using (true);
create policy agent_slip_legs_service_all on public.agent_slip_legs for all
    to service_role using (true) with check (true);

-- user_copied_slips: owner-scoped CRUD; service_role all.
create policy user_copied_slips_owner_all on public.user_copied_slips for all
    to authenticated
    using ((select auth.uid()) = user_id)
    with check ((select auth.uid()) = user_id);
create policy user_copied_slips_service_all on public.user_copied_slips for all
    to service_role using (true) with check (true);

-- Indexes
create index if not exists ai_agents_slug_idx
    on public.ai_agents (slug);
create index if not exists agent_slips_agent_status_idx
    on public.agent_slips (agent_id, status, created_at desc);
create index if not exists agent_slip_legs_slip_idx
    on public.agent_slip_legs (slip_id);
create index if not exists agent_slip_legs_fixture_idx
    on public.agent_slip_legs (fixture_id);
create index if not exists user_copied_slips_user_idx
    on public.user_copied_slips (user_id, created_at desc);

-- API role grants
grant select on public.ai_agents to anon, authenticated;
grant all on public.ai_agents to service_role;

grant select on public.agent_slips to anon, authenticated;
grant all on public.agent_slips to service_role;

grant select on public.agent_slip_legs to anon, authenticated;
grant all on public.agent_slip_legs to service_role;

grant select, insert, update, delete on public.user_copied_slips to authenticated;
grant all on public.user_copied_slips to service_role;
