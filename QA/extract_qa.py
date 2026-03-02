#!/usr/bin/env python3
"""
USMLE QA PDF → JSON extractor v5
川の流れ方式: 全テキスト行を読み順 (page, col, y) で一括処理。
テーブルは画像としてレンダリング（HTML解析を廃止）。
"""

import json
import os
import re
import sys
from datetime import datetime, timezone
from io import BytesIO

import fitz  # PyMuPDF

PDF_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "QA.pdf")
OUTPUT_JSON = os.path.join(os.path.dirname(os.path.abspath(__file__)), "qa_data.json")
IMAGES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "images")

# ---------------------------------------------------------------------------
# Parity-aware column bounds (even/odd 1-indexed pages)
# ---------------------------------------------------------------------------
COL_BOUNDS = {
    "even": {"L": (38, 269), "R": (290, 521), "split": 280},
    "odd":  {"L": (73, 304), "R": (325, 556), "split": 315},
}
PAGE_TOP = {"even": 65, "odd": 65}
PAGE_BOTTOM = 745.2

CHAPTERS = [
    (1, "Behavioral Science", 1, "General Principles", 4, 17),
    (2, "Biochemistry", 1, "General Principles", 18, 53),
    (3, "Embryology", 1, "General Principles", 54, 71),
    (4, "Microbiology", 1, "General Principles", 72, 101),
    (5, "Immunology", 1, "General Principles", 102, 123),
    (6, "Pathology", 1, "General Principles", 124, 141),
    (7, "Pharmacology", 1, "General Principles", 142, 161),
    (8, "Cardiovascular", 2, "Organ Systems", 162, 197),
    (9, "Endocrine", 2, "Organ Systems", 198, 233),
    (10, "Gastrointestinal", 2, "Organ Systems", 234, 271),
    (11, "Hematology-Oncology", 2, "Organ Systems", 272, 307),
    (12, "Musculoskeletal", 2, "Organ Systems", 308, 339),
    (13, "Neurology", 2, "Organ Systems", 340, 363),
    (14, "Psychiatry", 2, "Organ Systems", 364, 379),
    (15, "Renal", 2, "Organ Systems", 380, 415),
    (16, "Reproductive", 2, "Organ Systems", 416, 451),
    (17, "Respiratory", 2, "Organ Systems", 452, 487),
]

CHAPTER_NAMES = {c[1] for c in CHAPTERS}

# Symbol font → Unicode mapping
SYMBOL_FONT_MAP = {
    '#': 'α',
    'a': 'α', 'b': 'β', 'g': 'γ', 'd': 'δ', 'e': 'ε',
    'z': 'ζ', 'h': 'η', 'q': 'θ', 'i': 'ι', 'k': 'κ',
    'l': 'λ', 'm': 'μ', 'n': 'ν', 'x': 'ξ', 'o': 'ο',
    'p': 'π', 'r': 'ρ', 's': 'σ', 't': 'τ', 'u': 'υ',
    'f': 'φ', 'c': 'χ', 'y': 'ψ', 'w': 'ω',
    'j': 'ϕ', 'v': 'ϖ',
    'A': 'Α', 'B': 'Β', 'G': 'Γ', 'D': 'Δ', 'E': 'Ε',
    'Z': 'Ζ', 'H': 'Η', 'Q': 'Θ', 'I': 'Ι', 'K': 'Κ',
    'L': 'Λ', 'M': 'Μ', 'N': 'Ν', 'X': 'Ξ', 'O': 'Ο',
    'P': 'Π', 'R': 'Ρ', 'S': 'Σ', 'T': 'Τ', 'U': 'Υ',
    'F': 'Φ', 'C': 'Χ', 'Y': 'Ψ', 'W': 'Ω',
}

# Ligature normalization
LIGATURE_MAP = {
    '\ufb01': 'fi',  # ﬁ
    '\ufb02': 'fl',  # ﬂ
    '\ufb00': 'ff',
    '\ufb03': 'ffi',
    '\ufb04': 'ffl',
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def page_parity(page_1idx):
    """Return 'even' or 'odd' for a 1-indexed page number."""
    return "even" if page_1idx % 2 == 0 else "odd"


def get_col_bounds(page_1idx):
    """Return column bounds dict for a page."""
    return COL_BOUNDS[page_parity(page_1idx)]


def get_page_top(page_1idx):
    return PAGE_TOP[page_parity(page_1idx)]


def _map_symbol_font(text):
    return ''.join(SYMBOL_FONT_MAP.get(ch, ch) for ch in text)


def fix_ligatures(text):
    for lig, repl in LIGATURE_MAP.items():
        text = text.replace(lig, repl)
    return text


def clean_text(text):
    """Remove headers, footers, page numbers, annotations, artifacts, and ligatures."""
    text = fix_ligatures(text)
    lines = text.split("\n")
    cleaned = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            cleaned.append("")
            continue
        if stripped in ("HIGH-YIELD PRINCIPLES", "HIGH-YIELD SYSTEMS"):
            continue
        if re.match(r"^Section\s+(I{1,3}|IV|V):", stripped):
            continue
        if re.match(r"^Chapter\s*\d*\s*:", stripped):
            continue
        if re.match(r"^\d{1,3}$", stripped):
            continue
        if re.match(r"^CHAPTER\s+\d+$", stripped):
            continue
        if stripped in CHAPTER_NAMES:
            continue
        if stripped in ("\x0c", chr(12)):
            continue
        if stripped.startswith("Reproduced, with permission"):
            continue
        if stripped.startswith("Courtesy of"):
            continue
        if stripped == "QUESTIONS":
            continue
        if re.match(r"^AN\s*S\s*W\s*E\s*R\s*S$", stripped):
            continue
        if stripped == "ANSWERS":
            continue
        if stripped == "Answers":
            continue
        if re.match(r"^•\s*Answers?$", stripped):
            continue
        if re.match(r"^Chapter\s+\d+.*Answers?", stripped):
            continue
        if re.match(r"^Section\s+(I{1,3}|IV|V)\s*$", stripped):
            continue
        if re.match(r"^[A-Z][a-z]+-?[A-Z]?[a-z]*$", stripped) and stripped in CHAPTER_NAMES:
            continue
        if re.match(r"^Figure\s+\d+[-–]\d+", stripped):
            continue
        if re.search(r'[\x00-\x1f]', stripped) and ('Chapter' in stripped or 'Section' in stripped):
            continue
        if re.match(r"^•\s*Questions?$", stripped):
            continue
        if re.match(r"^(Control and Prevention|and Prevention)\b", stripped):
            continue
        if "•" in stripped and ("Questions" in stripped or "Answers" in stripped):
            continue
        if re.match(r"^\(?(Reproduced|Courtesy|Used)\b", stripped) and (
            "permission" in stripped.lower() or "courtesy" in stripped.lower()
        ):
            continue
        cleaned.append(line)
    return "\n".join(cleaned)


def join_hyphenated(text):
    return re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", text)


def normalize(text):
    text = join_hyphenated(text)
    text = re.sub(r"\n(?!\n)", " ", text)
    text = re.sub(r"  +", " ", text)
    return text.strip()


# ---------------------------------------------------------------------------
# 川の流れ: extract all text lines in reading order
# ---------------------------------------------------------------------------

def extract_lines_reading_order(doc, start_page_1, end_page_1):
    """Extract all text lines across pages in reading order.

    Returns list of dicts:
      {page_0idx, page_1idx, col, col_order, y, y_bottom, text, bbox}
    sorted by (page, col_order, y).
    """
    lines = []
    for page_1idx in range(start_page_1, end_page_1 + 1):
        page_0idx = page_1idx - 1
        page = doc[page_0idx]
        parity = page_parity(page_1idx)
        bounds = COL_BOUNDS[parity]
        top = PAGE_TOP[parity]

        blocks = page.get_text("dict")["blocks"]
        for block in blocks:
            if block.get("type") != 0:
                continue
            for line in block.get("lines", []):
                bbox = line["bbox"]
                # Filter header/footer
                if bbox[1] < top or bbox[3] > PAGE_BOTTOM:
                    continue

                # Build text with symbol font mapping + ligature fix
                text = ""
                for span in line.get("spans", []):
                    font_name = span.get("font", "")
                    span_text = span["text"]
                    if "Symbol" in font_name:
                        span_text = _map_symbol_font(span_text)
                    text += span_text
                text = fix_ligatures(text.strip())
                if not text:
                    continue

                # Determine column
                x_center = (bbox[0] + bbox[2]) / 2
                if x_center < bounds["split"]:
                    col = "L"
                    col_order = 0
                else:
                    col = "R"
                    col_order = 1

                lines.append({
                    "page_0idx": page_0idx,
                    "page_1idx": page_1idx,
                    "col": col,
                    "col_order": col_order,
                    "y": bbox[1],
                    "y_bottom": bbox[3],
                    "text": text,
                    "bbox": bbox,
                })

    lines.sort(key=lambda x: (x["page_0idx"], x["col_order"], x["y"]))
    return lines


# ---------------------------------------------------------------------------
# Stream parser: questions, choices, and gap detection
# ---------------------------------------------------------------------------

def parse_question_stream(lines):
    """Walk lines in reading order, detect questions and choice (A) positions.

    Returns list of dicts:
      {qnum, text_lines, last_text_line, choice_a_line, choices_text, all_lines}
    """
    questions = []
    current_q = None
    in_choices = False
    current_choice_letter = None

    Q_RE = re.compile(r"^(\d{1,3})\.\s+")
    CHOICE_A_RE = re.compile(r"^\(A\)\s")
    CHOICE_RE = re.compile(r"^\(([A-G])\)\s")

    for line in lines:
        text = line["text"]

        # Check for new question start
        m_q = Q_RE.match(text)
        if m_q:
            qnum = int(m_q.group(1))
            # Save previous question
            if current_q is not None:
                questions.append(current_q)

            first_text = text[m_q.end():]
            current_q = {
                "qnum": qnum,
                "q_text_parts": [first_text],
                "q_text_lines": [line],
                "last_text_line": line,
                "last_qmark_line": line if "?" in first_text else None,
                "choice_a_line": None,
                "choices": {},
                "all_lines": [line],
            }
            in_choices = False
            current_choice_letter = None
            continue

        if current_q is None:
            continue

        current_q["all_lines"].append(line)

        # Check for choice (A) — marks end of question text
        m_ca = CHOICE_A_RE.match(text)
        if m_ca and not in_choices:
            in_choices = True
            current_q["choice_a_line"] = line
            current_choice_letter = "A"
            current_q["choices"]["A"] = text[m_ca.end():]
            continue

        # Check for other choices
        m_c = CHOICE_RE.match(text)
        if m_c and in_choices:
            letter = m_c.group(1)
            current_choice_letter = letter
            current_q["choices"][letter] = text[m_c.end():]
            continue

        # Continuation line
        if in_choices and current_choice_letter:
            current_q["choices"][current_choice_letter] += " " + text
        elif not in_choices:
            current_q["q_text_parts"].append(text)
            current_q["q_text_lines"].append(line)
            current_q["last_text_line"] = line
            if "?" in text:
                current_q["last_qmark_line"] = line

    # Don't forget last question
    if current_q is not None:
        questions.append(current_q)

    return questions


# ---------------------------------------------------------------------------
# Image rendering — カラム全幅 × ?行下端〜(A)行上端
# ---------------------------------------------------------------------------

RENDER_DPI = 200
BLANK_THRESHOLD = 0.98
MIN_IMAGE_BYTES = 2000  # PNG < 2KB is effectively blank


def is_blank_image(pix, threshold=BLANK_THRESHOLD):
    """Check if a pixmap is mostly blank (white)."""
    samples = pix.samples
    total = len(samples)
    if total == 0:
        return True
    white_count = samples.count(255)
    return (white_count / total) > threshold


def render_column_region(page, clip_rect):
    """Render a page region to PNG bytes. Returns None if blank."""
    clip = fitz.Rect(clip_rect) & page.rect
    if clip.width < 20 or clip.height < 20:
        return None
    scale = RENDER_DPI / 72.0
    mat = fitz.Matrix(scale, scale)
    pix = page.get_pixmap(matrix=mat, clip=clip)
    if is_blank_image(pix):
        return None
    png_bytes = pix.tobytes("png")
    if len(png_bytes) < MIN_IMAGE_BYTES:
        return None
    return png_bytes


def render_question_media(doc, qmark_line, choice_a_line, margin=3):
    """Render region between ?-line bottom and (A)-line top at column full width.

    Handles same-column, cross-column, and cross-page cases.
    Each segment is rendered at column full width and blank-checked.
    Returns list of (bytes, "png") tuples (non-blank segments only).
    """
    if qmark_line is None or choice_a_line is None:
        return []

    p_qm = qmark_line["page_0idx"]
    p_ca = choice_a_line["page_0idx"]
    col_qm = qmark_line["col_order"]
    col_ca = choice_a_line["col_order"]
    y_start = qmark_line["y_bottom"] + margin
    y_end = choice_a_line["y"] - margin

    results = []

    # Build list of (page_0, col_letter, y_top, y_bot) segments to render
    segments = []

    if p_qm == p_ca and col_qm == col_ca:
        # Same column, same page
        segments.append((p_qm, qmark_line["col"], y_start, y_end))

    elif p_qm == p_ca and col_qm < col_ca:
        # Cross column on same page (L → R)
        segments.append((p_qm, "L", y_start, PAGE_BOTTOM))
        page_1 = p_ca + 1
        segments.append((p_ca, "R", get_page_top(page_1), y_end))

    else:
        # Cross page (possibly also cross column)
        page_1_qm = qmark_line["page_1idx"]
        page_1_ca = choice_a_line["page_1idx"]

        # Remainder of qmark page, starting column
        segments.append((p_qm, qmark_line["col"], y_start, PAGE_BOTTOM))
        # If qmark was in L column, also get R column of same page
        if col_qm == 0:
            segments.append((p_qm, "R", get_page_top(page_1_qm), PAGE_BOTTOM))

        # Full intermediate pages (both columns)
        for p0 in range(p_qm + 1, p_ca):
            p1 = p0 + 1
            segments.append((p0, "L", get_page_top(p1), PAGE_BOTTOM))
            segments.append((p0, "R", get_page_top(p1), PAGE_BOTTOM))

        # Choice page: up to choice (A)
        if col_ca == 1:
            # Choice in R → render L column first
            segments.append((p_ca, "L", get_page_top(page_1_ca), PAGE_BOTTOM))
        segments.append((p_ca, choice_a_line["col"], get_page_top(page_1_ca), y_end))

    for page_0, col_letter, y_top, y_bot in segments:
        page = doc[page_0]
        page_1 = page_0 + 1
        bounds = get_col_bounds(page_1)
        x0, x1 = bounds[col_letter]

        y_top = max(y_top, get_page_top(page_1))
        y_bot = min(y_bot, PAGE_BOTTOM)
        if y_bot - y_top < 20:
            continue

        clip = fitz.Rect(x0, y_top, x1, y_bot)
        rendered = render_column_region(page, clip)
        if rendered:
            results.append((rendered, "png"))

    return results


# ---------------------------------------------------------------------------
# Answer parsing (from answer section lines)
# ---------------------------------------------------------------------------

def extract_answer_text(doc, answers_page_0, end_page_1):
    """Extract answer section text using reading-order lines."""
    lines = extract_lines_reading_order(doc, answers_page_0 + 1, end_page_1)
    parts = []
    for line in lines:
        parts.append(line["text"])
    return "\n".join(parts)


def parse_answers(a_text):
    """Parse answers from the answers section text."""
    a_text = fix_ligatures(a_text)
    a_starts = list(
        re.finditer(r"(\d{1,3})\.\s+The correct answer is ([A-G])\.", a_text)
    )
    answers = {}
    for i, m in enumerate(a_starts):
        a_num = int(m.group(1))
        correct = m.group(2)
        start = m.end()
        end = a_starts[i + 1].start() if i + 1 < len(a_starts) else len(a_text)
        body = a_text[start:end]

        inc_matches = list(re.finditer(r"Answer\s+([A-G])\s+is\s+incorrect\.", body))
        if inc_matches:
            explanation = normalize(body[: inc_matches[0].start()])
            incorrect = []
            for j, im in enumerate(inc_matches):
                letter = im.group(1)
                ie_start = im.end()
                ie_end = (
                    inc_matches[j + 1].start()
                    if j + 1 < len(inc_matches)
                    else len(body)
                )
                inc_text = normalize(body[ie_start:ie_end])
                incorrect.append({"letter": letter, "text": inc_text})
        else:
            explanation = normalize(body)
            incorrect = []

        answers[a_num] = {
            "correct_answer": correct,
            "explanation": explanation,
            "incorrect_explanations": incorrect,
        }
    return answers


# ---------------------------------------------------------------------------
# Find ANSWERS page boundary
# ---------------------------------------------------------------------------

def find_answers_start_page(doc, start_page_1, end_page_1):
    """Find 0-indexed page where ANSWERS section begins."""
    for p in range(start_page_1 - 1, end_page_1):
        text = doc[p].get_text()
        if re.search(r"AN\s*S\s*W\s*E\s*R\s*S", text):
            return p
    return end_page_1


# ---------------------------------------------------------------------------
# Chapter processing
# ---------------------------------------------------------------------------

_IMAGE_REF_RE = re.compile(
    r"(shown in the (?:image|photograph|figure|x-ray|picture)"
    r"|pictured (?:below|above)"
    r"|(?:image|photograph|figure|x-ray|picture) (?:below|above|shown)"
    r"|see (?:the )?(?:image|figure|photograph)"
    r"|(?:is |are )?(?:pictured|shown|illustrated|depicted|presented|seen) (?:below|above|here))",
    re.I,
)

# Minimum gap between ?-line bottom and (A)-line top to consider image
MIN_GAP_FOR_IMAGE = 30  # points


def process_chapter(doc, ch_num, ch_name, section, section_name, start_page, end_page):
    """Process one chapter using 川の流れ方式.

    For each question:
      - Render カラム全幅 × (?行下端 〜 (A)行上端) if gap >= MIN_GAP_FOR_IMAGE
      - Blank check rejects empty regions
    """
    print(f"\n--- Ch{ch_num}: {ch_name} (p{start_page}-{end_page}) ---")

    # 1. Find ANSWERS boundary
    answers_page_0 = find_answers_start_page(doc, start_page, end_page)
    print(f"  ANSWERS page: {answers_page_0 + 1}")

    # 2. Extract Q section lines in reading order
    q_lines = extract_lines_reading_order(doc, start_page, answers_page_0)
    q_lines = [l for l in q_lines
                if not re.match(r"^Q\s*U\s*E\s*S\s*T\s*I\s*O\s*N\s*S$", l["text"])
                and not re.match(r"^\d{1,3}\.\s+The correct answer is", l["text"])]

    # 3. Parse question stream
    q_stream = parse_question_stream(q_lines)
    print(f"  Questions found in stream: {len(q_stream)}")

    # 4. Build results with images
    os.makedirs(IMAGES_DIR, exist_ok=True)
    img_count = 0

    results = []
    for qs in q_stream:
        qnum = qs["qnum"]

        # Build question text
        q_text_raw = " ".join(qs["q_text_parts"])
        q_text_raw = fix_ligatures(q_text_raw)
        q_text_final = normalize(q_text_raw)

        # Truncate at last "?" to remove trailing figure labels
        last_q_mark = q_text_final.rfind("?")
        if last_q_mark >= 0 and last_q_mark > len(q_text_final) * 0.3:
            q_text_final = q_text_final[: last_q_mark + 1]

        # Build choices
        choices = []
        for letter in sorted(qs["choices"].keys()):
            choice_text = normalize(fix_ligatures(qs["choices"][letter]))
            ans_leak = re.search(r"The correct answer is [A-G]\.", choice_text)
            if ans_leak:
                choice_text = choice_text[:ans_leak.start()].strip()
            choices.append({"letter": letter, "text": choice_text})

        # --- Image: render ?行下端 〜 (A)行上端, カラム全幅 ---
        img_paths = []
        qmark_line = qs["last_qmark_line"]
        choice_a_line = qs["choice_a_line"]

        if qmark_line and choice_a_line:
            # Calculate effective gap (considering cross-col/page)
            p_qm = qmark_line["page_0idx"]
            p_ca = choice_a_line["page_0idx"]
            col_qm = qmark_line["col_order"]
            col_ca = choice_a_line["col_order"]

            if p_qm == p_ca and col_qm == col_ca:
                gap = choice_a_line["y"] - qmark_line["y_bottom"]
            elif p_qm == p_ca and col_qm < col_ca:
                gap = (PAGE_BOTTOM - qmark_line["y_bottom"]) + \
                      (choice_a_line["y"] - get_page_top(choice_a_line["page_1idx"]))
            else:
                gap = 999  # cross-page always has media

            if gap >= MIN_GAP_FOR_IMAGE:
                rendered = render_question_media(doc, qmark_line, choice_a_line)
                for idx, (img_bytes, ext) in enumerate(rendered):
                    suffix = f"_{idx + 1}" if idx > 0 else ""
                    filename = f"ch{ch_num}_q{qnum}{suffix}.{ext}"
                    filepath = os.path.join(IMAGES_DIR, filename)
                    with open(filepath, "wb") as f:
                        f.write(img_bytes)
                    img_paths.append(f"images/{filename}")
                img_count += len(img_paths)

        results.append({
            "id": f"ch{ch_num}_q{qnum}",
            "section": section,
            "section_name": section_name,
            "chapter": ch_num,
            "chapter_name": ch_name,
            "question_number": qnum,
            "question_text": q_text_final,
            "choices": choices,
            "correct_answer": "",
            "explanation": "",
            "incorrect_explanations": [],
            "images": img_paths,
            "has_image": len(img_paths) > 0,
        })

    # 5. Parse answers
    a_text = extract_answer_text(doc, answers_page_0, end_page)
    a_clean = clean_text(a_text)
    answers = parse_answers(a_clean)

    # 6. Merge answers into results
    for r in results:
        qn = r["question_number"]
        ans = answers.get(qn, {})
        r["correct_answer"] = ans.get("correct_answer", "")
        r["explanation"] = ans.get("explanation", "")
        r["incorrect_explanations"] = ans.get("incorrect_explanations", [])

    q_set = set(r["question_number"] for r in results)
    a_set = set(answers.keys())
    if q_set - a_set:
        print(f"  WARN: Q without A: {sorted(q_set - a_set)}")
    if a_set - q_set:
        print(f"  WARN: A without Q: {sorted(a_set - q_set)}")

    img_total = sum(1 for r in results if r["has_image"])
    print(f"  Q={len(results)}, A={len(answers)}, images={img_total}")
    return results


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    print("=" * 60)
    print("USMLE QA PDF Extractor v5")
    print("  川の流れ方式 + テーブル画像化")
    print("=" * 60)

    if not os.path.exists(PDF_PATH):
        print(f"ERROR: PDF not found: {PDF_PATH}")
        sys.exit(1)

    doc = fitz.open(PDF_PATH)
    print(f"PDF: {len(doc)} pages")
    os.makedirs(IMAGES_DIR, exist_ok=True)

    # Clear old images
    for f in os.listdir(IMAGES_DIR):
        os.remove(os.path.join(IMAGES_DIR, f))

    all_questions = []
    for ch_num, ch_name, section, section_name, sp, ep in CHAPTERS:
        results = process_chapter(doc, ch_num, ch_name, section, section_name, sp, ep)
        all_questions.extend(results)

    doc.close()

    output = {
        "metadata": {
            "source": "USMLE QA PDF",
            "extracted_at": datetime.now(timezone.utc).isoformat(),
            "total_questions": len(all_questions),
            "version": "5.0",
        },
        "questions": all_questions,
    }

    with open(OUTPUT_JSON, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)

    # --- Summary ---
    print("\n" + "=" * 60)
    print("SUMMARY")
    print("=" * 60)
    total = len(all_questions)
    with_img = sum(1 for q in all_questions if q["has_image"])
    with_ans = sum(1 for q in all_questions if q["correct_answer"])
    with_exp = sum(1 for q in all_questions if q["explanation"])
    with_2ch = sum(1 for q in all_questions if len(q["choices"]) >= 2)

    print(f"Total:       {total}")
    print(f"With answer: {with_ans}")
    print(f"With expl:   {with_exp}")
    print(f"With >=2 ch: {with_2ch}")
    print(f"With image:  {with_img}")

    print(f"\nPer chapter:")
    for ch_num, ch_name, *_ in CHAPTERS:
        ch_qs = [q for q in all_questions if q["chapter"] == ch_num]
        nc = sum(1 for q in ch_qs if len(q["choices"]) >= 2)
        ni = sum(1 for q in ch_qs if q["has_image"])
        print(f"  Ch{ch_num:2d} {ch_name:25s}: {len(ch_qs):3d}Q {nc:3d}ch {ni:2d}i")

    # --- Validation ---
    print(f"\n{'=' * 60}")
    print("VALIDATION")
    print("=" * 60)

    ends_with_q = sum(1 for q in all_questions if q["question_text"].rstrip().endswith("?"))
    pct_q = ends_with_q * 100 // total if total else 0
    print(f"  Ends with '?':          {ends_with_q}/{total} ({pct_q}%)")

    chapter_in_qtext = sum(1 for q in all_questions if "Chapter" in q["question_text"])
    chapter_in_expl = sum(1 for q in all_questions if "Chapter" in q["explanation"])
    print(f"  'Chapter' in Q text:    {chapter_in_qtext}")
    print(f"  'Chapter' in expl:      {chapter_in_expl}")

    # Ligature check
    lig_count = 0
    for q in all_questions:
        for lig in LIGATURE_MAP:
            if lig in q["question_text"] or lig in q["explanation"]:
                lig_count += 1
                break
            for c in q["choices"]:
                if lig in c["text"]:
                    lig_count += 1
                    break
    print(f"  Ligature chars:         {lig_count}")

    choice_mismatch = 0
    for q in all_questions:
        choice_letters = set(c["letter"] for c in q["choices"])
        answer_letters = set()
        if q["correct_answer"]:
            answer_letters.add(q["correct_answer"])
        for ie in q.get("incorrect_explanations", []):
            answer_letters.add(ie["letter"])
        if choice_letters and answer_letters and choice_letters != answer_letters:
            choice_mismatch += 1
    print(f"  Choice/answer mismatch: {choice_mismatch}")

    no_choices = [q["id"] for q in all_questions if len(q["choices"]) < 2]
    no_answer = [q["id"] for q in all_questions if not q["correct_answer"]]
    no_expl = [q["id"] for q in all_questions if not q["explanation"]]
    print(f"  Missing choices (<2):   {len(no_choices)}")
    print(f"  Missing answer:         {len(no_answer)}")
    print(f"  Missing explanation:    {len(no_expl)}")

    # Image text reference check
    ref_no_img = []
    for q in all_questions:
        if _IMAGE_REF_RE.search(q["question_text"]) and not q["has_image"]:
            ref_no_img.append(q["id"])
    print(f"  Img ref but no image:   {len(ref_no_img)}")
    if ref_no_img:
        for qid in ref_no_img[:10]:
            print(f"    {qid}")

    # Detail issues
    issues = []
    for q in all_questions:
        if not q["correct_answer"]:
            issues.append(f"{q['id']}: no answer")
        if not q["explanation"]:
            issues.append(f"{q['id']}: no explanation")
        if len(q["choices"]) < 2:
            issues.append(f"{q['id']}: {len(q['choices'])} choices")

    if issues:
        print(f"\nISSUES ({len(issues)}):")
        for iss in issues[:30]:
            print(f"  - {iss}")
        if len(issues) > 30:
            print(f"  ... +{len(issues) - 30} more")
    else:
        print("\nAll questions passed validation!")

    print(f"\nOutput: {OUTPUT_JSON}")
    print(f"Images: {IMAGES_DIR}/")


if __name__ == "__main__":
    main()
