# Self-hosted / open-source machine translation engines for Eva (en→el), as of December 2026

Research method note: this session's network allowed WebSearch only. Direct fetches of huggingface.co, arxiv.org, mozilla.github.io and evalscope.readthedocs.io failed (DNS blocked in the sandbox). So most figures below come from search-result snippets of primary pages (HF model cards, Ollama library, Meta repo, Google blog), not full-page reads. Anything that needs a full model card (the TranslateGemma language list, the quickmt en-el table, the Firefox model registry) is marked as a gap. One fetch worked: the Argos Translate README on raw.githubusercontent.com.

## Which engines/models are viable and maintained as of 2026?

### Takeaway
Still maintained in 2026: LibreTranslate/Argos (releases in 2026), OPUS-MT/Marian (Helsinki-NLP, including the newer "tc-big" models), quickmt (CTranslate2 models that publish FLORES-200 comparisons), MADLAD-400 (CTranslate2 conversions, incl. Nextcloud's), Mozilla's Firefox Translations/Bergamot models (Greek supported both ways), and Google's TranslateGemma (Jan 2026, on Ollama). Two are ruled out or awkward for a commercial company: NLLB-200 (CC-BY-NC) and Bergamot as a server (it is a client-side library with no HTTP API).

### Cited Findings
**LibreTranslate / Argos Translate (the current stack)**
- LibreTranslate: latest release found is v1.9.6 (26 May 2026). An earlier release, v1.9.5, is dated 2026-03-03. A review says the repo was last changed 14 Nov 2026. — [PromptQuorum LibreTranslate review](https://www.promptquorum.com/power-local-llm/libretranslate-review); [PyPI libretranslate](https://pypi.org/project/libretranslate)
- Argos Translate 1.11.0 was released on PyPI on 2 Feb 2026, with GitHub activity through Aug 2026. One review calls the project possibly under-maintained (that is the reviewer's opinion). — [PromptQuorum Argos review](https://www.promptquorum.com/power-local-llm/argos-translate-review); [Argos Translate 1.10 announcement](https://community.libretranslate.com/t/argos-translate-1-10/1977)
- Argos supports Greek. It is dual-licensed MIT or CC0 and uses OpenNMT models run by CTranslate2 (`ARGOS_DEVICE_TYPE` is passed to CTranslate2 for GPU). Models ship as `.argosmodel` zip packages, and pairs without a direct model pivot through an intermediate language (e.g. via English). The README does not mention tag or markup handling. — [Argos Translate README](https://raw.githubusercontent.com/argosopentech/argos-translate/master/README.md)
- LibreTranslate is described as AGPL-3.0, with endpoints `/translate`, `/languages`, `/detect`. Quality is a recurring criticism ("understandable but noticeably weaker"; vendor blog). — [pistack 2026 guide](https://www.pistack.xyz/posts/2026-04-21-libretranslate-vs-argos-translate-self-hosted-translation-server-guide-2026/); [Langbly comparison (vendor)](https://langbly.com/blog/libretranslate-comparison/)
- Linux Magazine ran a 2026 feature on Argos Translate + LibreTranslate (issue 307). — [Linux Magazine](https://www.linux-magazine.com/Issues/2026/307/Argos-Translate-and-LibreTranslate)

**OPUS-MT / Marian (Helsinki-NLP)**
- `Helsinki-NLP/opus-mt-en-el` (older base model) and `opus-mt-tc-big-en-el` (newer, larger "transformer-big") both exist, plus a multilingual `opus-mt-en-grk`. — [opus-mt-en-el](https://huggingface.co/Helsinki-NLP/opus-mt-en-el); [opus-mt-tc-big-en-el card](https://huggingface.co/Helsinki-NLP/opus-mt-tc-big-en-el/blame/main/README.md); [opus-mt-en-grk](https://huggingface.co/Helsinki-NLP/opus-mt-en-grk/blob/main/README.md)
- OPUS-MT keeps a live benchmark dashboard (chrF/chrF++ by language, including external models). — [OPUS-MT Dashboard](https://opus.nlpl.eu/dashboard/index.php?pkg=opusmt&model=top&test=all&metric=chrf&scoreslang=all&trg=sat&chart=standard&start=0&end=9)

**quickmt (CTranslate2 bilingual models)**
- `quickmt/quickmt-en-el` and `quickmt-el-en` exist. Their cards benchmark against OPUS-MT and NLLB on FLORES-200 devtest with sacrebleu. — [quickmt-en-el card](https://huggingface.co/quickmt/quickmt-en-el/blob/main/.ipynb_checkpoints/README-checkpoint.md); [quickmt-el-en card](https://huggingface.co/quickmt/quickmt-el-en/blob/main/README.md)
- Example of the pattern on another pair: quickmt-en-ar scores BLEU 29.61 / chrF 61.59 / COMET 86.28 against opus-mt-en-ar at 23.02 / 54.74 / 83.21, and it was faster (last column 1 vs 4.37). — [quickmt-en-ar](https://huggingface.co/quickmt/quickmt-en-ar)
- A CC-BY-4.0 licence was mentioned for a quickmt model in search snippets. — [search snippet, quickmt cards](https://huggingface.co/quickmt/quickmt-el-en/blob/main/README.md)

**NLLB-200 (Meta)**
- Licensed CC-BY-NC-4.0 and described as a research release "not released for production deployment". Meta's fairseq/NLLB repo says all models are CC-BY-NC 4.0. — [nllb-200-distilled-600M card](https://huggingface.co/facebook/nllb-200-distilled-600M/blob/main/README.md); [fairseq nllb README](https://github.com/facebookresearch/fairseq/blob/nllb/README.md)
- Open-NLLB is a community effort to train freely usable (commercial) NLLB-style checkpoints. These are separate weights, not Meta's. — [Open-NLLB](https://github.com/gordicaleksa/Open-NLLB)
- CTranslate2 conversions exist (e.g. `entai2965/nllb-200-distilled-600M-ctranslate2`) and inherit the NC licence. — [CT2 conversion](https://huggingface.co/entai2965/nllb-200-distilled-600M-ctranslate2/commit/44e059d67862400f6d9b0c06835a922d39d63e44)

**MADLAD-400 (Google)**
- The MT checkpoints (3B, 7B-mt-bt, 10B) are tagged Apache-2.0 on HF CTranslate2 conversions. The ODC-BY licence in the paper refers to the dataset. The model covers 400+ languages including Greek; the target is selected with a prefix token `<2el>`. Cards call these research models not assessed for production. — [Nextcloud madlad400-7b-mt-bt-ct2-int8](https://huggingface.co/Nextcloud-AI/madlad400-7b-mt-bt-ct2-int8/blob/main/README.md?code=true); [santhosh/madlad400-3b-ct2](https://huggingface.co/santhosh/madlad400-3b-ct2/raw/main/README.md); [MADLAD-400 paper](https://arxiv.org/pdf/2309.04662)
- Nextcloud publishes int8 CTranslate2 builds of 3B and 7B (they back Nextcloud's own local translation app), so the conversions are maintained by a real product team. — [Nextcloud-AI madlad400-3b-mt-ct2-int8](https://huggingface.co/Nextcloud-AI/madlad400-3b-mt-ct2-int8/tree/main)
- A Railway deploy template wraps MADLAD-400-3B on CTranslate2 (CPU) behind a LibreTranslate-compatible `/translate` JSON API. It is a template, not an established project. — [Railway template](https://railway.com/deploy/translation-api-just-updated-libretranslate-compatible-400-languages-api-key-pre-set--translation-api-or-just-updated-libretra); [pistack guide](https://www.pistack.xyz/posts/2026-04-21-libretranslate-vs-argos-translate-self-hosted-translation-server-guide-2026/)

**Mozilla Firefox Translations / Bergamot**
- `mozilla/firefox-translations-models` hosts CPU-optimised Marian models (prod vs dev tiers). Models are one-directional and pivot only through English. — [firefox-translations-models](https://github.com/mozilla/firefox-translations-models); [Firefox translations overview](https://firefox-source-docs.mozilla.org/toolkit/components/translations/resources/01_overview.html)
- Greek: el→en shipped first, then a Mozilla employee confirmed en→el was released too ("both translations from Greek and to Greek are supported"). No date or version was found. — [Mozilla Connect: Support Greek translations](https://connect.mozilla.org/t5/ideas/support-greek-translations/idc-p/90226/highlight/true)
- Bergamot-translator is a C++/WASM library (MPL-2.0) for client-side translation, with no server or HTTP API. — [pistack guide](https://www.pistack.xyz/posts/2026-04-21-libretranslate-vs-argos-translate-self-hosted-translation-server-guide-2026/); [adverbum self-hosted MT comparison](https://www.adverbum.com/post/best-self-hosted-mt)
- TranslateLocally (a desktop app on the Bergamot engine) still gets reviews in 2026. — [PrivacyTools TranslateLocally](https://privacytools.io/app/translatelocally)

**TranslateGemma (Google, Jan 2026)**
- An open translation model family built on Gemma 3, in 4B/12B/27B sizes, covering 55 languages and evaluated on WMT24++. It was trained with SFT followed by RL against MetricX-QE/AutoMQM rewards, and also trained on about 500 extra pairs that have no published evals. — [Google blog](https://blog.google/innovation-and-ai/technology/developers-tools/translategemma/); [heise](https://heise.de/-11145954); [arXiv 2601.09012](https://arxiv.org/abs/2601.09012v2)
- Reported WMT24++ MetricX (lower is better): 4B 5.32, 12B 3.60, 27B 3.09. The 12B beats the Gemma 3 27B baseline. — [Ollama MedAIBase mirror card](https://ollama.com/MedAIBase/TranslateGemma:12b); [Google blog](https://blog.google/innovation-and-ai/technology/developers-tools/translategemma/)
- Licence: the official HF card is tagged `license: gemma` (Gemma Terms of Use; commercial use allowed subject to the prohibited-use policy). One outlier site claims Apache-2.0, which I treat as unreliable. — [translategemma-27b-it README](https://huggingface.co/google/translategemma-27b-it/resolve/main/README.md?download=true); [UBOS (outlier)](https://ubos.tech/news/google-translategemma-4b-open%E2%80%91source-translation-ai-model-redefines-multilingual-capabilities/)
- The chat template takes source/target language codes (ISO 639-1 or regional like en_US) and raises an error for unsupported codes. — [translategemma-27b-it README](https://huggingface.co/google/translategemma-27b-it/resolve/main/README.md?download=true); [42ailab GGUF card](https://huggingface.co/42ailab/TranslateGemma-4B-GGUF)

**Other open multilingual LLMs**
- EuroLLM (9B; 22B tech report Feb 2026) targets all 24 EU official languages, including Greek. Its HF blog claims the 9B beats Gemma-2-9B-IT and Aya-Expanse-8B at translation across EU languages (self-reported). — [EuroLLM-9B blog](https://huggingface.co/blog/eurollm-team/eurollm-9b); [EuroLLM-22B report](https://arxiv.org/html/2602.05879v1); [EuroLLM-9B report](https://arxiv.org/html/2506.04079v2)
- Aya Expanse (Cohere) has open weights at 8B and 32B. Greek is among its 23 languages per the paper. — [Aya Expanse paper](https://arxiv.org/html/2412.04261)

### Inferences
- For a draft-quality, staff-reviewed workflow, the realistic shortlist is: (1) keep LibreTranslate; (2) a stronger dedicated NMT model behind a small HTTP server (quickmt en-el, OPUS-MT tc-big, or MADLAD-400-3B via CTranslate2); (3) TranslateGemma 4B/12B via the existing Ollama path (zero new Python deps, since the project already has the `ollama` client and `OLLAMA_HOST`).
- Option 3 is the lowest integration effort and probably the best quality per unit of effort. Option 2 requires either a new dep (`ctranslate2`, `sentencepiece`) or running someone else's server container.
- Seamless (Meta) is speech-focused and shares NLLB's non-commercial licensing lineage. I did not research it further and do not recommend it for this use.

### Gaps
- Could not read the official TranslateGemma language list to confirm Greek (el) is among the 55. WMT24++ uses locale codes (e.g. el_GR is plausible), but no source I could reach confirmed it. — [WMT24++ dataset card](https://www.huggingface.co/datasets/google/wmt24pp/blame/388a8a9cf4ddddad75d9e0549e840ea1f3d36f29/README.md); [WMT24++ paper](https://aclanthology.org/2025.findings-acl.634). **Verify this before choosing TranslateGemma.**
- Tower / Tower-Plus (Unbabel): no search results on weights, licence or Greek coverage. Earlier Tower models covered only about 10 languages (my recollection, unverified; Greek was not among them as I recall).
- No source found on a maintained, ready-made HTTP server for OPUS-MT or quickmt models.
- Licences of Aya Expanse (believed CC-BY-NC, i.e. non-commercial; unverified here) and EuroLLM (believed Apache-2.0; unverified) were not confirmed.

## Licence, Greek quality, size, hardware, HTTP API, glossary/placeholders per engine

### Takeaway
Published en→el numbers cluster tightly for small NMT models: about 52 chrF on FLORES-200 devtest for OPUS-MT base and NLLB-600M, and about 54 for NLLB-1.3B. Only LLM-based TranslateGemma has strong aggregate numbers, and none of them are Greek-specific. None of the dedicated NMT engines has real glossary support. Term and placeholder protection must stay client-side (mask, then restore and validate), which is what machine_translate.py already does.

### Cited Findings
- **en→el FLORES-200 devtest (third-party, sacrebleu, quickmt card):** Helsinki-NLP/opus-mt-en-el BLEU 25 / chrF2 52.16; nllb-200-distilled-600M chrF 52.32; nllb-200-distilled-1.3B chrF 54.43. The quickmt-en-el score itself was not visible in the snippets. The table header was reported as inconsistent about direction. — [quickmt-en-el card](https://huggingface.co/quickmt/quickmt-en-el/blob/main/.ipynb_checkpoints/README-checkpoint.md)
- **el→en for context:** NLLB-600M 60.86, NLLB-1.3B 63.22 chrF. — [quickmt-el-en card](https://huggingface.co/quickmt/quickmt-el-en/blob/main/README.md)
- **opus-mt-tc-big-en-el (official card):** FLORES-101 devtest BLEU 27.4, Tatoeba BLEU 55.4. Reverse tc-big-el-en: FLORES-101 chrF 0.6125 / BLEU 33.9. — [opus-mt-tc-big-en-el card](https://huggingface.co/Helsinki-NLP/opus-mt-tc-big-en-el/blame/main/README.md); [opus-mt-tc-big-el-en card](https://huggingface.co/Helsinki-NLP/opus-mt-tc-big-el-en/blob/main/README.md)
- **TranslateGemma on Ollama:** official library `translategemma`. The default (4B) tag is 3.3 GB and `12b-it-q4_K_M` is 8.1 GB, with about 1.7M pulls. Google positions 4B for mobile/edge, 12B for "consumer laptops" and 27B for max fidelity. — [Ollama library translategemma](https://ollama.com/library/translategemma:latest); [Ollama 12b tag](https://ollama.com/library/translategemma:12b-it-q4_K_M); [Google blog](https://blog.google/innovation-and-ai/technology/developers-tools/translategemma/)
- **MADLAD-400 usage:** `pip install ctranslate2 sentencepiece`, prefix the source with `<2el>`. Available as 3B and 7B int8 CT2 builds. — [santhosh/madlad400-3b-ct2](https://huggingface.co/santhosh/madlad400-3b-ct2/raw/main/README.md); [Nextcloud 7B](https://huggingface.co/Nextcloud-AI/madlad400-7b-mt-bt-ct2-int8/blob/main/README.md?code=true)
- **Licence summary from the sources above:** Argos MIT/CC0 (code; model licences vary per package); LibreTranslate AGPL-3.0 (fine as a separate unmodified server); OPUS-MT CC-BY-4.0 (per HF cards); MADLAD-400 Apache-2.0; NLLB-200 CC-BY-NC-4.0 (non-commercial: not suitable for a company); Bergamot MPL-2.0; TranslateGemma Gemma Terms. — see sources above. [adverbum comparison](https://www.adverbum.com/post/best-self-hosted-mt)

**Comparison table** (sizes and hardware partly inferred; see Inferences)

| Engine | Licence (commercial?) | en→el evidence | Size / hardware | HTTP API | Term / placeholder handling |
|---|---|---|---|---|---|
| LibreTranslate (Argos) | AGPL server; MIT/CC0 lib (yes) | weakest in reviews; no Greek number found | ~100 MB-class models, CPU | Yes, built in | client-side masking only |
| OPUS-MT base / tc-big | CC-BY-4.0 (yes) | base chrF 52.2 (FLORES-200); tc-big BLEU 27.4 (FLORES-101) | ~300 MB (base) to ~1 GB (big); CPU fine | No official server (DIY or CT2) | none native |
| quickmt en-el | CC-BY-4.0 reported (yes) | card benchmarks vs OPUS/NLLB; own score not retrieved | small CT2 model, CPU | No (DIY) | none native |
| NLLB-200 600M/1.3B | CC-BY-NC (**no**) | chrF 52.3 / 54.4 | 600M-3.3B, CPU OK at 600M | DIY | none |
| MADLAD-400 3B/7B | Apache-2.0 (yes) | no Greek number found | 3B int8 ~3 GB RAM-class; CPU slow-ish, GPU better | Templates only (Railway, Nextcloud app) | none |
| Firefox/Bergamot | MPL-2.0 code; models open (yes) | Greek both ways shipped; no numbers found | tiny (~tens of MB), CPU | **No** (client-side) | HTML-tag-aware in browser; no glossary |
| TranslateGemma 4B/12B/27B | Gemma Terms (yes, with use policy) | MetricX 5.32/3.60/3.09 (all 55 langs); Greek inclusion unconfirmed | 3.3 GB / 8.1 GB q4; 12B needs ~10 GB+ VRAM or slow CPU | Yes, via Ollama (already supported) | prompt instructions; the fixed template limits custom instructions |

### Inferences
- Short UI strings (2-6 words) score poorly with sentence-level NMT whatever the engine, because there is no context. An LLM can be given a one-line context ("button label in a vehicle-telematics support app, formal register"), which dedicated NMT cannot take.
- TranslateGemma uses a fixed chat template keyed on language codes. Adding glossary or "keep {placeholders}" instructions may sit outside its training distribution. A general instruct model (e.g. Gemma 3 12B, EuroLLM-9B-Instruct) via Ollama accepts free-form instructions but is a less specialised translator. Worth an A/B on Eva's real strings.
- Latency: a CPU-only 4B q4 model through Ollama would likely take seconds per 50-line batch, not milliseconds. That is acceptable for a staff "Pre-translate" button but much slower than LibreTranslate. (Estimate, not measured.)
- Keep the existing client-side masking ({placeholders}, "Eva", "Telematix", emoji → opaque tokens, then restore and validate) whichever engine is chosen. No candidate offers a reliable native glossary.

### Gaps
- No measured latency or RAM figures found for any engine on short strings.
- No published Greek-specific COMET/chrF for TranslateGemma, MADLAD-400 or the Firefox el models.
- No authoritative WMT 2024/2025 general-MT findings for en→el. Greek was not a WMT general-task pair in those years as far as I know (unverified).
- OPUS-MT model sizes above come from general knowledge of Marian base/big architectures, not from a fetched card.

## Running a translation-capable LLM through Ollama (en→el)

### Takeaway
TranslateGemma is the most purpose-built option on Ollama's official library (4B is about 3.3 GB, 12B q4 is 8.1 GB, Gemma Terms licence). Confirm Greek is in its 55 languages before relying on it. EuroLLM-9B (EU languages including Greek) is the main general-purpose alternative with an explicit Greek focus.

### Cited Findings
- Official Ollama `translategemma` tags: default 3.3 GB and `12b-it-q4_K_M` 8.1 GB, with 4B/12B/27B available. — [Ollama library](https://ollama.com/library/translategemma:latest)
- Community mirrors offer q4/q8/bf16 variants of 4B/12B/27B (not official uploads). — [MedAIBase/TranslateGemma](https://ollama.com/MedAIBase/TranslateGemma)
- The 12B beats the Gemma 3 27B baseline on WMT24++ (MetricX), and Google says the 4B rivals the 12B baseline. — [Google blog](https://blog.google/innovation-and-ai/technology/developers-tools/translategemma/); [heise](https://heise.de/-11145954)
- EuroLLM covers all 24 EU languages including Greek and claims better translation than Gemma-2-9B-IT and Aya-Expanse-8B (self-reported). — [EuroLLM-9B blog](https://huggingface.co/blog/eurollm-team/eurollm-9b)
- Aya Expanse 8B/32B are open-weights multilingual models. — [Aya Expanse paper](https://arxiv.org/html/2412.04261)

### Inferences
- Integration: providers.py already speaks to Ollama, so machine_translate.py could call `ollama.chat(model="translategemma", ...)` without a new dependency. Under CLAUDE.md rules, any generation call should arguably go through ChatBot and be logged to usage_log. With a local model the cost would be 0, but it should still be logged.
- For a CPU-only host, the 4B is the practical size. 12B wants a GPU with roughly 10-12 GB VRAM or Apple-silicon unified memory (estimate from the 8.1 GB q4 file size).

### Gaps
- Not confirmed whether the official Ollama TranslateGemma template exposes the language-code template or expects a plain prompt.
- EuroLLM availability in the official Ollama library was not confirmed (community GGUFs likely exist).
- No independent en→el head-to-head between TranslateGemma, EuroLLM, Aya and Gemma 3 was found.

## Greek-specific pitfalls

### Takeaway
Final sigma, monotonic tonos, formal register (plural εσείς forms for a support product) and grammatical gender agreement are the main risks. Short context-free UI strings make register and gender errors much more likely, which supports staff review and context-aware (LLM) prompting.

### Cited Findings
- Final sigma rule: ς at word end, σ elsewhere. This is a basic check for MT output. — [Onetime Secret Greek translation guide](https://docs.onetimesecret.com/el_gr/translations/export-guide/)
- Unbabel's Greek post-editing guidelines have dedicated "Formal Register" and pronoun sections and list common MT errors, such as carrying over English prepositions. — [Unbabel Greek guidelines](https://help.unbabel.com/hc/en-us/articles/360008916073-Language-Guidelines-Greek)
- Greek gettext plurals: nplurals=2; plural=(n != 1). — [GNOME Greek team](https://l10n.gnome.org/teams/el)
- Microsoft publishes a Greek localization style guide (covering formal address, UI terminology). — [Microsoft ell StyleGuide](https://download.microsoft.com/download/3/9/6/3963b5d8-7e0d-49c7-868e-ad4b03a7eee5/ell-grc-StyleGuide.pdf)
- WordPress Polyglots: MT output should not be uploaded unless verified by a fluent speaker (consistent with Eva's draft-only flow). — [WordPress Polyglots](https://make.wordpress.org/polyglots/2026/07/29/hi-polyglots-team-im-2/)

### Inferences (general linguistic knowledge, not sourced in this session)
- **Imperative register for buttons:** "Send" can come out as informal singular «Στείλε» or as formal/plural «Στείλτε». Many Greek UIs use the formal plural, or a noun or infinitive-like form («Αποστολή»). MT picks inconsistently across a batch, so a glossary or style prompt should fix one convention.
- **All-caps strings drop the tonos** in Greek («ΑΠΟΣΤΟΛΗ», not «ΑΠΟΣΤΟΛΉ»). If the UI applies CSS uppercase, accented lowercase source text is fine. MT output in caps may wrongly keep accents.
- **Gender agreement** with unseen nouns (e.g. "Active" → ενεργός/ενεργή/ενεργό) is unresolvable without context. A "Selected (2)" string with a placeholder also hides number and gender.
- **Brand names** in Latin script inside Greek text need correct article and case usage (e.g. «την Eva»). MT may transliterate them («Εύα»), which the existing glossary/mask prevents.
- **Greek question mark** is «;». MT normally handles this, but a validator that compares punctuation between source and target would flag it falsely.
- **Greek text expands** roughly 20-30% versus English, which matters for buttons.

### Gaps
- No sourced quantitative study of MT register or gender errors for Greek UI strings was found.
