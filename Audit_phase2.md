# Audit Phase 2 — Ingestion ↔ Retrieval Alignment

Date: 2026-07-13
Scope: Cross-check of every field/assumption the retrieval pipeline makes against what the ingestion pipeline actually produces, and vice versa. Performed after fixing the retrieval-layer timeout/dedup/content bugs from the initial integration test pass.

## Active bug (fixed)

**Page numbers rendered as floats in citations** — e.g. `"Slide 6.0-7.0"` instead of `"Slide 6-7"`.

- Pinecone stores all numeric metadata as float, even though `EnrichedChunk.page_start` / `page_end` are typed `int` in ingestion (`src/ingestion/enricher.py`).
- `ContextBuilder._build_citation()` (`src/retrieval/context_builder.py`) formatted `page_start`/`page_end` directly from raw metadata with no cast: `f"{page_start}-{page_end}"`.
- This text goes straight into the context fed to the generation LLM, so it was visible in every citation.
- **Status: fixed** — cast to `int` before formatting in `_build_citation()`.

## Structural inconsistencies (not currently crashing anything, flagged for awareness)

1. **No `config/retrieval/*.yaml` files exist at all.** Every component (hybrid_search, metadata_filter, context_builder, confidence, reranker) is silently running on hardcoded Python fallback defaults, not the "configuration-driven" design described in each module's docstring.

2. **Section-template classification is effectively disabled.** `ContextBuilderConfig._default_config()` sets `classification.enabled: False`, and even if enabled, ingestion's `chunk_type` is structural (`"slide"`, `"topic_section"`, `"..._split"`) rather than semantic (`"definition"`, `"example"`, `"formula"`) like the classifier's heuristics expect. This is why every test's context shows a single `## GENERAL` section instead of the intended definition → explanation → example ordering.

3. **Two unrelated classes both named `AssembledContext`.**
   - `src/retrieval/config.py` defines one with fields `chunks`, `confidence`, `confidence_score`, `metadata`, `query_used`, `expanded_queries`, `total_candidates_retrieved`, `retrieval_time_ms` — never actually constructed anywhere in the codebase.
   - `src/retrieval/context_builder.py` defines the real one, with fields `formatted_context`, `chunks_used`, `tokens_used`, `sections`, `citations`, `template_used`, `metadata_header`, `truncated`, `diversity_applied` — this is what `ContextBuilder.build()` actually returns and what `OrchestratorResult.assembled_context` holds at runtime.
   - `orchestrator.py` imports the `config.py` name for its type hint but assigns the `context_builder.py` shape at runtime. Works today via duck typing (only `.chunks_used` and `.formatted_context` are accessed, and both exist on the real object), but is misleading — code written against the imported type would be wrong.

4. **`RetrievedChunk` and `RetrievalResult` (`config.py`) are fully dead code** — grepped for constructor calls across `src/`, neither is ever instantiated. The real pipeline uses `RerankedChunk` (`src/retrieval/reranker.py`) end-to-end instead.

5. **Metadata filter schema declares fields ingestion never populates.** `MetadataFilterConfig._default_config()` (`src/retrieval/metadata_filter.py`) declares `is_primary` (boolean) and `tags` (array) fields, but `ChunkEnricher.to_metadata()` (`src/ingestion/enricher.py`) never sets either key. Filtering on them would silently return zero results. Not triggered by any of the 5 current pipeline configs (`src/retrieval/pipelines/*.py`), but a landmine if a filter referencing either field is added later.

6. **`ConversationState`'s modeled hierarchy is deeper than what ingestion tracks.** `ConversationState` (`src/retrieval/query_rewriter.py`) models Subject → Module → Chapter → Topic → Concept → Subconcept, but ingested Pinecone metadata only has `course_name`, `chapter_title`, and `topic` — no `module` or subconcept-level field. `MetadataFilterBuilder._build_from_conversation()` correctly never reads `state.module` or `state.current_subconcept`, so there's no live bug — just an unused/mismatched model to be aware of if module-level filtering is ever wanted.

7. **Embedding dimension bookkeeping is misleading.** `EmbeddingGenerator.dimensions` reports `768` (from `MODEL_CONFIGS["gemini-embedding-001"].default_dimensions`), but a bug means that value is never propagated to `provider.dimensions`, so it's never actually passed to the Gemini API as `output_dimensionality`. The real output is `3072`, which happens to match the Pinecone index (`DIMENSIONS = 3072` in `src/ingestion/vector_store.py`) only by coincidence. If the propagation bug is fixed in isolation without also updating the index dimension, embeddings would silently drop to 768-dim and become incompatible with the existing 3072-dim index.

## Context

This audit followed a broader debugging pass (see conversation history) that fixed:
- Embedding fan-out (5 sequential API calls per query → 1 batched call)
- A `ConfidenceLevel` enum arithmetic crash in retry/timeout/fallback pipeline builders
- Missing agent LLM call timeout (was blowing the whole retrieval budget)
- Retry logic that didn't respect remaining time budget
- A dedup bug that collapsed all candidates down to 1 chunk per query (chunk_id string-splitting instead of using the real `parent_chunk_id` field)
- Missing chunk content in Pinecone metadata (ingestion never stored it; retrieval fell back to echoing the query text, which cascaded into the reranker dropping every candidate)

After those fixes plus the content backfill, 11/12 integration test queries returned real, relevant content with meaningful confidence scores (0.545–0.813) in ~2–2.4s each.
