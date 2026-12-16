-- 0002: hybrid retrieval. Full-text (tsvector, GIN) and vector (pgvector, HNSW)
-- rankings fused with Reciprocal Rank Fusion, following the Supabase hybrid
-- search pattern: https://supabase.com/docs/guides/ai/hybrid-search
--
-- * Filters are applied inside each ranking, before fusion, so a chunk the
--   caller may not see never enters the list.
-- * security invoker: the function runs with the caller's permissions and RLS.
-- * Only current (not superseded) versions are searched.
-- * mode = 'hybrid' | 'fts' | 'vector' lets the evaluation compare configurations.

-- OR-combined English query: natural-language questions rarely contain every
-- term of a passage, so AND (plainto_tsquery) would miss most matches.
-- Hyphenated terms such as PRO-CTCAE stay as phrases.
create function coa_or_tsquery(query_text text)
returns tsquery
language sql immutable parallel safe
as $$
    select coalesce(
        nullif(replace(plainto_tsquery('english', query_text)::text, ' & ', ' | '), '')::tsquery,
        ''::tsquery)
$$;

create function hybrid_search(
    query_text              text,
    query_embedding         vector(1024),
    match_count             int     default 40,
    rrf_k                   int     default 50,
    mode                    text    default 'hybrid',
    filter_coa_type         text    default null,
    filter_source           text[]  default null,
    filter_classification   text[]  default null
)
returns table (
    chunk_id        bigint,
    version_id      bigint,
    source_id       text,
    text            text,
    section_path    text[],
    page            int,
    page_end        int,
    score           double precision,
    fts_rank        int,
    vector_rank     int
)
language sql stable security invoker
as $$
with eligible as (
    select c.id, c.fts, c.embedding, d.source_id
    from chunks c
    join document_versions v on v.id = c.version_id
    join documents d on d.id = v.document_id
    where v.superseded_at is null
      and (filter_coa_type is null or filter_coa_type = any (c.coa_types))
      and (filter_source is null or d.source_id = any (filter_source))
      and (filter_classification is null or c.classification = any (filter_classification))
),
q as (select coa_or_tsquery(query_text) as tsq),
full_text as (
    select e.id,
           row_number() over (order by ts_rank_cd(e.fts, q.tsq) desc, e.id) as rank_ix
    from eligible e, q
    where mode in ('hybrid', 'fts') and e.fts @@ q.tsq
    order by rank_ix
    limit match_count * 2
),
semantic as (
    select e.id,
           row_number() over (order by e.embedding <=> query_embedding, e.id) as rank_ix
    from eligible e
    where mode in ('hybrid', 'vector') and query_embedding is not null and e.embedding is not null
    order by rank_ix
    limit match_count * 2
),
fused as (
    select coalesce(f.id, s.id) as id,
           coalesce(1.0 / (rrf_k + f.rank_ix), 0.0) + coalesce(1.0 / (rrf_k + s.rank_ix), 0.0) as score,
           f.rank_ix::int as fts_rank,
           s.rank_ix::int as vector_rank
    from full_text f
    full outer join semantic s on s.id = f.id
)
select c.id, c.version_id, d.source_id, c.text, c.section_path, c.page, c.page_end,
       fu.score, fu.fts_rank, fu.vector_rank
from fused fu
join chunks c on c.id = fu.id
join document_versions v on v.id = c.version_id
join documents d on d.id = v.document_id
order by fu.score desc, c.id
limit match_count
$$;
