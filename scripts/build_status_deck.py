"""Build the short status deck (about 5 minutes) for the advisors.

Usage:
    python scripts/build_status_deck.py

Writes docs/reports/slides/STATUS_2026-12-09.pptx. Every number on the slides
comes from docs/reports/stints/STINT_REPORT_2026-12-09.tex; change both together.
Shapes are native PowerPoint shapes, so the deck stays editable.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches, Pt

ROOT = Path(__file__).resolve().parents[1]
SLIDES = ROOT / "docs" / "reports" / "slides"
ASSETS = SLIDES / "assets"
FIGS = ROOT / "docs" / "reports" / "stints" / "figures"
OUT = SLIDES / "STATUS_2026-12-09.pptx"

# Palette: deep petrol for the frame, drilling amber as the one sharp accent.
INK = RGBColor(0x0E, 0x22, 0x30)
INK_2 = RGBColor(0x17, 0x34, 0x47)
TEXT = RGBColor(0x1B, 0x26, 0x30)
MUTED = RGBColor(0x5E, 0x6E, 0x7C)
LINE = RGBColor(0xD5, 0xDD, 0xE4)
SOFT = RGBColor(0xF2, 0xF5, 0xF8)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
AMBER = RGBColor(0xE3, 0x7B, 0x1C)
AMBER_SOFT = RGBColor(0xFD, 0xF0, 0xE3)
TEAL = RGBColor(0x14, 0x7D, 0x86)
TEAL_SOFT = RGBColor(0xE3, 0xF3, 0xF4)
GREEN = RGBColor(0x2E, 0x8B, 0x57)
GREEN_SOFT = RGBColor(0xE4, 0xF4, 0xEA)
RED = RGBColor(0xB4, 0x3A, 0x2E)
ICE = RGBColor(0xB8, 0xCC, 0xD9)

FONT = "Calibri"
W, H = 13.333, 7.5


# ---------------------------------------------------------------- helpers
def _no_shadow(shape):
    sp_pr = shape._element.spPr
    if sp_pr.find(qn("a:effectLst")) is None:
        sp_pr.append(sp_pr.makeelement(qn("a:effectLst"), {}))


def box(slide, x, y, w, h, fill=None, line=None, radius=None, shape=None, lw=1.0, name=None):
    kind = shape or (MSO_SHAPE.ROUNDED_RECTANGLE if radius else MSO_SHAPE.RECTANGLE)
    s = slide.shapes.add_shape(kind, Inches(x), Inches(y), Inches(w), Inches(h))
    if radius is not None and kind == MSO_SHAPE.ROUNDED_RECTANGLE:
        s.adjustments[0] = radius
    if fill is None:
        s.fill.background()
    else:
        s.fill.solid()
        s.fill.fore_color.rgb = fill
    if line is None:
        s.line.fill.background()
    else:
        s.line.color.rgb = line
        s.line.width = Pt(lw)
    _no_shadow(s)
    if name:
        s.name = name
    s.text_frame.text = ""
    return s


def text(slide, x, y, w, h, paras, size=16, color=TEXT, bold=False, align=PP_ALIGN.LEFT,
         anchor=MSO_ANCHOR.TOP, margin=0.0, spacing=None, name=None, shape=None):
    """paras: str, or list of paragraphs; a paragraph is str or list of (text, opts) runs."""
    if shape is None:
        shape = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = shape.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    for side in ("left", "right", "top", "bottom"):
        setattr(tf, f"margin_{side}", Inches(margin))
    if isinstance(paras, str):
        paras = [paras]
    for i, para in enumerate(paras):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        if spacing:
            p.space_after = Pt(spacing)
        runs = [(para, {})] if isinstance(para, str) else para
        for run_text, opts in runs:
            r = p.add_run()
            r.text = run_text
            f = r.font
            f.name = FONT
            f.size = Pt(opts.get("size", size))
            f.bold = opts.get("bold", bold)
            f.italic = opts.get("italic", False)
            f.color.rgb = opts.get("color", color)
    if name:
        shape.name = name
    return shape


def arrow(slide, x1, y1, x2, y2, color=MUTED, width=1.75):
    c = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2))
    c.line.color.rgb = color
    c.line.width = Pt(width)
    ln = c.line._get_or_add_ln()
    ln.append(ln.makeelement(qn("a:tailEnd"), {"type": "triangle", "w": "med", "len": "med"}))
    return c


def badge(slide, x, y, d, label, fill=AMBER, color=WHITE, size=14):
    s = box(slide, x, y, d, d, fill=fill, shape=MSO_SHAPE.OVAL)
    text(slide, 0, 0, 0, 0, [[(label, {"bold": True})]], size=size, color=color,
         align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE, shape=s)
    return s


def title(slide, words, sub=None, dark=False):
    text(slide, 0.6, 0.42, 12.1, 0.8, words, size=34, bold=True,
         color=WHITE if dark else INK, name="Title")
    if sub:
        text(slide, 0.6, 1.18, 12.1, 0.45, sub, size=16, color=ICE if dark else MUTED, name="Subtitle")


def footer(slide, n, dark=False):
    c = ICE if dark else MUTED
    text(slide, 0.6, 7.02, 8, 0.3, "GraphRAG for drilling reports  ·  status, 9 December 2026",
         size=10, color=c, name="Footer")
    text(slide, 11.73, 7.02, 1.0, 0.3, str(n), size=10, color=c, align=PP_ALIGN.RIGHT, name="Slide number")


def background(slide, color):
    bg = slide.background.fill
    bg.solid()
    bg.fore_color.rgb = color


def picture(slide, path, x, y, w=None, h=None, name=None):
    kw = {}
    if w is not None:
        kw["width"] = Inches(w)
    if h is not None:
        kw["height"] = Inches(h)
    p = slide.shapes.add_picture(str(path), Inches(x), Inches(y), **kw)
    if name:
        p.name = name
    return p


# ---------------------------------------------------------------- assets
def prepare_assets():
    ASSETS.mkdir(parents=True, exist_ok=True)
    # Title photo: the rig image from the 12 November deck, faded into the slide colour on the left.
    rig_src = ASSETS / "rig_source.jpg"
    rig = ASSETS / "title_rig.jpg"
    if rig_src.exists():
        im = Image.open(rig_src).convert("RGB")
        im = im.resize((1600, int(im.height * 1600 / im.width)))
        overlay = Image.new("RGB", im.size, (0x0E, 0x22, 0x30))
        mask = Image.new("L", im.size, 0)
        d = ImageDraw.Draw(mask)
        for x in range(im.width):
            t = x / im.width
            a = 245 if t < 0.38 else max(0, int(245 * (1 - (t - 0.38) / 0.30)))
            d.line([(x, 0), (x, im.height)], fill=a)
        Image.composite(overlay, im, mask).save(rig, quality=85)
    # App screenshots, cropped to the part that tells the story.
    crops = {
        "app_calculated.jpg": ("app-calculated.png", (0, 150, 2720, 1700)),
    }
    for out, (src, box_) in crops.items():
        im = Image.open(FIGS / src).convert("RGB").crop(box_)
        im = im.resize((1700, int(im.height * 1700 / im.width)))
        im.save(ASSETS / out, quality=88)
    return rig if rig.exists() else None


# ---------------------------------------------------------------- slides
def slide_title(prs, rig):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    background(s, INK)
    if rig:
        picture(s, rig, 0, 0, w=W, h=H, name="Rig photo")
    text(s, 0.7, 1.55, 7.0, 0.4, "VPI CAPSTONE  ·  STATUS UPDATE", size=14, bold=True, color=AMBER)
    text(s, 0.7, 2.0, 7.2, 1.9,
         [[("Ask the drilling reports,", {})], [("get answers you can ", {}), ("check", {"color": AMBER})]],
         size=40, bold=True, color=WHITE, name="Title")
    text(s, 0.7, 3.85, 6.8, 0.9,
         "A GraphRAG application over end-of-well and daily drilling reports, "
         "on open models the team runs itself",
         size=18, color=ICE)
    text(s, 0.7, 5.25, 6.8, 1.2, [
        [("Supervisors  ", {"color": ICE}), ("Dr. Le Duy Dung · MSc. Nguyen Anh Tuan", {"color": WHITE})],
        [("Team  ", {"color": ICE}), ("Thai Huu Tri · Nguyen Le Hung · Tran Quang Khai", {"color": WHITE})],
        [("9 December 2026", {"color": ICE})],
    ], size=14, spacing=4)
    s.notes_slide.notes_text_frame.text = (
        "About 10 seconds. One line: the team builds an assistant that answers questions about "
        "drilling reports, and every answer can be checked against the PDF page.")


def slide_problem(prs):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    background(s, WHITE)
    title(s, "The answers are in the reports, but buried",
          "Engineers ask simple questions; the facts are spread over hundreds of PDF pages")

    # Left: a stack of report pages.
    for i, (dx, dy) in enumerate([(0.36, 0.0), (0.24, 0.12), (0.12, 0.24), (0.0, 0.36)]):
        pg = box(s, 0.75 + dx, 2.05 + dy, 2.35, 3.0, fill=WHITE if i == 3 else SOFT, line=LINE, radius=0.04)
    px, py = 0.75, 2.41
    text(s, px + 0.22, py + 0.2, 2.0, 0.3, "DAILY DRILLING REPORT", size=10, bold=True, color=MUTED)
    for k in range(7):
        ww = [1.9, 1.6, 1.85, 1.2, 1.75, 1.5, 1.8][k]
        box(s, px + 0.22, py + 0.62 + k * 0.27, ww, 0.07, fill=LINE)
    box(s, px + 0.22, py + 0.62 + 2 * 0.27 - 0.06, 0.75, 0.19, fill=AMBER_SOFT, line=AMBER, lw=0.75)
    text(s, 0.75, 5.62, 2.8, 0.7, [
        [("302 pages", {"bold": True, "color": INK, "size": 20})],
        [("5 wells in the demo set; a real field has thousands", {})],
    ], size=12, color=MUTED)

    # Middle: what engineers ask.
    text(s, 4.2, 2.0, 4.1, 0.35, "WHAT ENGINEERS ASK", size=12, bold=True, color=TEAL)
    qs = ["How many hours of non-productive time did well AK-3 have?",
          "What caused the stuck pipe on AK-3 on 20 August?",
          "What total depth did AK-3 reach?"]
    for i, q in enumerate(qs):
        y = 2.45 + i * 1.18
        b = box(s, 4.2, y, 4.0, 0.95, fill=TEAL_SOFT, radius=0.18, name=f"Question {i + 1}")
        text(s, 0, 0, 0, 0, [[("“" + q + "”", {})]], size=15, color=INK, anchor=MSO_ANCHOR.MIDDLE,
             margin=0.16, shape=b)

    # Right: why it is hard.
    text(s, 8.85, 2.0, 3.9, 0.35, "WHY IT IS HARD", size=12, bold=True, color=AMBER)
    pains = [
        ("Σ", "Totals are scattered", "115 h of non-productive time on AK-3 is 28 activities over 10 days"),
        ("?", "Chatbots guess numbers", "A fluent wrong depth is worse than no answer"),
        ("", "The data is confidential", "No commercial cloud AI; what you may see depends on your role"),
    ]
    for i, (icon, head, body) in enumerate(pains):
        y = 2.45 + i * 1.18
        badge(s, 8.85, y + 0.05, 0.55, icon, fill=AMBER, size=16)
        if not icon:  # a padlock drawn from shapes; emoji render unevenly
            box(s, 9.035, y + 0.17, 0.18, 0.22, line=WHITE, shape=MSO_SHAPE.OVAL, lw=2.25)
            box(s, 8.99, y + 0.31, 0.27, 0.2, fill=WHITE, radius=0.15)
        text(s, 9.6, y, 3.2, 1.0, [[(head, {"bold": True, "color": INK, "size": 16})], [(body, {})]],
             size=13, color=MUTED, spacing=2)
    footer(s, 2)
    s.notes_slide.notes_text_frame.text = (
        "About 45 seconds. Start from the user: a drilling engineer with a simple question. "
        "The answer exists, but it is spread over many daily reports, so it has to be added up by hand. "
        "A general chatbot answers fluently but invents numbers, and the reports cannot go to a commercial cloud.")


def slide_product(prs, shot):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    background(s, WHITE)
    title(s, "Ask in plain words, get an answer you can check",
          "The application the team built (screenshot from its demo mode)")
    box(s, 0.6, 1.85, 7.3, 4.3, fill=SOFT, line=LINE, radius=0.03)
    picture(s, shot, 0.75, 2.0, w=7.0, name="App screenshot")
    text(s, 0.6, 6.25, 7.3, 0.6,
         "“How many hours of non-productive time did AK-3 have?”  →  115 hours, added up in code from 28 activities, each linked to its page",
         size=11, color=MUTED)
    items = [
        ("Exact", "Totals and figures are computed in code, never by the model"),
        ("Cited", "Every value links to the page of the PDF it came from"),
        ("Honest", "Says “not found” instead of guessing"),
        ("Private", "Open models of 8B or smaller, run by the team; no commercial APIs"),
        ("By role", "A user only ever sees the records their role allows"),
    ]
    for i, (head, body) in enumerate(items):
        y = 1.9 + i * 0.93
        badge(s, 8.35, y + 0.04, 0.5, "✓", fill=TEAL, size=16)
        text(s, 9.05, y, 3.75, 0.9, [[(head, {"bold": True, "color": INK, "size": 17})], [(body, {})]],
             size=13, color=MUTED)
    footer(s, 3)
    s.notes_slide.notes_text_frame.text = (
        "About 40 seconds. Show what the user gets. The number comes with the activities it was added up "
        "from, and each links to the page. These five promises are what the design is built around.")


def slide_architecture(prs):
    """The system as the code runs it on 9 December 2026: K1 package, stores, coordinator, FastAPI, web app."""
    s = prs.slides.add_slide(prs.slide_layouts[6])
    background(s, WHITE)
    title(s, "How it works today",
          "Four parts, joined by a versioned report package and a documented API")
    top, hh = 1.75, 4.45
    mid = top + 1.95

    # PDFs in.
    b = box(s, 0.5, mid - 0.7, 0.95, 1.4, fill=SOFT, line=LINE, radius=0.08)
    text(s, 0, 0, 0, 0, [[("PDF", {"bold": True, "size": 18, "color": INK})],
                         [("end-of-well + daily reports", {})]],
         size=10, color=MUTED, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE, margin=0.05, shape=b)
    arrow(s, 1.48, mid, 1.72, mid)

    def stage(x, w, num, name, owner, lines, color, soft):
        box(s, x, top, w, hh, fill=soft, radius=0.05)
        badge(s, x + 0.15, top + 0.17, 0.4, num, fill=color, size=13)
        text(s, x + 0.63, top + 0.12, w - 0.7, 0.4, [[(name, {"bold": True, "color": INK, "size": 15})]])
        text(s, x + 0.63, top + 0.45, w - 0.7, 0.3, owner, size=11, color=color, bold=True)
        step = (hh - 1.05) / len(lines)
        for i, (head, body) in enumerate(lines):
            c = box(s, x + 0.13, top + 0.92 + i * step, w - 0.26, step - 0.13, fill=WHITE, radius=0.08)
            text(s, 0, 0, 0, 0, [[(head, {"bold": True, "color": INK, "size": 12})], [(body, {})]],
                 size=10.5, color=MUTED, anchor=MSO_ANCHOR.MIDDLE, margin=0.08, shape=c)

    stage(1.75, 1.95, "1", "Read reports", "Khai", [
        ("Passages + tables", "layout-aware parsing, no AI model"),
        ("Daily activities", "hours, codes, depths per day"),
        ("Access labels", "a tier on every record, sealed by a hash manifest"),
    ], TEAL, TEAL_SOFT)
    text(s, 3.72, mid - 0.42, 0.42, 0.3, "K1", size=10, bold=True, color=TEAL, align=PP_ALIGN.CENTER)
    arrow(s, 3.74, mid, 4.0, mid)
    stage(4.03, 1.95, "2", "Stores", "Hung", [
        ("PostgreSQL + pgvector", "1,470 passages, search vectors, question log"),
        ("Neo4j graph", "206 well facts, 161 daily events"),
        ("Hosted on Hung's Mac", "shared over Tailscale until a server exists"),
    ], TEAL, TEAL_SOFT)
    arrow(s, 6.02, mid, 6.28, mid)

    # Engine: the coordinator in front of four lanes (graphrag/coordinator.py, lanes.py, rbac.py).
    x, w = 6.31, 3.95
    box(s, x, top, w, hh, fill=AMBER_SOFT, radius=0.05)
    badge(s, x + 0.15, top + 0.17, 0.4, "3", fill=AMBER, size=13)
    text(s, x + 0.63, top + 0.12, w - 0.7, 0.4, [[("Answering engine", {"bold": True, "color": INK, "size": 15})]])
    text(s, x + 0.63, top + 0.45, w - 0.7, 0.3, "Tri", size=11, color=AMBER, bold=True)

    def chip(cy, label, cx=None, cw=None, fill=WHITE, color=INK, bold=False, tag=None):
        cx = x + 0.13 if cx is None else cx
        cw = w - 0.26 if cw is None else cw
        c = box(s, cx, cy, cw, 0.38, fill=fill, radius=0.2)
        runs = [(label, {"bold": bold})]
        if tag:
            runs.append(("   " + tag, {"bold": True, "color": AMBER, "size": 9.5}))
        text(s, 0, 0, 0, 0, [runs], size=11, color=color, align=PP_ALIGN.CENTER,
             anchor=MSO_ANCHOR.MIDDLE, margin=0.03, shape=c)

    y0, pitch = top + 0.9, 0.45
    chip(y0, "Role filter, before any search or prompt", fill=INK, color=WHITE, bold=True)
    chip(y0 + pitch, "Frame the question", tag="MODEL CALL 1")
    chip(y0 + 2 * pitch, "Route in code: well, dates, kind")
    lane_w = (w - 0.26 - 0.08) / 2
    for i, lane in enumerate(["Passages", "Well facts", "Events: totals", "Reasoning: causes"]):
        chip(y0 + (3 + i // 2) * pitch, lane, cx=x + 0.13 + (i % 2) * (lane_w + 0.08), cw=lane_w,
             color=AMBER, bold=True)
    chip(y0 + 5 * pitch, "Total computed in code, or answer", tag="MODEL CALL 2")
    chip(y0 + 6 * pitch, "Code checks every value and citation")
    text(s, x + 0.13, y0 + 7 * pitch - 0.02, w - 0.26, 0.3, "Nothing found: “not stated”, with the closest passages",
         size=9.5, color=MUTED, align=PP_ALIGN.CENTER)
    arrow(s, 10.29, mid, 10.55, mid)

    stage(10.58, 2.25, "4", "API + web app", "Tri, Hung", [
        ("FastAPI", "role on every request; logs questions and marks"),
        ("Web app", "answer, evidence, the PDF page"),
        ("One command", "Docker Compose: proxy, API, stores"),
    ], INK, SOFT)

    # Model server, under the engine.
    m = box(s, x, top + hh + 0.15, w, 0.5, fill=WHITE, line=AMBER, radius=0.25, lw=1.0)
    text(s, 0, 0, 0, 0, [[("Model server  ", {"bold": True, "color": INK}),
                          ("Qwen3-8B / 4B on llama.cpp; OpenRouter on public data only", {})]],
         size=10.5, color=MUTED, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE, margin=0.05, shape=m)
    arrow(s, x + w / 2, top + hh + 0.15, x + w / 2, top + hh + 0.01, color=AMBER, width=1.25)
    text(s, 0.5, top + hh + 0.22, 5.6, 0.4,
         "Parts run on 5 wells, 302 pages (report package demo-v3)", size=11, color=MUTED)
    footer(s, 4)
    s.notes_slide.notes_text_frame.text = (
        "About 60 seconds. Khai's reader turns the PDFs into a versioned package (K1): passages, tables, daily "
        "activities, and an access label on every record. Hung's stores hold it: PostgreSQL with search vectors "
        "and the question log, Neo4j with the well facts and daily events, on Hung's Mac over Tailscale for now. "
        "Tri's engine filters by role first, makes one call to frame the question, routes it in code to one of four "
        "lanes, and either computes the result in code or makes one answer call; code checks every value and "
        "citation. FastAPI checks the role on every request and logs questions; the web app shows the answer with "
        "its evidence and the PDF page. Models are open and run by the team.")


def slide_results(prs):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    background(s, WHITE)
    title(s, "Results: right when it answers, honest when it cannot",
          "Measured on 119 factual & event questions, Qwen3-8B (+20/20 on reasoning probe)")
    cards = [
        ("96.6%", "correct when it answers", "86 of 89 answered", TEAL),
        ("100%", "of answers cite their source", "89 of 89 checked in code", TEAL),
        ("2.5%", "silent wrong numbers", "3 of 119; the risk to cut next", AMBER),
        ("85.7%", "correct overall", "102 of 119; 30 times it said “not found”", INK),
    ]
    for i, (num, lab, sub, col) in enumerate(cards):
        cx, cy = 0.6 + (i % 2) * 3.55, 1.95 + (i // 2) * 2.25
        box(s, cx, cy, 3.35, 2.05, fill=SOFT, radius=0.06)
        text(s, cx + 0.25, cy + 0.15, 3.0, 0.9, num, size=44, bold=True, color=col)
        text(s, cx + 0.25, cy + 1.0, 3.0, 1.0, [[(lab, {"bold": True, "color": INK, "size": 15})], [(sub, {})]],
             size=12, color=MUTED)

    # Right: reading the PDFs, before and after.
    rx = 8.05
    text(s, rx, 1.95, 4.7, 0.35, "READING THE PDFs: BEFORE → NOW", size=12, bold=True, color=TEAL)
    bars = [
        ("Table numbers read exactly", 178, 401, 401, 401, "178 → 401 of 401 · blind-verified vs. PDF"),
        ("Daily rows kept across page breaks", 47, 101, 101, 101, "47 → 101 of 101 · blind-verified vs. PDF"),
    ]
    by = 2.45
    for lab, b0, d0, b1, d1, val in bars:
        text(s, rx, by, 4.7, 0.3, [[(lab, {"bold": True, "color": INK})], ], size=13)
        text(s, rx, by + 0.3, 4.7, 0.3, val, size=12, color=MUTED)
        for j, (v, d, col, tag) in enumerate([(b0, d0, ICE, "before"), (b1, d1, TEAL, "now")]):
            yy = by + 0.68 + j * 0.3
            box(s, rx, yy, 3.9, 0.2, fill=SOFT)
            box(s, rx, yy, 3.9 * v / d, 0.2, fill=col)
            text(s, rx + 4.0, yy - 0.06, 0.7, 0.3, tag, size=11, color=TEAL if j else MUTED, bold=bool(j))
        by += 1.45
    box(s, rx, 5.4, 4.65, 0.75, fill=INK, radius=0.12)
    text(s, rx + 0.2, 5.4, 4.3, 0.75, [[("0 records leaked ", {"bold": True, "color": AMBER, "size": 18}),
                                         ("across roles, in engine and API", {})]],
         size=13, color=WHITE, anchor=MSO_ANCHOR.MIDDLE)
    text(s, 0.6, 6.48, 12.1, 0.4,
         "All questions so far are written by the team, not by drilling experts; they are not expert validation.",
         size=11, color=MUTED)
    footer(s, 5)
    s.notes_slide.notes_text_frame.text = (
        "About 50 seconds. The headline is trust: on 119 factual and event-total questions, when the system answers "
        "it is right 96.6% of the time (95% Wilson CI: 90.5% to 98.8%) and every answer is cited; when it does not "
        "know it says so. Overall is 102 of 119 (101 of 119 under exact-integer rescoring), plus 20 of 20 on a "
        "separate reasoning probe. The number to cut next is the 2.5% of silent wrong values. Reading the PDFs is "
        "now exact on the blind human-verified demo set. Caveat: the questions are the team's own, not experts'.")


def slide_asks(prs):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    background(s, WHITE)
    title(s, "Since 25 November: what the advisors asked for", "Five requests, each with a record in the repository")
    rows = [
        ("Evaluation as a main part", "42 blind PDF cases; judge & confidence-interval harness built; awaits VPI expert grading", "Partly"),
        ("Security by design", "Role filter before search in engine and API, 0 leaks; databases still to store the labels", "Partly"),
        ("Written acceptance criteria", "Answering: 10 of 10 gates met; reading: gates written; stores: still to write", "Partly"),
        ("Why this tool, not that", "Selection rationale for every tool and model; licence check, no AGPL code shipped", "Done"),
        ("Plug-and-play comparison", "Swap models or pipeline steps with one setting; paired statistical tests", "Done"),
    ]
    for i, (head, body, status) in enumerate(rows):
        y = 1.95 + i * 0.92
        box(s, 0.6, y, 12.1, 0.78, fill=SOFT, radius=0.12)
        badge(s, 0.8, y + 0.16, 0.46, str(i + 1), fill=INK, size=13)
        text(s, 1.45, y, 3.4, 0.78, head, size=16, bold=True, color=INK, anchor=MSO_ANCHOR.MIDDLE)
        text(s, 4.85, y, 6.3, 0.78, body, size=13, color=MUTED, anchor=MSO_ANCHOR.MIDDLE)
        col, soft = (GREEN, GREEN_SOFT) if status == "Done" else (AMBER, AMBER_SOFT)
        p = box(s, 11.35, y + 0.2, 1.15, 0.38, fill=soft, line=col, radius=0.5, lw=1.0)
        text(s, 0, 0, 0, 0, [[(status, {"bold": True})]], size=12, color=col,
             align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE, shape=p)
    footer(s, 6)
    s.notes_slide.notes_text_frame.text = (
        "About 40 seconds. On 25 November Dr. Dung asked the team to slow down on features and make these five "
        "things first-class. Tool rationale and plug-and-play comparison are done; evaluation, security, and "
        "acceptance criteria have the reader, engine, and API parts built and wait on VPI experts or the store side.")


def slide_next(prs):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    background(s, INK)
    title(s, "What is left, and what the team needs", dark=True)

    text(s, 0.6, 1.5, 5.4, 0.35, "STILL OPEN", size=12, bold=True, color=ICE)
    gaps = [
        ("No expert questions yet", "every test set is the team's own"),
        ("One report family", "new report layouts: 3 of 8 read cleanly"),
        ("No 24/7 server or GPU", "experts cannot use the app; model reruns wait"),
        ("Labels not in the databases", "the role filter runs in engine and API only"),
    ]
    for i, (head, body) in enumerate(gaps):
        y = 2.0 + i * 1.08
        box(s, 0.6, y + 0.08, 0.16, 0.16, fill=AMBER, shape=MSO_SHAPE.OVAL)
        text(s, 0.95, y, 4.9, 1.0, [[(head, {"bold": True, "color": WHITE, "size": 17})], [(body, {})]],
             size=13, color=ICE)

    text(s, 6.6, 1.5, 6.1, 0.35, "THE TEAM ASKS", size=12, bold=True, color=AMBER)
    asks = [
        ("1", "Approve the compute budget", "5 million VND (about US$190) for 3 months: a 24/7 server for experts and a rented GPU by the hour"),
        ("2", "Name 1–2 VPI drilling engineers", "and VPI's rules for who may see what; their questions become the first real test"),
    ]
    for i, (n, head, body) in enumerate(asks):
        y = 2.0 + i * 1.6
        box(s, 6.6, y, 6.1, 1.4, fill=INK_2, radius=0.08)
        badge(s, 6.85, y + 0.25, 0.6, n, fill=AMBER, size=18)
        text(s, 7.7, y + 0.18, 4.8, 1.3, [[(head, {"bold": True, "color": WHITE, "size": 18})], [(body, {})]],
             size=13, color=ICE, spacing=2)
    text(s, 6.6, 5.35, 6.1, 0.8, [
        [("Team next: ", {"bold": True, "color": WHITE}),
         ("store the access labels in the databases, add one end-to-end test across all four parts, "
          "and rerun the model tests on the new report package.", {})]], size=13, color=ICE)
    footer(s, 7, dark=True)
    s.notes_slide.notes_text_frame.text = (
        "About 40 seconds. Be plain about the gaps. The two asks unblock most of them: the budget gives the experts "
        "a server and the team a GPU; the expert names give the first real test set.")


def main():
    rig = prepare_assets()
    prs = Presentation()
    prs.slide_width, prs.slide_height = Emu(int(Inches(W))), Emu(int(Inches(H)))
    slide_title(prs, rig)
    slide_problem(prs)
    slide_product(prs, ASSETS / "app_calculated.jpg")
    slide_architecture(prs)
    slide_results(prs)
    slide_asks(prs)
    slide_next(prs)
    prs.core_properties.title = "GraphRAG for drilling reports: status, 9 December 2026"
    prs.core_properties.author = "Thai Huu Tri, Nguyen Le Hung, Tran Quang Khai"
    prs.save(OUT)
    print(f"wrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
