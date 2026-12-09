# Customer-support chatbot adoption, usage and customer expectations (as of Dec 2026)

Method note: ~16 searches/fetches. Gartner press-release pages returned HTTP 403 on direct fetch, so Gartner figures below come from search-result summaries of the Gartner releases (URLs are the Gartner releases themselves) and were not read in full. Vendor numbers are labeled "vendor claim". The research stayed generic (no project details used).

## Which channels do customers use, and which channels/capabilities are growing (incl. Europe/Greece, telematics)?

### Takeaway
Phone and human contact still dominate in Greece (Foundever/Focus Bari survey), while AI agents are now deployed across many channels by most service organisations (Salesforce). Messaging (WhatsApp) is growing strongly but I found no reliable Greece-specific or telematics/fleet/insurance channel data.

### Cited Findings
- Salesforce State of Service (AI Agents edition, survey 9 Mar-4 Apr 2026; vendor research): AI agent adoption in service rose from 39% (2025) to 66% (2026); 83% of orgs with AI agents have deployed them across five or more channels. — [Salesforce](https://www.salesforce.com/service/resources/state-of-service-ai-agents-edition/)
- Gartner (Aug 2025): self-service and live chat will surpass traditional channels as top customer-service technologies by 2027 (prediction/survey of leaders). — [Gartner](https://www.gartner.com/en/newsroom/press-releases/2025-08-27-gartner-survey-finds-self-service-and-live-chat-will-surpass-traditional-channels-as-top-customer-service-technologies-by-2027)
- Gartner (Jul 2026, 3,566 B2B/B2C customers surveyed Feb-Mar 2026): customers are ~3x more likely to use third-party GenAI (e.g. general assistants) than company-provided chatbots for service issues; 49% would be willing to use a company chatbot but only 7% did in their latest interaction (the 49%/7% figures were reported via a secondary summary). — [Gartner](https://www.gartner.com/en/newsroom/press-releases/2026-07-08-gartner-survey-finds-customers-are-three-times-more-likely-to-use-third-party-genai-than-company-provided-chatbots-for-customer-service)
- Greece, Foundever "Observatory 2025" with Focus Bari (as reported in press; sample not verified): 81% still pick up the phone first for customer service; 87% have tried chatbots but average satisfaction 4.8/10; 62% prefer human interaction; 46% say hybrid AI+human is best. — [To Vima summary / search result](https://www.tovima.com/finance/greek-consumers-embrace-ai-value-human-service/) (figures from the search summary of Greek press; the To Vima page I fetched itself reports the next bullet)
- Greece, Focus Bari "CX Stories" (reported by To Vima 1 Jul 2026; sample size and dates not given): 68% comfortable with digital tools (chatbots, online self-service, voice AI); 64% prefer a human for complex issues; 60% believe AI can improve CX (24/7, faster, quicker resolution); biggest CX detractors are rising prices (51%) and indifferent service (47%). — [To Vima](https://www.tovima.com/finance/greek-consumers-embrace-ai-value-human-service/)
- WhatsApp: Infobip says WhatsApp grew 35% on its platform in 2025 (vendor claim). — [Infobip](https://www.infobip.com/blog/whatsapp-statistics-2025-global-usage-market-overview)
- "68% of consumers prefer messaging a brand over calling" is attributed to Meta/BCG in a roundup; I could not verify the original. Gorgias-attributed claim of 2.4 min median WhatsApp first response with AI assist vs 6.8 h email is also secondhand vendor data. — [dev.to roundup](https://dev.to/alessandrobinda114/whatsapp-business-in-2026-the-statistics-every-business-needs-to-know-340p) (low reliability)
- Regional pattern: WhatsApp is the business channel in Southern Europe but a personal app in the US/Northern Europe, where business runs on email (commentary, not primary data). — [Infobip regional snapshot](https://cdn-web.infobip.com/uploads/markdown-exports/www.infobip.com/messaging-trends-report/regional-snapshot.md)
- Eurostat: 20.0% of EU enterprises (10+ staff) used AI in 2025 (13.5% in 2024); Greece is among the lowest (below ~9.3% per Cyprus Mail; 9.81% in 2024 per Greek Reporter citing Eurostat). No chatbot/customer-service breakdown found. — [Eurostat](https://ec.europa.eu/eurostat/web/products-eurostat-news/w/ddn-20251211-2); [Cyprus Mail](https://cyprus-mail.com/2025/12/12/cyprus-firms-slow-to-adopt-ai-despite-steady-improvement)
- Voice AI: Five9/Hanover (Apr 2026; 3,000 consumers + 600 decision makers, US/UK/DE; vendor-sponsored) 92% of orgs implemented or piloted AI in customer service; Twilio reports self-serve voice up >50% YoY in Q2 2026 (vendor claim) and says most people had fewer than 5-6 voice AI interactions in the past year; Verint: 38% of consumers say AI has not improved their service experience. — [Five9 via Barchart](https://www.barchart.com/story/news/2632905/new-five9-research-ai-adoption-in-cx-hits-92-but-consumer-trust-still-depends-on-human-support); [CX Today](https://www.cxtoday.com/contact-center/why-voice-ai-adoption-is-accelerating-in-2026/)
- Zendesk CX Trends 2026 (vendor survey, 6,000+ consumers, 22 countries): 74% of consumers expect 24/7 service due to AI; 93% of AI agents at high-maturity firms handle at least one non-text medium vs 54% at low maturity. — [Zendesk press release](https://www.zendesk.com/newsroom/press-releases/contextual-intelligence-becomes-the-new-standard-for-exceptional-customer-experience-in-2026/)

### Inferences
- For a Greek audience, a human fallback and phone/hand-off route matters more than channel breadth; web chat plus a human escalation path is the safest baseline, with WhatsApp a plausible growth channel but unsupported by Greek data here.
- Gartner's "third-party GenAI" finding implies customers arrive having already asked a general AI; accurate, account-specific answers are the differentiator a company bot has.

### Gaps
- No reliable channel-share data for Greece (WhatsApp/web chat/email/in-app) or for vehicle telematics, fleet, IoT or insurance sectors.
- No Eurostat Greece-specific chatbot figure (isoc_eb_ai dataset not queried directly).
- Original Meta/BCG messaging-preference report not located.

## Containment/resolution/deflection benchmarks, CSAT AI vs human, and cost

### Takeaway
Vendor-reported AI resolution rates are 50-76% averages (Intercom Fin) and 40% fully autonomous (Salesforce), while independent Gartner data show far lower self-service success (14%, 2024) and only 4% of leaders hitting expected AI ROI. Treat vendor benchmarks as upper bounds.

### Cited Findings
- Intercom Fin (vendor claim): average resolution rate 76% (Dreamforce 2026 page), earlier 51% average; top-10 average 85%. Metric definition changed in 2026 (Fin Constrained conversations removed from denominator), so older and newer numbers are not comparable. — [Intercom help](https://www.intercom.com/help/en/articles/15599377-update-to-fin-performance-metrics); [Fin benchmarks](https://fin.ai/benchmarks)
- Salesforce (vendor research): 40% of AI-involved case resolutions are completed fully autonomously; 70% of adopters see measurable value within 60 days; leaders expect ~20% cost reduction (expectation, not measured). — [Salesforce](https://www.salesforce.com/service/resources/state-of-service-ai-agents-edition/)
- Gartner (Aug 2024, 5,728 customers): only 14% of service issues fully resolved in self-service; only 36% even for "very simple" issues. — [Gartner](https://www.gartner.com/en/newsroom/press-releases/2024-08-19-gartner-survey-finds-only-14-percent-of-customer-service-issues-are-fully-resolved-in-self-service)
- Gartner (Nov 2026, 275 leaders surveyed Jul-Aug 2026): only 4% of service leaders have achieved expected ROI from AI; CMSWire reports 24% any positive return, AI spending up 38%; only 21% reduced headcount because of AI. — [Gartner](https://www.gartner.com/en/newsroom/press-releases/2026-11-04-gartner-survey-reveals-just-4-percent-of-customer-service-leaders-have-achieved-the-expected-roi-of-their-ai-initiatives); [CMSWire](https://www.cmswire.com/customer-experience/just-4-of-customer-service-leaders-hit-their-expected-automation-returns/)
- Gartner prediction (Mar 2025): agentic AI will autonomously resolve 80% of common issues by 2029, with ~30% operational cost reduction (forecast, not measurement). — [Gartner](https://www.gartner.com/en/newsroom/press-releases/2025-03-05-gartner-predicts-agentic-ai-will-autonomously-resolve-80-percent-of-common-customer-service-issues-without-human-intervention-by-20290)
- CSAT AI vs human: a 2026 vendor benchmark (Fini, vendor claim) shows business-hours human teams at 61-69% CSAT vs 24/7 AI with human escalation at 76-83%; the gap is attributed to coverage rather than AI quality. Fini also says CSAT often drops at the AI-to-human handoff. — [Fini](https://www.usefini.com/guides/ai-vs-human-agent-csat-benchmarks-compared)
- Intercom customer example (vendor): Nuuly 95% CSAT, 38% instant resolution. — [Intercom Fin](https://fin.ai/benchmarks)
- Salesforce: 72% of service ops professionals cite data readiness as a major AI blocker (59% of leaders); security is the top barrier. — [Salesforce](https://www.salesforce.com/service/resources/state-of-service-ai-agents-edition/)

### Inferences
- A defensible planning range for resolution: low tens of percent for generic bots, 40-70% for well-grounded agents per vendors; verify with own data.
- Cost-per-contact figures: not found in this pass.

### Gaps
- No independent (non-vendor) CSAT comparison AI vs human; no cost-per-contact benchmark found.
- Full Gartner 2026 releases not read (403).

## What customers want and what frustrates them; share preferring a human

### Takeaway
Customers want speed and 24/7 availability but overwhelmingly insist on a guaranteed route to a human; failed bot experiences are rarely forgiven.

### Cited Findings
- Gartner (Aug 2026, 3,566 customers): 87% say companies using GenAI for service must provide access to a human agent; about half say GenAI makes interactions easier; forcing customers through multiple failed AI attempts reduces reuse. — [Gartner](https://www.gartner.com/en/newsroom/press-releases/2026-08-04-gartner-survey-finds-87-percent-of-customers-say-companies-using-genai-for-customer-service-must-provide-access-to-a-human-agent0)
- Gartner (Sep 2026): only 27% would try a chatbot again after a negative experience. — [Gartner](https://www.gartner.com/en/newsroom/press-releases/2026-09-02-gartner-finds-only-27-percent-of-customers-would-try-a-chatbot-again-after-a-negative-experience)
- Gartner (Jul 2024, 5,728 customers, fielded Dec 2023): 64% would prefer companies not use AI for service; 53% would consider switching; top concern is harder access to a person, then job loss, then wrong answers. — [Gartner](https://www.gartner.com/en/newsroom/press-releases/2024-07-09-gartner-survey-finds-64-percent-of-customers-would-prefer-that-companies-didnt-use-ai-for-customer-service)
- SurveyMonkey (Dec 2025, US adults): 79% strongly prefer a human over an AI agent (seen via secondary summary only). — [SurveyMonkey](https://www.surveymonkey.com/curiosity/customer-service-statistics)
- Zendesk (vendor): 74% expect 24/7 service; 95% expect clear explanations of AI-made decisions; transparency demands up 63% YoY; 85% of CX leaders say memory-rich AI agents are essential for personalisation. — [Zendesk](https://www.zendesk.com/newsroom/press-releases/contextual-intelligence-becomes-the-new-standard-for-exceptional-customer-experience-in-2026/)
- Greece: 62-64% prefer a human (see section 1). — [To Vima](https://www.tovima.com/finance/greek-consumers-embrace-ai-value-human-service/)
- Handoff context loss as CSAT killer: vendor argument (Fini, Contentstack), not measured independently. — [Fini](https://www.usefini.com/guides/ai-vs-human-agent-csat-benchmarks-compared)

### Inferences
- Ranked by evidence strength: (1) easy human escalation, (2) correct answers, (3) 24/7 speed, (4) transparency/explanations, (5) context carry-over. "No repeating themselves" is supported only by vendor reasoning here.

### Gaps
- No quantified "repeat myself" frustration statistic found; no telematics/insurance-sector expectation data.

## Proactive messaging and features correlated with higher resolution

### Takeaway
Evidence for proactive messaging impact is vendor marketing only; one survey warns of alert fatigue. Feature-to-resolution correlations are mostly vendor claims (maturity, multimodal, integrations, knowledge quality).

### Cited Findings
- Randall Reilly/CCJ survey: 10% of fleet respondents cancelled OEM telematics service because of too many emails/alerts; Northland survey: 44% struggle with too much telematics data and not enough clarity. — [CCJ](https://ccjdigital.com/15541925); [Business Fleet](https://www.businessfleet.com/news/northland-survey-finds-fleets-struggle-to-turn-telematics-data-into-safety-action)
- Michelin Connected Fleet and Verizon Connect (vendor marketing): proactive delay/ETA notices build trust; no measured effect size. — [Michelin](https://connectedfleet.michelin.com/en-us/blog/how-to-improve-customer-experience-by-improving-your-fleet-operations); [Verizon Connect](https://www.verizonconnect.com/resources/article/improve-fleet-customer-service)
- Zendesk (vendor): high-maturity firms' agents handle non-text media far more (93% vs 54%). — [Zendesk](https://www.zendesk.com/newsroom/press-releases/contextual-intelligence-becomes-the-new-standard-for-exceptional-customer-experience-in-2026/)
- Salesforce: data readiness and tech integration are the top enablers/blockers (88% of leaders prioritise integration). — [Salesforce](https://www.salesforce.com/service/resources/state-of-service-ai-agents-edition/)

### Inferences
- Account-specific answers (integration with customer data) and knowledge quality are the most consistently cited drivers; proactive messages should be opt-in and rate-limited.

### Gaps
- No rigorous measured effect of proactive messaging on CSAT/resolution; no controlled feature-ablation data.

## What operators/support leaders value in admin features

### Takeaway
Leaders prioritise CSAT, operational efficiency, self-service success and knowledge management; I found no survey ranking admin features (analytics vs gap detection vs QA vs testing).

### Cited Findings
- Gartner (Feb 2026, 321 leaders): top priorities are improving CSAT, operational efficiency and self-service success; 91% under pressure to implement AI in 2026. — [Gartner](https://gartner.com/en/newsroom/press-releases/2026-02-18-gartner-survey-finds-ninety-one-percent-of-customer-service-leaders-under-pressure-to-implement-ai-in-2026)
- Gartner: 58% of leaders aim to upskill agents into knowledge-management specialists; many orgs have knowledge article backlogs and inconsistent review. — [Gartner](https://gartner.com/en/newsroom/press-releases/2025-12-17-customer-service-and-support-leaders-must-prioritize-blending-human-strengths-with-ai-intelligence-in-2026)
- Intercom reframed its resolution metric and exposes involvement/resolution rates and benchmarks as core analytics (vendor product evidence of what operators watch). — [Intercom help](https://www.intercom.com/help/en/articles/15599377-update-to-fin-performance-metrics)

### Inferences
- Knowledge maintenance, resolution/involvement analytics and trust (security) are most evidence-backed; QA and testing are plausible but unquantified.

### Gaps
- No ranked operator feature-value survey found; Forrester not accessible/paywalled.

## EU regulatory expectations (AI Act, GDPR)

### Takeaway
Since 2 Aug 2026, EU AI Act Art. 50(1) requires chatbots to tell users they are talking to AI at or before first interaction (unless obvious); GDPR Art. 22 and transparency duties apply case by case.

### Cited Findings
- Art. 50(1): users must be informed they interact with AI, at the latest at first interaction; exception only where obvious to a reasonably well-informed, observant person (to be read narrowly). Applies from 2 Aug 2026 regardless of risk class. — [AI Act Service Desk-style guide](https://artificialintelligenceact.eu/transparency-rules-article-50/); [Morgan Lewis](https://www.morganlewis.com/ru/blogs/sourcingatmorganlewis/2026/08/eu-ai-acts-transparency-rules-what-went-into-effect-on-2-august)
- The AI omnibus deal (May 2026) gave existing generative systems until 2 Dec 2026 only for the Art. 50(2) machine-readable marking; it does not delay 50(1). — [artificialintelligenceact.eu](https://artificialintelligenceact.eu/transparency-rules-article-50/)
- Fines for transparency breaches up to EUR 15M or 3% of worldwide turnover (law-firm commentary). — [CMS](https://cms.law/en/gbr/legal-updates/eu-ai-act-transparency-real-world-examples)
- GDPR Art. 22: prohibition in principle on solely automated decisions with legal or similarly significant effects, with exceptions and safeguards; CJEU SCHUFA (C-634/21) read "decision" broadly. Meaningful information about logic is required. — [Bird & Bird](https://twobirds.com/insights/2023/global/key-takeaways-from-the-schufa-case-of-the-cjeu); [A&O Shearman](https://www.aoshearman.com/en/insights/ao-shearman-on-data/cjeu-rules-that-a-credit-score-constitutes-automated-decision-making-under-the-gdpr)
- Customer demand lines up: 95% expect explanations of AI decisions (Zendesk, vendor). — [Zendesk](https://www.zendesk.com/newsroom/press-releases/contextual-intelligence-becomes-the-new-standard-for-exceptional-customer-experience-in-2026/)

### Inferences
- A support bot that only answers questions and files tickets is unlikely to trigger Art. 22, but actions with significant effects (cancellations, claims, refunds) need a human-review path; this is my reading, not legal advice.
- Practical checklist: AI disclosure banner at chat start in the chat language, human escalation, data-minimisation/PII redaction, deletion rights, logging.

### Gaps
- Final Commission Art. 50 guidelines text and EDPB guidance on chatbots/LLMs not located; sources are secondary commentary, not the Official Journal.
