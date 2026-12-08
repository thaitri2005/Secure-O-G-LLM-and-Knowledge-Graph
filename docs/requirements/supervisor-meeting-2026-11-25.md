# Supervisor meeting, 25 November 2026

Digest of the Teams transcript (32 minutes, in Vietnamese, auto-transcribed with many errors; this digest paraphrases what was clearly said). **Present:** Dr. Le Duy Dung, MSc. Nguyen Anh Tuan (left at about minute 28), Tri, Hung, Khai. **Kind:** input to the [specification](../PROJECT_DESIGN.md), not the source of truth. How each point is met is decided in the decisions D-70 to D-73 ([§13.1](../PROJECT_DESIGN.md#131-decision-register)).

## What Dr. Dung asked

| # | Direction | What he said, in short | Decision |
|---|---|---|---|
| 1 | **Evaluation is a major component** | Not only architecture and workflow: how is each part evaluated, with which metrics and tests? A small human or expert check set keeps quality honest; a model used as a judge covers the large volume at lower cost. The method must be written down so another team could repeat it on a harder corpus, because the model can still be wrong. Each part (ingestion, storage, answering engine) gets its own evaluation and question set | D-70 |
| 2 | **Trust at scale** | A buyer asks how to believe the system: given 100,000 documents, how many does it get wrong, and how is that known? Tests must be thorough. Explainability and references back to the source documents come after, when the team gets there | D-70, D-72 |
| 3 | **Access by role, from the start** | A specialist may not read what a director may. Everything is ingested, but an answer must be built only from what the asker's account may read. This is a database and storage problem that feeds the answering engine's context; follow the organisation's own access rules (ask anh Tuấn). Accuracy can improve over time; reliability and security by design must be there from the beginning | D-71 |
| 4 | **Say why each tool was chosen** | Why this OCR or table tool and not another? The criteria (size limit, commercial status, benchmarks) are what a committee will ask for. Tri's answer: first the model must be small enough (under 8B, a size that fits one card), then public benchmarks and the team's own tests | D-72 |
| 5 | **Acceptance criteria and software engineering practice** | Define when ingestion is done and when storage is done. Unit tests, and an integration test where two systems join. Anything the team cannot answer for itself: raise it, and the supervisors will work out the criteria with the team | D-72 |
| 6 | **A platform for anh Tuấn's research** | The system should let anh Tuấn plug in a fine-tuned model or a different graph design and compare versions and model choices with numbers for his thesis. Today the team uses pre-trained models and has not fine-tuned any. Anh Tuấn joins the design of the tests and benchmarks | D-73 |
| 7 | **Slow down and design it in** | The features delivered so far are enough to show. Now go slower: decide what must be met to put this in real use (evaluation, security, access to documents, onboarding tens of users, or tens of thousands in a group) and spend most of the first semester there. After that, design the solution to reach it | D-70 to D-72 |

## What was said about the application and the language

- **Models (Tri):** the question is understood and the answer written by an 8B model; a 4B model extracts facts offline, which cuts cost; embeddings use a 0.6B model; nothing is fine-tuned.
- **Lanes (Tri):** passages, well facts, events (totals computed by code on the event graph) and reasoning about causes. The first three are stable. The reasoning lane waits for experts to say what people ask. One interface joins all four, so a lane can be separated, added or removed. In the exact mode, when no evidence is found, the answer says so and still shows nearby passages.
- **English first (anh Tuấn):** drilling and production reports are mostly English; mixed Vietnamese and English documents are mostly exploration reports. English is acceptable for these documents now. Benchmarks are also more common in English (Tri).
- **Public data (anh Tuấn):** the team works on public data. Talking to users was held back until there was an interface. The plan is to involve domain experts so reliability can be judged, then reconsider whether real documents change the picture.
- **Experts and real documents (anh Tuấn):** he will bring in VPI domain staff as early as possible and ask about more realistic documents. If needed, the three students can sign an NDA with the institute and work on real data.
- **Reviewing answers (Tri):** the interface lets an expert mark whether an answer is right while using it.

## Aside

Dr. Dung suggested the students take his practical course (about 12 weeks, this or the next run) if their timetable allows, since it covers evaluation and cost optimisation in depth.
