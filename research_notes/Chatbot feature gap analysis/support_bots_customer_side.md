# Customer-side features of leading support chatbots / AI agents (as of Dec 2026)

Method note: about 14 tool calls (searches plus 2 page fetches). Almost all product data comes from vendor pages, so it counts as vendor claims. Independent data is limited to Gartner surveys, Forrester via secondary sources, and Zendesk's published accessibility reports. Search summaries were used for several products. The WebFetch tool read only the Fin pages, so claims for other products are less verified. Treat every "feature present" entry as "vendor says so", not as tested.

## Which customer-side features are table stakes vs differentiators?

### Takeaway
Table stakes (nearly all vendors, vendor-stated): web widget plus WhatsApp/Messenger/Instagram/SMS/email, multilingual replies with language detection, handoff to a human with context, and knowledge-grounded answers. Differentiators: native voice/phone agents, multi-step "procedures" that take actions, source citations shown to customers, published WCAG conformance reports, and outcome-based pricing. Public evidence on file upload, rich replies and CSAT survey details was thin in what I found.

### Cited Findings
**Channels**
- Intercom Fin (vendor page): voice (via your existing telephony provider), email (replies from your domain, with cited sources), live chat on web/iOS/Android, WhatsApp, Instagram, Facebook Messenger, SMS, Discord, Slack, and a Fin Agent API. — [Fin channels](https://fin.ai/channels)
- Fin on WhatsApp (search summary of Intercom's page): auto-transcribes voice notes, supports rich media, and falls back to a human. — [Intercom WhatsApp connector](https://www.intercom.com/integrations/connectors/whatsapp)
- Zendesk (Relate, May 2026, vendor): AI agents generally available across messaging, email and voice with shared context. Voice AI agents support 60+ languages. Summary says the voice product is powered by Amazon Connect (single secondary report). — [Zendesk newsroom](https://www.zendesk.com/newsroom/articles/zendesk-unveils-powerful-new-ai-capabilities-within-the-resolution-platform-to-accelerate-service-at-scale), [CMSWire](https://cmswire.com/customer-experience/zendesk-unveils-autonomous-ai-workforce-at-relate-2026)
- Ada (vendor): voice, chat, email, messaging apps, SMS, in-app and social. — [Ada platform](https://www.ada.cx/platform)
- Freshworks Freddy (vendor): email, chat, SMS and voice. — [Freshworks platform](https://www.freshworks.com/de/platform/ai-capability/?stream=top)
- Tidio Lyro (vendor): live chat, WhatsApp, Instagram, Messenger, and email on one Tidio page. — [Tidio features](https://tidio.com/features)
- Salesforce Agentforce for Service (vendor): website, mobile app, SMS, WhatsApp, Facebook Messenger, Apple Messages for Business. Agentforce Voice is the phone channel. WhatsApp Voice runs through Agentforce Contact Center. The Fall 2026 release adds in-conversation selling and payments on WhatsApp. — [Salesforce WhatsApp voice](https://www.salesforce.com/blog/agentforce-contact-center-whatsapp-voice/), [Agentforce Voice](https://admin.salesforce.com/blog/2026/introducing-agentforce-voice), [Fall 2026 release](https://www.salesforce.com/blog/service-cloud-fall-2026-releases/)
- Microsoft Copilot Studio (vendor docs, mixed): Teams has automatic Entra ID authentication. Other channels need manual authentication. A Microsoft blog says WhatsApp is GA, but one docs page marked it "No". Teams Phone Agent voice integration is in preview and needs no authentication. Live-agent escalation needs Dynamics 365 Omnichannel or another engagement hub. — [Channels doc](https://learn.microsoft.com/en-us/microsoft-copilot-studio/guidance/channels), [Teams Phone Agent](https://learn.microsoft.com/en-us/microsoft-copilot-studio/voice-teams-phone-agent)
- Sierra and Decagon: both offer chat, email and voice. Sources disagree on which is stronger in voice. Decagon added voice with ElevenLabs. Sierra is described as voice-strong. These are comparison blogs, several from competitors. — [Sacra comparison](https://sacra.com/research/sierra-vs-decagon/), [Voiceflow (competitor)](https://www.voiceflow.com/articles/sierra-ai)

**Multilingual**
- Fin: 45 languages on social messaging with automatic language detection, and 28 voice languages. — [Fin channels](https://fin.ai/channels)
- Ada: counts conflict (50+ on one page, 60 in a June 2026 update). — [Ada July 2026 update](https://www.ada.cx/blog/agentic-ai-customer-service-updates-july-2026/)
- Freddy: 60+ claimed on its current page, 40+ in a 2025 press release. — [Freddy page](https://www.freshworks.com/freshdesk/omni/freddy-ai-agent/)
- Lyro: detects and replies in the customer's language. Counts conflict (12 vs dozens). — [Tidio features](https://tidio.com/features)
- Zendesk: switches between 60+ languages mid-conversation. — [Zendesk newsroom](https://www.zendesk.com/newsroom/articles/zendesk-unveils-powerful-new-ai-capabilities-within-the-resolution-platform-to-accelerate-service-at-scale)

**Human handoff**
- Fin: hands off "with full context" so customers do not repeat themselves. Voice has escalation paths and office-hour routing. Procedures can pause for approval or a human before sensitive actions. — [Fin channels](https://fin.ai/channels), [Fin 3](https://www.intercom.com/en/blog/whats-new-with-fin-3)
- Salesforce: Omni-Channel routing by skill, availability and capacity. Supervisors see real-time escalations and sentiment. — [Salesforce Service](https://developer.salesforce.com/docs/service)
- Customer demand (independent): 87% of customers say access to a human agent is essential when GenAI is used (Gartner, n=3,566, Feb-Mar 2026). Only 27% would try a chatbot again after a bad experience. — [Gartner Aug 2026](https://www.gartner.com/en/newsroom/press-releases/2026-08-04-gartner-survey-finds-87-percent-of-customers-say-companies-using-genai-for-customer-service-must-provide-access-to-a-human-agent0), [Gartner Sep 2026](https://www.gartner.com/en/newsroom/press-releases/2026-09-02-gartner-finds-only-27-percent-of-customers-would-try-a-chatbot-again-after-a-negative-experience)

**Actions and authenticated users**
- Fin Procedures (Fin 3): multi-step workflows (e.g. damaged order claims) with data connectors, conditional steps and code, plus approval checkpoints and a simulation library. The Fin channels page names order tracking only as an example and does not describe customer authentication. — [Fin 3](https://www.intercom.com/en/blog/whats-new-with-fin-3)
- Decagon "Agent Operating Procedures" are the comparable construct. — [Sacra](https://sacra.com/research/sierra-vs-decagon/)
- Copilot Studio: authentication is automatic only on Teams and manual elsewhere. — [Channels doc](https://learn.microsoft.com/en-us/microsoft-copilot-studio/guidance/channels)

**Citations**
- Fin shows sources in live chat and cites sources in email. — [Fin channels](https://fin.ai/channels)
- Agentforce and Copilot Studio citation behavior was not confirmed in my searches.

**Accessibility**
- Zendesk Web Widget: dated Accessibility Conformance Report (Sept 2025) covering WCAG 2.1 A and AA, with some criteria "Partially Supports" on its EAA page. The Sunshine Conversations Web Messenger is in maintenance mode. — [Zendesk ACR PDF](https://web-assets.zendesk.com/pdf/Zendesk+Web+Widget+ACR+International+Edition+-+September+2025.pdf), [Zendesk EAA page](https://www.zendesk.com/company/agreements-and-terms/accessibility/eaa/zendesk-web-widget/)
- Intercom: clearest public claim is WCAG 2.0 AA (2018 blog). A community reply says it is not fully compliant. — [Intercom blog](https://www.intercom.com/blog/messenger-accessibility/), [Intercom community](https://community.intercom.com/messenger-8/accessibility-issues-screen-readers-color-contrast-2268)

**Knowledge input and uploads (agent-side, but shapes customer answers)**
- Lyro learns from URLs, FAQs, CSV, PDF and Zendesk articles. Crawl cap is 60 pages. — [MyAskAI guide (third party)](https://myaskai.com/blog/tidio-ai-complete-guide-2026)

### Inferences
- Channel breadth and multilingual detection are now baseline. Voice agents are the 2026 battleground: Fin, Zendesk, Ada, Freddy, Agentforce, Copilot Studio (preview), Sierra and Decagon all advertise one.
- Published, dated WCAG conformance reports are rare. Zendesk is the only vendor where I found one, so this is a real differentiator and a compliance risk in the EU (European Accessibility Act).
- Citations to the customer are not universal, and Fin is the only vendor where I confirmed them.

### Gaps
- Customer file/image/screenshot upload: not stated on Fin's channel page; no reliable per-vendor evidence found.
- Rich replies (buttons, carousels, forms), proactive messages, typing/streaming, suggested follow-ups and transcript email: not researched in depth; no sourced findings. Only a Fin note on quick-reply contrast and a Fin "follow-ups when customers go quiet" mention.
- CSAT collection: Fin uses an AI-derived "CX Score" instead of a described survey. Per-vendor CSAT survey features were not found.

## Which channels carry the most volume, and in which regions (Europe/Greece)?

### Takeaway
Voice is still large: one Zendesk-cited figure says voice is about 40% of contact-center volume. Messaging apps are growing. No credible per-region support-volume split exists in what I found, and Greece-specific data is absent.

### Cited Findings
- Voice is about 40% of contact center volume, per a Zendesk-sourced item (vendor-sourced stat; snippet only, not verified in full). — [CMSWire](https://www.cmswire.com/the-wire/zendesks-momentum-shows-contact-centers-are-racing-to-end-silos-as-voice-volumes-climb/)
- Stated preferences (Freshworks via Kayako, overlapping answers): 41% live chat for quick questions, 48% phone for complex issues, 37% email for formal matters. — [Kayako](https://kayako.com/blog/customer-service-trends/)
- Forrester snapshot: 61% of boomers prefer voice, while Gen Z preferences are spread roughly evenly. — [Forrester](https://www.forrester.com/report/brands-must-adopt-an-omnichannel-approach-for-customer-service/RES187518)
- Greece: a vendor guide calls Viber the dominant customer communication app, with Messenger and WhatsApp also popular. A website-technology tracker shows widgets on Greek sites: Messenger 46.5%, WhatsApp 31.5%, Viber 28.4%. This measures embedded apps, not support volume. — [Converge Greece](https://converge-static.pages.dev/regions/greece), [wmtips](https://www.wmtips.com/technologies/instant-messaging/country/gr/)
- Zendesk 2021 Europe/UK report: WhatsApp support requests grew sharply. — [Zendesk](https://www.zendesk.co.uk/blog/charts-cxtrends-europe-1)

### Inferences
- For a Greek audience, Viber and Messenger probably matter at least as much as WhatsApp. This rests on weak, partly vendor-sourced evidence.
- The 40% voice figure is likely a global contact-center number, not a chatbot-channel share.

### Gaps
- No independent WhatsApp/voice/email share of support conversations by region, and nothing Greece-specific on support volume (Meta, ELSTAT or Statista data would be needed).
- Intercom's 2026 Customer Service Transformation Report has channel data behind a download; I could not read it.

## Which features measurably drive resolution rate or CSAT?

### Takeaway
No independent study I found links a specific customer-side feature to resolution or CSAT. Vendors claim resolution rates of 66-84% (definitions differ), and evidence points to knowledge quality, actions/procedures, and easy human escalation as the drivers.

### Cited Findings
- Fin: average resolution 66% across 6,000+ customers, with over 20% above 80% (Fin 3 post); 76% average per Intercom's resources page and a SleekFlow summary of a March 2026 Intercom post. The two Intercom figures conflict. All vendor claims. — [Fin 3](https://www.intercom.com/en/blog/whats-new-with-fin-3), [Intercom resources](https://www.intercom.com/resources), [SleekFlow](https://sleekflow.io/en-us/blog/sleekflow-vs-intercom)
- Zendesk: up to 80% for voice AI agents claimed (2025 preview); earlier voice blog said over 50%. Now priced only on verified resolutions. — [TechCrunch](https://www.techcrunch.com/2025/10/08/zendesk-says-its-new-ai-agent-can-solve-80-of-support-issues), [Zendesk newsroom](https://www.zendesk.com/newsroom/articles/zendesk-unveils-powerful-new-ai-capabilities-within-the-resolution-platform-to-accelerate-service-at-scale)
- Ada: 84% automated resolution (platform page, vendor). — [Ada](https://www.ada.cx/platform)
- Freddy: 40-45% (2024 launch average), "up to 80%" now; 54% for one customer. — [Freshworks](https://freshworks.com/theworks/company-news/freddy-ai-agent-cx-ex)
- Lyro: 67% average on Tidio's page (other pages say 70-75%); independent guide says most stores land 40-60%. Premium tier has a guaranteed 50% resolution floor. — [Tidio](https://www.tidio.com/solutions/customer-service/), [MyAskAI](https://myaskai.com/blog/tidio-ai-complete-guide-2026)
- Decagon: 70% chat and voice resolution in a customer story (vendor). — [Decagon vs Sierra](https://decagon.ai/vs/sierra)
- Independent: customers are about three times more likely to use third-party GenAI than company chatbots (Gartner, July 2026). A human fallback is the most common thing that would win over reluctant customers. — [Gartner Jul 2026](https://www.gartner.com/en/newsroom/press-releases/2026-07-08-gartner-survey-finds-customers-are-three-times-more-likely-to-use-third-party-genai-than-company-provided-chatbots-for-customer-service)
- Metric caution: a deflected ticket is not a resolved one, and several vendors have moved to outcome-based pricing. Ada notes that containment and CSAT can leave blind spots. — [Infotech](https://www.infotech.com/software-reviews/vendor-technology-notes/zendesk-bets-on-ai-that-solves-not-just-deflects), [Ada](https://www.ada.cx/platform)

### Inferences
- Because "resolution" is defined differently per vendor, the numbers cannot be compared directly. The rates are not tied to individual customer-side features.
- The Gartner findings suggest a visible, easy handoff matters for acceptance, but no study tied it to higher CSAT.

### Gaps
- No independent, feature-level evidence on resolution or CSAT (e.g. effect of buttons, citations, file upload, proactive messages).
- No independent benchmark that normalizes "resolution" across vendors.
- Drift/Salesloft was not covered (sales-oriented, low relevance); Sierra and Decagon were covered only via comparison articles.
