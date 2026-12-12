"""Audit local CPU OCR on fixed hybrid pages, a reviewed table and NEW DEV scans."""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict
import importlib.util
import itertools
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from graph_builder.corpus.analysis import analyze_pdf
from graph_builder.corpus.ocr_engines import engine_fingerprint
from graph_builder.corpus.store import file_sha256
from graph_builder.corpus.text_layer import source_page
from scripts import benchmark_scan_ocr as scan
from scripts.run_track_a_ablation import read_json, write_json
from scripts.run_track_a_component_ablation import OUT, configure_export_threads

FOLDER = OUT / "ocr"
MODELS = ROOT / "data/interim/ocr_models"
DEMO = OUT / "components/full/release"
SCAN = ROOT / "data/interim/dataset-candidates/osti_rrge-3_completion.pdf"
ENGINES = ("rapidocr", "easyocr", "tesseract", "vietocr")
NUMBER = re.compile(r"(?<![\w.])-?\d+(?:,\d{3})*(?:\.\d+)?(?![\w.])")
KEYWORDS = ("well", "depth", "drilling", "casing", "pressure", "temperature", "cement", "survey", "formation", "mud")


def safe_source(path: Path) -> Path:
    path = path.resolve()
    if not (path.is_relative_to((ROOT / "data/raw").resolve()) or path == SCAN.resolve()):
        raise ValueError(f"OCR source is outside the authorized inputs: {path}")
    return path


def tesseract() -> str | None:
    return shutil.which("tesseract") or next((str(p) for p in (
        Path("C:/Program Files/Tesseract-OCR/tesseract.exe"),
        Path("C:/Program Files (x86)/Tesseract-OCR/tesseract.exe")) if p.is_file()), None)


def inventory() -> dict:
    from scripts.compare_k1_releases import rows

    config = read_json(ROOT / "data/interim/k1-demo-corpus/config.json")
    files = {row["file_id"]: row for row in rows(DEMO, "files")}
    pages = [{"source": files[row["file_id"]]["original_name"], "page": row["page"], "mode": row["mode"]}
             for row in rows(DEMO, "pages")]
    counts = Counter(row["mode"] for row in pages)
    engines = {}
    for name in ENGINES:
        if name == "tesseract":
            exe = tesseract()
            if exe:
                check = subprocess.run([exe, "--list-langs"], capture_output=True, text=True, check=True)
                engines[name] = {"available": "eng" in check.stdout.split(), "executable": exe,
                                 "languages": check.stdout, "version": subprocess.run(
                                     [exe, "--version"], capture_output=True, text=True, check=True).stdout.splitlines()[0]}
            else:
                engines[name] = {"available": False, "reason": "executable absent"}
            continue
        try:
            fingerprint = engine_fingerprint(MODELS, dict(config["ocr"], engine=name))
        except (ValueError, ImportError) as error:
            engines[name] = {"available": False, "reason": str(error)}
        else:
            engines[name] = {"available": importlib.util.find_spec(name) is not None, **fingerprint}
    scan_pages = [asdict(page) for page in analyze_pdf(safe_source(SCAN), config["analysis"])]
    ledger = read_json(ROOT / "data/interim/qa/demo-v3/qa-ledger.json")
    ocr_signals = [{"source": files[document["file_id"]]["original_name"], "page": page["page"],
                    "signals": [signal for signal in page.get("signals", []) if signal["code"] == "OCR_PAGE_NO_REFERENCE"]}
                   for document in ledger["documents"] for page in document["pages"]
                   if any(signal["code"] == "OCR_PAGE_NO_REFERENCE" for signal in page.get("signals", []))]
    caveats = [json.loads(line) for line in (ROOT / "data/interim/qa/demo-v3/provenance_caveats.jsonl")
               .read_text(encoding="utf-8").splitlines() if line.strip()]
    caveated = {row["record_id"] for row in caveats if any(c["tag"] == "ocr_unverified" for c in row["caveats"])}
    chunks = rows(DEMO, "chunks")
    provenance = {"ocr_unverified_records": dict(Counter(row["record_type"] for row in caveats if row["record_id"] in caveated)),
                  "ocr_true_chunks": sum(chunk.get("ocr") is True for chunk in chunks),
                  "ocr_true_without_caveat": [chunk["chunk_id"] for chunk in chunks
                                              if chunk.get("ocr") is True and chunk["chunk_id"] not in caveated]}
    return {"demo_modes": dict(counts), "demo_pages": pages, "engines": engines,
            "ocr_page_no_reference": ocr_signals,
            "provenance": provenance,
            "scan_source": SCAN.relative_to(ROOT).as_posix(), "scan_sha256": file_sha256(SCAN), "scan_pages": scan_pages}


def numeric(text: str) -> Counter:
    return Counter(match.group().replace(",", "") for match in NUMBER.finditer(text))


def agreement(first: Counter, second: Counter) -> dict:
    common = sum((first & second).values())
    return {"shared": common, "first": sum(first.values()), "second": sum(second.values()),
            "jaccard": common / sum((first | second).values()) if first or second else None}


def prepare(data: dict) -> dict:
    import pypdfium2

    chosen = []
    for source in sorted({p["source"] for p in data["demo_pages"] if p["mode"] == "hybrid"}):
        numbers = [p["page"] for p in data["demo_pages"] if p["source"] == source and p["mode"] == "hybrid"]
        for index in (len(numbers) // 3, 2 * len(numbers) // 3):
            chosen.append((ROOT / "data/raw" / source, numbers[index], "hybrid", 2.5))
    scan_pages = [p["page"] for p in data["scan_pages"] if p["mode"] == "ocr"]
    for index in (0, len(scan_pages) // 2, len(scan_pages) - 1):
        for scale in (2.5, 3.0):
            chosen.append((SCAN, scan_pages[index], "new_dev_scan", scale))
    # Source-only inspection identifies the first content page after the daily and bit appendices.
    # These raster pages have searchable text layers, so analysis routes them to hybrid mode.
    for number in (26, 46):
        for scale in (2.5, 3.0):
            chosen.append((SCAN, number, "new_dev_scan", scale))
    gold = read_json(ROOT / "configs/benchmarks/track_a_gold_v1.json")
    case = next(c for c in gold["cases"] if c["case_id"] == "dg-forge-directional-survey")
    control = gold["sources"][case["source_key"]]
    chosen.append((ROOT / "data/raw" / control["original_name"], case["page_numbers"][0], "human_verified_control", 2.5))
    samples = []
    for pdf, number, group, scale in chosen:
        safe_source(pdf)
        name = f"{pdf.stem}-p{number}-s{scale}"
        folder = FOLDER / "pages" / name
        folder.mkdir(parents=True, exist_ok=True)
        layer = source_page(pdf, number, upright=True)
        turn = layer["upright_turn"]
        with pypdfium2.PdfDocument(pdf) as document:
            page = document[number - 1]
            image = page.render(scale=scale, rotation=turn).to_pil().convert("RGB")
            image.save(folder / "image.png")
        reference = " ".join(word["text"] for word in layer["words"])
        item = {"id": name, "source": pdf.relative_to(ROOT).as_posix(), "source_sha256": file_sha256(pdf),
                "page": number, "group": group, "scale": scale, "dpi": 72 * scale, "upright_turn": turn,
                "image": (folder / "image.png").relative_to(ROOT).as_posix(), "image_sha256": file_sha256(folder / "image.png"),
                "image_size": list(image.size), "reference_text": reference,
                "reference_numeric": dict(numeric(reference)),
                "reference_keywords": {word: len(re.findall(rf"\b{word}\b", reference.casefold())) for word in KEYWORDS}}
        if group == "human_verified_control":
            item["gold"] = {"case_id": case["case_id"], "verification_status": case["verification_status"],
                            "bbox": case["bbox"], "header_rows": case["ground_truth"]["header_rows"],
                            "numeric": dict(numeric(" ".join(value for row in case["ground_truth"]["grid"]
                                                             [case["ground_truth"]["header_rows"]:] for value in row)))}
        write_json(folder / "input.json", item)
        samples.append(item)
    manifest = {"selection": "Two hybrid pages at integer one-third and two-thirds indices per demo PDF, "
                 "first/middle/last NEW DEV OCR page, the first content pages after the NEW DEV daily and bit "
                 "appendix separators (26 and 46), plus the reviewed FORGE survey control. "
                 "Source-image inspection showed the initial scan sample included a separator and a blank page. "
                 "The two content scans were added to retain those controls while measuring drilling text and cells. "
                 "All engines share 180 dpi inputs, with 216 dpi repetitions on the five NEW DEV scans.",
                "samples": samples, "keywords": KEYWORDS,
                "reference_scope": "Hybrid text-layer consistency covers only visible source-layer words. "
                "Scan comparisons measure agreement and scale stability. The reviewed table uses its frozen numeric reference."}
    path = FOLDER / "sample.json"
    if path.is_file() and read_json(path) != json.loads(json.dumps(manifest)):
        previous = read_json(path)
        indexed = {sample["id"]: sample for sample in samples}
        if any(indexed.get(sample["id"]) != sample for sample in previous["samples"]):
            raise ValueError("The recorded OCR sample or PDF bytes differ")
        write_json(FOLDER / "initial_sample.json", previous)
    write_json(path, manifest)
    return manifest


def load_engine(name: str):
    import torch
    from PIL import Image

    torch.set_num_threads(2)
    if name == "rapidocr":
        from rapidocr import RapidOCR

        rapid = MODELS / "RapidOcr"
        engine = RapidOCR(params={"Global.log_level": "error", "Global.text_score": 0.5,
                                 "Det.model_path": str(rapid / "PP-OCRv6_det_small.onnx"),
                                 "Rec.model_path": str(rapid / "PP-OCRv6_rec_small.onnx"),
                                 "Cls.model_path": str(rapid / "ch_ppocr_mobile_v2.0_cls_mobile.onnx"),
                                 "EngineConfig.onnxruntime.intra_op_num_threads": 2})
        return lambda path: scan.rapid_page(engine, path, 1)
    if name == "easyocr":
        import easyocr

        engine = easyocr.Reader(["en"], gpu=False, model_storage_directory=str(MODELS), download_enabled=False, verbose=False)

        def run(path):
            found = engine.readtext(str(path), detail=1, paragraph=False, workers=0, batch_size=1)
            words = [scan.Word(text, (float(min(p[0] for p in box)), float(min(p[1] for p in box)),
                                     float(max(p[0] for p in box)), float(max(p[1] for p in box))), float(score))
                     for box, text, score in found if score >= 0.5]
            return [word.text for word in words], words

        return run
    if name == "tesseract":
        executable = tesseract()
        os.environ["PATH"] = str(Path(executable).parent) + os.pathsep + os.environ.get("PATH", "")
        return scan.tesseract_page
    from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
    from graph_builder.corpus.ocr_engines import ocr_options
    from graph_builder.corpus.vietocr_engine import VietOcrModel

    options = ocr_options(MODELS, {"engine": name, "model_size": "small", "languages": ["en"], "scale": 2.5}, True)
    engine = VietOcrModel(True, None, options, AcceleratorOptions(device=AcceleratorDevice.CPU, num_threads=2))

    def run(path):
        with Image.open(path) as source:
            image = source.convert("RGB")
        boxes = engine.detect(image)
        crops = []
        for left, top, right, bottom in boxes:
            pad = (bottom - top) * 0.15
            crops.append(image.crop((max(0, left - pad), max(0, top - pad),
                                     min(image.width, right + pad), min(image.height, bottom + pad))))
        words = [scan.Word(text, box, score) for box, (text, score) in zip(boxes, engine.recognize(crops)) if score >= 0.5]
        return [word.text for word in words], words

    return run


class Memory:
    """Sample RSS for the OCR worker and its live children during one call."""
    def __enter__(self):
        import psutil

        self.process = psutil.Process()
        self.peak = self.process.memory_info().rss
        self.stop = threading.Event()

        def observe():
            while not self.stop.is_set():
                total = 0
                for proc in [self.process, *self.process.children(recursive=True)]:
                    try:
                        total += proc.memory_info().rss
                    except psutil.Error:
                        continue
                self.peak = max(self.peak, total)
                self.stop.wait(0.02)

        self.thread = threading.Thread(target=observe, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.stop.set()
        self.thread.join()


def worker(name: str) -> None:
    import psutil

    configure_export_threads()
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["OMP_THREAD_LIMIT"] = "2"
    path = FOLDER / "engines" / name
    path.mkdir(parents=True, exist_ok=True)
    binding = read_json(FOLDER / "inventory.json")["engines"][name]
    receipt = path / "binding.json"
    if receipt.is_file() and read_json(receipt) != binding:
        raise ValueError(f"Saved observations use different OCR settings or model bytes for {name}")
    write_json(receipt, binding)
    samples = read_json(FOLDER / "sample.json")["samples"]
    pending = []
    for item in samples:
        receipt = path / f"{item['id']}.json"
        if receipt.is_file():
            if read_json(receipt)["image_sha256"] != item["image_sha256"]:
                raise ValueError(f"Saved image differs for {item['id']}")
        else:
            pending.append(item)
    if not pending:
        print(f"{name}: all observations are already recorded", flush=True)
        return
    started = perf_counter()
    with Memory() as memory:
        run = load_engine(name)
    loaded = {"seconds": perf_counter() - started, "peak_rss_bytes": memory.peak}
    write_json(path / ("supplemental_load.json" if (path / "load.json").is_file() else "load.json"), loaded)
    for item in pending:
        image = ROOT / item["image"]
        if file_sha256(image) != item["image_sha256"]:
            raise ValueError(f"Image bytes differ for {item['id']}")
        started = perf_counter()
        with Memory() as memory:
            lines, words = run(image)
        wall = perf_counter() - started
        text = "\n".join(lines)
        data = {"engine": name, "sample_id": item["id"], "image_sha256": item["image_sha256"],
                "seconds": wall, "peak_rss_bytes": memory.peak, "worker_peak_working_set_bytes":
                getattr(psutil.Process().memory_info(), "peak_wset", None), "text": text,
                "words": [asdict(word) for word in words], "numeric": dict(numeric(text)),
                "keywords": {word: len(re.findall(rf"\b{word}\b", text.casefold())) for word in KEYWORDS}}
        if "gold" in item:
            box = [value * item["scale"] for value in item["gold"]["bbox"]]
            inside = [word.text for word in words if box[0] <= (word.box[0] + word.box[2]) / 2 <= box[2]
                      and box[1] <= (word.box[1] + word.box[3]) / 2 <= box[3]]
            data["gold_numeric"] = agreement(Counter(item["gold"]["numeric"]), numeric(" ".join(inside)))
        write_json(path / f"{item['id']}.json", data)
        print(name, item["id"], f"{wall:.2f} s", flush=True)


def summarize(manifest: dict, availability: dict, outcomes: dict) -> dict:
    summaries, pairwise, stability, differences = {}, [], [], []
    for name, status in outcomes.items():
        folder = FOLDER / "engines" / name
        runs = [read_json(folder / f"{item['id']}.json") for item in manifest["samples"]] if status["exit_code"] == 0 else []
        by_group = {}
        for group in ("hybrid", "new_dev_scan", "human_verified_control"):
            items = [(item, row) for item, row in zip(manifest["samples"], runs) if item["group"] == group and item["scale"] == 2.5]
            score = Counter()
            for item, row in items:
                score.update({"numeric_matched": agreement(Counter(item["reference_numeric"]), Counter(row["numeric"]))["shared"],
                              "numeric_reference": sum(item["reference_numeric"].values()),
                              "keyword_matched": sum((Counter(item["reference_keywords"]) & Counter(row["keywords"])).values()),
                              "keyword_reference": sum(item["reference_keywords"].values())})
            by_group[group] = {"pages": len(items), "seconds_per_page": sum(row["seconds"] for _, row in items) / len(items) if items else None,
                               "peak_rss_bytes": max((row["peak_rss_bytes"] for _, row in items), default=None), **score}
        if runs:
            control = next(row for row in runs if "gold_numeric" in row)
            by_group["human_verified_control"]["gold_numeric"] = control["gold_numeric"]
            scan_items = [item for item in manifest["samples"] if item["group"] == "new_dev_scan" and item["scale"] == 2.5]
            indexed = {row["sample_id"]: row for row in runs}
            for item in scan_items:
                other = next(s for s in manifest["samples"] if s["source"] == item["source"] and s["page"] == item["page"] and s["scale"] == 3.0)
                stability.append({"engine": name, "page": item["page"], **agreement(Counter(indexed[item["id"]]["numeric"]), Counter(indexed[other["id"]]["numeric"]))})
            for item, run in zip(manifest["samples"], runs):
                expected, predicted = Counter(item["reference_numeric"]), Counter(run["numeric"])
                differences.append({"engine": name, "sample_id": item["id"], "group": item["group"],
                                    "native_numeric_missing": dict(expected - predicted),
                                    "numeric_beyond_native_layer": dict(predicted - expected),
                                    "missing_keywords": dict(Counter(item["reference_keywords"]) - Counter(run["keywords"]))})
        summaries[name] = {"status": status, "groups": by_group, "load": read_json(folder / "load.json") if runs else None}
    for item in manifest["samples"]:
        if item["group"] != "new_dev_scan" or item["scale"] != 2.5:
            continue
        for first, second in itertools.combinations([name for name, status in outcomes.items() if status["exit_code"] == 0], 2):
            a, b = [read_json(FOLDER / "engines" / name / f"{item['id']}.json") for name in (first, second)]
            pairwise.append({"page": item["page"], "engines": [first, second], **agreement(Counter(a["numeric"]), Counter(b["numeric"]))})
    return {"inventory": availability, "selection": manifest["selection"], "sample_count": len(manifest["samples"]),
            "engines": summaries, "scan_inter_engine_numeric": pairwise, "scan_scale_stability": stability,
            "native_reference_differences": differences,
            "execution": {"device": "cpu", "threads": 2, "rss_sampling_interval_seconds": 0.02,
                          "tesseract_page_segmentation_mode": 11, "neural_recognizer_confidence_cutoff": 0.5},
            "numeric_token_pattern": NUMBER.pattern, "keyword_lexicon": KEYWORDS,
            "numeric_normalization": "Thousands separators removed. Signs and decimal precision retained.",
            "reference_scope": manifest["reference_scope"], "llm_calls": 0, "cost": 0}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", choices=ENGINES, help=argparse.SUPPRESS)
    parser.add_argument("--report-only", action="store_true")
    args = parser.parse_args()
    if args.worker:
        worker(args.worker)
        return 0
    FOLDER.mkdir(parents=True, exist_ok=True)
    if args.report_only:
        availability = inventory()
        if read_json(FOLDER / "inventory.json")["engines"] != availability["engines"]:
            raise ValueError("Installed OCR engines or model bytes differ from the recorded inventory")
        write_json(FOLDER / "inventory.json", availability)
        manifest = read_json(FOLDER / "sample.json")
        outcomes = read_json(FOLDER / "outcomes.json")
    else:
        availability = inventory()
        inventory_path = FOLDER / "inventory.json"
        if inventory_path.is_file() and read_json(inventory_path)["engines"] != availability["engines"]:
            raise ValueError("Installed OCR engines or model bytes differ from the recorded inventory")
        write_json(FOLDER / "inventory.json", availability)
        manifest = prepare(availability)
        outcomes = {}
        for name, info in availability["engines"].items():
            if not info["available"]:
                continue
            print(f"Running {name} on {len(manifest['samples'])} fixed images", flush=True)
            logfile = FOLDER / f"{name}.log"
            if logfile.is_file():
                attempt = 1
                while (FOLDER / f"{name}.attempt{attempt}.log").exists():
                    attempt += 1
                shutil.copyfile(logfile, FOLDER / f"{name}.attempt{attempt}.log")
            with logfile.open("w", encoding="utf-8") as stream:
                result = subprocess.run([sys.executable, __file__, "--worker", name], cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT)
            outcomes[name] = {"exit_code": result.returncode, "log": f"{name}.log"}
            write_json(FOLDER / "outcomes.json", outcomes)
    summary = summarize(manifest, availability, outcomes)
    write_json(FOLDER / "summary.json", summary)
    lines = ["# Real-page CPU OCR audit", "", manifest["selection"], "", manifest["reference_scope"], "",
             "| Engine | Group | Pages | s/page | Peak RSS MiB | Native numeric consistency | Native keywords | Reviewed grid numerics |",
             "|---|---|---:|---:|---:|---:|---:|---:|"]
    for name, engine in summary["engines"].items():
        for group, metrics in engine["groups"].items():
            if not metrics["pages"]:
                continue
            ref = "—" if group == "new_dev_scan" else f"{metrics['numeric_matched']}/{metrics['numeric_reference']}"
            keywords = "—" if group == "new_dev_scan" else f"{metrics['keyword_matched']}/{metrics['keyword_reference']}"
            gold = metrics.get("gold_numeric")
            score = f"{gold['shared']}/{gold['first']}" if gold else "—"
            lines.append(f"| {name} | {group} | {metrics['pages']} | {metrics['seconds_per_page']:.2f} | "
                         f"{metrics['peak_rss_bytes']/2**20:.1f} | {ref} | {keywords} | {score} |")
    lines += ["", "[Page predictions, model inventory, numeric agreement and scale stability](summary.json)"]
    (FOLDER / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return int(not any(status["exit_code"] == 0 for status in outcomes.values()))


if __name__ == "__main__":
    raise SystemExit(main())
