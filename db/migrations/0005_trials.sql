-- 0005: ClinicalTrials.gov studies (breast cancer, phase 3, interventional).
-- Only the protocol modules listed in coa.trials.ingest.KEPT_MODULES are kept:
-- contact and location details (names, phone numbers, e-mails) are dropped
-- before storage, so no personal data enters the database.
create table trials (
    nct_id            text primary key check (nct_id ~ '^NCT[0-9]{8}$'),
    brief_title       text not null,
    official_title    text,
    overall_status    text,
    study_type        text,
    phases            text[] not null default '{}',
    lead_sponsor      text,
    last_update_date  date not null,      -- lastUpdatePostDateStruct.date upstream
    raw_sha256        text not null check (raw_sha256 ~ '^[0-9a-f]{64}$'),
    raw               jsonb not null,     -- the kept modules, unmodified
    processed_at      timestamptz not null default now(),
    constraint trials_no_contacts check (
        not (raw ? 'contactsLocationsModule') and not (raw ? 'resultsSection'))
);

-- Outcome measures exactly as registered. Never edited: entity resolution
-- writes links in a separate table.
create table trial_outcomes (
    nct_id       text not null references trials (nct_id) on delete cascade,
    kind         text not null check (kind in ('primary', 'secondary', 'other')),
    position     int  not null check (position >= 0),
    measure      text not null,
    description  text,
    time_frame   text,
    primary key (nct_id, kind, position)
);

alter table trials enable row level security;
alter table trial_outcomes enable row level security;
