-- 0006: entity resolution from outcome text to registry instruments.
-- trial_outcomes is never modified: links live here, with how they were found.

-- A person's decision on "this verbatim text mentions this instrument". Keyed
-- by the text hash, so a decision survives re-ingestion and applies to every
-- trial that registered the same wording.
create table resolution_decisions (
    text_sha256    text not null check (text_sha256 ~ '^[0-9a-f]{64}$'),
    instrument_id  text not null references instruments (id),
    decision       text not null check (decision in ('accepted', 'rejected')),
    reviewer       text not null,
    note           text,
    decided_at     timestamptz not null default now(),
    primary key (text_sha256, instrument_id)
);

create table outcome_instrument_links (
    nct_id            text not null,
    kind              text not null,
    position          int  not null,
    instrument_id     text not null references instruments (id),
    field             text not null check (field in ('measure', 'description')),
    text_sha256       text not null check (text_sha256 ~ '^[0-9a-f]{64}$'),
    matched_text      text not null,          -- the span as it appears upstream
    alias             text not null,          -- the registry alias that matched
    method            text not null check (method in ('exact', 'normalized', 'fuzzy')),
    confidence        numeric(4, 3) not null check (confidence between 0 and 1),
    review_status     text not null check (review_status in ('auto_accepted', 'pending', 'accepted', 'rejected')),
    resolver_version  text not null,
    resolved_at       timestamptz not null default now(),
    primary key (nct_id, kind, position, instrument_id),
    foreign key (nct_id, kind, position) references trial_outcomes (nct_id, kind, position) on delete cascade
);
create index outcome_instrument_links_instrument_idx on outcome_instrument_links (instrument_id);
create index outcome_instrument_links_pending_idx on outcome_instrument_links (review_status) where review_status = 'pending';

-- What downstream code may treat as resolved: automatic matches above the
-- threshold and matches a person accepted. Pending and rejected never appear.
create view resolved_outcome_instruments with (security_invoker = true) as
select l.nct_id, l.kind, l.position, l.instrument_id, l.method, l.confidence, l.review_status,
       o.measure, o.description, o.time_frame
from outcome_instrument_links l
join trial_outcomes o using (nct_id, kind, position)
where l.review_status in ('auto_accepted', 'accepted');

alter table resolution_decisions enable row level security;
alter table outcome_instrument_links enable row level security;
