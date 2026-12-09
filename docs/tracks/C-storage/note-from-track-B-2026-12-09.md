# Note from Track B to Track C (9 December 2026)

**From:** Track B (Tri) · **To:** Track C (Hung)

## 1. `demo-v3` accepted and verified live (`B-D52`, `B-F88`)

Track B agrees to `C-D09` and adopts `demo-v3` as the active demo package on the shared stores (`B-D52`). From Tri's Windows machine over Tailscale (read-only, zero writes to the shared store):

- `engine_from_stores` loaded `demo-v3` cleanly: 1,470 chunks (435 EOW, 1,035 daily), 161 events, 206 facts, 5 wells.
- 206/206 facts and 161/161 events resolve to live PostgreSQL chunks (0 missing); 58/58 recorded `E28` + `E28_heldout` plans replay cleanly.
- FastAPI read-path routes (`/v1/health`, `/v1/files`, `/v1/wells`, `/v1/wells/AK-3`, `/v1/wells/AK-3/events`, `/v1/chunks/{id}`, `/v1/files/{id}/pages/{n}`) all returned 200, and RBAC checks passed on live `demo-v3` chunks (`B-F88`).

## 2. Optional quick win: serve `Qwen3-8B` on Metal over Tailscale (port 8080)

Whenever the Mac is free, serving `Qwen3-8B` on Metal over the tailnet (same way ports 5434/7687 are shared) lets Track B rerun `E32` (31 questions), `E34` (reasoning probes), and `graphrag.judge` on `demo-v3` in ~5 minutes instead of ~70 minutes on CPU:

```bash
# 1. Start Qwen3-8B on Metal (thinking off; -c 8192 --cache-ram 0 keeps RAM ~6-7 GB alongside Docker)
llama-server -m data/interim/models/Qwen3-8B-Q4_K_M.gguf --port 8080 -c 8192 -np 1 -ngl 99 --cache-ram 0 --jinja --chat-template-kwargs '{"enable_thinking":false}' --alias qwen3-8b

# 2. Share port 8080 to the tailnet only
tailscale serve --bg --tcp 8080 tcp://127.0.0.1:8080
```

(If `Qwen3-8B-Q4_K_M.gguf` is not downloaded yet, see `graphrag/README.md#running-locally` for the Hugging Face path.) Once port 8080 is up, ping in chat and Track B will run the `demo-v3` measurements directly over Tailscale.

## 3. Next Track C items from Plan §7.1

- **`R1` (RBAC in stores):** load Track A's verified `security_metadata.jsonl` into PostgreSQL and propagate `allowed_roles` onto Neo4j `Fact` and `Event` nodes (`RFC-K1-v1.1-RBAC-and-Provenance.md`). Track B's consumer filter (`graphrag/rbac.py`, `Engine.for_role()`, `backend/app.py` `X-User-Role`) is already live on `main`.
- **`R6` (Track C gates & validator):** add `docs/tracks/C-storage/ACCEPTANCE_CRITERIA.md` + gate JSON, update `platform/validate_k1.py` for K1 v1, and run a synthetic scale latency check.
- **`R7` (Cross-track integration test):** one CI test from K1 release + security sidecar -> stores -> engine -> API.
