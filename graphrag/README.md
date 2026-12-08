# graphrag: Track B code

The answering engine: the model client, the lanes and the coordinator the application uses (specification §8.1), the baseline they are measured against, and the GraphRAG candidates compared with it in the first build (§4.5, §8.4). Findings, decisions and runs are logged in [docs/tracks/B-graphrag/log.md](../docs/tracks/B-graphrag/log.md).

## Architecture

The life of a question in `graphrag.coordinator`: one framing call, then code picks the lanes, falls back in a fixed order, and either reports a result computed by code or makes one answer call (below). Violet boxes are model calls; blue boxes are code. In `graphrag.baseline` and `graphrag.events`, which reports are asked about is chosen per run, by the command you use; that pipeline, with its retrieval settings (B-D23, B-D26, B-D29), is drawn in [specification §8.4](../docs/PROJECT_DESIGN.md#84-what-the-first-build-runs-today).

![The life of a question in the coordinator](../docs/diagrams/15-life-of-a-question.svg)

<details>
<summary>Diagram source (Mermaid)</summary>

```mermaid
flowchart TD
    Q["Question, and mode:<br/>allow fallback, or exact"]:::ui
    Q --> F["1. Frame: one model call<br/>kind, report type,<br/>plan, problem"]:::model
    F --> R["2. Route in code<br/>read wells and dates,<br/>pick lanes by kind"]:::svc
    R -- "cause" --> L4["Reasoning lane<br/>a problem and what<br/>surrounds it"]:::svc
    R -- "over time,<br/>with a plan" --> L3["Events lane<br/>code runs the plan<br/>on the event graph"]:::svc
    R -- "daily reports" --> L1["Passages lane<br/>BM25 by well<br/>and date"]:::svc
    R -- "anything else" --> L2["Well facts lane,<br/>then passages lane"]:::svc
    L4 & L3 & L1 & L2 --> E{"3. Evidence<br/>found?"}
    E -- "no, mode<br/>allows fallback" --> FB["Fallback:<br/>passages lane"]:::svc
    E -- "no, exact mode" --> NF["No answer<br/>not stated, or not found<br/>in the graph, with the<br/>closest passages"]:::ui
    FB -- "nothing" --> NF
    FB -- "passages" --> H
    E -- "yes" --> H{"4. Computed<br/>by code?"}
    H -- "yes" --> CR["Code reports the result,<br/>cited to its events"]:::svc
    H -- "no" --> A["Answer: one model call<br/>from the evidence only"]:::model
    A --> C["5. Code checks<br/>citations and values"]:::svc
    CR & C --> OUT["Answer with citations,<br/>lanes used, calls,<br/>tokens, seconds"]:::ui
    classDef ui fill:#e4f3ea,stroke:#3b7d57,color:#1b2a3a
    classDef svc fill:#e8f0fa,stroke:#3d6a9c,color:#1b2a3a
    classDef store fill:#fdf0d0,stroke:#a67512,color:#1b2a3a
    classDef model fill:#f0e7f9,stroke:#7b52ab,color:#1b2a3a
    classDef ext fill:#f3f4f6,stroke:#6b7280,color:#1b2a3a,stroke-dasharray:5 4
```

</details>

| Module | What it does |
|---|---|
| `client.py` | One OpenAI-compatible client for hosted (OpenRouter) and local (llama.cpp) endpoints. It provides chat with JSON-schema output, embeddings, a cache keyed by the full request, a per-run ledger (calls, tokens, seconds, cost) and the private-data guard. It resolves model profiles (below) |
| `bench.py` | The model bench: checks a model, runs the measurement suite, evaluates acceptance gates (`gate`), prints `B0→B5` ablation/scale reports (`report`), and compares runs ([below](#trying-a-model-profiles-and-the-bench-d-62-d-68)) |
| `eval_stats.py` | Statistical intervals (Wilson, bootstrap), paired McNemar's test, error taxonomy, `B0→B5` progressive ablation, and scale reliability projection |
| `judge.py` | Hybrid Human-Gold + calibrated LLM-as-a-Judge harness (Cohen's κ, sensitivity/specificity, Rogan–Gladen adjustment) |
| `rbac.py` | Consumer-side fail-closed RBAC policy (`AccessPolicy.from_sidecars`) and pre-ranking filtering across chunks, facts, and events |
| `data.py` | The inputs: K1 version 0 chunks (`data/processed/gdr_chunks_full.jsonl`), the AK-3 daily-report chunks, and every question set with its gold data |
| `retrieval.py` | BM25, dense embeddings from an endpoint, and reciprocal-rank fusion. Every retriever takes an `allowed` chunk set (a payload filter). `wells:<retriever>` searches only the documents that name a well the question names (B-C11, E18); `dates:<retriever>` only the pages of the report dates it names (E27) |
| `scoring.py` | The prototype's value-matching and answer rules, so results compare with E10, with one difference: a whole number must match exactly, and only a number with decimals may be 0.5% off (B-F85). `normalize` puts dates and numbers in one form after the call |
| `citations.py` | Checks each model citation against the retrieved chunks and attaches a verified one in code (B-C08) |
| `baseline.py` | Command line for retrieval and answer runs; it writes `graphrag/results/<name>.json`. `--facts` adds a graph's extracted facts under each passage; `--withhold-unsupported` drops answers without a supported citation |
| `validate.py` | Checks extracted facts before they reach an answer: value written in its chunk as a number of its own (not inside a longer number, a fraction or a date), a duration read by the model written with "days" or "hours" beside it, one well named in its document, no zeros, no contradictions (B-C15, E20, B-F68, B-F85). `baseline.py --fact-sheet <graph> --validate` puts each named well's validated facts before the passages; `--strict-facts` also checks their context (E26) |
| `tables.py` | Facts from table rows by K2's `table_mappings`, with no model call (B-C16, E22, E29): `python -m graphrag.tables --pool three --name my_tables` |
| `table_eval.py` | Scores table facts on unseen reports against independent gold, raw and after validation (E29) |
| `k4.py` | K4 answer records for Track C (B-C18): `python -m graphrag.k4 <run>` writes `<run>.k4.jsonl`, valid against `schemas/k4_answer_record.schema.json` |
| `events.py` | The event graph for questions over time on daily reports (E28, B-D26): built with no model call; the model plans, code runs the plan. `plan_value` gives a result as values and a unit |
| `lanes.py` | The four lanes behind one shape (specification §8.1): `passages`, `well_facts`, `events`, `reasoning`, each `(question, frame, engine) -> Evidence`. `Engine` holds what they read |
| `coordinator.py` | One framing call, then lanes chosen in code, a fixed fallback and the exact-answer mode (D-64). Reports a computed result in code. Pooled runs over several question sets or question files |
| `stores.py` | The engine read from the stores: passages from PostgreSQL, events and facts from Neo4j, and the vector search inside the database. Gives the same engine as the files do |
| `compare_runs.py` | Two result files side by side, question by question |
| `expert.py` | From a person's answers to a runnable question file, with no model call: a sheet to fill in, the build of the file, a check ([guide](../docs/EXPERT_PILOT.md)). Also turns the plain `answer` field of a hand-written question file into gold |
| `reasoning.py` | The reasoning lane for questions about causes (specification §8.6): finds the problem in the event graph, gathers what surrounds it in code, asks for stated and possible causes under a JSON schema, drops causes without a supported citation, lists what is missing; scores the reasoning probe |
| `factgraph.py` | The per-well fact graph as nodes and relationships for Track C's Neo4j loader (specification §8.5) |
| `oracle.py` | Answers with retrieval bypassed, to separate parsing, retrieval and model failures (E24). A diagnostic: it reads the gold data |
| `lightrag_run.py` | LightRAG 1.5.7 (MIT, as a library, `.venv-lightrag`) on our chunks, client and answer harness (E19) |
| `ontology.py` | K2 ontology slice: glossary from the reports' tables, rendering as extractor guidance |
| `neo4j_kg.py` | neo4j-graphrag-python (Apache-2.0, used as a library) on the K1 chunks: the ontology profile as its schema, our client as its LLM and embedder, facts read back from Neo4j and scored against the gold facts (E16) |

Endpoints are listed in [`configs/graphrag/endpoints.json`](../configs/graphrag/endpoints.json), and model profiles in [`configs/graphrag/models/`](../configs/graphrag/models/) ([below](#trying-a-model-profiles-and-the-bench-d-62-d-68)). Hosted endpoints read their key from the environment, for example `OPENROUTER_API_KEY`. Local endpoints refuse no data class; hosted ones accept public data only.

## The coordinator (D-64)

Measured on one question set per lane ([E33](../docs/experiments/E33-coordinator.md)): 101 of 119 against 87 of 119 with the lane chosen by hand, at the same number of calls, on questions the team wrote. `python -m graphrag.bench run <profile> --suite full` runs every set with its baselines ([the bench](#trying-a-model-profiles-and-the-bench-d-62-d-68)); the run that counts is an expert's set through both paths ([guide](../docs/EXPERT_PILOT.md)).

```powershell
# One question set per lane in one pool, no lane given (E33). --k1: daily reports and events from the K1 package
python -m graphrag.coordinator answer --questions prototype ak3_daily ak3_events ak3_events_heldout --k1 --no-embeddings --name E33_cpu_coordinator_pool
# Graph answers only: facts and computed results, no fallback to passages (D-59)
python -m graphrag.coordinator answer --questions ak3_events_heldout --mode exact --name my_exact
# K4 version 0.2 records
python -m graphrag.k4 E33_cpu_coordinator_pool
# The fact graph as nodes and relationships for Neo4j
python -m graphrag.factgraph --facts E20_graph_three_qwen3-4b E27_tables_three --name my_fact_graph
```

- A question costs one framing call, plus one answer call unless code computed the result.
- Which model serves which role (`frame`, `answer`, `extract`, `embed`) is in [`configs/graphrag/roles.json`](../configs/graphrag/roles.json); `GRAPHRAG_PROFILE=<profile>` puts one profile on the roles it lists.
- `--no-embeddings` answers questions naming several wells with per-well BM25, when the embedding server is not running.
- Tests: `tests/test_graphrag_lanes.py`, with stand-in models.

## The reasoning lane (specification §8.6, D-61)

**Measured once, and still a probe** ([E34](../docs/experiments/E34-reasoning-probe.md)): with Qwen3-8B the lane finds the cause the reports state and quotes it, and it also lists nearby events as causes. The checks below that say "in code" came from that run.

```powershell
# The probe: a question file of reasoning questions with the gold below (E34)
python -m graphrag.coordinator answer --questions graphrag/gold/<probe file>.json --name E34_reasoning_probe
# Score a recorded run again against the same file
python -m graphrag.reasoning score E34_reasoning_probe graphrag/gold/<probe file>.json
```

The framing call gives the kind `cause` and a `problem`: date, depth, non-productive code and up to three keywords. Code reads a date in the question and it wins over the model's. A `cause` question goes to the `reasoning` lane, in both modes.

| Step | What happens | Model calls |
|---|---|---:|
| 1. Find the problem | AK-3's 28 non-productive events form 6 incidents: runs with one non-productive code and no gap of more than a day. Date, depth (within 50 ft or 5%) and code select among them; keywords narrow them. With no incident, events the keywords name form the problems (a productive day with "partial losses"). Several problems: the answer lists them and asks which (status `ask_which`). None: the coordinator's fallback to passages, daily reports first | 0 |
| 2. Gather | The problem's own events (marked `*`), then the events of the day before and after, nearest first, in 6,000 characters; 3 passages of the problem's days from the daily reports, other than the events' own tables and repeats; 3 end-of-well passages that mention it. Each piece gets an ID: `E1`... for events, `P1`... for passages | 0 |
| 3. Answer in two parts | One call under a JSON schema: `stated` (causes a report gives) and `possible` (factors visible in the evidence), each item with citations to IDs and a quote. Code keeps an item only if a citation passes `citations.resolve` (ID shown and quote in it, or the quote in other shown evidence) and counts the items it removed. Exact mode hides `possible` and counts the hidden items | 1 |
| 4. What is missing | The fixed list of what one well's reports do not hold (offset wells, formation pressures, drilling parameters over time, lessons-learned reports), plus up to 5 items the model adds | 0 |

**What code checks, because the real model got it wrong (E34).**

| The model's output | The check |
|---|---|
| The problem's date, depth and keywords | Kept only where the question says them; a date read from the question always wins |
| The problem's non-productive code | A code the reports do not use as one (an activity code such as `STUCK`) is read as a keyword. When a day is asked about and no incident of that day carries the code, the code is dropped |
| Keywords | Every keyword must be named somewhere in an incident. For an activity that is not non-productive time, one keyword is enough on a named day, all of them otherwise |
| A stated cause | Its quote must be in the evidence (four letters or digits at least) and sit in a clause that gives a reason: "due to", "because", "waiting on", "unable", "delay", "failed". One stated cause per clause. With a day asked about, nothing first written on a later day. Whatever fails is shown under `possible`, and counted in `moved_to_possible` |

**Budget.** At most about 13,200 characters of evidence (3,300 tokens). Measured in E34: a question the lane answers costs two calls, about 4,800 prompt tokens with the framing call, and about 660 completion tokens: three times the prompt of an end-of-well lookup, inside the 8k slot. On AK-3's six incidents the answer prompt is 1,400 to 2,900 tokens.

**Question file.** `--questions` takes set names or paths of question files. A file's set name is its file name without `.json`; its expected lane is `expected_lane`, by default `reasoning`, and a question may name its own. A question may give its gold as a plain `answer` ("1955 ft", "not stated"), which is how a person's answers come in ([guide](../docs/EXPERT_PILOT.md)). A reasoning question carries its own gold:

```json
{"status": "SIMULATED: ...", "version": "0.1",
 "questions": [
   {"id": "r01", "kind": "cause", "question": "What caused the stuck pipe on AK-3 on 20 August 2016?", "gold": [],
    "outcome": "answer", "gold_problem": {"date": "2016-08-20", "npt_code": "KICK"},
    "stated_causes": [{"cause": "plugged inner barrel", "terms": ["plugged inner barrel", "inner barrel"],
                       "chunks": ["<chunk IDs where a report states it>"]}]}],
 "facts": []}
```

| Field | Meaning |
|---|---|
| `outcome` | `answer` (one problem is meant), `ask_which` (several are, and asking is right) or `fallback` (no problem in the event graph is meant). Default `answer` |
| `gold_problem` | The problem meant: a `date` inside it and, if given, its `npt_code` |
| `stated_causes` | Every cause a report states for it: `terms` that name it (any one, case-insensitive) and the `chunks` that state it; empty `chunks` accepts any kept citation. An empty list means no report states a cause |

A question with `stated_causes` is scored in its row (`reasoning_score`) and in the run's `reasoning` summary, by the two measures of §8.6:

- **stated cause found and cited:** every gold cause is in `stated`, naming one of its terms and cited to one of its chunks (an event citation counts all the chunks the event was read from); with no gold cause, `stated` must be empty;
- **unsupported claims:** `stated` items that name no gold cause, that is, something said as fact that no report gives. `possible` items are labelled as possibilities and not counted; items code removed are counted apart (`removed_by_check`).

A row is correct when the problem was found (or asked about, or not found, as `outcome` says), every stated cause was found and cited, and there is no unsupported claim. K4 records of these rows are version 0.3, with a `reasoning` object. Tests: `tests/test_graphrag_reasoning.py`, on the recorded AK-3 events with stand-in models.

## The UI (D-60)

```powershell
python -m graphrag.ui        # then open http://127.0.0.1:8765
```

- **Recorded runs:** pick a question set and a run (E19 to E28); each question shows its path through the pipeline, the answer and whether it is correct, the cited passage with its page, and, for the event graph, the query plan and the events the total was computed from. "Compare with" puts a second run of the same questions beside it, for example the event graph against plain RAG. Needs no model, so it works on a laptop; passage text shows only where that corpus is on the machine.
- **Ask a question:** answers a new question through the coordinator: the framing call and code choose the lane, or you force the end-of-well lanes or the event graph by hand. Needs llama.cpp on port 8080; hosted endpoints are off in the UI.
- Standard library only, listening on 127.0.0.1. Tests: `tests/test_graphrag_ui.py`.

## Trying a model: profiles and the bench (D-62, D-68)

Three layers let a model be swapped and tested, and the project has all three:

| Layer | What it is | Here |
|---|---|---|
| Serving | A program that runs a model and gives it an address | llama.cpp for every recorded result. Ollama, LM Studio and vLLM work too: anything that speaks the OpenAI API |
| One way in | Changing the model without changing code | `graphrag/client.py` speaks the OpenAI API to any address; OpenRouter is the hosted way in. A **model profile** names one model on one address |
| Evaluation | Running our own questions through our own pipeline and comparing | The **bench**, `python -m graphrag.bench`. It runs the real coordinator, retrieval and checks, which a general prompt-comparison tool cannot |

No gateway library and no outside evaluation tool is added: the first would duplicate the client, the second cannot score answers the way [`scoring.py`](scoring.py) and the citation checks do (Track B log B-D48).

Point at an open-weight model and measure it with one command. What to run when compute arrives, and in what order, is in [next-runs.md](../docs/tracks/B-graphrag/next-runs.md).

```powershell
python -m graphrag.bench check qwen3-8b.local                    # a few calls: is the model usable here?
python -m graphrag.bench run qwen3-8b.local --suite quick        # the prototype's 31 questions, the setup check
python -m graphrag.bench run qwen3-8b.local --suite full --k1 data/interim/k1/demo-v2
python -m graphrag.bench compare bench_qwen3-8b.local_full bench_qwen3-8b.openrouter_full --stats
python -m graphrag.bench gate
python -m graphrag.bench report
python scripts/experiment_record.py E33 bench_qwen3-8b.local_full --title "..."   # a draft record, prose left blank
```

**A model profile** is one JSON file in [`configs/graphrag/models/`](../configs/graphrag/models/): one model on one endpoint.

| Field | Meaning |
|---|---|
| `endpoint`, or `base_url` and `api_key_env` | An endpoint of `endpoints.json`, or an address of its own with the name of the variable holding its key. An address other than 127.0.0.1 counts as hosted: reach a rented machine through an SSH tunnel |
| `model` | The model ID as that endpoint knows it (on llama.cpp, the server's `--alias`) |
| `file` | The model file a llama.cpp server must run; `check` and `run` refuse a server running another |
| `hosted` | May make an endpoint stricter, never less strict: a hosted endpoint takes public data only |
| `thinking_off`, `request` | How thinking is turned off there, and the fields added to every request to do it (OpenRouter's `reasoning`, a pinned `provider`) |
| `context`, `price_in`, `price_out` | The context the server must have; US$ per million tokens when the endpoint does not report cost |
| `roles` | The roles it may serve, of `frame`, `answer` and `extract`; all three by default |
| `compare_as` | `endpoint:model` of recorded runs made with the same model copy, so `compare` lines it up with them |

Wherever a command takes `--endpoint`, it also takes a profile name, a profile file, or `endpoint:model`; `--model` must then be the profile's model. `GRAPHRAG_PROFILE=<profile>` puts a profile on every role it lists, and a role of the roles file may name one (`{"profile": "qwen3-8b.openrouter"}`, as in [`deploy/models/roles.openrouter.json`](../deploy/models/roles.openrouter.json)). `roles.json` itself is unchanged.

**`check`** sends three calls: the framing schema, an answer schema on a real question, and a prompt of the size the reasoning lane sends at most. It reports in a table whether the endpoint answers, the model ID exists, the server runs the profile's file with enough context, each reply is valid under its schema, thinking is off (no reasoning block, no more completion tokens than the text explains), tokens are reported, and the seconds for one call. A required check that fails gives exit code 1 and one sentence on what to change.

**`run`** runs the existing commands one after another, one request at a time, so each writes its run file in `graphrag/results/` as it always does.

| Suite | Steps |
|---|---|
| `quick` | The baseline on the prototype's 31 questions (about 31 calls) |
| `full` | The hand-routed baseline of each question set with the adopted settings; the coordinator on all seven sets pooled, 221 questions (E33 recorded four of them, 119 questions); with `--k1`, every step on the K1 package and the prototype questions on its AK-3 report (E32); the reasoning probe (E34). `--no-embeddings` replaces fusion and the fact-sheet ranking with BM25 |

Beside the run files, `<name>.bench.json` records the profile, the endpoint, the server's settings (llama.cpp's `/props`: model file, build, context, slots), the date, each step and the totals of calls, tokens, seconds and cost.

- **Resuming.** Run the same command again: finished steps are skipped, and answered questions come from the request cache, at no new cost. A run resumes only with the same profile, server and options.
- **The cache never crosses models.** A profile's calls are cached under its name and the model file and build the server reports, besides the full request; `--fresh` adds the run's name, so nothing earlier is reused.
- **`compare`** gives, per question set, the score, wrong answers, and calls, prompt and completion tokens, seconds and cost per question. For the coordinator it gives the hand-routed score from the same profile and how often it chose the expected lane. Runs of different profiles, or a hosted and a local run, go in separate tables and are never lined up. Recorded run files can be named too; a local profile lines up with those of its `compare_as`.
- Tests: `tests/test_graphrag_bench.py`, against `scripts/stub_model_server.py` on a free port. **The stand-in proves the wiring, never a score**, and `compare` and the draft record say so when it answered.

## Running locally

Models live in ignored `data/interim/models/`. Start the servers with llama.cpp's `llama-server`. On an Nvidia GPU, use the CUDA build from the [llama.cpp releases](https://github.com/ggml-org/llama.cpp/releases) (E15 used b12015, `win-cuda-12.4-x64` plus its `cudart` zip, unpacked into ignored `data/interim/llama.cpp/`) and `-ngl 99`. On a laptop with an integrated GPU, use `--device none -ngl 0` instead: the Vulkan backend runs out of device memory. On a rented Linux GPU, `bash scripts/setup_gpu_box.sh` builds llama.cpp, downloads the models and starts both servers below.

```powershell
llama-server -m data/interim/models/Qwen3-Embedding-0.6B-Q8_0.gguf --embedding --pooling last --port 8081 -c 8192 -b 2048 -ub 2048 -ngl 99 --alias qwen3-embedding-0.6b
# The answer model (E17). Thinking stays off. One slot, 32k: LightRAG needs it, and the baseline scores the same (E19).
llama-server -m data/interim/models/Qwen3-8B-Q4_K_M.gguf --port 8080 -c 32768 -np 1 -ngl 99 --jinja --chat-template-kwargs '{"enable_thinking":false}' --alias qwen3-8b

python -m graphrag.baseline retrieval --pool ak3 --retrievers bm25 dense:qwen3-embedding-0.6b fusion:bm25+dense:qwen3-embedding-0.6b --name my_run
python -m graphrag.baseline answer --pool ak3 --retriever bm25 --k 5 --endpoint local-llama --model qwen3-8b --name my_answers
```

Pools:

- `slice`: the 15 prototype chunks;
- `ak3`: the whole AK-3 end-of-well report, 60 chunks;
- `three`: AK-3 plus two other end-of-well reports as distractors, 372 chunks;
- `ak3_all`: the AK-3 end-of-well report and all its appendices (E28);
- `k1_ak3` and `k1_daily`: the AK-3 end-of-well report and its four daily-report attachments from the K1 version 1 package in ignored `data/interim/k1/` (E30, E32);
- `ak3_daily`: the four AK-3 daily-report attachments, 898 chunks, used with `--questions ak3_daily`. The chunks are ignored by git; to regenerate them, see [next-runs.md](../docs/tracks/B-graphrag/next-runs.md).

Measurement runs send one request at a time: parallel requests make llama.cpp results non-repeatable (B-F19).

### Without a GPU, on Linux

The baseline model also runs on a CPU, which is enough to check the whole pipeline with the real model and to make the short measurements. This was done on 25 November 2026 on a cloud machine with 4 cores and 16 GB of memory (Track B log B-F71).

```bash
mkdir -p data/interim/llama.cpp data/interim/models && cd data/interim/llama.cpp
curl -L -o l.tar.gz https://github.com/ggml-org/llama.cpp/releases/download/b12015/llama-b12015-bin-ubuntu-x64.tar.gz && tar xzf l.tar.gz && cd ../../..
curl -L -o data/interim/models/Qwen3-8B-Q4_K_M.gguf https://huggingface.co/Qwen/Qwen3-8B-GGUF/resolve/main/Qwen3-8B-Q4_K_M.gguf
export LD_LIBRARY_PATH=$PWD/data/interim/llama.cpp/llama-b12015
data/interim/llama.cpp/llama-b12015/llama-server -m data/interim/models/Qwen3-8B-Q4_K_M.gguf --port 8080 -c 8192 -np 1 -ngl 0 -t 4 --cache-ram 0 --jinja --chat-template-kwargs '{"enable_thinking":false}' --alias qwen3-8b &
python -m graphrag.bench check qwen3-8b.cpu
python -m graphrag.bench run qwen3-8b.cpu --suite quick
```

- **Speed:** about 13 prompt tokens and 2.4 answer tokens a second on 4 cores: about two and a quarter minutes for a lookup from five passages, five for a question about a cause. The 31 prototype questions took 70 minutes; the 221 pooled questions, asked twice, would take a day.
- **Memory:** start the server with `--cache-ram 0`. This release of llama.cpp keeps earlier prompts in memory, up to 8 GB by default; on a 16 GB machine the server grew from 7 GB to 12 GB over a run and was killed three times before the cause was found. With the cache off it holds about 7 GB at an 8k context. A measurement loses nothing: the run resumes from the request cache on disk
- **Context:** 8,192 tokens is enough for every prompt the engine sends (the longest, a question about a cause, is about 4,500). The profile `qwen3-8b.cpu` says so.
- **Comparing:** it is the same model file on another build of llama.cpp, so its scores are lined up with its own baseline rerun first (`compare_as` is `cpu:qwen3-8b`).

## neo4j-graphrag-python (E16)

It needs Neo4j with APOC and its own environment, because it requires a newer `pypdf` than the main lock file allows (B-C09):

```powershell
docker compose -f configs/graphrag/docker-compose.yml up -d
py -3.12 -m venv .venv-graphrag
.venv-graphrag\Scripts\python -m pip install -r requirements-graphrag.lock.txt
.venv-graphrag\Scripts\python -m graphrag.neo4j_kg --pool ak3 --model qwen3-8b --prompt library --name my_graph
python -m graphrag.baseline answer --pool ak3 --retriever bm25 --k 5 --endpoint local-llama --model qwen3-8b --facts my_graph --name my_answers_with_facts
```

Each build clears the Neo4j database first. Neo4j Browser is at http://127.0.0.1:7474 (user `neo4j`, password `graphrag-dev`, local only).

Tests: `python -m unittest discover -s tests -p "test_graphrag.py"`. The tests make no model calls; the `neo4j_kg` tests run only in `.venv-graphrag`.

## The baseline

Adopted in B-D23 and B-D26: retrieval routed by well and date, and the event graph for questions over time on daily reports.

```powershell
# End-of-well reports: BM25 by well; questions naming several wells use per-well fusion and evidence first (E26)
python -m graphrag.baseline answer --pool three --retriever wells:bm25 --k 5 --multi-well-retriever perwell:fusion:bm25+dense:qwen3-embedding-0.6b --endpoint local-llama --model qwen3-8b --name my_answers
# Daily reports: also filtered by the report date the question names (E27)
python -m graphrag.baseline answer --pool ak3_daily --questions ak3_daily_heldout --retriever dates:wells:bm25 --k 5 --endpoint local-llama --model qwen3-8b --name my_daily_answers
# Daily reports, questions over time: the event graph, which falls back to retrieval (E28)
python -m graphrag.events answer --questions ak3_events_heldout --endpoint local-llama --model qwen3-8b --name my_event_answers
# K4 answer records for Track C
python -m graphrag.k4 my_answers
```

## The per-well fact graph and its fact sheet (E22, E26, E27; B-D29)

A per-well fact graph from two sources, checked in code before it reaches the answer model. Part of the design and of the end-of-well answer path (B-D29). On new lookup questions it ties the baseline so far; the expert questions are to show where it helps. Use `--strict-facts` with it.

```powershell
# 1. Table facts by K2's mappings (no model call)
python -m graphrag.tables --pool three --name my_tables
# 2. Prose facts by neo4j-graphrag with Qwen3-4B (llama-server on port 8082, endpoint local-llama-2; Neo4j running)
.venv-graphrag\Scripts\python -m graphrag.neo4j_kg --pool three --endpoint local-llama-2 --model qwen3-4b --prompt library --name my_graph
# 3. Answers: both fact sources, validated, the 3 most relevant K2 properties per question
python -m graphrag.baseline answer --pool three --retriever wells:bm25 --k 5 --multi-well-retriever perwell:fusion:bm25+dense:qwen3-embedding-0.6b --fact-sheet my_graph my_tables --validate --strict-facts --sheet-properties 3 --endpoint local-llama --model qwen3-8b --name my_answers
```

The cross-report probe runs with `--questions probe`.

## LightRAG (E19, E21)

```powershell
py -3.12 -m venv .venv-lightrag
.venv-lightrag\Scripts\python -m pip install -r requirements-lightrag.lock.txt
python -m graphrag.ontology guidance --out data/interim/k2_eowr_v1_guidance.txt
.venv-lightrag\Scripts\python -m graphrag.lightrag_run index --pool three --model qwen3-8b --guidance data/interim/k2_eowr_v1_guidance.txt --name my_index
.venv-lightrag\Scripts\python -m graphrag.lightrag_run answer --index my_index --mode mix --budget small --name my_lightrag_answers
```

LightRAG's prompts need a 32k slot: run the Qwen3-8B server with `-c 32768 -np 1`.
