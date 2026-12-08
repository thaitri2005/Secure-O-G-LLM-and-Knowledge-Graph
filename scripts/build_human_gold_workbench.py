"""Generate a self-contained offline HTML workbench for human verification of Track A gold cases.

    python scripts/build_human_gold_workbench.py [--gold configs/benchmarks/track_a_gold_v1.json] \
        [--raw data/raw] [--out data/interim/gold-review] [--dpi 150]

The workbench renders ONLY the original source PDF pages (turned upright when sideways) alongside the pre-populated
silver reference ground truth — never K1 pipeline outputs — so human verification stays blind to pipeline errors while
eliminating manual from-scratch transcription.
"""
from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
import sys
from typing import Any

REPO = Path(__file__).resolve().parents[1]


def render_case_pages(gold: dict, cases: list[dict], raw_dir: Path, pages_dir: Path, dpi: int) -> dict[str, dict]:
    """Render each needed (source_key, page) upright to PNG once and return page metadata."""
    import pypdfium2 as pdfium
    from graph_builder.corpus.orientation import rotate_bbox
    from graph_builder.corpus.text_layer import source_document_cache, source_page

    pages_dir.mkdir(parents=True, exist_ok=True)
    needed: dict[str, set[int]] = {}
    for case in cases:
        needed.setdefault(case["source_key"], set()).update(int(p) for p in case["page_numbers"])

    rendered: dict[str, dict] = {}
    scale = dpi / 72.0
    for source_key, page_nums in sorted(needed.items()):
        src = gold["sources"][source_key]
        pdf_path = raw_dir / src["original_name"]
        if not pdf_path.is_file():
            continue
        with source_document_cache(pdf_path), pdfium.PdfDocument(str(pdf_path)) as doc:
            for pno in sorted(page_nums):
                layer = source_page(pdf_path, pno, upright=True)
                turn = int(layer.get("upright_turn") or 0)
                page = doc[pno - 1]
                try:
                    phys_w, phys_h = page.get_size()
                    pil_img = page.render(scale=scale).to_pil()
                finally:
                    page.close()
                if turn in (90, 180, 270):
                    pil_img = pil_img.rotate(-turn, expand=True)
                rel_img = f"pages/{source_key}_p{pno}.png"
                out_img = pages_dir.parent / rel_img
                if not out_img.is_file():
                    pil_img.save(out_img, format="PNG", optimize=True)
                rendered[f"{source_key}:{pno}"] = {
                    "image": rel_img,
                    "phys_width": round(float(phys_w), 2),
                    "phys_height": round(float(phys_h), 2),
                    "view_width": round(float(layer["width"]), 2),
                    "view_height": round(float(layer["height"]), 2),
                    "upright_turn": turn,
                    "pdf_rotation": int(layer.get("rotation") or 0),
                }

    # Precompute upright highlight bbox per case on its first page when bbox is available
    for case in cases:
        p0 = int(case["page_numbers"][0])
        meta = rendered.get(f"{case['source_key']}:{p0}")
        clip = ((case.get("source") or {}).get("extraction") or {}).get("clip_upright")
        if clip and meta:
            case["_upright_bbox"] = [round(float(v), 2) for v in clip]
        elif case.get("bbox") and meta:
            turn = meta["upright_turn"]
            bb = [float(v) for v in case["bbox"]]
            if turn:
                bb = rotate_bbox(bb, meta["phys_width"], meta["phys_height"], turn)
            case["_upright_bbox"] = [round(float(v), 2) for v in bb]
        else:
            case["_upright_bbox"] = None
    return rendered


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="vi">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Track A — Human Gold Review Workbench</title>
<style>
  :root {
    --bg: #0f172a; --panel: #1e293b; --panel2: #273549; --border: #334155;
    --text: #f1f5f9; --muted: #94a3b8; --accent: #38bdf8; --ok: #22c55e;
    --warn: #f59e0b; --danger: #ef4444; --edit: #a855f7;
  }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; background: var(--bg); color: var(--text); height: 100vh; display: flex; flex-direction: column; overflow: hidden; }
  header { background: var(--panel); border-bottom: 1px solid var(--border); padding: 10px 16px; display: flex; align-items: center; gap: 14px; flex-wrap: wrap; }
  header h1 { font-size: 16px; margin: 0; font-weight: 700; color: var(--accent); white-space: nowrap; }
  .pill-bar { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
  button, select, input[type="text"] { background: var(--panel2); color: var(--text); border: 1px solid var(--border); border-radius: 6px; padding: 6px 10px; font-size: 13px; cursor: pointer; }
  button:hover { border-color: var(--accent); }
  button.active { background: var(--accent); color: #0f172a; border-color: var(--accent); font-weight: 600; }
  button.btn-ok { background: #166534; border-color: var(--ok); color: #fff; font-weight: 600; }
  button.btn-ok:hover { background: #15803d; }
  button.btn-export { background: #0369a1; border-color: var(--accent); color: #fff; font-weight: 600; }
  .spacer { flex: 1; }
  .stats { font-size: 13px; color: var(--muted); white-space: nowrap; }
  .stats b { color: var(--ok); }
  main { flex: 1; display: flex; min-height: 0; overflow: hidden; }
  aside { width: 260px; min-width: 160px; max-width: 520px; flex-shrink: 0; background: var(--panel); display: flex; flex-direction: column; min-height: 0; }
  .pane-splitter { width: 6px; flex-shrink: 0; background: var(--border); cursor: col-resize; position: relative; transition: background 0.15s; z-index: 10; }
  .pane-splitter:hover, .pane-splitter.dragging { background: var(--accent); }
  .pane-splitter::after { content: ""; position: absolute; top: 50%; left: 2px; width: 2px; height: 28px; transform: translateY(-50%); background: rgba(255,255,255,0.28); border-radius: 2px; }
  .case-list { flex: 1; overflow-y: auto; padding: 6px; }
  .case-item { padding: 8px 10px; border-radius: 6px; margin-bottom: 4px; cursor: pointer; border: 1px solid transparent; font-size: 12.5px; }
  .case-item:hover { background: var(--panel2); }
  .case-item.current { border-color: var(--accent); background: rgba(56, 189, 248, 0.12); }
  .case-item .cid { font-weight: 600; word-break: break-all; display: flex; justify-content: space-between; gap: 6px; }
  .case-item .cmeta { color: var(--muted); font-size: 11.5px; margin-top: 3px; }
  .badge { font-size: 10.5px; padding: 1px 6px; border-radius: 99px; font-weight: 600; white-space: nowrap; }
  .b-pending { background: #334155; color: #cbd5e1; }
  .b-approved { background: rgba(34, 197, 94, 0.2); color: #4ade80; border: 1px solid #22c55e; }
  .b-edited { background: rgba(168, 85, 247, 0.22); color: #d8b4fe; border: 1px solid #a855f7; }
  .b-skip { background: rgba(245, 158, 11, 0.2); color: #fcd34d; }
  .pane { display: flex; flex-direction: column; min-height: 0; min-width: 220px; flex: 1 1 50%; overflow: hidden; }
  .pane-bar { background: var(--panel); border-bottom: 1px solid var(--border); padding: 8px 12px; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 13px; }
  .viewer { flex: 1; overflow: auto; background: #090d16; padding: 16px; position: relative; }
  .page-wrap { position: relative; display: inline-block; transform-origin: top left; box-shadow: 0 6px 24px rgba(0,0,0,0.6); }
  .page-wrap img { display: block; max-width: none; }
  .bbox-overlay { position: absolute; border: 2.5px solid #ef4444; background: rgba(239, 68, 68, 0.09); pointer-events: none; box-shadow: 0 0 0 2px rgba(255,255,255,0.5); }
  .editor-wrap { flex: 1; overflow: auto; padding: 14px; }
  .meta-box { background: var(--panel); border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; margin-bottom: 12px; font-size: 12.5px; line-height: 1.5; }
  .meta-box code { color: var(--accent); }
  table.grid-edit { border-collapse: collapse; table-layout: fixed; width: max-content; min-width: 100%; font-size: 12.5px; margin-top: 8px; }
  table.grid-edit th, table.grid-edit td { border: 1px solid var(--border); padding: 0; vertical-align: top; }
  table.grid-edit th { position: relative; background: #1e3a5f; color: #bae6fd; padding: 6px 10px 6px 7px; font-weight: 600; text-align: left; user-select: none; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .col-resizer { position: absolute; top: 0; right: 0; width: 7px; height: 100%; cursor: col-resize; z-index: 3; }
  .col-resizer:hover, .col-resizer.active { background: rgba(56, 189, 248, 0.65); }
  table.grid-edit tr.hdr-row td textarea { background: rgba(56, 189, 248, 0.14); font-weight: 700; color: #e0f2fe; }
  table.grid-edit td textarea.cell-input { width: 100%; border: none; background: transparent; color: var(--text); padding: 5px 7px; font-size: 12.5px; font-family: inherit; line-height: 1.4; outline: none; resize: none; overflow: hidden; white-space: pre-wrap; word-break: break-word; display: block; min-height: 28px; }
  table.grid-edit td textarea.cell-input:focus { background: rgba(56, 189, 248, 0.18); box-shadow: inset 0 0 0 1.5px var(--accent); }
  table.grid-edit td.changed { background: rgba(168, 85, 247, 0.22); }
  .row-idx { width: 38px; text-align: center; color: var(--muted); font-size: 11px; background: var(--panel); padding: 6px 4px !important; user-select: none; vertical-align: middle !important; }
  .phrase-item { display: flex; gap: 6px; margin-bottom: 6px; align-items: flex-start; }
  .phrase-item textarea { flex: 1; background: var(--panel); color: var(--text); border: 1px solid var(--border); border-radius: 6px; padding: 6px 8px; font-size: 12.5px; line-height: 1.45; min-height: 36px; font-family: inherit; resize: none; overflow: hidden; white-space: pre-wrap; word-break: break-word; }
  .phrase-item textarea.changed { border-color: var(--edit); background: rgba(168, 85, 247, 0.14); }
  .join-card { background: var(--panel); border: 1px solid var(--border); border-radius: 8px; padding: 16px; margin-top: 8px; }
  .join-opt { display: flex; align-items: center; gap: 10px; padding: 10px 12px; border: 1px solid var(--border); border-radius: 6px; margin-bottom: 8px; cursor: pointer; }
  .join-opt.selected { border-color: var(--accent); background: rgba(56, 189, 248, 0.12); }
  .note-input { width: 100%; margin-top: 10px; background: var(--panel); color: var(--text); border: 1px solid var(--border); border-radius: 6px; padding: 7px 9px; font-size: 12.5px; }
  .modal-bg { position: fixed; inset: 0; background: rgba(0,0,0,0.72); display: none; align-items: center; justify-content: center; z-index: 50; }
  .modal { background: var(--panel); border: 1px solid var(--border); border-radius: 10px; padding: 20px; max-width: 680px; width: 92%; }
  .modal pre { background: #090d16; padding: 10px; border-radius: 6px; overflow-x: auto; color: #7dd3fc; font-size: 12.5px; }
</style>
</head>
<body>
<header>
  <h1>Track A · Human Gold Workbench</h1>
  <div class="pill-bar" id="filterBar">
    <button data-filter="demo" class="active">🎯 Demo Release (34)</button>
    <button data-filter="all">Tất cả Local (47)</button>
    <button data-filter="pending">Chưa duyệt</button>
    <button data-filter="approved">Đã duyệt</button>
    <button data-filter="edited">Đã sửa</button>
  </div>
  <select id="kindFilter">
    <option value="all">Mọi loại (Kind)</option>
    <option value="table_grid">Bảng (table_grid)</option>
    <option value="form_kv">Form (form_kv)</option>
    <option value="table_join">Nối trang (table_join)</option>
    <option value="keyed_cells">Ô chi phí (keyed_cells)</option>
    <option value="page_phrases">Câu trên trang (page_phrases)</option>
  </select>
  <div class="spacer"></div>
  <label style="font-size:12.5px;color:var(--muted)">Người duyệt:
    <input type="text" id="reviewerName" value="Tran Quang Khai" style="width:155px;margin-left:4px">
  </label>
  <span class="stats" id="statsText">0 / 34 đã duyệt</span>
  <button onclick="document.getElementById('importFile').click()">📂 Nạp JSON</button>
  <input type="file" id="importFile" accept=".json" style="display:none" onchange="importDecisions(event)">
  <button class="btn-export" onclick="exportDecisions()">💾 Xuất kết quả duyệt</button>
</header>

<main id="mainLayout">
  <aside id="sidebarPane">
    <div style="padding:8px;border-bottom:1px solid var(--border)">
      <input type="text" id="searchBox" placeholder="Tìm case_id / tên file..." style="width:100%" oninput="renderList()">
    </div>
    <div class="case-list" id="caseList"></div>
  </aside>

  <div class="pane-splitter" id="splitLeft" title="Kéo để chỉnh độ rộng danh sách ca (nháy đúp để đặt lại)"></div>

  <section class="pane" id="pdfPane">
    <div class="pane-bar">
      <strong id="pdfTitle">Trang PDF gốc</strong>
      <div class="pill-bar" id="pageTabs"></div>
      <div class="spacer"></div>
      <label style="font-size:12px"><input type="checkbox" id="showBbox" checked onchange="renderPage()"> Khung đỏ</label>
      <select id="zoomSelect" onchange="renderPage()">
        <option value="0.75">75%</option>
        <option value="0.95" selected>95%</option>
        <option value="1.25">125%</option>
        <option value="1.6">160%</option>
        <option value="2.0">200%</option>
      </select>
    </div>
    <div class="viewer" id="pdfViewer"></div>
  </section>

  <div class="pane-splitter" id="splitRight" title="Kéo để chỉnh tỉ lệ PDF / Bảng dữ liệu (nháy đúp để chia 50/50)"></div>

  <section class="pane" id="editorPane">
    <div class="pane-bar">
      <button onclick="stepCase(-1)" title="Alt+Left">⬅ Trước</button>
      <button onclick="stepCase(1)" title="Alt+Right">Tiếp ➡</button>
      <div class="spacer"></div>
      <button onclick="resetCurrent()" title="Khôi phục về bản nháp ban đầu">↺ Khôi phục nháp</button>
      <button onclick="setDecision('skipped')">⏭ Bỏ qua</button>
      <button class="btn-ok" onclick="approveAndNext()" title="Phím tắt: Alt + A">✅ Duyệt & Qua ca tiếp (Alt+A)</button>
    </div>
    <div class="editor-wrap" id="editorWrap"></div>
  </section>
</main>

<div class="modal-bg" id="exportModal" onclick="if(event.target===this)this.style.display='none'">
  <div class="modal">
    <h3 style="margin-top:0;color:var(--ok)">✅ Đã tải file <code>human_gold_decisions.json</code>!</h3>
    <p style="font-size:13.5px;line-height:1.5;color:var(--text)">
      Chạy lệnh sau trong terminal (hoặc nhắn lại cho AI chạy giúp) để tự động cập nhật các ô bạn đã sửa vào CSV/JSON gốc, tạo biên bản <code>HUMAN_GOLD_REVIEW.md</code> và lật trạng thái sang <code>human_verified</code>:
    </p>
    <pre id="applyCmd"></pre>
    <div style="text-align:right;margin-top:14px">
      <button onclick="document.getElementById('exportModal').style.display='none'">Đóng</button>
    </div>
  </div>
</div>

<script>
const DATA = __WORKBENCH_DATA__;
const STORAGE_KEY = "track_a_human_gold_workbench_v1";

let state = loadState();
let filteredIds = [];
let currentId = DATA.cases[0]?.case_id || null;
let currentPageIdx = 0;

function loadState() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw) return JSON.parse(raw);
  } catch (e) {}
  return { reviewer: "Tran Quang Khai", decisions: {} };
}
function saveState() {
  state.reviewer = document.getElementById("reviewerName").value.trim() || "Tran Quang Khai";
  try { localStorage.setItem(STORAGE_KEY, JSON.stringify(state)); } catch (e) {}
  updateStats();
}
document.getElementById("reviewerName").value = state.reviewer || "Tran Quang Khai";
document.getElementById("reviewerName").addEventListener("input", saveState);

function deepClone(x) { return JSON.parse(JSON.stringify(x)); }
function getCase(id) { return DATA.cases.find(c => c.case_id === id); }
function getEntry(c) {
  if (!state.decisions[c.case_id]) {
    state.decisions[c.case_id] = { status: "pending", truth: deepClone(c.ground_truth), note: "" };
  }
  return state.decisions[c.case_id];
}
function isEdited(c) {
  const e = state.decisions[c.case_id];
  if (!e) return false;
  return JSON.stringify(e.truth) !== JSON.stringify(c.ground_truth);
}

let activeFilter = "demo";
document.querySelectorAll("#filterBar button").forEach(btn => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("#filterBar button").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    activeFilter = btn.dataset.filter;
    function initSplitters() {
  const aside = document.getElementById("sidebarPane");
  const pdfPane = document.getElementById("pdfPane");
  const editorPane = document.getElementById("editorPane");
  const mainEl = document.getElementById("mainLayout");
  const applyLayout = () => {
    const lay = state.layout || {};
    if (lay.sidebarWidth) aside.style.width = lay.sidebarWidth + "px";
    if (lay.pdfPct) {
      pdfPane.style.flex = `0 0 ${lay.pdfPct}%`;
      editorPane.style.flex = "1 1 auto";
    } else {
      pdfPane.style.flex = "1 1 50%";
      editorPane.style.flex = "1 1 50%";
    }
  };
  applyLayout();

  const splitLeft = document.getElementById("splitLeft");
  splitLeft.addEventListener("mousedown", (e) => {
    e.preventDefault();
    const startX = e.clientX;
    const startW = aside.getBoundingClientRect().width;
    splitLeft.classList.add("dragging");
    document.body.style.cursor = "col-resize";
    const onMove = (me) => {
      const w = Math.max(160, Math.min(520, startW + (me.clientX - startX)));
      aside.style.width = w + "px";
      autoGrowAll();
    };
    const onUp = () => {
      splitLeft.classList.remove("dragging");
      document.body.style.cursor = "";
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
      state.layout = { ...(state.layout || {}), sidebarWidth: Math.round(aside.getBoundingClientRect().width) };
      saveState();
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  });
  splitLeft.addEventListener("dblclick", () => {
    aside.style.width = "260px";
    state.layout = { ...(state.layout || {}), sidebarWidth: 260 };
    saveState(); autoGrowAll();
  });

  const splitRight = document.getElementById("splitRight");
  splitRight.addEventListener("mousedown", (e) => {
    e.preventDefault();
    const startX = e.clientX;
    const startW = pdfPane.getBoundingClientRect().width;
    const avail = mainEl.getBoundingClientRect().width - aside.getBoundingClientRect().width - 12;
    splitRight.classList.add("dragging");
    document.body.style.cursor = "col-resize";
    const onMove = (me) => {
      if (avail <= 0) return;
      const pct = Math.max(20, Math.min(75, ((startW + (me.clientX - startX)) / avail) * 100));
      pdfPane.style.flex = `0 0 ${pct}%`;
      editorPane.style.flex = "1 1 auto";
      autoGrowAll();
    };
    const onUp = () => {
      splitRight.classList.remove("dragging");
      document.body.style.cursor = "";
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
      const pct = avail > 0 ? (pdfPane.getBoundingClientRect().width / avail) * 100 : 50;
      state.layout = { ...(state.layout || {}), pdfPct: Math.round(pct * 10) / 10 };
      saveState();
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  });
  splitRight.addEventListener("dblclick", () => {
    if (state.layout) delete state.layout.pdfPct;
    applyLayout(); saveState(); autoGrowAll();
  });
}

initSplitters();
renderList(true);
  });
});
document.getElementById("kindFilter").addEventListener("change", () => renderList(true));

function updateStats() {
  const demoCases = DATA.cases.filter(c => c.in_demo_release);
  const demoApproved = demoCases.filter(c => state.decisions[c.case_id]?.status === "approved").length;
  const allApproved = DATA.cases.filter(c => state.decisions[c.case_id]?.status === "approved").length;
  const editedCount = DATA.cases.filter(c => isEdited(c)).length;
  document.getElementById("statsText").innerHTML =
    `Demo: <b>${demoApproved}/${demoCases.length}</b> đã duyệt · Tổng: <b>${allApproved}/${DATA.cases.length}</b> · Đã sửa: <b style="color:#d8b4fe">${editedCount}</b>`;
}

function renderList(autoSelect = false) {
  const q = document.getElementById("searchBox").value.trim().toLowerCase();
  const kf = document.getElementById("kindFilter").value;
  const list = DATA.cases.filter(c => {
    const st = state.decisions[c.case_id]?.status || "pending";
    const ed = isEdited(c);
    if (activeFilter === "demo" && !c.in_demo_release) return false;
    if (activeFilter === "pending" && st === "approved") return false;
    if (activeFilter === "approved" && st !== "approved") return false;
    if (activeFilter === "edited" && !ed) return false;
    if (kf !== "all" && c.kind !== kf) return false;
    if (q && !c.case_id.toLowerCase().includes(q) && !c.original_name.toLowerCase().includes(q) && !c.stratum.toLowerCase().includes(q)) return false;
    return true;
  });
  filteredIds = list.map(c => c.case_id);
  if (autoSelect && filteredIds.length && !filteredIds.includes(currentId)) {
    currentId = filteredIds[0];
    currentPageIdx = 0;
  }
  const el = document.getElementById("caseList");
  el.innerHTML = list.map((c, idx) => {
    const st = state.decisions[c.case_id]?.status || "pending";
    const ed = isEdited(c);
    let badge = `<span class="badge b-pending">Chờ duyệt</span>`;
    if (st === "approved") badge = `<span class="badge b-approved">✓ Đã duyệt${ed ? " (Sửa)" : ""}</span>`;
    else if (ed) badge = `<span class="badge b-edited">✎ Đã sửa</span>`;
    else if (st === "skipped") badge = `<span class="badge b-skip">Bỏ qua</span>`;
    return `<div class="case-item ${c.case_id === currentId ? 'current' : ''}" onclick="selectCase('${c.case_id}')">
      <div class="cid"><span>${idx + 1}. ${c.case_id}</span>${badge}</div>
      <div class="cmeta">${c.kind} · ${c.stratum} · p.${c.page_numbers.join(',')}</div>
    </div>`;
  }).join("");
  updateStats();
  renderCurrent();
}

function selectCase(id) {
  currentId = id;
  currentPageIdx = 0;
  renderList(false);
}

function stepCase(delta) {
  if (!filteredIds.length) return;
  const i = filteredIds.indexOf(currentId);
  const next = Math.max(0, Math.min(filteredIds.length - 1, (i === -1 ? 0 : i) + delta));
  selectCase(filteredIds[next]);
}

function setDecision(status) {
  const c = getCase(currentId);
  if (!c) return;
  const entry = getEntry(c);
  entry.status = status;
  entry.reviewed_at = new Date().toISOString();
  saveState();
  renderList(false);
}

function approveAndNext() {
  setDecision("approved");
  const i = filteredIds.indexOf(currentId);
  if (i >= 0 && i + 1 < filteredIds.length) {
    selectCase(filteredIds[i + 1]);
  }
}

function resetCurrent() {
  const c = getCase(currentId);
  if (!c) return;
  if (!confirm("Khôi phục đáp án của ca này về bản nháp ban đầu?")) return;
  state.decisions[c.case_id] = { status: "pending", truth: deepClone(c.ground_truth), note: "" };
  saveState();
  renderList(false);
}

function renderCurrent() {
  const c = getCase(currentId);
  if (!c) {
    document.getElementById("pdfViewer").innerHTML = "<p style='color:var(--muted)'>Không có ca nào khớp bộ lọc.</p>";
    document.getElementById("editorWrap").innerHTML = "";
    return;
  }
  const tabs = document.getElementById("pageTabs");
  tabs.innerHTML = c.page_numbers.map((p, idx) =>
    `<button class="${idx === currentPageIdx ? 'active' : ''}" onclick="currentPageIdx=${idx};renderCurrent()">Trang ${p}</button>`
  ).join("");
  document.getElementById("pdfTitle").textContent = `${c.original_name}`;
  renderPage();
  renderEditor(c);
}

function renderPage() {
  const c = getCase(currentId);
  if (!c) return;
  const pno = c.page_numbers[currentPageIdx] || c.page_numbers[0];
  const meta = DATA.pages[`${c.source_key}:${pno}`];
  const viewer = document.getElementById("pdfViewer");
  if (!meta) {
    viewer.innerHTML = `<p style="color:var(--danger)">Không tìm thấy ảnh trang ${pno}</p>`;
    return;
  }
  const zoom = parseFloat(document.getElementById("zoomSelect").value || "1");
  const showBox = document.getElementById("showBbox").checked && currentPageIdx === 0 && c._upright_bbox;
  const dispW = meta.view_width * 1.45 * zoom;
  const dispH = meta.view_height * 1.45 * zoom;
  let boxHtml = "";
  if (showBox) {
    const [x0, y0, x1, y1] = c._upright_bbox;
    const sx = dispW / meta.view_width;
    const sy = dispH / meta.view_height;
    boxHtml = `<div class="bbox-overlay" style="left:${x0*sx}px;top:${y0*sy}px;width:${Math.max(8,(x1-x0)*sx)}px;height:${Math.max(8,(y1-y0)*sy)}px"></div>`;
  }
  const rotNote = meta.upright_turn ? ` <span class="badge b-edited">Đã tự xoay thẳng ${meta.upright_turn}° từ PDF xoay ${meta.pdf_rotation}°</span>` : "";
  viewer.innerHTML = `<div style="margin-bottom:8px;font-size:12px;color:var(--muted)">Trang ${pno} (${meta.view_width}×${meta.view_height} pt)${rotNote}</div>
    <div class="page-wrap" style="width:${dispW}px;height:${dispH}px">
      <img src="${meta.image}" style="width:${dispW}px;height:${dispH}px" alt="Page ${pno}">
      ${boxHtml}
    </div>`;
}

function esc(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

function autoGrow(el) {
  if (!el) return;
  el.style.height = "auto";
  el.style.height = Math.max(28, el.scrollHeight) + "px";
}
function autoGrowAll() {
  requestAnimationFrame(() => {
    document.querySelectorAll("#editorWrap textarea").forEach(autoGrow);
  });
}
function cellKeyDown(ev) {
  if (ev.key === "Enter" && !ev.shiftKey) {
    ev.preventDefault();
    const td = ev.target.closest("td");
    const tr = ev.target.closest("tr");
    if (td && tr && tr.nextElementSibling) {
      const idx = Array.from(tr.children).indexOf(td);
      const nextEl = tr.nextElementSibling.children[idx]?.querySelector("textarea");
      if (nextEl) { nextEl.focus(); nextEl.select?.(); }
    }
  }
}

function getColWidths(caseId, defaults) {
  const saved = (state.colWidths || {})[caseId];
  if (Array.isArray(saved) && saved.length === defaults.length) return saved.slice();
  return defaults.slice();
}
function saveColWidth(caseId, idx, widthPx, totalCols) {
  if (!state.colWidths) state.colWidths = {};
  if (!Array.isArray(state.colWidths[caseId]) || state.colWidths[caseId].length !== totalCols) {
    const table = document.querySelector("#editorWrap table.grid-edit");
    const cols = table ? Array.from(table.querySelectorAll("colgroup col[data-col-idx]")) : [];
    state.colWidths[caseId] = cols.map(col => parseInt(col.style.width, 10) || 120);
  }
  state.colWidths[caseId][idx] = Math.round(widthPx);
  saveState();
}
function resetColWidths() {
  if (state.colWidths && currentId) {
    delete state.colWidths[currentId];
    saveState();
    renderCurrent();
  }
}
function attachColResizers(caseId) {
  const table = document.querySelector("#editorWrap table.grid-edit");
  if (!table) return;
  const cols = Array.from(table.querySelectorAll("colgroup col[data-col-idx]"));
  table.querySelectorAll("th .col-resizer").forEach(handle => {
    handle.addEventListener("mousedown", (e) => {
      e.preventDefault();
      e.stopPropagation();
      const idx = parseInt(handle.dataset.colIdx, 10);
      const col = cols[idx];
      if (!col) return;
      const startX = e.clientX;
      const startW = col.getBoundingClientRect().width || parseInt(col.style.width, 10) || 120;
      handle.classList.add("active");
      document.body.style.cursor = "col-resize";
      const onMove = (me) => {
        const w = Math.max(48, Math.min(900, startW + (me.clientX - startX)));
        col.style.width = w + "px";
        autoGrowAll();
      };
      const onUp = () => {
        handle.classList.remove("active");
        document.body.style.cursor = "";
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", onUp);
        const finalW = parseInt(col.style.width, 10) || startW;
        saveColWidth(caseId, idx, finalW, cols.length);
      };
      window.addEventListener("mousemove", onMove);
      window.addEventListener("mouseup", onUp);
    });
  });
}

function renderEditor(c) {
  const entry = getEntry(c);
  const truth = entry.truth;
  const orig = c.ground_truth;
  const wrap = document.getElementById("editorWrap");
  let body = "";

  if (c.kind === "table_grid") {
    const rows = truth.grid;
    const origRows = orig.grid || [];
    const ncols = rows.reduce((m, r) => Math.max(m, r.length), 0);
    const defaultWidths = Array.from({length: ncols}, (_, j) => {
      let maxLen = 4;
      for (const r of rows) maxLen = Math.max(maxLen, String(r[j] ?? "").length);
      return Math.max(70, Math.min(340, maxLen * 7 + 26));
    });
    const widths = getColWidths(c.case_id, defaultWidths);
    body += `<div style="display:flex;gap:6px;align-items:center;margin-bottom:6px;flex-wrap:wrap">
      <span style="font-size:12.5px;color:var(--muted)">Kích thước: <b>${rows.length} dòng × ${ncols} cột</b> (Header: ${truth.header_rows} dòng) · <i>Kéo mép phải tiêu đề cột để chỉnh độ rộng</i></span>
      <div class="spacer"></div>
      <button onclick="resetColWidths()" title="Đặt lại độ rộng các cột">↺ Cỡ cột</button>
      <button onclick="gridAddRow()">+ Thêm dòng cuối</button>
      <button onclick="gridDelRow()">- Xoá dòng cuối</button>
      <button onclick="gridAddCol()">+ Thêm cột</button>
      <button onclick="gridDelCol()">- Xoá cột cuối</button>
    </div>
    <div style="overflow-x:auto"><table class="grid-edit">
      <colgroup><col style="width:38px">${widths.map((w, j) => `<col data-col-idx="${j}" style="width:${w}px">`).join("")}</colgroup>
      <thead><tr><th class="row-idx">#</th>${Array.from({length: ncols}, (_, j) => `<th>C${j+1}<div class="col-resizer" data-col-idx="${j}"></div></th>`).join("")}</tr></thead>
      <tbody>` +
      rows.map((r, i) => `<tr class="${i < truth.header_rows ? 'hdr-row' : ''}">
        <td class="row-idx">${i < truth.header_rows ? 'H'+(i+1) : i - truth.header_rows + 1}</td>` +
        Array.from({length: ncols}, (_, j) => {
          const val = r[j] ?? "";
          const oval = (origRows[i] || [])[j] ?? "";
          const chg = val !== oval ? "changed" : "";
          return `<td class="${chg}"><textarea class="cell-input" rows="1" onkeydown="cellKeyDown(event)" oninput="updateGridCell(${i},${j},this.value,this);autoGrow(this)">${esc(val)}</textarea></td>`;
        }).join("") + `</tr>`).join("") +
      `</tbody></table></div>`;
  } else if (c.kind === "form_kv") {
    const pairs = truth.pairs;
    const origPairs = orig.pairs || [];
    const widths = getColWidths(c.case_id, [110, 210, 280]);
    body += `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;gap:6px;flex-wrap:wrap">
      <span style="font-size:12.5px;color:var(--muted)"><b>${pairs.length}</b> cặp Nhãn — Giá trị · <i>Kéo mép phải tiêu đề cột để chỉnh độ rộng</i></span>
      <div class="spacer"></div>
      <button onclick="resetColWidths()" title="Đặt lại độ rộng các cột">↺ Cỡ cột</button>
      <button onclick="kvAddPair()">+ Thêm cặp</button>
    </div>
    <div style="overflow-x:auto"><table class="grid-edit">
      <colgroup><col style="width:38px"><col data-col-idx="0" style="width:${widths[0]}px"><col data-col-idx="1" style="width:${widths[1]}px"><col data-col-idx="2" style="width:${widths[2]}px"><col style="width:52px"><col style="width:36px"></colgroup>
      <thead><tr><th class="row-idx">#</th><th>Block<div class="col-resizer" data-col-idx="0"></div></th><th>Key (Nhãn in trên trang)<div class="col-resizer" data-col-idx="1"></div></th><th>Value (Giá trị)<div class="col-resizer" data-col-idx="2"></div></th><th>Mask</th><th></th></tr></thead>
      <tbody>` +
      pairs.map((p, i) => {
        const op = origPairs[i] || {};
        const chg = (p.key !== op.key || p.value !== op.value || (p.block||"") !== (op.block||"") || !!p.masked !== !!op.masked) ? "changed" : "";
        return `<tr>
          <td class="row-idx">${i+1}</td>
          <td class="${chg}"><textarea class="cell-input" rows="1" onkeydown="cellKeyDown(event)" oninput="updateKv(${i},'block',this.value);autoGrow(this)">${esc(p.block||'')}</textarea></td>
          <td class="${chg}"><textarea class="cell-input" rows="1" onkeydown="cellKeyDown(event)" oninput="updateKv(${i},'key',this.value);autoGrow(this)">${esc(p.key)}</textarea></td>
          <td class="${chg}"><textarea class="cell-input" rows="1" onkeydown="cellKeyDown(event)" oninput="updateKv(${i},'value',this.value);autoGrow(this)">${esc(p.value)}</textarea></td>
          <td style="text-align:center;vertical-align:middle"><input type="checkbox" ${p.masked ? 'checked' : ''} onchange="updateKv(${i},'masked',this.checked)"></td>
          <td style="text-align:center;vertical-align:middle"><button style="padding:2px 6px" onclick="kvDelPair(${i})">×</button></td>
        </tr>`;
      }).join("") + `</tbody></table></div>`;
  } else if (c.kind === "keyed_cells") {
    const cells = truth.cells;
    const origCells = orig.cells || [];
    const widths = getColWidths(c.case_id, [220, 170, 140]);
    body += `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;gap:6px;flex-wrap:wrap">
      <span style="font-size:12.5px;color:var(--muted)"><b>${cells.length}</b> ô số liệu theo khoá dòng & cột</span>
      <button onclick="resetColWidths()" title="Đặt lại độ rộng các cột">↺ Cỡ cột</button>
    </div>
    <div style="overflow-x:auto"><table class="grid-edit">
      <colgroup><col style="width:38px"><col data-col-idx="0" style="width:${widths[0]}px"><col data-col-idx="1" style="width:${widths[1]}px"><col data-col-idx="2" style="width:${widths[2]}px"></colgroup>
      <thead><tr><th class="row-idx">#</th><th>Row Key<div class="col-resizer" data-col-idx="0"></div></th><th>Column<div class="col-resizer" data-col-idx="1"></div></th><th>Value<div class="col-resizer" data-col-idx="2"></div></th></tr></thead>
      <tbody>` +
      cells.map((cell, i) => {
        const oc = origCells[i] || {};
        const chg = (cell.row_key !== oc.row_key || cell.column !== oc.column || cell.value !== oc.value) ? "changed" : "";
        return `<tr>
          <td class="row-idx">${i+1}</td>
          <td class="${chg}"><textarea class="cell-input" rows="1" onkeydown="cellKeyDown(event)" oninput="updateKeyed(${i},'row_key',this.value);autoGrow(this)">${esc(cell.row_key)}</textarea></td>
          <td class="${chg}"><textarea class="cell-input" rows="1" onkeydown="cellKeyDown(event)" oninput="updateKeyed(${i},'column',this.value);autoGrow(this)">${esc(cell.column)}</textarea></td>
          <td class="${chg}"><textarea class="cell-input" rows="1" onkeydown="cellKeyDown(event)" oninput="updateKeyed(${i},'value',this.value);autoGrow(this)">${esc(cell.value)}</textarea></td>
        </tr>`;
      }).join("") + `</tbody></table></div>`;
  } else if (c.kind === "page_phrases") {
    const block = truth.phrases[0];
    const origPhrases = (orig.phrases[0] || {}).phrases || [];
    body += `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
      <span style="font-size:12.5px;color:var(--muted)">Các câu/đoạn văn in trên trang ${block.page} (không tính bảng): <b>${block.phrases.length}</b> mục</span>
      <button onclick="phraseAdd()">+ Thêm đoạn</button>
    </div>` +
    block.phrases.map((ph, i) => {
      const chg = ph !== origPhrases[i] ? "changed" : "";
      return `<div class="phrase-item">
        <span class="row-idx" style="padding-top:8px !important">${i+1}</span>
        <textarea class="${chg}" rows="1" oninput="updatePhrase(${i},this.value,this);autoGrow(this)">${esc(ph)}</textarea>
        <button onclick="phraseDel(${i})" style="padding:4px 8px">×</button>
      </div>`;
    }).join("");
  } else if (c.kind === "table_join") {
    body += `<div class="join-card">
      <p style="margin-top:0;font-size:13.5px">Kiểm tra bảng ở cuối <b>Trang ${truth.pages[0]}</b> và đầu <b>Trang ${truth.pages[1]}</b> (bấm nút chuyển Trang ở khung trái để xem cả 2 trang):</p>
      <div class="join-opt ${truth.expected === 'joined' ? 'selected' : ''}" onclick="updateJoin('joined')">
        <input type="radio" name="joinExp" ${truth.expected === 'joined' ? 'checked' : ''}>
        <div><b>joined (Nối tiếp cùng 1 bảng)</b><div style="font-size:12px;color:var(--muted)">Bảng ở trang ${truth.pages[1]} là phần kéo dài sang trang của bảng cuối trang ${truth.pages[0]}.</div></div>
      </div>
      <div class="join-opt ${truth.expected === 'separate' ? 'selected' : ''}" onclick="updateJoin('separate')">
        <input type="radio" name="joinExp" ${truth.expected === 'separate' ? 'checked' : ''}>
        <div><b>separate (Hai bảng độc lập)</b><div style="font-size:12px;color:var(--muted)">Hai bảng khác nhau, không được gộp làm một.</div></div>
      </div>
    </div>`;
  }

  wrap.innerHTML = `<div class="meta-box">
    <div><b>Case:</b> <code>${c.case_id}</code> · <b>Stratum:</b> <code>${c.stratum}</code> · <b>Source file:</b> <code>${esc(c.editable_target)}</code></div>
    ${c.notes ? `<div style="margin-top:4px;color:#fcd34d">💡 Ghi chú: ${esc(c.notes)}</div>` : ""}
    <div style="margin-top:4px;color:var(--muted)">Nguồn nháp ban đầu: ${esc(c.verification_caveat)}</div>
  </div>
  ${body}
  <input class="note-input" placeholder="Ghi chú của người duyệt (tuỳ chọn, ví dụ: đã kiểm tra khớp từng ô số trên trang PDF)..." value="${esc(entry.note || '')}" oninput="updateNote(this.value)">`;
  attachColResizers(c.case_id);
  autoGrowAll();
}

function updateNote(v) { getEntry(getCase(currentId)).note = v; saveState(); }
function updateGridCell(i, j, v, inputEl) {
  const c = getCase(currentId);
  const g = getEntry(c).truth.grid;
  while (g[i].length <= j) g[i].push("");
  g[i][j] = v;
  getEntry(c).truth.num_rows = g.length;
  getEntry(c).truth.num_cols = g.reduce((m, r) => Math.max(m, r.length), 0);
  const oval = ((c.ground_truth.grid || [])[i] || [])[j] ?? "";
  inputEl.parentElement.classList.toggle("changed", v !== oval);
  saveState();
}
function gridAddRow() {
  const t = getEntry(getCase(currentId)).truth;
  const ncols = t.grid.reduce((m, r) => Math.max(m, r.length), 1);
  t.grid.push(Array(ncols).fill(""));
  t.num_rows = t.grid.length;
  saveState(); renderCurrent();
}
function gridDelRow() {
  const t = getEntry(getCase(currentId)).truth;
  if (t.grid.length <= Math.max(1, t.header_rows + 1)) return;
  t.grid.pop(); t.num_rows = t.grid.length;
  saveState(); renderCurrent();
}
function gridAddCol() {
  const t = getEntry(getCase(currentId)).truth;
  t.grid.forEach(r => r.push(""));
  t.num_cols = t.grid[0].length;
  saveState(); renderCurrent();
}
function gridDelCol() {
  const t = getEntry(getCase(currentId)).truth;
  if ((t.grid[0]?.length || 0) <= 1) return;
  t.grid.forEach(r => r.pop());
  t.num_cols = t.grid[0].length;
  saveState(); renderCurrent();
}
function updateKv(i, field, val) {
  const p = getEntry(getCase(currentId)).truth.pairs[i];
  if (field === "masked") { if (val) p.masked = true; else delete p.masked; }
  else p[field] = val;
  saveState();
}
function kvAddPair() {
  getEntry(getCase(currentId)).truth.pairs.push({ block: "", key: "", value: "" });
  saveState(); renderCurrent();
}
function kvDelPair(i) {
  const pairs = getEntry(getCase(currentId)).truth.pairs;
  if (pairs.length <= 1) return;
  pairs.splice(i, 1); saveState(); renderCurrent();
}
function updateKeyed(i, field, val) {
  getEntry(getCase(currentId)).truth.cells[i][field] = val;
  saveState();
}
function updatePhrase(i, val, el) {
  const c = getCase(currentId);
  getEntry(c).truth.phrases[0].phrases[i] = val;
  const orig = ((c.ground_truth.phrases[0] || {}).phrases || [])[i];
  el.classList.toggle("changed", val !== orig);
  saveState();
}
function phraseAdd() {
  getEntry(getCase(currentId)).truth.phrases[0].phrases.push("");
  saveState(); renderCurrent();
}
function phraseDel(i) {
  const arr = getEntry(getCase(currentId)).truth.phrases[0].phrases;
  if (arr.length <= 1) return;
  arr.splice(i, 1); saveState(); renderCurrent();
}
function updateJoin(val) {
  getEntry(getCase(currentId)).truth.expected = val;
  saveState(); renderCurrent();
}

function exportDecisions() {
  saveState();
  const payload = {
    schema_version: "track_a_human_review/1",
    exported_at: new Date().toISOString(),
    reviewer: state.reviewer,
    gold_manifest_sha256: DATA.gold_sha256,
    cases: {}
  };
  for (const c of DATA.cases) {
    const e = state.decisions[c.case_id];
    if (!e || (e.status === "pending" && !isEdited(c) && !e.note)) continue;
    payload.cases[c.case_id] = {
      status: e.status,
      edited: isEdited(c),
      note: e.note || "",
      reviewed_at: e.reviewed_at || payload.exported_at,
      ground_truth: e.truth
    };
  }
  const blob = new Blob([JSON.stringify(payload, null, 2) + "\n"], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "human_gold_decisions.json";
  a.click();
  document.getElementById("applyCmd").textContent =
    `explorations\\ingestion\\.venvs\\docling\\Scripts\\python.exe scripts/apply_human_gold_review.py --decisions "$HOME\\Downloads\\human_gold_decisions.json" --raw data/raw`;
  document.getElementById("exportModal").style.display = "flex";
}

function importDecisions(ev) {
  const file = ev.target.files[0];
  if (!file) return;
  const reader = new FileReader();
  reader.onload = () => {
    try {
      const data = JSON.parse(reader.result);
      if (data.reviewer) {
        state.reviewer = data.reviewer;
        document.getElementById("reviewerName").value = data.reviewer;
      }
      for (const [cid, rec] of Object.entries(data.cases || {})) {
        if (rec.ground_truth) {
          state.decisions[cid] = { status: rec.status || "pending", truth: rec.ground_truth, note: rec.note || "", reviewed_at: rec.reviewed_at };
        }
      }
      saveState(); renderList(false);
      alert("Đã nạp dữ liệu duyệt thành công!");
    } catch (err) { alert("File JSON không hợp lệ: " + err); }
  };
  reader.readAsText(file, "utf-8");
}

window.addEventListener("keydown", (e) => {
  if (e.altKey && (e.key === "a" || e.key === "A")) { e.preventDefault(); approveAndNext(); }
  else if (e.altKey && e.key === "ArrowRight") { e.preventDefault(); stepCase(1); }
  else if (e.altKey && e.key === "ArrowLeft") { e.preventDefault(); stepCase(-1); }
});

function initSplitters() {
  const aside = document.getElementById("sidebarPane");
  const pdfPane = document.getElementById("pdfPane");
  const editorPane = document.getElementById("editorPane");
  const mainEl = document.getElementById("mainLayout");
  const applyLayout = () => {
    const lay = state.layout || {};
    if (lay.sidebarWidth) aside.style.width = lay.sidebarWidth + "px";
    if (lay.pdfPct) {
      pdfPane.style.flex = `0 0 ${lay.pdfPct}%`;
      editorPane.style.flex = "1 1 auto";
    } else {
      pdfPane.style.flex = "1 1 50%";
      editorPane.style.flex = "1 1 50%";
    }
  };
  applyLayout();

  const splitLeft = document.getElementById("splitLeft");
  splitLeft.addEventListener("mousedown", (e) => {
    e.preventDefault();
    const startX = e.clientX;
    const startW = aside.getBoundingClientRect().width;
    splitLeft.classList.add("dragging");
    document.body.style.cursor = "col-resize";
    const onMove = (me) => {
      const w = Math.max(160, Math.min(520, startW + (me.clientX - startX)));
      aside.style.width = w + "px";
      autoGrowAll();
    };
    const onUp = () => {
      splitLeft.classList.remove("dragging");
      document.body.style.cursor = "";
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
      state.layout = { ...(state.layout || {}), sidebarWidth: Math.round(aside.getBoundingClientRect().width) };
      saveState();
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  });
  splitLeft.addEventListener("dblclick", () => {
    aside.style.width = "260px";
    state.layout = { ...(state.layout || {}), sidebarWidth: 260 };
    saveState(); autoGrowAll();
  });

  const splitRight = document.getElementById("splitRight");
  splitRight.addEventListener("mousedown", (e) => {
    e.preventDefault();
    const startX = e.clientX;
    const startW = pdfPane.getBoundingClientRect().width;
    const avail = mainEl.getBoundingClientRect().width - aside.getBoundingClientRect().width - 12;
    splitRight.classList.add("dragging");
    document.body.style.cursor = "col-resize";
    const onMove = (me) => {
      if (avail <= 0) return;
      const pct = Math.max(20, Math.min(75, ((startW + (me.clientX - startX)) / avail) * 100));
      pdfPane.style.flex = `0 0 ${pct}%`;
      editorPane.style.flex = "1 1 auto";
      autoGrowAll();
    };
    const onUp = () => {
      splitRight.classList.remove("dragging");
      document.body.style.cursor = "";
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
      const pct = avail > 0 ? (pdfPane.getBoundingClientRect().width / avail) * 100 : 50;
      state.layout = { ...(state.layout || {}), pdfPct: Math.round(pct * 10) / 10 };
      saveState();
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  });
  splitRight.addEventListener("dblclick", () => {
    if (state.layout) delete state.layout.pdfPct;
    applyLayout(); saveState(); autoGrowAll();
  });
}

initSplitters();
renderList(true);
</script>
</body>
</html>
"""


def build_workbench(gold_path: Path, raw_dir: Path, out_dir: Path, dpi: int = 150) -> dict[str, Any]:
    """Render local PDF pages and write out_dir/index.html."""
    import hashlib

    gold = json.loads(gold_path.read_text(encoding="utf-8"))
    gold_sha = hashlib.sha256(gold_path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    local_cases = []
    for case in gold["cases"]:
        src = gold["sources"][case["source_key"]]
        if not src.get("local_pdf") or "ground_truth" not in case:
            continue
        item = copy.deepcopy(case)
        item["in_demo_release"] = bool(src.get("in_demo_release"))
        item["original_name"] = src["original_name"]
        item["editable_target"] = case["source"].get("csv") or case["source"]["file"]
        local_cases.append(item)

    # Sort demo_release cases first, then by document and page number so PDF reading flows naturally
    local_cases.sort(key=lambda c: (not c["in_demo_release"], c["source_key"], c["page_numbers"][0], c["case_id"]))
    pages_meta = render_case_pages(gold, local_cases, raw_dir, out_dir / "pages", dpi)
    workbench_data = {
        "gold_name": gold["name"],
        "gold_sha256": gold_sha,
        "cases": [
            {
                "case_id": c["case_id"],
                "source_key": c["source_key"],
                "original_name": c["original_name"],
                "in_demo_release": c["in_demo_release"],
                "page_numbers": c["page_numbers"],
                "stratum": c["stratum"],
                "kind": c["kind"],
                "editable_target": c["editable_target"],
                "verification_caveat": c["verification_caveat"],
                "notes": c.get("notes", ""),
                "_upright_bbox": c.get("_upright_bbox"),
                "ground_truth": c["ground_truth"],
            }
            for c in local_cases
        ],
        "pages": pages_meta,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    html = HTML_TEMPLATE.replace("__WORKBENCH_DATA__", json.dumps(workbench_data, ensure_ascii=False))
    index_path = out_dir / "index.html"
    index_path.write_text(html, encoding="utf-8")
    return {
        "index": str(index_path),
        "total_local_cases": len(local_cases),
        "demo_cases": sum(1 for c in local_cases if c["in_demo_release"]),
        "rendered_pages": len(pages_meta),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--gold", type=Path, default=REPO / "configs/benchmarks/track_a_gold_v1.json")
    parser.add_argument("--raw", type=Path, default=REPO / "data/raw")
    parser.add_argument("--out", type=Path, default=REPO / "data/interim/gold-review")
    parser.add_argument("--dpi", type=int, default=150)
    args = parser.parse_args(argv)
    summary = build_workbench(args.gold, args.raw, args.out, args.dpi)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
