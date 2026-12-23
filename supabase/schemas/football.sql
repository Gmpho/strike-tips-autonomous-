-- Strike Tips Paid Football & Entitlements Schema (v1).
-- Matches supabase/schemas/rls.sql conventions:
--   - (select auth.uid()) evaluated once per query.
--   - Users read-only on entitlements; service_role writes via verified webhooks.
--   - Completely isolated from horse-racing ledger & predictor league tables.

create table if not exists public.premium_entitlements (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references auth.users(id) on delete cascade,
    feature text not null check (feature in ('football', 'pro_bundle', 'pdf_picks')),
    status text not null check (status in ('active', 'trialing', 'past_due', 'canceled')),
    provider text not null check (provider in ('paystack', 'stripe', 'manual')),
    provider_ref text not null,
    current_period_end timestamptz not null,
    updated_at timestamptz not null default now(),
    unique (user_id, feature)
);

create table if not exists public.football_fixtures (
    fixture_id text primary key,
    league text not null,
    home_team text not null,
    away_team text not null,
    kickoff_iso timestamptz not null,
    status text not null default 'scheduled'
        check (status in ('scheduled', 'live', 'finished', 'postponed', 'void')),
    home_score int,
    away_score int,
    home_form_json jsonb not null default '{}'::jsonb,
    away_form_json jsonb not null default '{}'::jsonb,
    source text not null default 'api',
    updated_at timestamptz not null default now()
);

create table if not exists public.football_edges (
    id uuid primary key default gen_random_uuid(),
    fixture_id text not null references public.football_fixtures(fixture_id) on delete cascade,
    market text not null,
    bookmaker text not null default 'consensus',
    book_odds numeric not null check (book_odds > 1.0),
    fair_odds numeric not null check (fair_odds > 1.0),
    fair_prob numeric not null check (fair_prob > 0 and fair_prob < 1),
    implied_prob numeric not null check (implied_prob > 0 and implied_prob < 1),
    edge numeric not null,
    expected_value numeric not null,
    kelly_fraction numeric not null check (kelly_fraction >= 0 and kelly_fraction <= 0.05),
    confidence text not null check (confidence in ('STRONG_VALUE', 'VALUE', 'MARGINAL', 'NO_EDGE')),
    is_free_pick boolean not null default false,
    outcome text check (outcome in ('WON', 'LOST', 'VOID', 'EXPIRED')),
    created_at timestamptz not null default now(),
    unique (fixture_id, market, bookmaker)
);

create table if not exists public.football_alert_rules (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references auth.users(id) on delete cascade,
    name text not null,
    rule_json jsonb not null,
    enabled boolean not null default true,
    created_at timestamptz not null default now()
);

-- Row Level Security
alter table public.premium_entitlements enable row level security;
alter table public.football_fixtures enable row level security;
alter table public.football_edges enable row level security;
alter table public.football_alert_rules enable row level security;

-- Entitlements: owner read-only; ONLY service_role writes via verified webhook.
create policy entitlements_owner_read on public.premium_entitlements for select
    to authenticated using ((select auth.uid()) = user_id);
create policy entitlements_service_all on public.premium_entitlements for all
    to service_role using (true) with check (true);

-- Fixtures: public read for teaser schedule; service_role writes.
create policy football_fixtures_public_read on public.football_fixtures for select
    using (true);
create policy football_fixtures_service_all on public.football_fixtures for all
    to service_role using (true) with check (true);

-- Edges: one SELECT policy per role (avoids multiple_permissive_policies advisor).
-- anon sees free picks; authenticated sees free picks plus paid edges with active entitlement.
create policy football_edges_anon_free_read on public.football_edges for select
    to anon using (is_free_pick = true);
create policy football_edges_authenticated_read on public.football_edges for select
    to authenticated using (
        is_free_pick = true
        or exists (
            select 1 from public.premium_entitlements e
            where e.user_id = (select auth.uid())
              and e.feature in ('football', 'pro_bundle')
              and e.status in ('active', 'trialing')
              and e.current_period_end > now()
        )
    );
create policy football_edges_service_all on public.football_edges for all
    to service_role using (true) with check (true);

-- Alert rules: owner-scoped CRUD.
create policy football_alert_rules_owner_all on public.football_alert_rules for all
    to authenticated
    using ((select auth.uid()) = user_id)
    with check ((select auth.uid()) = user_id);

-- Indexes
create index if not exists entitlements_user_feature_idx
    on public.premium_entitlements (user_id, feature);
create index if not exists football_fixtures_league_kickoff_idx
    on public.football_fixtures (league, kickoff_iso);
create index if not exists football_edges_fixture_idx
    on public.football_edges (fixture_id);
create index if not exists football_edges_free_idx
    on public.football_edges (is_free_pick, created_at desc)
    where is_free_pick = true;
create index if not exists football_alert_rules_user_idx
    on public.football_alert_rules (user_id);

-- API role grants (migration football_schema_grants_v1).
-- Supabase default privileges only give REFERENCES/TRIGGER/TRUNCATE, so DML must be explicit.
grant select on public.premium_entitlements to authenticated;
grant all on public.premium_entitlements to service_role;

grant select on public.football_fixtures to anon, authenticated;
grant all on public.football_fixtures to service_role;

grant select on public.football_edges to anon, authenticated;
grant all on public.football_edges to service_role;

grant select, insert, update, delete on public.football_alert_rules to authenticated;
grant all on public.football_alert_rules to service_role;
