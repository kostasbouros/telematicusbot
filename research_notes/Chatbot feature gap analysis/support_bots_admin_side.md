# Admin / operator / human-agent portal features of leading customer-support chatbot platforms (as of late 2026)

Evidence legend: [V] = vendor claim; [I] = independent or user review; [C] = competitor-authored content (treat as biased). Research budget was about 15 tool calls, so coverage is uneven; see Gaps in each section.

## 1. Which admin features exist per product (feature-by-feature)

### Takeaway
Every major platform now ships a closed improvement loop: mine failed conversations, suggest content fixes, simulate or batch-test, then publish. Intercom Fin, Salesforce Agentforce, Copilot Studio and Ada document this most clearly. Zendesk is catching up (Relate 2026 announcements, mostly early access). Tidio and Freshworks offer thinner back-office tooling. Findings on roles/SSO/SCIM, audit logs, versioning/approval, data retention/GDPR and A/B/staged rollout were mostly NOT found in this pass.

### Cited Findings

**Intercom (Fin)**
- Content gap detection: "Suggestions" recommend content improvements from conversations Fin could not resolve. [V] — [Intercom blog Fin 3](https://www.intercom.com/blog/whats-new-with-fin-3/)
- Suggestions flag duplicate and contradictory content, learn from rejected suggestions, and offer one-click knowledge base updates in Zendesk and Salesforce. [V] — [Intercom blog Fin 3](https://www.intercom.com/blog/whats-new-with-fin-3/)
- Suggestions also cover data, actions and guidance, not only articles. [V] — [Intercom blog Fin 3](https://www.intercom.com/blog/whats-new-with-fin-3/)
- No-code "Procedures": SOPs written in natural language (AI Assistant drafts a first version from the KB and past conversations), with deterministic controls (data connectors, conditional steps, small code snippets) and checkpoints where Fin pauses for approval or hands off to a human before sensitive actions. [V] — [Intercom blog Fin 3](https://www.intercom.com/blog/whats-new-with-fin-3/)
- Simulations: multi-turn simulated conversations per Procedure and customer segment, stored in a Simulation library and re-run to catch regressions; AI Assistant suggests fixes and extra test cases; "run all" tests all procedures. [V] — [Intercom blog Fin 3](https://www.intercom.com/blog/whats-new-with-fin-3/); [Intercom help: Fin testing](https://www.intercom.com/help/en/articles/10521711-fin-testing-beta)
- Batch testing (older path) uses real customer questions drawn from past conversations or an AI topic; the Test page is free and batch answers are not billed. [V] — [Intercom help: Fin testing](https://www.intercom.com/help/en/articles/10521711-fin-testing-beta)
- Insights: CX Score with CX Score Reasons (filter/segment), Topics Explorer (rename, merge, move, create topics and sub-topics), Topic Trends report flagging weekly spikes/drops in volume or Fin resolution. [V] — [Intercom blog Fin 3](https://www.intercom.com/blog/whats-new-with-fin-3/)
- Channel handoff controls: in Slack, Fin steps back when a human joins; for voice, escalation rules and office-hour routing; voice calls auto-logged with transcript, summary, outcome. [V] — [Intercom blog Fin 3](https://www.intercom.com/blog/whats-new-with-fin-3/)
- Reported scale: 66% average resolution rate across 6,000+ customers. [V] — [Intercom blog Fin 3](https://www.intercom.com/blog/whats-new-with-fin-3/)
- Pricing: G2 lists Fin at $0.99 per resolution (one "outcome"). [I, listing] — [G2 Fin](https://www.g2.com/products/fin/reviews)

**Zendesk (AI agents)**
- Relate 2026: Agent Builder (no-code, "build, test, deploy, optimize"; early access); Quality Score analyzing 100% of human and AI interactions on Suite Professional+ (coming soon, early access); Admin Copilot (GA) for spotting operational issues and suggesting workflow changes; Knowledge Copilot (early access) flags content gaps, outdated and inconsistent content; Analyst Copilot (early access) for trends/root causes; knowledge connectors incl. SharePoint, Google Drive, Notion; single control plane and Action Flows for governance; employee agents enforce source-level permissions. [V] — [Zendesk Relate 2026](https://www.zendesk.com/in/newsroom/articles/relate-2026/)
- Pricing: outcome-based, charged only for verified resolutions. [V] — [Zendesk Relate 2026](https://www.zendesk.com/in/newsroom/articles/relate-2026/)
- Third-party (partly competitor) pricing detail: Copilot $50/agent/month, QA add-on $35/agent/month, $1.50 per automated resolution on committed pack and $2.00 pay-as-you-go, uncapped overage; figures conflict across sources, verify with Zendesk. [C] — [Intercom comparison](https://www.intercom.com/learning-center/zendesk-pricing); [eesel](https://eesel.ai/blog/zendesk-ai-pricing/)
- The Relate article does not announce a separate simulation feature (testing is only mentioned inside Agent Builder). [V] — [Zendesk Relate 2026](https://www.zendesk.com/in/newsroom/articles/relate-2026/)

**Salesforce Agentforce**
- Testing Center now sits in Agentforce Studio: conversation-level testing with simulated user personas, custom evaluations, editable test grid, voice-agent test replay. [V] — [Salesforce blog](https://www.salesforce.com/blog/agentforce-testing-center/)
- CLI/CI-CD: `sf agent run test`; DevOps Testing Center quality gates can block agent deployments until suites pass. [V] — [Salesforce blog](https://www.salesforce.com/blog/agentforce-testing-center/)
- Observability (formerly Command Center): session trace data model (inputs, responses, reasoning steps, LLM calls, guardrail checks) and real-time alerts. [V] — [Salesforce blog](https://www.salesforce.com/blog/agentforce-testing-center/)
- Pricing: Flex Credits, $0.10 per action ($500 per 100k credits, 20 credits per action); usage monitored near real time via Digital Wallet; voice uses different multipliers. [V] — [Salesforce pricing](https://www.salesforce.com/agentforce/pricing/?bc=DB); [Flex Credits blog](https://www.salesforce.com/de/blog/flex-credits/)

**Microsoft Copilot Studio**
- Analytics "Themes": LLM clustering of user questions into named groups; first run covers last week and proposes up to 10 themes; new questions classified daily, new theme list weekly; needs at least 50 generative-answer questions in 7 days; each theme shows question count, answer rate, user reaction. [V] — [MS Learn analytics themes](https://learn.microsoft.com/en-us/microsoft-copilot-studio/analytics-themes)
- Drill-down to individual questions to identify knowledge gaps. [V] — [MS Learn analytics themes](https://learn.microsoft.com/en-us/microsoft-copilot-studio/analytics-themes)
- Documented limitation: quality analytics do not break down which queries or knowledge sources led to low quality, and sentiment is measured on a sample of sessions. [V, self-reported limits] — [MS Learn FAQ analytics](https://learn.microsoft.com/en-us/microsoft-copilot-studio/faqs-analytics)
- Agent evaluation (public preview Oct 2025): auto-generated test sets, AI graders, can combine with manual/uploaded sets, and can evaluate questions from the Themes view. [V] — [MS Copilot blog Oct 2025](https://www.microsoft.com/en-us/microsoft-copilot/blog/?p=6342); [MS Learn analytics themes](https://learn.microsoft.com/en-us/microsoft-copilot-studio/analytics-themes)

**Ada**
- Performance Center includes Playbooks, Simulations, resolution-rate reporting; Coaching applies staff feedback on past conversations to future ones; Unified Reasoning Engine across channels. [V] — [Ada platform](https://www.ada.cx/platform/?gn=1)
- Automated Resolution Rate report under Analytics > Reports. [V] — [Ada docs](https://docs.ada.cx/docs/optimization/conversations/resolution-rate-optimization)
- Claims 80%+ automated resolution for customers (marketing). [V] — [Ada platform](https://www.ada.cx/platform/?gn=1)
- Older independent-ish data point: previous Ada product had 70% containment but 30% resolution, illustrating containment vs resolution gap. [Vendor-partner case study, OpenAI] — [OpenAI Ada story](https://openai.com/index/ada)

**Freshworks (Freddy AI)**
- Freddy AI Insights available on Freshservice Enterprise only, needs manual admin enablement (up to 24h); Copilot licenses purchasable per agent and controlled by admin. [V] — [Freshservice help](https://support.freshservice.com/support/solutions/articles/50000009477-understanding-freddy-copilot-pricing)
- Insights said to be bundled in Freshdesk Enterprise ($89/agent/month); autonomous Freddy AI Agent on all plans; per-session pricing unverified. [C] — [eesel Freddy pricing](https://www.eesel.ai/blog/freddy-ai-pricing)

**Tidio (Lyro)**
- Lyro billed on "AI conversations": paid from $39/month for 50 conversations; separate metering from Customer Service and Flows. [V/C] — [Tidio plans](https://www.tidio.com/plans/); [eesel Tidio reviews](https://www.eesel.ai/blog/tidio-ai-reviews)
- Analytics show resolution rate, resolved/unresolved counts and knowledge used; custom analytics only in the top tier. [V/C] — [eesel Tidio reviews](https://www.eesel.ai/blog/tidio-ai-reviews)
- A G2 reviewer says built-in reporting covers basics and they audit conversations by hand and build their own reports. [I] — [eesel Tidio reviews quoting G2](https://www.eesel.ai/blog/tidio-ai-reviews)
- Lyro hands off to a human and learns from the reply. [V/C] — [eesel Tidio reviews](https://www.eesel.ai/blog/tidio-ai-reviews)

**Sierra / Decagon**
- Both price against outcomes (per resolved conversation); Decagon also lists a per-conversation option and a reported $50,000 annual platform fee; rates not public. [C/aggregator] — [Fin comparison](https://fin.ai/learn/sierra-vs-decagon-vs-ada); [Voiceflow](https://www.voiceflow.com/blog/decagon-vs-sierra)
- Voiceflow notes each vendor defines and grades its own resolution metric. [C] — [Voiceflow](https://www.voiceflow.com/blog/decagon-vs-sierra)

### Inferences
- Content-gap detection feeding suggested edits, plus simulation/regression testing, is now present at the top vendors (Intercom, Salesforce, Ada, Copilot Studio) and announced by Zendesk, so it is becoming table stakes for enterprise tiers.
- Gating by tier is common (Zendesk Quality Score on Professional+, Freddy Insights on Enterprise, Tidio custom analytics top tier): mature admin tooling is a premium-tier differentiator for the mid-market vendors.
- Salesforce differentiates on engineering-grade governance (trace data model, CI/CD gates, per-action metering), Intercom on content-ops UX (Suggestions, Topics, Procedures).

### Gaps
- No sources found this pass for: roles/permissions, SSO/SCIM, audit logs, versioning/approval workflows, multi-language content management, data retention/GDPR tooling, A/B or staged rollout, alerts (other than Agentforce), analytics export/BI/API, auto-tagging beyond Topics, knowledge connectors for Intercom/Ada/Freshworks, human-inbox features (SLAs, macros, routing) per product. Sierra/Decagon admin features (simulations etc.) not verified: search returned only pricing.
- Fin help-center pages listed roles/QA/audit as "not covered" in the article fetched; need Intercom help docs.

## 2. Table stakes vs differentiators

### Takeaway
Based on what multiple vendors ship: table stakes = knowledge ingestion, resolution/CSAT reporting, human handoff with context, topic clustering. Differentiators = simulation/regression testing, AI-suggested content fixes with contradiction detection, natural-language procedures with approval checkpoints, trace-level observability with CI gates, QA scoring of 100% of conversations, and outcome-based pricing.

### Cited Findings
- Topic clustering exists at Intercom (Topics Explorer) and Copilot Studio (Themes), and Tidio shows resolved/unresolved reporting; all three at different depth. — see section 1 sources
- Contradiction/duplicate detection in KB suggestions appears only in Intercom's Fin 3 among vendors checked. [V] — [Intercom blog Fin 3](https://www.intercom.com/blog/whats-new-with-fin-3/)
- Gartner's 2026 Magic Quadrant for Conversational AI Platforms (published 7 July 2026, 14 vendors incl. Salesforce, Google, Kore.ai, NiCE Cognigy) points to changing governance needs and agentic AI; criteria not publicly available. [I, abstract only] — [Gartner abstract](https://www.gartner.com/en/documents/8098097)

### Inferences
- The table-stakes/differentiator split above is my synthesis from vendor feature lists, not from an analyst ranking.

### Gaps
- Gartner/Forrester criteria and customer-service-specific reports were paywalled; no independent table-stakes taxonomy found.

## 3. What operators say matters most

### Takeaway
G2 themes for Fin: strong on speed and accuracy, but cost predictability and results depending on knowledge base quality are the main concerns. Operator pain points cluster on billing transparency and needing manual auditing.

### Cited Findings
- Fin has about 4.5 on G2 across roughly 3,700-3,900 reviews; praise for quick, accurate answers and easy setup (one summary cites 435 reviews on speed/accuracy). [I] — [G2 Fin reviews](https://www.g2.com/products/fin/reviews)
- Top cons: pricing/unexpected costs, AI limitations, support responsiveness, limited customization. [I] — [G2 Fin reviews](https://www.g2.com/products/fin/reviews)
- Reviewers complain about "assumed resolutions" (customer leaves, billed as resolved) and no way to dispute a resolution; per-resolution billing hard to budget. [I] — [G2 Fin reviews](https://www.g2.com/products/fin/reviews)
- Reviewers state Fin's effectiveness depends on structure and completeness of the KB. [I] — [G2 Fin reviews](https://www.g2.com/products/fin/reviews)
- Tidio reviewers: pricing confusing, built-in analytics shallow, manual conversation audits needed. [I via competitor blog] — [eesel Tidio reviews](https://www.eesel.ai/blog/tidio-ai-reviews)
- Zendesk and Voiceflow sources note resolution is defined by the vendor, so "verified resolution" definitions matter. [C] — [Voiceflow](https://www.voiceflow.com/blog/decagon-vs-sierra)

### Inferences
- Operators value: transparent, auditable resolution definition; content-gap workflow; predictable cost; ability to inspect why a conversation was (not) resolved.

### Gaps
- Capterra and G2 pages for Zendesk, Ada, Freshworks, Agentforce, Copilot Studio not reviewed; no vendor case study outcomes beyond headline resolution rates.

## 4. QA and continuous-improvement loops in mature products

### Takeaway
The mature loop is: analyze (topics, CX/quality score, trace) -> identify gaps -> AI-suggested fix with human approval -> simulate/regression test -> deploy (Salesforce adds CI gates) -> monitor. Scoring is moving from sampled to 100% coverage.

### Cited Findings
- Intercom frames Insights -> Suggestions -> Simulations/Test as one flywheel; simulation library enables regression testing after content or procedure changes. [V] — [Intercom blog Fin 3](https://www.intercom.com/blog/whats-new-with-fin-3/); [Intercom Fin capabilities](https://intercom.com/fin/capabilities)
- Zendesk Quality Score: automated measurement of 100% of human and AI interactions. [V, early access] — [Zendesk Relate 2026](https://www.zendesk.com/in/newsroom/articles/relate-2026/)
- Agentforce: persona-driven conversation tests, custom evaluations, CI/CD deploy gates, trace logs with guardrail checks, real-time alerts. [V] — [Salesforce blog](https://www.salesforce.com/blog/agentforce-testing-center/)
- Copilot Studio: evaluation sets generated from analytics themes, AI graders. [V, preview] — [MS Learn analytics themes](https://learn.microsoft.com/en-us/microsoft-copilot-studio/analytics-themes)
- Ada: Coaching feedback on past conversations applied to future behavior, plus simulations. [V] — [Ada platform](https://www.ada.cx/platform/?gn=1)
- Copilot Studio sentiment analytics measure a sample, not all sessions (limitation). [V] — [MS Learn FAQ analytics](https://learn.microsoft.com/en-us/microsoft-copilot-studio/faqs-analytics)

### Inferences
- Gaps in the field: independent evidence of effectiveness of these loops is absent; all QA claims are vendor-authored.

### Gaps
- Human-agent QA scoring (scorecards, calibration) details not researched; Sierra/Decagon QA/simulation features not verified; approval/versioning workflows for content not found for any vendor.
