-- 0004: instrument registry. Metadata about instruments only: never item text.
create table licensors (
    id          text primary key,
    name        text not null unique,
    synced_at   timestamptz not null default now()
);

create table instruments (
    id              text primary key,
    acronym         text,
    name            text,
    coa_type        text not null check (coa_type in ('PRO', 'ClinRO', 'ObsRO', 'PerfO')),
    licensor_id     text references licensors (id),
    source_ids      text[] not null default '{}',
    registry_entry  jsonb not null,
    synced_at       timestamptz not null default now(),
    constraint instruments_named check (acronym is not null or name is not null),
    -- Defence in depth: the registry must never carry item wording.
    constraint instruments_no_items check (
        not (registry_entry ? 'items') and not (registry_entry ? 'item_text'))
);

-- Conditions of use, one row per instrument. verified = false means nobody has
-- checked the licensor's terms: the instrument may be listed, but no licence
-- claim may be shown.
create table usage_rights (
    instrument_id           text primary key references instruments (id),
    verified                boolean not null,
    licence_type            text,
    commercial_use          text,
    redistribution_allowed  boolean,
    terms_url               text check (terms_url like 'https://%'),
    verified_on             date,
    unverified_reason       text,
    constraint usage_rights_verified_complete check (
        not verified or (terms_url is not null and verified_on is not null
                         and redistribution_allowed is not null))
);

-- Names under which an instrument appears in free text (outcome measures).
create table instrument_aliases (
    instrument_id   text not null references instruments (id),
    alias           text not null,
    normalized      text not null,
    primary key (instrument_id, normalized)
);
create unique index instrument_aliases_normalized_idx on instrument_aliases (normalized);

alter table licensors enable row level security;
alter table instruments enable row level security;
alter table usage_rights enable row level security;
alter table instrument_aliases enable row level security;
