-- 0001: documentary evidence domain (sources, documents, versions, chunks).
-- See docs/architecture.md#data-model. Applied by `coa db migrate`.

create extension if not exists vector;

-- Sources mirror registry/sources.yaml (synced by `coa registry sync`).
create table sources (
    id                      text primary key,
    title                   text not null,
    issuer                  text not null,
    source_type             text not null,
    jurisdiction            text,
    status                  text,
    url                     text not null check (url like 'https://%'),
    download_url            text check (download_url like 'https://%'),
    format                  text,
    phase                   text,
    publication_date        text,
    classification          text not null check (classification in (
                                'P1_public_redistributable',
                                'P2_public_restricted',
                                'P3_proprietary_synthetic')),
    licence_summary         text,
    licence_terms_url       text not null check (licence_terms_url like 'https://%'),
    redistribution_allowed  boolean not null,
    attribution_required    boolean not null default false,
    licence_verified        boolean not null,
    verified_on             date,
    registry_entry          jsonb not null,
    synced_at               timestamptz not null default now(),
    -- Non-redistributable material can never be classified as redistributable text.
    constraint sources_licence_matches_class check (
        redistribution_allowed or classification <> 'P1_public_redistributable')
);

-- One logical document per source URL; content changes create new versions.
create table documents (
    id          bigint generated always as identity primary key,
    source_id   text not null references sources (id),
    url         text not null,
    created_at  timestamptz not null default now(),
    unique (source_id, url)
);

-- Immutable versions keyed by content hash.
create table document_versions (
    id              bigint generated always as identity primary key,
    document_id     bigint not null references documents (id),
    sha256          text not null check (sha256 ~ '^[0-9a-f]{64}$'),
    byte_size       bigint not null check (byte_size > 0),
    content_type    text,
    retrieved_at    timestamptz not null default now(),
    storage_path    text,
    page_count      int check (page_count > 0),
    parser          text,
    parser_version  text,
    status          text not null default 'downloaded'
                    check (status in ('downloaded', 'loaded')),
    loaded_at       timestamptz,
    superseded_at   timestamptz,
    superseded_by   bigint references document_versions (id),
    unique (document_id, sha256)
);

create table chunks (
    id                      bigint generated always as identity primary key,
    version_id              bigint not null references document_versions (id),
    chunk_index             int not null check (chunk_index >= 0),
    text                    text not null check (length(btrim(text)) > 0),
    section_path            text[] not null default '{}',
    section_title           text not null default '',
    page                    int not null check (page >= 1),
    page_end                int check (page_end >= page),
    bbox                    jsonb,
    classification          text not null check (classification in (
                                'P1_public_redistributable',
                                'P2_public_restricted',
                                'P3_proprietary_synthetic')),
    redistribution_allowed  boolean not null,
    content_hash            text not null check (content_hash ~ '^[0-9a-f]{64}$'),
    token_count             int,
    coa_types               text[] not null default '{}',
    embedding               vector(1024),
    embedding_model         text,
    embedding_revision      text,
    embedding_device        text,
    fts                     tsvector generated always as (
                                to_tsvector('english'::regconfig, section_title || ' ' || text)) stored,
    created_at              timestamptz not null default now(),
    unique (version_id, chunk_index),
    unique (version_id, content_hash),
    constraint chunks_embedding_provenance check (
        embedding is null or (embedding_model is not null and embedding_revision is not null))
);

create index chunks_fts_idx on chunks using gin (fts);
create index chunks_embedding_idx on chunks using hnsw (embedding vector_cosine_ops);
create index chunks_version_idx on chunks (version_id);
create index document_versions_current_idx on document_versions (document_id) where superseded_at is null;

-- Public view: only current, redistributable P1 text.
create view public_chunks with (security_invoker = true) as
select c.*
from chunks c
join document_versions v on v.id = c.version_id
where v.superseded_at is null
  and c.classification = 'P1_public_redistributable'
  and c.redistribution_allowed;

-- Row Level Security on every table. No policies yet (v0.4 adds roles), so
-- Supabase's API roles (anon, authenticated) see nothing; the pipeline connects
-- as the database owner.
alter table sources enable row level security;
alter table documents enable row level security;
alter table document_versions enable row level security;
alter table chunks enable row level security;
