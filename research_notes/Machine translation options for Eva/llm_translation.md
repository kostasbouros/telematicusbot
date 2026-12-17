# LLM-based translation (Claude / Gemini / Ollama) for Eva's short UI strings, vs dedicated MT engines (as of 2026-12-08)

Research environment note: aclanthology.org, arxiv.org, ai.google.dev and huggingface.co were NOT reachable from this session (DNS blocked by the sandbox network policy). Claims from those sources below come from search-engine snippets/abstract summaries, not full-text reads; they are flagged "(snippet)". Anthropic docs (platform.claude.com) were read in full.

## 1. Quality evidence: LLMs vs dedicated NMT, especially English→Greek and short context-poor strings

### Takeaway
At the general-MT level, frontier LLMs have matched or overtaken dedicated NMT since 2024 (WMT24 human eval: Claude 3.5 Sonnet best overall; Intento 2025: 89% of top performers are LLMs). There is NO rigorous, current, English→Greek-specific head-to-head of Claude/Gemini vs DeepL/Google Translate for short UI strings; the Greek evidence is indirect (multilingual benchmarks that include many languages, plus a gender-bias study). For a few hundred staff-reviewed UI strings, the practical quality question is better answered by a small in-house A/B on Eva's own strings than by the literature.

### Cited Findings
- WMT24 General MT (human evaluation with professional annotators, ESA protocol): "The best performing system in general is Claude-3.5-Sonnet winning in 9 language pairs"; the best participating (dedicated/fine-tuned) system, Unbabel Tower70B, won 8. The organisers collected outputs from 8 LLMs and 4 online MT providers. Paper title: "The LLM Era is Here but MT is Not Solved Yet". Greek was not a WMT24 general-task pair (inferred from pair list in snippets; not verified in full text). — [WMT24 findings (Google Research page)](https://research.google/pubs/findings-of-the-wmt24-general-machine-translation-shared-task-the-llm-era-is-here-but-mt-is-not-solved-yet/); [ACL Anthology PDF](https://aclanthology.org/2024.wmt-1.1.pdf) (snippet)
- WMT24's organisers warned that automatic metrics are biased and that the human ranking supersedes the preliminary automatic one. — [Preliminary WMT24 ranking](https://arxiv.org/pdf/2407.19884) (snippet)
- WMT25 General MT ("Time to Stop Evaluating on Easy Test Sets", Kocmi et al.): 30 language pairs, 60 systems (36 participant, 24 LLMs collected by organisers), human evaluation for half the pairs. In the preliminary automatic ranking, Hunyuan-MT placed first for all but one pair, but human evaluation showed it considerably lower than top systems — a concrete example of metric-vs-human divergence. I could not read the final per-system human ranking (full text blocked). — [WMT25 findings](https://aclanthology.org/2025.wmt-1.22) (snippet); [Preliminary WMT25 ranking](https://arxiv.org/html/2508.14909v1) (snippet)
- WMT24++ (Google + Unbabel, 2025) extends WMT24 to 55 languages/dialects with new human references and post-edits; authors report frontier LLMs (OpenAI o1, Gemini-1.5 Pro, Claude 3.5) are the best MT systems in all 55 languages by automatic metrics, outperforming standard MT providers — but caution that metrics may be biased and that human evaluation is needed to make cross-language quality claims. I could not confirm from accessible text that Greek (el_GR) is among the 55 or read its per-language scores. Note Google co-authored it. — [WMT24++ (arXiv 2502.12404)](https://arxiv.org/html/2502.12404v1) (snippet); [ACL Findings 2025](https://aclanthology.org/2025.findings-acl.634) (snippet); [Slator coverage](https://tech.slator.com/?p=103569)
- Intento "State of Translation Automation 2025" (9th annual, Oct 2025): 46 MT engines and LLMs across 11 language pairs; 14 solutions were top performers across all pairs, and LLMs were 89% of top performers (vs 55% in 2024); customised solutions outperformed off-the-shelf; reviewers often could not distinguish AI from human translation. No English→Greek breakdown found (Greek may not be among the 11 pairs; full report gated). — [Intento report page](https://inten.to/the-state-of-translation-automation-2025/); [PR Newswire release](https://tools.prnewswire.com/en-us/live/20813/release/20251029EN10549)
- English→Greek specific (2025, peer-reviewed, narrow): GITT 2025 study of gender bias in EN→EL found persistent gender bias in both Google Translate and DeepL; DeepL beat Google Translate and GPT-4o on feminine gender-unambiguous sentences; all struggled with ambiguous cases. Not an overall quality ranking. — [arXiv 2506.09558](https://arxiv.org/abs/2506.09558v1); [ACL Anthology GITT 2025](https://aclanthology.org/2025.gitt-1.2.pdf) (snippet)
- Older general evidence (2023, flag as dated): GPT-4 translation found comparable to commercial systems. — [Jiao et al., "Is ChatGPT a good translator?"](https://arxiv.org/pdf/2301.08745)
- An "nllb-com.pages.dev" page claims GPT-4 > DeepL > Google for EN→EL with BLEU/COMET numbers but cites no test set/method — unreliable, do not use. — [nllb-com.pages.dev](https://nllb-com.pages.dev/english-to-greek-translation)
- Localization-specific (short strings / placeholders): a 2026 AMTA paper on LLM-based localization QA for game text uses a bug taxonomy including placeholder/formatting errors, omission, terminology, and notes UI constraints (length, line breaks) that standard MT evaluation ignores. No peer-reviewed benchmark specifically on short UI strings with placeholders was found. — [AMTA 2026 research paper](https://aclanthology.org/2026.amta-research.12.pdf) (snippet)
- Practitioner reports: a production AI-translation pipeline shipped a corrupted `{var1}` placeholder to production in 7 languages; author recommends validating placeholders against the source and rejecting mismatches. — [DEV Community postmortem](https://dev.to/pakvothe/our-ai-translation-pipeline-shipped-var1-to-production-in-7-languages-5fag). Vendor blogs note LLM non-determinism and placeholder/HTML mishandling risk. — [Localize](https://localizejs.com/articles/the-3-best-llms-for-translation); Lokalise claims on placeholder handling are marketing, not controlled benchmarks — [Lokalise](https://lokalise.com/blog/can-llm-translate-text-accurately/)

### Inferences
- The benchmark evidence (WMT24, WMT24++, Intento) consistently favours frontier LLMs over dedicated NMT at the general level; there is no evidence suggesting Greek is an exception, but there is also no direct EN→EL human evaluation with current Claude/Gemini models. Greek is a mid/high-resource European language, so LLM quality is likely strong; the bigger differentiator for UI strings is context, register and terminology control, which LLMs accept via instructions and dedicated NMT (LibreTranslate/OPUS-MT) generally does not (DeepL offers glossaries and a formality switch for some languages).
- Short, context-poor strings (e.g. "Close", "Track", "Open") are where all MT is weakest (ambiguity of part-of-speech/sense). LLMs can be told "this is a button label in a vehicle-telematics support chat", which a plain NMT API cannot use; this is the main qualitative advantage over the current LibreTranslate path.
- The benchmarks cited are for flagship models (Claude 3.5 Sonnet, Gemini 1.5 Pro, o1); Haiku/Flash-Lite-class models will be weaker. For a few hundred strings, cost is negligible even on Sonnet 5.5 (see §3), so model tier need not be chosen for cost.

### Gaps
- No accessible human evaluation of Claude 5.x / Gemini 3.5 on EN→EL; WMT25 final human ranking and whether Greek is in WMT24++ could not be verified (full texts blocked).
- No benchmark specifically measuring LibreTranslate (Argos/OPUS-MT) vs LLMs on EN→EL UI strings.
- Intento per-pair data (and whether Greek is covered) is gated.

## 2. Best practices for reliable structured LLM translation, and failure modes

### Takeaway
Use schema-constrained output (Anthropic structured outputs / strict tool use; Gemini response schema) with an array of `{id, text}` objects, then validate deterministically in Python: same count, same ids in order, identical placeholder multiset, protected terms and emoji present, non-empty. Retry or fall back per failing item. Put glossary/do-not-translate, register, and UI-role context in the prompt. Schema decoding guarantees JSON shape, not array length or content correctness.

### Cited Findings
- Anthropic structured outputs: `output_config.format` with `type: "json_schema"` constrains the response to a schema; "strict tool use" (`strict: true`) schema-validates tool inputs. Guarantees: always valid JSON, required fields present, correct types, no retries for schema violations. Claude Haiku 5.5 (`claude-haiku-5-5`) is supported; status stable. — [Anthropic structured outputs docs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs)
- Limits relevant here: array `minItems` supported only with values 0 or 1 (so the schema cannot enforce "exactly 50 items"); `additionalProperties` must be false; no `oneOf`/recursion; constraints like `minLength`/`maxLength` are stripped and validated client-side by SDK helpers (Python `client.messages.parse()` with Pydantic). Dict/map fields yield only `{}` — use explicit objects/arrays. First request with a new schema incurs grammar-compilation latency (cached 24 h); the format adds a system prompt (extra input tokens) and changing it invalidates prompt cache. — [Anthropic structured outputs docs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs)
- Tool use adds a fixed tool system prompt: Claude Haiku 5.5 = 286 tokens (auto/none) or 406 tokens (any/tool); Sonnet 5.5 = 286 tokens. — [Anthropic pricing: tool use](https://platform.claude.com/docs/en/about-claude/pricing)
- Placeholder validation against source and rejecting mismatches is the recommended practitioner guard after a real production incident. — [DEV Community](https://dev.to/pakvothe/our-ai-translation-pipeline-shipped-var1-to-production-in-7-languages-5fag)
- LLMs are non-deterministic and can mishandle placeholders and markup. — [Localize](https://localizejs.com/articles/the-3-best-llms-for-translation)
- Localization error taxonomy to check for: mistranslation, omission, terminology, placeholder/formatting, length/line-break issues. — [AMTA 2026](https://aclanthology.org/2026.amta-research.12.pdf) (snippet)
- TranslateGemma (open model) expects a fixed single-user-message template naming source and target language and returning only the translation — i.e. dedicated translation LLMs are tuned for one segment per call, not JSON batches. — [Ollama library: translategemma](https://ollama.com/library/translategemma:latest)

### Inferences (recommended design for Eva; these are engineering judgments, not sourced facts)
- Input: send a JSON array `[{"id": "btn_send", "en": "Send", "role": "button label", "max_chars": 20}, ...]`; output schema `{"translations": [{"id": string, "el": string}]}`. Keyed ids make reordering/merging detectable even when the array length is not enforced by the schema.
- Post-validate each item: `len(out)==len(in)`, ids match in order, `re.findall(r"\{[^{}]*\}")` multiset equal, "Eva"/"Telematix" present if present in source, emoji sequence equal, output != "" and not equal to a known refusal/explanation pattern, Greek script present for non-name strings. On failure: re-request only the failing ids (smaller batch), then mark as "needs manual" rather than store a bad draft.
- Placeholder masking is a stronger option than instructions alone: replace `{name}` with opaque tokens like `⟦0⟧` (or keep them but instruct "copy verbatim"), restore after; this also works for the LibreTranslate path.
- Register: state the choice explicitly (e.g. polite/formal plural "εσείς" forms for customer-facing text, or informal "εσύ" — pick one, matching Eva's chat persona) and include 3-5 fixed example pairs; ask for correct tonos accents and Greek question mark ";" usage. Provide a glossary of approved Greek terms for domain words (e.g. vehicle tracking, geofence, ignition) — staff can maintain it like other content.
- Temperature: low (0-0.3) for consistency; with schema-constrained decoding, thinking/extended reasoning is unnecessary for this task.
- Known LLM failure modes to guard against: adding explanations/notes or quotation marks; merging two short lines or splitting one; translating/transliterating names ("Εύα" for Eva) or placeholders (`{όνομα}`); dropping emoji; over-long renderings for buttons; inconsistent register across batches; hallucinated content for very short/ambiguous inputs; refusing or "answering" a string that reads like a question/instruction (prompt injection via UI text is low risk since strings are staff-authored).
- Consistency across batches: include the glossary and the same few-shot examples in every batch (cacheable prefix); optionally include already-approved translations as examples.
- Fits CLAUDE.md: call through ChatBot (e.g. a `translate_batch` method) so usage is logged to usage_log with frozen cost; no customer data in the prompt.

### Gaps
- Gemini structured-output (response_schema) limits for gemini-3.5-flash-lite could not be read (ai.google.dev blocked).
- No published measurement of placeholder-corruption or line-merge rates for Claude/Gemini with constrained decoding.

## 3. Cost at this volume (300 strings × ~8 words, one target language)

### Takeaway
Order of magnitude: about one US cent per full run on Haiku 5.5, a few cents on Gemini 3.5 Flash-Lite, roughly $0.10-0.20 on Sonnet 5.5. Even with retries and Greek token inflation, cost is negligible; quality and reliability should drive model choice.

### Cited Findings
- Claude Haiku 5.5 (prompts ≤100k tokens): $0.10 / MTok input, $0.50 / MTok output; cache hits $0.01/MTok; Batch API halves to $0.05/$0.25. (>100k-token prompts: $0.50/$2.50.) — [Anthropic pricing](https://platform.claude.com/docs/en/about-claude/pricing)
- Claude Sonnet 5.5: $2 / MTok input, $10 / MTok output; batch $1/$5. — [Anthropic pricing](https://platform.claude.com/docs/en/about-claude/pricing)
- Claude 4.7 and later models use a newer tokenizer that produces ~30% more tokens for the same text than earlier models (content-dependent). — [Anthropic pricing](https://platform.claude.com/docs/en/about-claude/pricing)
- Gemini 3.5 Flash-Lite: $0.30 / M input, $2.50 / M output on the standard paid tier, batch ~50% off; released Jul 2026; 1M context. These figures come from third-party trackers — Google's official page could not be fetched; check the project's config.MODELS / Google pricing page. — [pricepertoken](https://pricepertoken.com/pricing-page/model/google-gemini-3.5-flash-lite); [eesel.ai](https://eesel.ai/blog/gemini-3-5-flash-lite-pricing); [llm-stats](https://llm-stats.com/models/gemini-3.5-flash-lite)
- Greek token inflation (open-model tokenizers): Mistral 7B tokenizer 6.80 tokens/word for Greek vs 1.49 for English (Meltemi paper); Llama 3.1 8B 2.73 vs 1.33, often character-level for Greek (Krikri paper); Greek-extended vocabularies bring Greek to ~1.5-1.65 tokens/word. — [Meltemi (arXiv 2407.20743)](https://arxiv.org/pdf/2407.20743) (snippet); [Krikri (arXiv 2505.13772)](https://arxiv.org/pdf/2505.13772) (snippet)
- A 2026 audit finds commercial API providers have invested more tokenizer capacity in multilingual coverage than current open-weight models (no Greek-specific Claude/Gemini figure found). — [Tokenization premium cost audit (arXiv 2608.09046)](https://arxiv.org/pdf/2608.09046) (snippet); see also [Token Tax (arXiv 2509.05486)](https://arxiv.org/pdf/2509.05486) (snippet)

### Inferences (worked estimate; assumptions stated)
- Source text: 300 × 8 words ≈ 2,400 English words ≈ 3,000-4,000 tokens. Wrap in JSON with ids/role hints: ≈ 8,000 tokens. Per-batch fixed overhead (instructions + glossary + few-shot ≈ 1,000 tokens, plus structured-output/tool system prompt ≈ 300-400) × 6 batches ≈ 8,000 tokens. Total input ≈ 16,000 tokens.
- Output: Greek words are longer and tokenize worse; assume 2-3× the English token count (no exact Claude/Gemini Greek figure found) ≈ 8,000-10,000 tokens + JSON keys ≈ 12,000 tokens.
- Haiku 5.5: 16k × $0.10/M + 12k × $0.50/M ≈ $0.0016 + $0.006 ≈ **$0.008 per full run**. Even 5× for retries/longer prompts ≈ $0.04.
- Gemini 3.5 Flash-Lite (third-party price): 16k × $0.30/M + 12k × $2.50/M ≈ $0.005 + $0.03 ≈ **$0.035**.
- Sonnet 5.5: 16k × $2/M + 12k × $10/M ≈ $0.03 + $0.12 ≈ **$0.15**.
- Batch API / prompt caching could halve these further but add latency and (for Anthropic Batch) 29-day retention; not worth it at this scale.
- Note: with these prices Gemini 3.5 Flash-Lite is MORE expensive than Haiku 5.5 per token; routing.rank's cost estimate should pick Haiku if both are tier-eligible (verify config.MODELS prices).

### Gaps
- Official Google pricing for gemini-3.5-flash-lite not verified directly.
- No measured Greek tokens/word for Claude 5.x or Gemini 3.5 tokenizers; count with Anthropic's token counting endpoint on Eva's real strings to firm up the estimate.

## 4. Data-use terms for API inputs (Anthropic, Google) as of late 2026

### Takeaway
Anthropic: commercial API data is not used for training without express permission; current docs say prompt/output content is not retained by default except for "Covered Models" (Fable/Mythos 5.x, 30 days) and flagged content (up to 2 years). Google Gemini API: paid tier (billing-enabled Cloud project) is not used to improve products and is logged only for abuse detection; unpaid tier may be used for product improvement with human review — except users in the EEA/UK/Switzerland, where paid-tier data terms apply to all services. UI strings contain no customer data, so exposure is minimal either way.

### Cited Findings
- Anthropic: "Retained data is never used for model training without your express permission." "Conversation content (your prompts and Claude's outputs) is not retained by default; the exception is Covered Models, which require 30-day retention." Covered Models = Claude Fable 5.2/5.1/5, Mythos 5.2/5.1/5 (not Haiku/Sonnet). Batch API has 29-day retention. Structured outputs: prompts/outputs not stored, only the JSON schema cached up to 24 h. "If a chat or session is flagged, Anthropic may retain inputs and outputs for up to 2 years." ZDR available via sales. — [Anthropic API and data retention](https://platform.claude.com/docs/en/manage-claude/api-and-data-retention)
- Conflict: Anthropic's privacy centre article (as summarised in search) says inputs/outputs are automatically deleted on the backend within 30 days; an older policy page cited 90-day retention for AUP-flagged prompts. The current API docs page (read in full above) is the most recent and specific. — [Anthropic privacy centre: data retention](https://privacy.claude.com/en/articles/7996866-how-long-do-you-store-my-organization-s-data) (snippet); [Anthropic UK gov policy page (older)](https://www.anthropic.com/uk-government-internal-ai-safety-policy-response/data-input-controls-and-audit) (snippet)
- Google Gemini API Additional Terms (archived 2025 versions; a version effective 2026-03-23 exists but its text was not readable): Paid Services — Google does not use prompts or responses to improve products; logs them for a limited period solely for Prohibited Use Policy enforcement and legal disclosures. Unpaid Services — content used to provide, improve and develop products; human reviewers may read de-linked inputs/outputs; "Do not submit sensitive, confidential, or personal information to the Unpaid Services." Gemini API counts as Paid only via a Cloud project with active billing. For EEA, Switzerland or UK users, the Paid Services data terms apply to all services including unpaid quota. — [Gemini API terms (Apr 2025 archive)](https://ai.google.dev/gemini-api/terms-archive/terms_04_03_25); [Oct 2025 archive](https://ai.google.dev/gemini-api/terms-archive/terms_10_07_25); [current terms](https://ai.google.dev/terms) (snippets)

### Inferences
- Since the Pre-translate input is staff-authored UI copy (no customer data, no client_ip/user_agent), the data-use risk is low for both providers; the company being in Greece (EEA) means paid-tier Gemini data terms apply even on free quota, per the archived terms (verify against current text).
- Avoid the Anthropic Batch API if minimal retention matters (29 days); standard Messages calls are fine.

### Gaps
- Current (2026-03-23) Gemini API terms wording not read directly; retention period for paid-tier abuse logs not stated in snippets.

## 5. Ollama-served open models as a free local LLM path (brief)

### Takeaway
Google's TranslateGemma (Gemma 3-based, 4B/12B/27B, 55 languages, evaluated on WMT24++) is in the official Ollama library and is the most relevant local option; the 12B q4 build (~8 GB) runs on a consumer machine. It is tuned for one segment per prompt with a fixed template, so batching/JSON reliability must be handled by Eva's code (per-string calls + the same validator). Greek-specialised open LLMs (Meltemi, Krikri) exist and fix Greek tokenization.

### Cited Findings
- TranslateGemma: open translation models built on Gemma 3 in 4B, 12B, 27B; 55 languages; 12B scores 3.60 MetricX on WMT24++ vs 4.04 for the 27B base Gemma 3 (lower is better); also trained on ~500 extra pairs; Gemma Terms of Use (not OSI open source). Released Jan 2026. — [Google blog](https://blog.google/innovation-and-ai/technology/developers-tools/translategemma/); [arXiv 2601.09012](https://arxiv.org/abs/2601.09012v2) (snippet); [InfoQ](https://www.infoq.com/news/2026/01/google-translategemma-models)
- Ollama library has official `translategemma` tags: `12b` default (q4_K_M ≈ 8.1 GB), `12b-it-q8_0` ≈ 13 GB, `27b-it-bf16` ≈ 55 GB, plus 4B variants; fixed single-user-message prompt template specifying source/target languages and asking for only the translation; ~1.7M downloads, "updated 6 months ago". — [Ollama: translategemma](https://ollama.com/library/translategemma:latest); [12b tag](https://ollama.com/library/translategemma:12b)
- Greek-focused open LLMs: Meltemi (Mistral-based, Greek fertility reduced from 6.80 to 1.52 tokens/word) and Llama-Krikri-8B (Greek fertility 1.65). — [Meltemi](https://arxiv.org/pdf/2407.20743) (snippet); [Krikri](https://arxiv.org/pdf/2505.13772) (snippet)

### Inferences
- Local path costs nothing per call and sends nothing off-premises, but needs a GPU/RAM host and gives no structured-output guarantee comparable to Anthropic's grammar-constrained decoding (Ollama does support JSON-schema "format" for general models, but TranslateGemma's template is single-segment — not verified). It fits Eva's existing providers.py Ollama path with no new dependency.
- Quality of TranslateGemma vs Claude/Gemini on EN→EL is unknown; its MetricX numbers are averages across languages.

### Gaps
- No Greek-specific TranslateGemma score found; no evidence on its handling of placeholders/register.
- Whether Ollama's structured `format` works with TranslateGemma's template was not checked.
