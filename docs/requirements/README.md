# Stakeholder requirements

**Updated:** 9 December 2026 · **Kind:** input to the [project specification](../PROJECT_DESIGN.md), not the source of truth

This folder holds the two VPI documents that define what the project is asked to do, an English digest of them with requirement IDs (SR-xx), and digests of the supervisor meetings. They are inputs. The [project specification](../PROJECT_DESIGN.md) decides how each requirement is met, narrowed or dropped ([§1.2](../PROJECT_DESIGN.md#12-stakeholder-requirements-and-how-they-are-met)), and lists what is still to agree ([§13.2](../PROJECT_DESIGN.md#132-open-questions-for-supervisor-meetings)). When VPI sends a new document or a meeting changes direction, update the digest here first, then the specification.

**Current direction: the [28 October](supervisor-meeting-2026-10-28.md), [9 November](supervisor-meeting-2026-11-09.md) and [25 November](supervisor-meeting-2026-11-25.md) meetings** (specification D-36 to D-47, D-58 to D-63 and D-70 to D-73):

- a GraphRAG application for drilling reports; open-source GraphRAG code is used as libraries and references, with no base adopted wholesale (D-50);
- open-weight models of about 7B or smaller, never commercial APIs;
- compute is rented, on public data only: the team has no GPU or server of its own (D-68);
- scope by document type (end-of-well and daily drilling reports);
- separate stores linked by one ID scheme;
- review by exception;
- a full application delivered as a capstone, not research;
- from 9 November: a coordinator that routes each question, the three parts connected behind a simple application that domain experts can use, and reasoning questions as a target;
- the comparison of VLM page parsers is deferred (D-63); tables stay their own workstream;
- roles split into data, backend and frontend;
- from 25 November: evaluation as a major component (a small human check set plus a calibrated model judge, one method any team could repeat), access by role built in from the start, a stated reason for each tool chosen, acceptance criteria and tests for each part, and a platform on which anh Tuấn can compare fine-tuned models and graph designs.

The [7 October meeting](supervisor-meeting-2026-10-07.md) still holds where 28 October does not override it: the ontology is the user's input, entities need unified IDs, people stay in the loop, and the team reuses open-source work. Its "QA second", per-claim review and "geology excluded" points are superseded.

## The documents

| Document | Origin | Content |
|---|---|---|
| `originals/capstone-proposal-vpi.pdf` | Capstone project proposal, Vietnam Petroleum Institute (VPI) | Title, supervisors, company, one-page project description, team size |
| `originals/KGinEP-vi.docx` (and `originals/KGinEP-en.docx`, the English copy) | "Xây dựng Đồ thị tri thức cho tài liệu chuyên ngành lĩnh vực Dầu khí" (Building knowledge graphs for oil-and-gas technical documents), in Vietnamese | VPI's view of why oil-and-gas knowledge needs knowledge graphs, the main difficulties, and the intended three-layer approach |
| [`supervisor-meeting-2026-10-07.md`](supervisor-meeting-2026-10-07.md) | Supervisor meeting with MSc. Nguyen Anh Tuan, 7 October 2026 (digest of the Teams transcript) | Graph builder first, user-supplied ontology, builder difficulties, admin application, data and domain, schedule |
| [`supervisor-meeting-2026-11-09.md`](supervisor-meeting-2026-11-09.md) | Supervisor meeting with MSc. Nguyen Anh Tuan, 9 November 2026 (digest of the Teams transcript) | Reasoning question type, a coordinator for routing, a user switch for exact answers, a simple UI early, swappable models, human review, how to report to the professor |
| [`supervisor-meeting-2026-11-25.md`](supervisor-meeting-2026-11-25.md) | Meeting with Dr. Le Duy Dung and MSc. Nguyen Anh Tuan, 25 November 2026 (digest of the Teams transcript) | Evaluation as a major component, trust at scale, access by role, reasons for tool choices, acceptance criteria, a research comparison platform, slowing down to design these in |
| [`supervisor-meeting-2026-10-28.md`](supervisor-meeting-2026-10-28.md) | Supervisor meeting with MSc. Nguyen Anh Tuan, 28 October 2026 (digest of the Teams transcript) | GraphRAG, open models ≤ ~7B, compute, VLM parsing, tables, data scope by document type, storage and IDs, ontology control, process; list of removed design content |

The originals are **not committed**: the repository is public, and `originals/` is in `.gitignore` until VPI agrees to publication. Share them through the team drive. The digest below paraphrases them.

## Capstone proposal (digest)

- **Project:** Secure Domain-Specific LLM and Knowledge Graph Platform for Oil & Gas Technical Intelligence.
- **Supervisors:** Dr. Le Duy Dung; MSc. Nguyen Anh Tuan (Vietnam Petroleum Institute). **Company:** Vietnam Petroleum Institute. **Students:** three BSCS students.
- **Motivation:** generic or commercial LLM services see limited use in oil and gas because domain data is technically complex, operational documents are sensitive, and security requirements are strict.
- **Aim:** a pilot of an in-house, secure AI platform for extracting, organizing and reasoning over PVN's technical knowledge.
- **Focus:** automated pipelines that extract structured knowledge from unstructured technical documents; a domain-specific oil-and-gas knowledge graph; customized LLM-based reasoning and question answering.
- **Deployment:** secure on-premise or private-cloud, so PVN keeps full control of sensitive data and builds long-term technological independence in industrial AI.

## Knowledge graphs in oil and gas (digest of KGinEP)

1. **Context.** Oil and gas spans upstream (exploration, field development, production) to midstream and downstream (transport, processing, refining, petrochemicals, energy). Each area has deep knowledge: theory, experimental data, operating procedures, technical standards and, above all, the experience of experts. The knowledge is large, highly specialized and intricately connected across areas.
2. **Need.** Expert knowledge built up over years is often not fully written down. When experienced staff retire or move, it is lost or becomes hard to reach. This matters most in geology, geophysics, drilling, production, refinery operation and equipment maintenance. Storing documents is not enough: knowledge must be modelled, linked and organized so users can query relationships between objects, events, conclusions and expert experience.
3. **Knowledge differs by segment.** Upstream problems are uncertain and admit several answers. One problem can be explained in different ways depending on data, assumptions or schools of thought, and conclusions can complement, compete with or contradict each other while each remains valid in some context. The graph must therefore hold several hypotheses, their supporting evidence, opposing views and the relations between them, not a single conclusion. Midstream, downstream and production operations are more systematic and deterministic: equipment belongs to a system, performs a function, takes input from one unit and feeds the next. There the graph models the operating system's structure to support retrieval, impact analysis and operational knowledge.
4. **Role of a knowledge graph.** Represent knowledge as entities, attributes and relationships instead of separate documents, so that it can link many sources; connect theory with data and practical experience; represent several viewpoints on one problem; express support, dependency, competition and contradiction; retrieve by relationship rather than keyword; and give AI/LLM systems structured context. The graph becomes a knowledge layer between documents, data, experts and AI systems.
5. **Main difficulties.** (1) Diverse sources: technical reports, design documents, procedures, standards, operation logs, geological and geophysical reports, technical databases and expert-written documents. (2) Inconsistent concepts: one object has several names across units, projects and disciplines, and one term can mean different things in different contexts. (3) Several languages: Vietnamese, English, Russian and others. (4) Complex relations: cause and effect, dependency, condition, correlation, evidence, hypothesis, contradiction, inheritance. (5) Large and growing: knowledge keeps arriving from projects, production and new experience.
6. **Approach.** One graph for the whole industry would make concepts, relations and maintenance too hard to unify. Build **domain-specific knowledge graphs** instead, for areas with clear scope such as geology, geophysics, drilling, production, equipment and maintenance, plant operation, refining and petrochemicals, safety and environment, and commerce and supply chain. Each fits its domain's data, terminology, entity types and relations. Connect them through **unified entity identification**: a well, field, piece of equipment, plant, product or organizational unit has one consistent identifier in every domain.
7. **Overall problem: three layers.** A knowledge ecosystem that is split by discipline but connected at the entity level:
   1. **Domain knowledge graphs**, one per discipline;
   2. **Unified entity and ontology layer**: identifiers, ontology and shared concepts that link entities across domains;
   3. **Knowledge application layer**: RAG, Graph RAG, expert assistants, technical question answering, decision support and domain AI models.

   The end goal is to move oil-and-gas knowledge from documents, data and individual experience into a structured, linked, queryable system that keeps growing.
8. **Reference documents.** The list has one placeholder entry ("Exploration: Example"). The actual documents are still to be supplied.

## Requirements (SR)

Each requirement paraphrases one statement of the documents above. How each is met, narrowed or deferred is decided in [specification §1.2](../PROJECT_DESIGN.md#12-stakeholder-requirements-and-how-they-are-met), not here.

| ID | Requirement | Source |
|---|---|---|
| SR-01 | Secure in-house platform; on-premise or private-cloud deployment; the data owner keeps full control of sensitive data | Proposal |
| SR-02 | Automated pipelines that extract structured knowledge from unstructured technical documents | Proposal |
| SR-03 | A domain-specific oil-and-gas knowledge graph | Proposal, KGinEP §6 |
| SR-04 | Customized LLM-based reasoning and question answering | Proposal, KGinEP §7 |
| SR-05 | Long-term technological independence | Proposal |
| SR-06 | Separate domain knowledge graphs rather than one monolithic graph | KGinEP §6 |
| SR-07 | Unified entity identification and shared ontology across domains | KGinEP §6–7 |
| SR-08 | Several hypotheses, supporting evidence and opposing views, and their relations | KGinEP §3–4 |
| SR-09 | Deterministic system structure for midstream, downstream and operations (equipment, systems, functions, flows) for impact analysis | KGinEP §3 |
| SR-10 | Rich relation types: cause and effect, dependency, condition, correlation, evidence, hypothesis, contradiction, inheritance | KGinEP §5 |
| SR-11 | Synonyms and context-dependent terms | KGinEP §5 |
| SR-12 | Vietnamese, English and Russian material | KGinEP §5 |
| SR-13 | Diverse source types (reports, designs, procedures, standards, logs, databases, expert documents) | KGinEP §5 |
| SR-14 | Continuous growth | KGinEP §5 |
| SR-15 | Preserve expert knowledge; link theory, data and practical experience | KGinEP §2, §4 |
| SR-16 | Retrieval by relationship, not only keyword | KGinEP §4 |
| SR-17 | Application layer: RAG, Graph RAG, expert assistant, technical QA, decision support | KGinEP §7 |
| SR-18 | The knowledge is PVN's technical knowledge | Proposal |
