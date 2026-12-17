-- 0008: Okapi BM25 for the full-text ranking, and a weight for it in fusion.
--
-- Why: ts_rank_cd has no inverse document frequency, so words that appear in
-- most chunks (FDA, EMA, patient, PRO, trial) count as much as rare ones.
-- On the v0.3 question set BM25 raised full-text MRR from 0.346 to 0.592 and
-- won on both halves of the set (docs/experiments/2026-12-fts-and-fusion.md).
--
-- * Document frequencies, corpus size and average length are computed per
--   query over the *eligible* chunks (current versions, caller's filters,
--   RLS), so there are no statistics tables to refresh and nothing a caller
--   may not see influences the ranking.
-- * The small per-query CTEs are MATERIALIZED: inlined, the planner
--   re-evaluated the document-frequency subqueries once per candidate row
--   (5.7 s instead of 0.1 s on 757 chunks).
-- * k1 = 1.2 and b = 0.75 (textbook defaults, not tuned on the question set).
-- * fts_ranking = 'ts_rank_cd' keeps the previous ranking for comparison.
-- * fts_weight scales the full-text term in Reciprocal Rank Fusion
--   (w / (k + rank)); 1.0 is plain RRF.

create function coa_tsvector_length(v tsvector)
returns int
language sql immutable parallel safe
as $$
    select coalesce(sum(cardinality(positions)), 0)::int from unnest(v)
$$;

alter table chunks
    add column fts_length int generated always as (
        coa_tsvector_length(to_tsvector('english'::regconfig, section_title || ' ' || text))) stored;

drop function hybrid_search(text, vector, int, int, text, text, text[], text[]);

create function hybrid_search(
    query_text              text,
    query_embedding         vector(1024),
    match_count             int     default 40,
    rrf_k                   int     default 50,
    mode                    text    default 'hybrid',
    filter_coa_type         text    default null,
    filter_source           text[]  default null,
    filter_classification   text[]  default null,
    fts_ranking             text    default 'bm25',
    fts_weight              double precision default 1.0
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
    select c.id, c.fts, c.fts_length, c.embedding, d.source_id
    from chunks c
    join document_versions v on v.id = c.version_id
    join documents d on d.id = v.document_id
    where v.superseded_at is null
      and (filter_coa_type is null or filter_coa_type = any (c.coa_types))
      and (filter_source is null or d.source_id = any (filter_source))
      and (filter_classification is null or c.classification = any (filter_classification))
),
-- ts_rank_cd ranking (before 0008)
q as (select coa_or_tsquery(query_text) as tsq),
fts_cd as (
    select e.id,
           row_number() over (order by ts_rank_cd(e.fts, q.tsq) desc, e.id) as rank_ix
    from eligible e, q
    where mode in ('hybrid', 'fts') and fts_ranking = 'ts_rank_cd' and e.fts @@ q.tsq
),
-- BM25 ranking
qlex as materialized (
    select distinct l.lexeme
    from unnest(to_tsvector('english', query_text)) l
    where mode in ('hybrid', 'fts') and fts_ranking = 'bm25'
),
qbm as materialized (select string_agg(quote_literal(lexeme), ' | ')::tsquery as tsq from qlex),
corpus as materialized (select count(*)::float as n, greatest(avg(fts_length), 1)::float as avgdl from eligible),
df as materialized (
    select ql.lexeme,
           (select count(*) from eligible e where e.fts @@ quote_literal(ql.lexeme)::tsquery)::float as ndoc
    from qlex ql
),
bm25 as (
    select e.id,
           sum(ln(1 + (c.n - df.ndoc + 0.5) / (df.ndoc + 0.5))
               * u.tf * 2.2 / (u.tf + 1.2 * (0.25 + 0.75 * e.fts_length / c.avgdl))) as score
    from eligible e
    cross join qbm
    cross join corpus c
    cross join lateral (select l.lexeme, cardinality(l.positions) as tf from unnest(e.fts) l) u
    join df on df.lexeme = u.lexeme
    where qbm.tsq is not null and e.fts @@ qbm.tsq
    group by e.id
),
fts_bm as (
    select id, row_number() over (order by score desc, id) as rank_ix from bm25
),
full_text as (
    select id, rank_ix from fts_cd
    union all
    select id, rank_ix from fts_bm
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
           coalesce(fts_weight / (rrf_k + f.rank_ix), 0.0) + coalesce(1.0 / (rrf_k + s.rank_ix), 0.0) as score,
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
