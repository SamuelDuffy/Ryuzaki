# Competitor scan, December 2026: AI investigators and feature gaps

Collected 2026-12-20 from vendors' own product pages, release notes and press releases. This is vendor marketing, not independent evaluation. Some sites blocked direct reads (cellebrite.com, oxygenforensics.com and parts of nuix.com), so those rows rest on search-engine excerpts of the official pages; they are marked *(excerpt)*. Confirm deployment, availability and licensing with each vendor before relying on any of it. Related: [competitive-landscape.md](competitive-landscape.md).

## AI investigators in the market

| Product | What the vendor says it does | Autonomy | Cites sources | Where it runs | Stated limits |
| --- | --- | --- | --- | --- | --- |
| Cellebrite Genesis *(excerpt)* | Agentic AI over a case-level evidence set (extractions, CDRs, documents, media; "70+ file formats"). Agents propose next steps. "Deep Investigator" analyses app databases from new or unsupported apps. | Agentic; investigator drives | Claimed: every answer links to its source, shows how it was generated, and opens the original in Cellebrite Reader | Cloud by default; on-prem version for select organisations | Outputs are "investigative leads"; answers only from supplied evidence, no internet search; no published models or error rates; performance claims are early-access anecdotes |
| Cellebrite Guardian Investigate *(excerpt)* | Natural-language Q&A over case files; chains multi-step tasks (CDR normalisation, chat-relationship classification); timeline building; OSINT enrichment; "courtroom-ready narrative" generation | Prompted, with agentic chaining | Not stated | AWS Bedrock; vendor says data stays in the customer environment | Outputs need investigator validation; GA date inconsistent across pages (early 2026) |
| Cellebrite Pathfinder *(excerpt)* | AI media analysis and topic detection, speech-to-text, translation (60+ languages), OCR across 30+ sources | User-driven | Not stated | On-prem (VM or server) or AWS VPC | None stated |
| Exterro ARMOUR for FTK | "Turns a natural-language objective into a planned set of forensic steps"; "returns evidence-linked results that an investigator reviews and approves" | Agentic, within policy and approval gates | Results linked to evidence | Not stated (model-agnostic layer) | Write, containment and destructive actions need explicit human authorisation; reaches endpoints only through an MCP layer |
| Exterro Intelligence (FTK) | "AI-driven summarization and identification of forensic artifacts" | Automatic | Not stated | Not stated | None stated |
| Magnet Review: Intelligent Insights | Turns evidence "into actionable leads in minutes"; suggests and runs follow-up searches | Prompted | Yes: links to source evidence, citation verification | Cloud (SaaS) | "Leads, not conclusions"; flags leading prompts; "Proof Reader" layer checks for hallucination; early access, US/UK |
| Magnet Review: Intelligent Search | Natural-language search over media, documents and messages | Prompted | Not stated | Not stated | None stated |
| Magnet Copilot (AXIOM Cyber 9.0) | Q&A that "highlights relevant artifacts and cites case data" | Prompted | Yes | One page says "offline AI-enabled Q&A"; unverified | Axiom Premier / Cyber licences only |
| Magnet AI classifiers (Griffeye, T3K.AI) | Media classification (extremism, narcotics, weapons); deepfake detection in early access | Automatic | n/a | Not stated | None stated |
| Belkasoft BelkaGPT (+ Hub) | Q&A over a case knowledge base built when a source is added; picture classification | Prompted | Yes: three sources per answer | **Fully offline**; Hub moves inference to on-prem GPUs | Vendor tells users to "validate replies using the referenced artifacts"; language support varies |
| Nuix Discover: AI Chat | "Synthesizes answers drawn directly from document content, with citations"; every interaction logged | Prompted | Yes | Cloud; on-prem LLM support claimed, not confirmed for AI Chat | Early adopter now; GA date unclear |
| Nuix Discover: summaries, Cog enrichment, clustering, predictive coding | Summary per document at ingest; AI metadata and categorisation; concept clustering; continuous active learning | Automatic | Not stated | On-prem "coming sooner" | None stated |
| Axon Draft One | Drafts report narratives from body-worn camera audio | Prompted per report | No; gaps left as placeholders | Not stated | Officer sign-off mandatory; default scope excludes arrests and felonies; AI use disclosed by default |
| MSAB XAMN, Oxygen | Automatic image categorisation (weapons, drugs, people); Oxygen face and similar-image search | Automatic | n/a | Oxygen: cloud or local server | None stated |

### Where Ryuzaki's investigator differs

1. **Originals first.** The reviewer must open every cited original before the agent's interpretation is shown, enforced on the server. No vendor describes this.
2. **Structured leads.** A lead must carry supporting and contrary evidence, an alternative explanation and a discriminator, and claims of identity or role stay unresolved. Vendors say "leads, not conclusions" but describe no such structure.
3. **A pre-declared release gate with measured error rates.** Frozen thresholds, held-out case families (including an exculpatory one), safety counts, and test families that run once. No vendor publishes accuracy or error rates.
4. **Local by design.** Pinned, hash-checked local models, loopback-only runtime, per-case isolation. Only Belkasoft is comparably offline; Cellebrite Genesis is cloud by default.

The catch: the vendor assistants ship today, and Ryuzaki's has not yet passed its own gate (the baseline's committed run is "not met"; the model agent has not run on the families).

## Feature gaps (no device acquisition needed), ranked

| # | Gap | Vendors | Size | Notes |
| --- | --- | --- | --- | --- |
| 1 | Speech-to-text and translation for audio, video and foreign-language chat | Cellebrite Pathfinder/Guardian, Axon, Nuix | M | Local Whisper-class model; transcripts as derivatives with spans |
| 2 | Cited case Q&A and semantic search | Magnet, Nuix, Belkasoft, Cellebrite | M–L | Build on the local runtime (#114); citations must resolve; originals-first rules apply |
| 3 | AI media categorisation (weapons, drugs, nudity) | All | M | Local model; labelled as screening; policy decision on categories |
| 4 | Video authenticity (structure, origin, editing) | Magnet Verify | M | Extends BT02 video timing |
| 5 | CDR normalisation across carriers | Cellebrite | M | Fits record exhibits and Timeline |
| 6 | Windows and Apple artifact viewers (registry, plist, MFT) | Belkasoft, MSAB | M | On exported files |
| 7 | Concept clustering and continuous active learning | Nuix | M–L | Triage of large collections |
| 8 | Automatic redaction suggestions (faces, plates, screens) | Axon | L | Suggestions reviewed by the examiner; existing leakage checks |
| 9 | Workflow automation: CLI, approval gates, throughput dashboards | FTK, Magnet AUTOMATE, Belkasoft | M | Extends the lab jobs view |
| 10 | Wi-Fi BSSID and cell-tower ID to map position | Cellebrite | M | Pinned offline reference dataset |
| 11 | Reviewed linking of phone numbers to chat aliases | MSAB, Cellebrite | S | Examiner-approved links only; never silent merges |
| 12 | Drone and vehicle data parsers | Oxygen, Belkasoft | M | |
| 13 | Sigma and YARA scanning | Belkasoft | M | |
| — | Multi-camera sync | Axon | M | |
| — | Early-case-assessment tier; labels synced back from portable packages | Nuix, FTK | M | |

## Out of scope by design

- Device, cloud, memory and disk acquisition; file carving; disk-image parsing. Ryuzaki works from exports.
- Shared browser review for many users (multi-user auth is out of scope in CLAUDE.md).
- OSINT enrichment (no scraping).
- Face recognition: needs an explicit policy decision first because of misuse risk.

## What Ryuzaki has that no vendor advertises

Authorship verification with explicit score semantics and INCONCLUSIVE; pre-declared release gates; competing-hypothesis matrices; fragility and objection analysis; blinded review sessions; declared export coverage; originals-first, evidence-bound AI drafts; SQLite/WAL inspection with byte offsets; offline verifiable exhibit packages with leakage-checked redaction; audio and footwear examiner tools without automated conclusions.

## Sources

- Magnet: magnetforensics.com/products/magnet-review/, /magnet-one/, /magnet-axiom/, /magnet-automate/, /magnet-graykey/, /magnet-ai/; blog posts on AXIOM Cyber 9.0 and Intelligent Insights
- Cellebrite *(excerpts)*: cellebrite.com/en/products/cellebrite-genesis/, /pathfinder/, /guardian/guardian-investigate/, /cellebrite-inseyets/physical-analyzer/, /ufed/; cellebrite.com/en/blog/agentic-ai-for-digital-investigations-cellebrite/; Autumn 2025 release notes; investors.cellebrite.com Guardian Investigate launch release
- Exterro: exterro.com/digital-forensics-software/ftk-central, /ftk-forensic-toolkit; exterro.com/armour; "Moving from trigger to truth" (ARMOUR for FTK)
- Nuix: nuix.com/products/nuix-discover; AI Chat ILTACON release; Nuix Discover fact sheet (2026-08); 2025 Annual Report; Discover on-premises page
- Belkasoft: belkasoft.com/x, /whats_new_in_belkax_2_0, /belkagpt, /belkagpt-hub
- MSAB: msab.com/product/analyze/
- Oxygen *(excerpts)*: oxygenforensics.com OFD product page; Oxygen Analytic Center updates
- Axon: axon.com/uk/products/axon-evidence; axon.com/products/draft-one
- Autopsy: sleuthkit.org/autopsy/features.php (no AI features advertised)
