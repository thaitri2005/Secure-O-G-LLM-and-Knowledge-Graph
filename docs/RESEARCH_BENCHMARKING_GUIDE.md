# Research Benchmarking Guide (Plug-and-Play Variants)

This guide explains how to plug in a **fine-tuned LLM** (e.g., LoRA/GGUF) or a **modified graph/retriever configuration** and run reproducible A/B comparisons with statistical significance (`D-73`).

## 1. Plug in a fine-tuned model

1. Create a model profile JSON in `configs/graphrag/models/<my-model>.json` (copy `qwen3-8b.local.json` and update `model`, `file`, and `base_url`).
2. Verify the endpoint and JSON-schema compliance:
   ```powershell
   python -m graphrag.bench check <my-model>
   ```
3. Run the benchmark suite:
   ```powershell
   python -m graphrag.bench run <my-model> --suite quick --name my_ft_quick
   ```

## 2. Plug in a pipeline variant

Create or copy a variant JSON in `configs/graphrag/variants/<my-variant>.json` specifying `profile`, `suite`, `k1`, and `no_embeddings`:
```powershell
python -m graphrag.bench run qwen3-8b.local --variant coordinator_default --name exp_v1
```

## 3. Compare with statistical rigor

Run paired McNemar's test and 95% bootstrap confidence intervals against the baseline:
```powershell
python -m graphrag.bench compare bench_qwen3-8b.local_quick my_ft_quick --stats
```

## 4. Check acceptance gates & generate ablation report

```powershell
python -m graphrag.bench gate
python -m graphrag.bench report
```
