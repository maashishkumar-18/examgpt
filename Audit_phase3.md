# Phase 3 Audit — Generation Layer

**Scope:** `src/generation/` (config.py, prompt_builder.py, llm_client.py, post_processor.py, orchestrator.py) and `src/config/generation/` (generation.yaml, models.yaml, post_processing.yaml, prompts/*.yaml)

**Method:** Full read of all five generation-layer source files, all four YAML config files, and repo-wide grep for cross-layer imports (retrieval, Pinecone, embeddings, reranker) and test coverage.

**Overall verdict:** The layered architecture and phase boundary are sound — Generation is genuinely retrieval-independent and consumes/produces only `GenerationRequest`/`GenerationResponse`. One unhandled-exception crash path that directly violated Objective 8's success criterion has been **fixed and verified** (see Addendum below). Remaining items are two explicit placeholder implementations, no automated test suite, and several smaller contract/config leaks detailed below — none of which block Phase 4 integration.

> **Addendum (post-review):** After discussion, the reviewer reclassified two findings and one fix was applied:
> - **Fixed:** the unguarded `get_mode_config`/`get_model_config` crash path (Objective 8, High) — see "Addendum: Fix Applied" at the end of this document.
> - **Reclassified — accepted as designed:** "PromptBuilder formats citations" is no longer treated as a violation. Embedding citation markers into LLM-facing context is a different responsibility from formatting citations for the end user (which remains exclusively PostProcessor's job); the shared `CitationFormatter` utility spanning both is acceptable.
> - **Reclassified — downgraded to Medium:** absence of an automated test suite. Manual, real-data validation exists for all four components plus the full pipeline, which is more coverage than "no testing" implies. Recommended to add pytest after Phase 4 stabilizes rather than block on it now.

---

## Objective 1 — Architecture Integrity

| Check | Result |
|---|---|
| PromptBuilder only builds prompts | ✅ Pass |
| LLMClient only talks to providers | ✅ Pass |
| PostProcessor only cleans/validates/formats | ✅ Pass |
| Orchestrator only coordinates | ✅ Pass (mostly — see note) |
| No circular dependencies | ✅ Pass — clean DAG: `config.py` ← `{prompt_builder, llm_client, post_processor}` ← `orchestrator` |

**Findings:**
- **Minor duplication:** `CitationFormatter.format_chunk()` and `format_citation()` in [config.py:515-545](src/generation/config.py#L515-L545) are near-identical bodies (same branching on `CitationStyle`, differing only in which dataclass they read fields from). Low severity, but it is duplicated business logic that could be one method taking either type.
- **Minor duplication:** `section_headers` dict in `StandardContextAssembly.__init__` ([prompt_builder.py:287-302](src/generation/prompt_builder.py#L287-L302)) defines the key `"conclusion"` twice (lines 296 and 301, both `"## CONCLUSION"`). Harmless (same value) but indicates copy-paste residue.
- **Minor redundancy:** `GenerationOrchestrator.__init__` constructs its own `ContextAssembler(strategy=StandardContextAssembly())` ([orchestrator.py:152-155](src/generation/orchestrator.py#L152-L155)) which is unconditionally overwritten on the very first call to `generate()` via `strategy_selector.select()` + `prompt_builder.set_assembly_strategy()` ([orchestrator.py:187-188](src/generation/orchestrator.py#L187-L188)). Dead construction, not a bug.

## Objective 2 — Contract Integrity

| Contract | Used consistently? |
|---|---|
| GenerationRequest, Prompt, GeneratedAnswer, GenerationResponse, RetrievedChunk, RetrievalMetadata, Citation, UsageStats, ModelInfo | ✅ All present in `config.py`, all typed dataclasses, all threaded through the pipeline without dict substitutes |

**Findings:**
- **Deliberate escape hatches remain:** `RetrievedChunk.metadata`, `RetrievalMetadata.extra`, `UsageStats.provider_metadata`, `ModelInfo.extra`, `ExamPattern.extra`, and `GeneratedAnswer.raw_response: Any` are all open `Dict[str, Any]`/`Any` fields. This is a reasonable, contained way to carry provider-specific data, but it means "no ad-hoc dictionaries" is not literally true — flag as an accepted, bounded exception rather than a violation.
- **Dead contract fields (hidden assumption, inverse direction):** `GenerationRequest.conversation_history`, `exam_pattern`, and `syllabus_reference` are declared fields but are **never read anywhere in the pipeline** — grep confirms zero references outside their declaration in `config.py`. `PromptBuilder.build()` only pulls `context`, `context_header`, `query`, `course`, `chapter` into its variable map ([prompt_builder.py:751-757](src/generation/prompt_builder.py#L751-L757)). A caller populating `conversation_history` or `exam_pattern` today gets no behavioral effect and no warning — a silent no-op. This should either be wired in or documented as reserved-for-future.

## Objective 3 — Configuration Audit

| File | Verified |
|---|---|
| generation.yaml | ✅ modes, default_mode, default_model_key, versions |
| models.yaml | ✅ 3 models (gemini_flash, gemini_pro, gpt4) with provider, temperature, tokens, retries, timeouts |
| post_processing.yaml | ✅ citation style, grounding thresholds, cleanup flags |
| prompt templates | ✅ context_aware.yaml, simple_explanation.yaml — full system/user text lives in YAML, none in code |
| Env vars | ✅ `EXAMGPT_GENERATION_CONFIG_DIR`, `EXAMGPT_GENERATION_DEFAULT_MODE`, `EXAMGPT_GENERATION_DEFAULT_MODEL`, `EXAMGPT_PROMPT_TEMPLATES_DIR`, `GEMINI_API_KEY`, `OPENAI_API_KEY` |

**Findings:**
- No hardcoded `temperature = 0.3` or `model = "gemini-2.5-flash"` in business logic (prompt_builder.py, llm_client.py, post_processor.py, orchestrator.py) — confirmed by grep. All such values only appear as **dataclass field defaults** in `config.py` (`ModelConfig.temperature: float = 0.3` etc., [config.py:308](src/generation/config.py#L308)) and as **YAML fallback defaults** inside `from_yaml()` (`model_data.get("temperature", 0.3)`, [config.py:419](src/generation/config.py#L419)). These are intentional fallback safety nets, but they duplicate the YAML values in two places — if `models.yaml` is ever edited without also updating the dataclass default (or vice versa), the two can silently drift, and a missing/malformed YAML key degrades silently rather than failing loudly.
- **Citation style is only partially externalized.** `CitationStyle` (the enum: inline/footnote/appended/none) is config-driven, but the actual **string templates** are hardcoded in `CitationFormatter` — e.g. `f"[{course_name} | {chapter_title} | {location_str}]"` and `f"Pages {start}-{end}"` / `f"Slide {start}"` ([config.py:524-529](src/generation/config.py#L524-L529), [config.py:553-566](src/generation/config.py#L553-L566)). Changing the bracket/pipe format or location wording requires a code change, not a YAML edit — a literal violation of "no hardcoded citation styles" and of the success criterion "changing configuration requires editing YAML only."
- Similarly, `CitationExtractor`'s detection pattern (`r'\[([^\]]+)\]'`) and its `_is_citation` heuristics (pipe-detection, `slide|page` regex) are hardcoded in `post_processor.py` ([post_processor.py:64, 85-100](src/generation/post_processor.py#L64)), not configurable via YAML, even though `post_processing.yaml` exists as the natural home for such a pattern.

## Objective 4 — Prompt Pipeline Audit

| Capability | Present |
|---|---|
| Template loading | ✅ `TemplateLoader` with caching, by `prompt_id` not path |
| Variable substitution | ✅ `{var}` syntax via `_substitute_with_validation` |
| Context assembly | ✅ `ContextAssembler` + 4 pluggable strategies (Standard, Minimal, Chronological, ExamAnswer) |
| Assembly strategy selection | ✅ present, but lives in the **Orchestrator** (`AssemblyStrategySelector`), not PromptBuilder — consistent with Objective 7's spec, not a defect |
| Prompt version tracking | ✅ `template_version` read from YAML `version:` field, carried on `Prompt` and `GenerationResponse.prompt_version` |
| Token counting | ✅ `TokenCounter` — tiktoken if available, char/4 fallback |
| Warning generation | ⚠️ Partial — see finding below |
| Template validation | ✅ `TemplateLoader.load()` raises `ValueError` if both `system` and `user` are empty |

**Findings:**
- **PromptBuilder does format citations, via a shared dependency.** The success criteria says "PromptBuilder never... formats citations," but every `ContextAssemblyStrategy` (`StandardContextAssembly`, `MinimalContextAssembly`, etc.) calls `self.citation_formatter.format_chunk(chunk, citation_style)` to embed citation strings directly into the context text sent to the LLM ([prompt_builder.py:324, 387](src/generation/prompt_builder.py#L324)). This is arguably necessary — the LLM needs citation markers in context to cite them back — but it is a literal violation of the stated checklist item. Net effect: `CitationFormatter` is a shared utility invoked by **both** PromptBuilder (for context assembly) and PostProcessor (for extracted-citation display), which blurs the "PromptBuilder never formats citations" boundary even though it doesn't compromise determinism.
- **Missing-variable warnings never reach the caller.** `_substitute_with_validation` only calls `logger.warning(...)` ([prompt_builder.py:814-818](src/generation/prompt_builder.py#L814-L818)) — it does not append to any list that flows into `Prompt` or, ultimately, `GenerationResponse.warnings`. A template referencing an undefined variable degrades silently from the API consumer's point of view (visible only in server logs), contradicting Objective 9's expectation that "Warnings" be part of per-request diagnosability.
- Confirmed via grep: no `import google.generativeai`, no `pinecone`, no citation-formatting calls from raw prompt strings outside `ContextAssemblyStrategy` — the pipeline is otherwise deterministic and self-contained.

## Objective 5 — LLM Client Audit

| Capability | Present |
|---|---|
| Gemini isolated | ✅ `GeminiAdapter`, lazy-imports `google.generativeai` only inside itself |
| OpenAI isolated | ✅ `OpenAIAdapter`, lazy-imports `openai` only inside itself |
| Provider registry | ✅ `ProviderRegistry`, case-insensitive, extensible via `.register()` |
| Retry policy centralized | ✅ Exponential backoff loop lives only in `LLMClient.generate()`, not in adapters |
| Timeouts | ✅ `config.timeout_seconds` passed into every adapter call |
| Provider-independent GeneratedAnswer | ✅ Both adapters return the same dataclass shape |
| Usage statistics | ✅ `UsageStats` populated from provider-specific response fields, normalized |

**Findings:**
- **Adapter contract says "raise, don't return errors," but LLMClient itself returns error-shaped objects instead of raising** — by design, for graceful degradation (see Objective 8). This means the `try/except` wrapped around `self.llm_client.generate(prompt, model_config)` in the orchestrator ([orchestrator.py:207-217](src/generation/orchestrator.py#L207-L217)) is largely unreachable dead code for ordinary provider failures (rate limit, timeout, API error, empty response) since `LLMClient.generate()` swallows all of those internally and returns a `GeneratedAnswer(finish_reason="error")` rather than raising. It only remains reachable for a genuinely unexpected exception (e.g., `ProviderRegistry.get()` raising `ValueError` for an unknown provider string, which happens before the retry loop). Not a bug, but worth simplifying/documenting so the redundancy is intentional rather than accidental.
- Gemini's system-prompt handling is a documented SDK workaround (fake `user`→`model` turn pair to simulate a system role, [llm_client.py:172-176](src/generation/llm_client.py#L172-L176)). This is correctly contained inside `GeminiAdapter` and does not leak into shared code — acceptable, but worth a comment noting it consumes extra tokens/turns.
- **Success criterion met:** swapping `gemini_flash` for `gpt4` in `generation.yaml`/`models.yaml` requires no changes to PromptBuilder, PostProcessor, or Orchestrator — confirmed by inspection; nothing in those three files branches on `provider`.

## Objective 6 — PostProcessor Audit

| Capability | Present |
|---|---|
| Answer cleaning | ✅ `AnswerCleaner` — artifact stripping, whitespace normalization, truncation |
| Citation extraction | ✅ `CitationExtractor.extract()` |
| Citation parsing | ✅ `CitationExtractor.parse_citation()` |
| Citation mapping | ✅ `_match_citation_to_chunk()` — strict match then relaxed course+chapter fallback |
| Grounding validation | ⚠️ Only keyword-overlap is implemented — see finding |
| Response construction | ✅ Builds full `GenerationResponse` |
| Does NOT retrieve/rerank/prompt-engineer/call LLM | ✅ Confirmed — `post_processor.py` imports only from `src.generation.config`, no LLM/retrieval imports |

**Findings:**
- **`GroundingValidator`'s `"llm_check"` and `"both"` methods are unimplemented placeholders.** Both silently fall back to `_keyword_overlap_check` ([post_processor.py:206-211](src/generation/post_processor.py#L206-L211)) with no warning that the configured method differs from what's actually running. If `post_processing.yaml` is ever set to `grounding_check_method: llm_check`, the operator will believe LLM-based grounding is active when it is not.
- `PostProcessor.__init__`'s fallback default (`if config is None: config = PostProcessingConfig(...)`, [post_processor.py:378-387](src/generation/post_processor.py#L378-L387)) hardcodes the same values as `post_processing.yaml`'s current defaults. Same drift risk as Objective 3's finding on `ModelConfig` defaults — two sources of truth for the same defaults.
- Malformed citations (fewer than 3 `|`-separated parts) are silently dropped in the extraction loop ([post_processor.py:440-452](src/generation/post_processor.py#L440-L452)) with no per-item warning; only a blanket "No citations found" warning fires, and only if the final list is empty. Doesn't crash, but under-reports partial extraction failures.

## Objective 7 — Orchestrator Audit

| Capability | Present |
|---|---|
| Request lifecycle | ✅ `generate()` is the single entry point |
| Generation ID | ✅ `uuid.uuid4()[:8]` generated fresh per call |
| Timing | ✅ prompt/gen/post-processing/total all measured |
| Diagnostics | ✅ warnings list threaded through, final log line |
| Strategy selection | ✅ `AssemblyStrategySelector` maps `GenerationMode` → assembly strategy |
| Component composition | ✅ constructor wires PromptBuilder/LLMClient/PostProcessor, all injectable for testing |
| Graceful failures | ⚠️ Mostly — see Objective 8 for the one gap |
| Never touches Pinecone/retrieval/prompt-building/answer-cleaning directly | ✅ Confirmed via import grep — no retrieval or citation-formatting imports in `orchestrator.py` |

**Findings:**
- Note on `request_id`: `config.py`'s docstring for `GenerationRequest` says "IDs are provided by the orchestrator, not generated here," but in practice **only `generation_id` is created inside `GenerationOrchestrator.generate()`**; `request_id` must already be set by whatever constructs the `GenerationRequest` (presumably a Phase 4 caller). Not a defect, just a naming ambiguity worth clarifying in the docstring — "the orchestrator" here doesn't mean *this* orchestrator for `request_id`.
- See Objective 8 for the one real correctness gap in this file (unhandled `ValueError` from Step 1).

## Objective 8 — Error Handling Audit

| Failure mode | Handled gracefully? |
|---|---|
| PromptBuilder failure (`build()` raising) | ✅ Caught, returns error `GenerationResponse` |
| LLM timeout | ✅ Retried internally by `LLMClient`, never propagates |
| LLM exception | ✅ Retried/caught internally; outer `try/except` in orchestrator as backstop |
| Empty response | ✅ Explicit check (`not generated.content or finish_reason == "error"`) → error response |
| Malformed citations | ✅ Doesn't crash (silently skipped, see Objective 6 note) |
| Grounding failure | ✅ Doesn't crash — sets `is_grounded=False` + warning |
| **Configuration error (unknown mode/model key)** | ❌ **Crashes — see below** |
| Missing prompt-templates directory | ❌ **Crashes at construction time — see below** |

**Findings (highest priority in this audit):**
- **`GenerationOrchestrator.generate()` Step 1 is not wrapped in a try/except:**
  ```python
  mode_config = self.config.get_mode_config(request.mode)          # orchestrator.py:183
  model_config = self.config.get_model_config(mode_config.model_key)  # orchestrator.py:184
  ```
  Both `get_mode_config` and `get_model_config` ([config.py:488-500](src/generation/config.py#L488-L500)) raise a bare `ValueError` if the mode isn't in `generation.yaml`'s `modes:` section, or if the mode's `model_key` isn't in `models.yaml`'s `models:` section. Since this happens *before* any try/except block in `generate()`, the exception propagates straight out of the generation layer to the caller — a direct violation of Objective 8's success criterion ("Every failure returns `GenerationResponse` instead of crashing") and of Objective 15's boundary contract (a config typo in Phase 3 should never crash whatever calls it in Phase 4). **Recommended fix:** wrap Step 1 in the same try/except pattern used for the other steps and route to `_build_error_response`.
- **`PromptBuilder.__init__` raises `FileNotFoundError` if the templates directory doesn't exist** ([prompt_builder.py:549-552](src/generation/prompt_builder.py#L549-L552)). Since `GenerationOrchestrator.__init__` constructs a `PromptBuilder` eagerly and unguarded ([orchestrator.py:158-160](src/generation/orchestrator.py#L158-L160)), a missing/misconfigured `EXAMGPT_PROMPT_TEMPLATES_DIR` crashes at orchestrator *construction* time, not at `generate()` time — outside the scope of any per-request error handling. This is arguably acceptable as a fail-fast startup check (you'd want to know immediately, not per-request), but it should be a deliberate, documented choice rather than an incidental side effect, and it means "no crashing" only holds once the orchestrator has successfully been constructed.

## Objective 9 — Logging Audit

| Item | Logged? |
|---|---|
| Mode | ✅ |
| Model | ✅ |
| Prompt time | ✅ (in the f-string, `prompt={prompt_time:.0f}ms`) |
| Generation time | ✅ |
| Post-processing time | ✅ (`pp={pp_time:.0f}ms`) |
| Total time | ✅ |
| Token usage | ✅ (`tokens={generated.usage.total_tokens}`) |
| Grounding status | ✅ |
| Citation count | ✅ |
| Warnings | ⚠️ Present on the response object, but **not included in the log line itself** |

**Findings:**
- The one consolidated `logger.info(...)` diagnostic line ([orchestrator.py:266-274](src/generation/orchestrator.py#L266-L274)) covers everything except the actual warning *contents* — you'd have to inspect the returned `GenerationResponse.warnings` in code, not the logs, to see what specifically went wrong (missing template variables, ungrounded answer text reason, etc.).
- **This log line only fires on the success path.** Every error path (`_build_error_response`) returns early after only a scattered `logger.error(f"...")` call specific to that failure — there is no single structured "generation failed" summary line analogous to the success line. Diagnosing a failed request requires correlating multiple log statements rather than reading one.
- Logging is plain f-string, not structured (no JSON/key-value logger). Fine for local dev, a gap for production log aggregation (see Objective 14).

## Objective 10 — Performance Audit

| Metric | Measured? | Exposed on `GenerationResponse`? |
|---|---|---|
| Prompt assembly latency | ✅ computed (`prompt_time`) | ❌ Not a field on `GenerationResponse` — only in the log line |
| LLM latency | ✅ | ✅ `generation_time_ms` |
| Post-processing latency | ✅ computed (`pp_time`) | ❌ Not a field on `GenerationResponse` — only in the log line |
| Total latency | ✅ | ✅ `total_time_ms` |
| Prompt token count | ✅ on the intermediate `Prompt` object | ❌ Discarded after prompt is built — not merged into `GenerationResponse.usage` |
| Completion token count | ✅ | ✅ `usage.output_tokens` |
| Total token usage | ✅ | ✅ `usage.total_tokens` |

**Finding:** Prompt-build latency and post-processing latency are computed every request but only ever reach a human via the log line — they are not part of the typed `GenerationResponse` contract. A caller that wants to programmatically track per-stage latency (e.g., to alert on slow prompt assembly specifically) cannot do so from the response object alone. If per-request programmatic access to stage timings is desired, `GenerationResponse` would need `prompt_time_ms` / `post_processing_time_ms` fields.

## Objective 11 — Validation Audit

| Module | Standalone validation? | Real (non-mocked) data? | Real model calls where applicable? |
|---|---|---|---|
| PromptBuilder | ✅ `__main__` block builds real sample requests, tests all 4 strategies, tests variable-validation warnings | ✅ | N/A (no LLM calls in this layer) |
| LLMClient | ✅ `__main__` block loads real YAML config, lists providers/credentials, calls Gemini live if `GEMINI_API_KEY` set | ✅ | ✅ conditional on credentials |
| PostProcessor | ✅ `__main__` block processes a realistic multi-citation sample answer | ✅ | N/A |
| GenerationOrchestrator | ✅ `__main__` block runs the full pipeline, live Gemini call if credentials present | ✅ | ✅ conditional on credentials |

**Findings:**
- All four modules have genuine `if __name__ == "__main__":` validation scripts using real sample data (not mocks), which is good practice for smoke-testing.
- **These are print-and-eyeball scripts, not automated assertions.** None of them exit non-zero or fail loudly on an incorrect result (except `llm_client.py`'s early `exit(1)` if no models load at all). There is no `assert` anywhere in these blocks. A regression (e.g., citation extraction silently returning 0 results) would print differently but wouldn't fail a CI run — this weakens "meaningful outputs" into "outputs a human must read," and ties directly into the Objective 13 gap below.
- No standalone configuration-validation script exists for `config.py` itself (not explicitly required by the objective's module list, but worth noting since `GenerationConfig.from_yaml()` is the riskiest piece — see Objective 8's ValueError finding).

## Objective 12 — Dependency Audit

**Result: ✅ Full pass.** Grepped `src/generation/*.py` for `pinecone`, `hybrid_search`, `reranker`, `context_builder`, `embedding`, `vector`:
- Zero real imports of any retrieval-layer module.
- The only hits are: a placeholder class name (`SemanticGroupingClassifier`) and its constructor parameter `embedding_model: Optional[Any]`, which is **never actually wired to any embedding model** — it's a no-op stub that falls back to `MetadataBasedClassifier` (see Objective 14).
- Confirmed the reverse direction too: `src/retrieval/*.py` has zero imports of `src.generation`.

Generation's only real dependencies are: its own `config.py`, `PromptBuilder`, `LLMClient`, `PostProcessor`, the shared contracts, and third-party libs (`yaml`, `dotenv`, optional `tiktoken`, and lazily-imported `google.generativeai`/`openai` inside adapters only). **Generation is genuinely retrieval-independent.**

## Objective 13 — Test Coverage Audit

**Result: ❌ Fails — no automated test suite exists.**

- The only test-like file in the repo is `test.py` at the project root, which just lists available Gemini models via the SDK — unrelated to the generation pipeline.
- There is no `tests/` directory, no `pytest`/`unittest` usage anywhere in `src/`.
- Coverage of the objective's required execution paths (context-aware mode, simple-explanation mode, different assembly strategies, citation extraction, grounding, LLM failures, empty answers, prompt validation, configuration loading) exists only as **manual, human-verified smoke checks** inside the `__main__` blocks discussed in Objective 11 — and even those don't cover LLM failure injection (rate limit, timeout, credential error simulation) or configuration-loading edge cases (missing YAML, unknown mode/model key — precisely the case that crashes per Objective 8).
- **Recommendation:** add a real `tests/generation/` suite (pytest) with mocked `ProviderAdapter`s to exercise the failure paths without live API calls, plus a config-loading test that asserts `generate()` returns an error `GenerationResponse` (not a raised exception) for an unknown mode/model key — this would also serve as the regression test for the Objective 8 finding once fixed.

## Objective 14 — Production Readiness Audit

| Criterion | Status |
|---|---|
| Configuration driven | ⚠️ Mostly — citation format strings and extraction regex are hardcoded (Objective 3/6) |
| No hardcoding | ⚠️ See above |
| No placeholder implementations | ❌ Fails — see below |
| No TODOs in critical flow | ❌ Fails — see below |
| Deterministic behavior | ⚠️ Mostly — `prompt_id` generation includes `time.time()` (see below) |
| Structured logging | ❌ Plain f-strings, not structured |
| Graceful degradation | ⚠️ Mostly — one unhandled crash path (Objective 8) |
| Version tracking | ✅ `prompt_version`, `config_version`, `template_version` all present |
| Request tracing | ✅ `request_id`, `generation_id` present throughout |

**Findings:**
- **Explicit placeholder / TODO in critical flow:** `SemanticGroupingClassifier.classify()` ([prompt_builder.py:149-153](src/generation/prompt_builder.py#L149-L153)) contains a literal `# TODO: Implement semantic grouping with embeddings` and silently falls back to `MetadataBasedClassifier`. It's not currently wired into any `ModeConfig`/`AssemblyStrategySelector` path by default, so it's dormant rather than actively misleading — but it exists as dead, unfinished production code.
- **Explicit placeholder:** `GroundingValidator`'s `"llm_check"`/`"both"` methods (post_processor.py, discussed in Objective 6) are unimplemented and silently alias to keyword-overlap — this one *is* reachable via `post_processing.yaml` configuration today, so it's a more active risk than the classifier stub.
- **Reproducibility gap:** `PromptBuilder._generate_prompt_id()` hashes `f"{request_id}:{template_id}:{time.time()}"` ([prompt_builder.py:832-835](src/generation/prompt_builder.py#L832-L835)). Because wall-clock time is baked into the ID, the same `GenerationRequest` run twice produces two different `prompt_id`s — fine for uniqueness/tracing, but it means `prompt_id` cannot be used as a reproducibility/idempotency key the way `template_version` can.

## Objective 15 — Phase Boundary Audit (Most Important)

**Result: ✅ Pass — this is the strongest part of the layer.**

- Single public entry point: `GenerationOrchestrator.generate(request: GenerationRequest) -> GenerationResponse`.
- `RetrievedChunk` and `RetrievalMetadata` are pure pass-through data contracts — Generation reads `course_name`, `chapter_title`, `location_type/start/end`, `content`, `score`, and an opaque `metadata`/`extra` dict, but never assumes *how* those chunks were retrieved, what vector store produced them, or what `namespace`/`retrieval_method` strings mean beyond treating them as opaque labels.
- Confirmed (Objective 12) zero imports of Pinecone, hybrid search, reranker, context-builder internals, or embedding models anywhere in `src/generation/`.
- **The layer can be dropped into Phase 4 unmodified**, provided Phase 4 constructs a valid `GenerationRequest` — the one caveat being that Phase 4 must guarantee `request.mode` and its associated `model_key` always resolve in the loaded `GenerationConfig`, since that specific failure mode currently escapes as a raw exception rather than a `GenerationResponse` (Objective 8). That's a robustness gap, not a boundary-leakage problem — the boundary itself is clean.

---

## Summary of Findings by Severity

**High (fix before production):**
1. `GenerationOrchestrator.generate()` Step 1 (`get_mode_config`/`get_model_config`) is unguarded — an unknown mode or model key raises `ValueError` and crashes the caller instead of returning an error `GenerationResponse`. Violates Objective 8 and weakens Objective 15's boundary guarantee. *(orchestrator.py:183-184)*
2. No automated test suite exists for the generation layer (Objective 13) — all validation is manual/eyeball via `__main__` blocks (Objective 11).

**Medium:**
3. `GroundingValidator`'s `llm_check`/`both` methods are unimplemented placeholders that silently behave as `keyword_overlap` if configured — misleading if `post_processing.yaml` is set to `llm_check`. *(post_processor.py:204-211)*
4. Citation string templates and citation-detection regex are hardcoded in Python (`CitationFormatter`, `CitationExtractor`), not externalized to YAML, despite `post_processing.yaml` existing as the natural home. *(config.py:515-566, post_processor.py:64-100)*
5. `PromptBuilder` (via `ContextAssemblyStrategy` classes) formats citations into context text using the shared `CitationFormatter` — a literal violation of "PromptBuilder never formats citations," even though it's arguably necessary for the LLM to see citation markers. *(prompt_builder.py:324, 387)*
6. `GenerationRequest.conversation_history`, `exam_pattern`, `syllabus_reference` are dead fields — accepted but never consumed anywhere in the pipeline. *(config.py:153-157)*
7. Missing-template-variable warnings only reach `logger.warning`, never `GenerationResponse.warnings` — invisible to API consumers. *(prompt_builder.py:814-818)*

**Low (polish / consistency):**
8. `SemanticGroupingClassifier` is an explicit, dormant TODO stub. *(prompt_builder.py:131-153)*
9. Duplicate `"conclusion"` key in `section_headers` dict (harmless, same value twice). *(prompt_builder.py:296, 301)*
10. `CitationFormatter.format_chunk`/`format_citation` duplicate near-identical logic across two dataclass types.
11. `prompt_time`/`pp_time` are computed but not exposed as fields on `GenerationResponse` — only visible in logs. *(orchestrator.py)*
12. Success-path logging is a rich single line; failure paths log only scattered `logger.error` calls with no equivalent consolidated summary.
13. `prompt_id` bakes in `time.time()`, so it isn't reproducible across repeated runs of an identical request.
14. `ModelConfig`/`PostProcessingConfig` dataclass defaults duplicate the current YAML defaults in two places (config.py fallback vs. YAML file), risking silent drift.

**Confirmed clean:** Objective 12 (dependency isolation) and the core of Objective 15 (phase boundary) — Generation has zero coupling to Pinecone, hybrid search, reranking, context-builder internals, or embedding models, in either direction.

---

## Addendum: Fix Applied — Unhandled Configuration Exception (Finding #1, High)

**Change:** [orchestrator.py](src/generation/orchestrator.py)

1. Step 1 of `GenerationOrchestrator.generate()` is now wrapped in a `try/except`. If `self.config.get_mode_config(request.mode)` or `self.config.get_model_config(mode_config.model_key)` raises (unknown mode or model key), the exception is logged and routed through `_build_error_response(..., model_config=None, ...)` instead of propagating out of `generate()`.
2. `_build_error_response`'s `model_config` parameter is now `Optional[ModelConfig]`. When `None` (i.e. the error occurred before configuration could be resolved), it builds a fallback `ModelInfo(provider="unknown", model_name="unknown")` instead of calling `.to_model_info()` on a non-existent config object.

**Verified:**
- Constructed a `GenerationConfig` with `modes["context_aware"].model_key` pointed at a nonexistent model key and called `orchestrator.generate(request)`. Previously this raised an unhandled `ValueError` out of `generate()`; it now returns a valid `GenerationResponse` with `answer=""`, `model_info=ModelInfo(provider="unknown", model_name="unknown")`, and the failure message captured in `warnings`.
- Re-ran the normal success path (valid `gemini_flash` config) to confirm Step 1 still resolves correctly and produces no warnings — the fix does not affect the happy path.

**Status:** Objective 8 finding #1 is resolved. The remaining Objective 8 note (fail-fast `FileNotFoundError` in `PromptBuilder.__init__` if the templates directory is missing, at orchestrator *construction* time) was left as-is per the reviewer's assessment that fail-fast-on-startup is an acceptable, distinct behavior from per-request error handling.
