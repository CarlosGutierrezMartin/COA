-- 0003: agent traces. Every run and every step (model call or tool call) is stored.
create table agent_runs (
    id              uuid primary key,
    question        text not null,
    model           text not null,
    status          text not null default 'running'
                    check (status in ('running', 'answered', 'partially_answered', 'abstained',
                                      'incomplete', 'error')),
    partial         boolean not null default false,
    budget          jsonb not null,
    usage           jsonb not null default '{}',
    cost_usd        numeric(10, 6) not null default 0,
    answer          jsonb,
    error           text,
    replayed        boolean not null default false,
    started_at      timestamptz not null default now(),
    finished_at     timestamptz
);

create table agent_steps (
    id              bigint generated always as identity primary key,
    run_id          uuid not null references agent_runs (id),
    step_index      int not null,
    kind            text not null check (kind in ('model', 'tool', 'harness')),
    name            text,
    arguments       jsonb,
    result          jsonb,
    is_error        boolean not null default false,
    input_tokens    int,
    output_tokens   int,
    latency_ms      int,
    model           text,
    created_at      timestamptz not null default now(),
    unique (run_id, step_index)
);

create index agent_steps_run_idx on agent_steps (run_id);

alter table agent_runs enable row level security;
alter table agent_steps enable row level security;
