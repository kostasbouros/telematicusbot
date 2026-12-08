# Commercial machine translation APIs as alternatives to self-hosted LibreTranslate (as of Dec 2026)

Research method note: in this session WebFetch could not reach deepl.com, developers.deepl.com, azure.microsoft.com or aws.amazon.com (DNS blocked by the session network policy), and the Google pricing page came back truncated. Findings below come from search-result extracts of official pages (cloud.google.com, docs.cloud.google.com, learn.microsoft.com, aws.amazon.com, support.deepl.com, support.laratranslate.com) plus some third-party aggregators. Figures I could not tie to a current official page are marked **[UNVERIFIED]** or **[earlier date]**. Re-check exact prices on the live pages before deciding.

## Which commercial APIs exist, and which support Greek?

### Takeaway
All the major engines (DeepL, Google, Microsoft Azure, Amazon, Lara/ModernMT) translate English to Greek. The main differences are free-tier size, glossary and tag handling, and data terms, not whether Greek is available.

### Cited Findings
- DeepL publishes a language list via `GET /v3/languages` (the `/v2/languages` endpoint is deprecated). Each language has a `features` object listing `formality`, `custom_instructions`, `tag_handling`, `glossary`, `writing_style`, `tone`. Formality only needs support on the target side; a glossary needs both languages to support it and covers one source/target pair. — [DeepL: using the languages API](https://developers.deepl.com/docs/languages/using-the-languages-api)
- DeepL has a public EN to EL translator page, which confirms Greek as a language pair. — [DeepL EN-EL](https://www.deepl.com/translator/l/en/el)
- Google Cloud Translation comes in Basic (v2) and Advanced (v3) editions. Advanced adds glossaries, Translation LLM and Adaptive Translation. The release notes say glossaries now work with Translation-LLM and Adaptive Translation. — [Google glossary docs](https://docs.cloud.google.com/translate/docs/glossary); [Google release notes](https://docs.cloud.google.com/translate/release-notes)
- Azure Translator's 2025-10-01-preview API can use standard NMT or an LLM (GPT-4o-mini or GPT-4o). The LLM option needs a Microsoft Foundry resource. — [Azure Translator preview overview](https://learn.microsoft.com/en-ca/azure/ai-services/translator/text-translation/preview/overview)
- ModernMT is being replaced by Lara Translate from the same company (Translated), which has a ModernMT migration page and notes that "the pricing model is different from ModernMT". — [Lara: ModernMT migration](https://laratranslate.com/modernmt-migration-support)
- WMT25 included English to Greek, but only in a multilingual subtrack with automatic evaluation only. — [WMT25 findings (ACL Anthology)](https://aclanthology.org/anthology-files/pdf/wmt.real/2025.wmt-1.1.pdf), per search summary

### Inferences
- Greek is a standard, mid-resource pair. Every engine above should give a usable first draft of short UI strings, which suits "staff review the draft".
- From prior knowledge **[UNVERIFIED in this session]**: Google, Azure and Amazon each list over 100 languages including Greek ("el"), as do Systran, Lingvanex and Yandex. Yandex Cloud is Russia-based, so it is a poor fit for an EU/GDPR posture. Smartling, Crowdin and Lokalise mostly route MT to these same engines (DeepL, Google, Azure, AWS) inside a TMS. That only makes sense if the project adopts a TMS, which is overkill for a few hundred strings.

### Gaps
- I could not fetch DeepL's live `/v3/languages` feature list for EL, so it is unconfirmed whether EL has `glossary` and `tag_handling` (likely) or `formality` (it does not; see below).
- I did not research Systran, Lingvanex or Yandex pricing (I hit the search budget).

## Pricing, free tiers, signup and rate limits

### Takeaway
At under 100k characters a month, Eva's usage costs nothing on DeepL API Free (500k/month), Google (500k/month free, roughly $10 credit), Azure F0 (2M/month) or Lara Free (10k/month, too small to rely on). Amazon's 2M/month for 12 months only applies to AWS accounts opened before 15 July 2025. Newer accounts get a credit-based plan instead.

### Cited Findings
**DeepL**
- DeepL API Free covers up to 500,000 characters per month. It does not include DeepL Write or speech translation. — [DeepL support: API Free](https://support.deepl.com/hc/en-us/articles/360021200939-DeepL-API-Free)
- DeepL API Pro has no free characters and no volume cap. It bills a monthly base fee plus a per-character rate. — [DeepL support](https://support.deepl.com/hc/articles/360020685720)
- Third-party aggregators quote Pro at about **$5.49/month plus $25 per million characters**, and mention a newer "Growth" plan at $26/month plus overage. **[UNVERIFIED: third-party, figures disagree]** — [Activepieces 2026 guide](https://www.activepieces.com/blog/deepl-api-pricing-free-vs-pro-plans-2026-guide); [eesel.ai](https://www.eesel.ai/blog/en/deepl-pricing.md). Prior knowledge (not checked this session): the EU price was historically €4.99/month plus €20 per million.

**Google Cloud Translation**
- NMT (Basic v2 and Advanced v3): the first 500,000 characters per month are free. Some page versions call this "a $10 credit every month". After that it costs **$20 per million characters**. — [Google Cloud Translation pricing](https://cloud.google.com/products/translate/pricing)
- Translation LLM: **$10 per million input characters plus $10 per million output characters**. Google describes this as "cost equivalent with NMT". — [Google pricing](https://cloud.google.com/translate/pricing)
- Adaptive Translation: **$25 per million**, charged on both input and output. One newer page version shows volume tiers of $25, $22.50 and $20 per million. — [Google pricing](https://cloud.google.com/translation/pricing)
- An empty request is billed as one character. Some cached versions show older custom-model pricing ($80 per million), so the cached page versions are inconsistent. — [Google pricing](https://cloud.google.com/translate/pricing)

**Microsoft Azure AI Translator**
- **F0 free tier: 2 million characters per month**, covering any mix of standard and custom translation training. S1 is pay-as-you-go per million characters, with monthly commitment tiers (for example 250M blocks). — [Azure Translator pricing](https://azure.microsoft.com/en-us/pricing/details/translator/)
- Custom translation shows **$40 per million characters**. The S1 standard text rate did not render in the extracts. — [Azure pricing](https://azure.microsoft.com/pricing/details/translator/), per search summary
- S1 standard text translation is commonly cited at **$10 per million characters**. **[UNVERIFIED this session: long-standing figure, not seen on the live page]**
- NMT is billed on source-text characters. — [Azure preview overview](https://learn.microsoft.com/en-ca/azure/ai-services/translator/text-translation/preview/overview)

**Amazon Translate**
- Standard real-time text and batch document translation cost **$15 per million characters**. Free tier: **2M characters per month for 12 months** from the first request. Real-time document translation has no free tier (Docx $30/M). Active Custom Translation costs $60/M (500k free for 2 months). Billing counts all characters including whitespace. — [Amazon Translate pricing](https://aws.amazon.com/translate/pricing/)
- **Caveat:** from 15 July 2025, AWS moved new accounts to a credit-based Free Tier: $100 at signup plus up to $100 more earned. A "Free plan" account expires after 6 months or when the credits run out. Accounts opened before that date stay on the legacy 12-month trials. — [AWS What's New, Jul 2025](https://aws.amazon.com/about-aws/whats-new/2025/07/aws-free-tier-credits-month-free-plan); [AWS News Blog](https://aws.amazon.com/blogs/aws/aws-free-tier-update-new-customers-can-get-started-and-explore-aws-with-up-to-200-in-credits)

**Lara Translate (successor to ModernMT)**
- Lara API Free: **10,000 characters per month**. Pro: **€20 per million characters**. Team: **€15 per million**. Enterprise is negotiated. Only source characters are billed. API usage is billed separately from the UI plans' character pool. — [Lara support: API Free vs Pro/Team](https://support.laratranslate.com/en/lara-api-free-vs.-lara-api-pro-and-team); [Lara API Free](https://support.laratranslate.com/en/lara-api-free)

### Inferences
- At under 100k characters a month: DeepL Free, Google (within 500k) and Azure F0 all cost **€0**. Even on paid rates the cost would be about $1–2.50 a month, plus DeepL Pro's base fee.
- Azure F0 has the largest permanent free allowance (2M/month) with no expiry. Google's 500k/month is also permanent but needs a billing account.
- Lara Free's 10k/month would cover only part of one pre-translate session across several languages (a few hundred lines × N languages), so it is not a free option in practice.

### Gaps
- Credit-card requirements could not be verified from official pages this session. Prior knowledge **[UNVERIFIED]**: DeepL API Free asks for a card for identity verification but does not charge it; Google Cloud and Azure need a billing account or card even for free usage; AWS needs a card.
- Rate limits (requests per second, characters per minute) were not confirmed for any provider. Prior knowledge **[UNVERIFIED]**: Azure F0 throttles at about 2M characters per hour; Azure v3 accepts up to 1,000 array elements and 50,000 characters per request; DeepL accepts up to 50 `text` values per request and 128 KiB request bodies.
- I could not see DeepL's current Pro price on deepl.com directly.

## Glossary / do-not-translate, placeholders, formality, batch

### Takeaway
To protect "Eva", "Telematix", emoji and `{placeholders}`, the most portable method is to wrap them in markup before sending and unwrap them after. All the big engines honour some form of "do not translate" markup in HTML/XML mode. DeepL's formality parameter does **not** support Greek.

### Cited Findings
- **DeepL formality** applies to Dutch, French, German, Italian, Japanese (a polite/plain switch, which is a different feature), Spanish, Vietnamese, Polish, Portuguese (PT and BR) and Russian. **Greek is not listed.** — [DeepL support: formality](https://support.deepl.com/hc/en-us/articles/4406432463762)
- DeepL also offers `prefer_more` / `prefer_less` formality values, which degrade gracefully on languages without formality support (third-party documentation). — [Brightspot DeepL plugin docs](https://docs.brightspot.com/docs/plugins/translation/deepl)
- **Google**: `translate="no"` and `class="notranslate"` stop translation, but only when the text is sent as HTML (MIME type text/html). Plain-text requests cannot skip segments selectively. Google also asks that unaltered MT output published on the web be labelled as machine translated. — [Google troubleshooting](https://docs.cloud.google.com/translate/troubleshooting); [Google markup](https://docs.cloud.google.com/translate/markup)
- A 2021 Google forum thread reports a `notranslate` span inside `<title>` still being translated, so edge cases exist. — [Google Groups](https://groups.google.com/g/google-translate-api/c/6BRHjwVDx4c)
- **Google glossaries** are Advanced (v3) only. They are unidirectional or equivalent term sets, case-sensitive by default, up to about 10.4 MB input. Resources made on the EU endpoint cannot be used from the global endpoint, and vice versa. — [Google glossary docs](https://docs.cloud.google.com/translate/docs/glossary)
- **Azure**: `class="notranslate"` or `translate="no"` work only with `textType=html`. The **dynamic dictionary** (`<mstrans:dictionary translation="...">phrase</mstrans:dictionary>`) forces a given translation inline, but only reliably for compound nouns such as proper or product names, and it requires an explicit `from` language. — [Azure: prevent translation](https://learn.microsoft.com/en-us/azure/ai-services/translator/prevent-translation); [Azure dynamic dictionary](https://learn.microsoft.com/en-ca/azure/ai-services/translator/dynamic-dictionary)
- Azure Custom Translator (needed for persistent glossaries or dictionaries) stores the uploaded documents in the chosen region. — [Azure Translator FAQ](https://learn.microsoft.com/en-us/azure/ai-services/translator/faq)

### Inferences
- A recommended pattern that works across engines: before sending, replace each `{placeholder}`, "Eva", "Telematix" and emoji with `<x id="n"/>` or `<span translate="no">…</span>`. Send in HTML/XML mode (DeepL `tag_handling=xml` + `ignore_tags`; Google `format=html`; Azure `textType=html`). Restore and verify after. This needs no glossary, so the 10k–500k free tiers suffice.
- For Greek, formal and informal address has to come from staff review or a glossary. DeepL's `formality` cannot do it. LLM-based options (Google Translation LLM, Azure LLM preview, Lara, DeepL `custom_instructions` if EL supports it) can be steered by instruction.
- Batch size of about 50 strings fits every provider's per-request limits. Prior knowledge **[UNVERIFIED]**: DeepL takes 50 texts per call, Azure 1,000 elements and 50k characters, Google v2 128 `q` values.

### Gaps
- Whether DeepL glossaries support EN to EL is unconfirmed this session. Prior knowledge **[UNVERIFIED]**: DeepL widened glossary support to all its languages in 2024–2025.
- Amazon Translate custom terminology and Lara glossary support for Greek were not checked.

## Plain HTTPS + API key, auth model

### Takeaway
DeepL, Azure and Google Basic v2 can all be called with stdlib urllib and a static key in a header or query parameter, so no new dependency is needed. Google Advanced v3 (glossaries, LLM) and Amazon Translate require OAuth/service-account tokens or AWS SigV4 signing, which are much more awkward without an SDK.

### Cited Findings
- Google Basic (v2) accepts **API keys** as well as service accounts. Audit logging exists only for Advanced v3. Basic uses global endpoints only. — [Google API overview](https://docs.cloud.google.com/translate/docs/intro-to-v3); [Google audit logging](https://docs.cloud.google.com/translate/docs/audit-logging)
- Azure Translator v3 is a REST API at `api.cognitive.microsofttranslator.com`. — [Azure migrate to v3](https://learn.microsoft.com/en-us/azure/ai-services/translator/migrate-to-v3)

### Inferences
- Prior knowledge **[UNVERIFIED this session]** on how each is called:
  - **DeepL:** `POST https://api-free.deepl.com/v2/translate` (Pro: `api.deepl.com`) with header `Authorization: DeepL-Auth-Key <key>` and a JSON body.
  - **Azure:** `POST /translate?api-version=3.0&to=el` with headers `Ocp-Apim-Subscription-Key` and `Ocp-Apim-Subscription-Region`, and a JSON array body.
  - **Google v2:** `POST https://translation.googleapis.com/language/translate/v2?key=…`.
  - **Google v3:** needs an OAuth bearer token (service account JWT).
  - **Amazon:** needs AWS Signature v4, which you can hand-code with hmac/hashlib but is error-prone.
  - **Lara:** has its own access-key auth; Lara's API docs were not checked.

### Gaps
- Lara and ModernMT REST auth details were not verified.

## Data handling, EU residency, GDPR

### Takeaway
DeepL Pro, Azure (all tiers) and Google (Basic and Advanced) state they do not store submitted text. DeepL's Free tier is the exception: its terms bar confidential or personal data and it reportedly may use text to improve models. That is acceptable here because only staff-written UI strings are sent. DeepL (Germany) and Lara (Italy) are EU companies. Google Advanced offers an EU-only endpoint.

### Cited Findings
- DeepL API Pro: texts are not written to persistent storage and are not used for training. Data handling may differ between Free and Pro. — [DeepL developer privacy page](https://developers.deepl.com/docs/resources/privacy); [DeepL data-protection blog](https://www.deepl.com/blog/exploring-deepl-data-protection-strategy)
- DeepL Free Services terms forbid processing content with confidential or personal data. Personal data is only allowed under a Pro subscription. — [DeepL Free terms](https://www.deepl.com/pro-license?tab=free)
- A third-party summary says DeepL may use Free-tier content for a limited time to train and improve its networks. **[third-party; official clause not seen]** — [ConductAtlas: DeepL privacy](https://conductatlas.com/platform/deepl/deepl-privacy-policy/)
- Azure Translator: there is no permanent copy and no data at rest, and no-trace applies to all pricing tiers including F0. Custom Translator documents are stored in the selected region. — [Azure Translator FAQ](https://learn.microsoft.com/en-us/azure/ai-services/translator/faq); [Azure migrate to v3](https://learn.microsoft.com/en-us/azure/ai-services/translator/migrate-to-v3); [Azure data privacy](https://learn.microsoft.com/legal/cognitive-services/translator/data-privacy-security)
- Google: text is used only as needed to provide the service and held briefly in memory. Basic is covered by the Cloud Data Processing Addendum. — [Google data usage FAQ](https://docs.cloud.google.com/translate/data-usage)
- Google Advanced has an EU multi-region endpoint `translate-eu.googleapis.com`, where data at rest and ML processing stay in the EU (requests use an EU region such as europe-west1). Basic v2 is global-only. — [Google endpoints](https://docs.cloud.google.com/translate/docs/advanced/endpoints)

### Inferences
- Eva sends no customer data, so DeepL Free's "no personal data" condition is met as long as staff never paste customer text into UI strings. Azure F0 has the strongest stated privacy of the free options (no-trace on all tiers).
- Strict EU processing points to Google v3 on the EU endpoint (needs OAuth), or DeepL and Lara as EU-headquartered vendors. Azure has EU regional endpoints too, but they were not verified here.

### Gaps
- Whether Azure's EU regional host keeps processing inside the EU was not confirmed. Amazon Translate's data-use and opt-out policy (AWS AI services have historically had an opt-out for service improvement) was not checked. I did not confirm the exact Google sentence on training use.

## Published English to Greek quality comparisons

### Takeaway
There is no recent independent head-to-head of commercial engines specifically for English to Greek. Intento's 2025 report found LLM-based systems now dominate top results generally, and one 2025 academic paper found DeepL beat Google and GPT-4o on part of an EN to EL gender-bias test.

### Cited Findings
- Intento "State of Translation Automation 2025" (9th edition) tested 46 MT engines and LLMs on 11 language pairs. LLMs made up **89% of top performers** (55% in 2024), and a multi-agent workflow rated best in 9 of 11 pairs. Public summaries do not say whether Greek was among the pairs. — [Slator](https://slator.com/intento-releases-9th-annual-state-of-translation-automation-2025-industry-report/); [Intento](https://inten.to/the-state-of-translation-automation-2025/)
- Gkovedarou, Daems and De Bruyne (GITT 2025) built GendEL, a 240-sentence EN to EL gender-bias test of Google Translate and DeepL (plus GPT-4o). Both MT systems show persistent gender bias. **DeepL outperformed Google Translate and GPT-4o on feminine gender-unambiguous sentences.** — [arXiv 2506.09558](https://arxiv.org/abs/2506.09558v1); [ACL Anthology GITT 2025](https://aclanthology.org/2025.gitt-1.2.pdf)
- In an older study (2023), ChatGPT was competitive with Google and DeepL on EN to DE but lagged on lower-resource EN to RO. GPT-4 closed much of the gap. — [arXiv 2301.08745](https://arxiv.org/pdf/2301.08745)

### Inferences
- For short UI strings with staff review, any of DeepL, Google or Azure is likely good enough. Gender agreement and formal or informal "you" are the most likely Greek errors to review. The trend toward LLMs suggests the project's existing LLM providers (Claude, Gemini, already behind ChatBot) are a credible alternative, though that is outside this note's scope.

### Gaps
- I found no published 2025–2026 COMET or human-evaluation ranking for EN to EL across DeepL, Google, Azure, Amazon and Lara. Intento's pair list needs the full (gated) report.
