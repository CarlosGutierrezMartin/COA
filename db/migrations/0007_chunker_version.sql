-- v0.3: record which chunker produced a version's chunks, so a chunking change
-- (here: removing running headers and line numbers) can re-chunk a document
-- version that is already loaded without a new download. Null = chunker "1".
alter table document_versions add column if not exists chunker_version text;
