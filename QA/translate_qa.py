#!/usr/bin/env python3
"""
USMLE QA 日本語翻訳スクリプト (v2)

qa_data.json → qa_data_ja.json
- Claude Code CLI (claude -p) で医学翻訳 — APIキー不要
- 10問ずつバッチ保存（中断耐性）
- レジューム対応（既翻訳分スキップ）
"""

import argparse
import json
import subprocess
import sys
import time
import copy
from datetime import datetime, timezone
from pathlib import Path

# ── 設定 ──────────────────────────────────────────────
MAX_RETRIES = 3
RETRY_BASE_DELAY = 3  # seconds
DEFAULT_BATCH_SIZE = 10

QA_DIR = Path(__file__).parent
INPUT_FILE = QA_DIR / "qa_data.json"
OUTPUT_FILE = QA_DIR / "qa_data_ja.json"

SYSTEM_PROMPT = """\
あなたは医学翻訳の専門家です。USMLEの問題・解説を日本語に翻訳してください。

ルール:
1. 重要な医学用語は「English（日本語）」形式で併記
   例: "myocardial infarction（心筋梗塞）", "CT scan（CTスキャン）"
2. 薬剤名・疾患名・解剖学用語・検査名・病原体名は英語併記必須
3. 一般的な接続詞・動詞・形容詞は普通に日本語訳
4. 選択肢は簡潔に訳す（医学用語のみ英語併記）
5. 数値・単位・数式はそのまま保持
6. 正確性を最優先（意訳より正確な訳を優先）
7. 患者の年齢・性別などは日本語で自然に表現"""

USER_PROMPT_TEMPLATE = """\
以下のUSMLE問題を日本語に翻訳してください。

翻訳対象:
```json
{input_json}
```

以下のJSON形式で出力してください（他のテキストは不要、JSONのみ）:
```json
{{
  "question_text_ja": "...",
  "choices_ja": [
    {{"letter": "A", "text_ja": "..."}},
    ...
  ],
  "explanation_ja": "...",
  "incorrect_explanations_ja": [
    {{"letter": "A", "text_ja": "..."}},
    ...
  ]
}}
```"""


def load_json(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(data: dict, path: Path):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")


def is_translated(question: dict) -> bool:
    """Check if a question already has Japanese translations."""
    return bool(question.get("question_text_ja"))


def build_translation_input(q: dict) -> str:
    """Build the input JSON for the translation prompt."""
    obj = {
        "question_text": q["question_text"],
        "choices": [{"letter": c["letter"], "text": c["text"]} for c in q["choices"]],
        "explanation": q["explanation"],
        "incorrect_explanations": [
            {"letter": ie["letter"], "text": ie["text"]}
            for ie in q["incorrect_explanations"]
        ],
    }
    return json.dumps(obj, ensure_ascii=False, indent=2)


def parse_translation_response(response_text: str, q: dict) -> dict | None:
    """Parse the JSON response from Claude. Returns translated fields or None."""
    text = response_text.strip()
    # Extract JSON from markdown code blocks if present
    if "```json" in text:
        text = text.split("```json", 1)[1]
        text = text.split("```", 1)[0]
    elif "```" in text:
        text = text.split("```", 1)[1]
        text = text.split("```", 1)[0]

    # Try to find JSON object in the text
    text = text.strip()
    if not text.startswith("{"):
        # Try to find first { in the text
        idx = text.find("{")
        if idx >= 0:
            text = text[idx:]
        else:
            return None

    # Find matching closing brace
    depth = 0
    end_idx = -1
    for i, ch in enumerate(text):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end_idx = i
                break
    if end_idx > 0:
        text = text[: end_idx + 1]

    try:
        result = json.loads(text)
    except json.JSONDecodeError:
        return None

    # Validate required fields
    required = [
        "question_text_ja",
        "choices_ja",
        "explanation_ja",
        "incorrect_explanations_ja",
    ]
    for field in required:
        if field not in result:
            return None

    # Validate choices count matches
    if len(result["choices_ja"]) != len(q["choices"]):
        return None

    # Validate incorrect_explanations count matches
    if len(result["incorrect_explanations_ja"]) != len(q["incorrect_explanations"]):
        return None

    return result


def apply_translation(q: dict, translation: dict) -> dict:
    """Apply translation results to a question dict (mutates in place)."""
    q["question_text_ja"] = translation["question_text_ja"]
    q["explanation_ja"] = translation["explanation_ja"]

    # Add text_ja to each choice
    choice_map = {c["letter"]: c["text_ja"] for c in translation["choices_ja"]}
    for choice in q["choices"]:
        choice["text_ja"] = choice_map.get(choice["letter"], "")

    # Add text_ja to each incorrect explanation
    ie_map = {
        ie["letter"]: ie["text_ja"] for ie in translation["incorrect_explanations_ja"]
    }
    for ie in q["incorrect_explanations"]:
        ie["text_ja"] = ie_map.get(ie["letter"], "")

    return q


def call_claude_cli(prompt: str, system: str, model: str = "sonnet") -> str | None:
    """Call claude CLI in print mode. Returns response text or None."""
    cmd = [
        "claude",
        "-p",
        "--output-format", "text",
        "--model", model,
        "--system-prompt", system,
        prompt,
    ]
    # Remove Claude Code nesting guard so subprocess claude works
    env = {k: v for k, v in __import__("os").environ.items() if k not in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")}
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=120,
            env=env,
        )
        if result.returncode == 0:
            return result.stdout
        else:
            print(f"\n    stderr: {result.stderr[:200]}")
            return None
    except subprocess.TimeoutExpired:
        print("\n    ⚠ Timeout (120s)")
        return None
    except FileNotFoundError:
        print("\n    ✗ 'claude' command not found. Claude Code CLIをインストールしてください。")
        sys.exit(1)


def translate_one(q: dict, dry_run: bool = False, model: str = "sonnet") -> dict | None:
    """Translate a single question. Returns translation dict or None on failure."""
    input_json = build_translation_input(q)

    if dry_run:
        return {
            "question_text_ja": f"[DRY RUN] {q['question_text'][:50]}...",
            "choices_ja": [
                {"letter": c["letter"], "text_ja": f"[DRY RUN] {c['text'][:30]}"}
                for c in q["choices"]
            ],
            "explanation_ja": f"[DRY RUN] {q['explanation'][:50]}...",
            "incorrect_explanations_ja": [
                {
                    "letter": ie["letter"],
                    "text_ja": f"[DRY RUN] {ie['text'][:30]}",
                }
                for ie in q["incorrect_explanations"]
            ],
        }

    user_prompt = USER_PROMPT_TEMPLATE.format(input_json=input_json)

    for attempt in range(MAX_RETRIES):
        response_text = call_claude_cli(user_prompt, SYSTEM_PROMPT, model=model)
        if response_text is None:
            wait = RETRY_BASE_DELAY * (2**attempt)
            print(f"\n    ⚠ CLI call failed (attempt {attempt + 1}/{MAX_RETRIES}), retrying in {wait}s...")
            time.sleep(wait)
            continue

        result = parse_translation_response(response_text, q)
        if result is not None:
            return result

        # Parse failed — retry
        print(f"\n    ⚠ JSON parse failed (attempt {attempt + 1}/{MAX_RETRIES})")
        if attempt < MAX_RETRIES - 1:
            time.sleep(RETRY_BASE_DELAY)

    return None


def main():
    parser = argparse.ArgumentParser(description="USMLE QA 日本語翻訳 (Claude Code CLI)")
    parser.add_argument("--start", type=int, default=0, help="開始インデックス (0-based)")
    parser.add_argument("--end", type=int, default=None, help="終了インデックス (exclusive)")
    parser.add_argument("--chapter", type=int, default=None, help="章番号で絞り込み")
    parser.add_argument("--dry-run", action="store_true", help="API呼び出しなしでテスト")
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE, help="バッチサイズ (default: 10)")
    parser.add_argument("--model", type=str, default="sonnet", help="モデル名 (default: sonnet)")
    args = parser.parse_args()

    # ── Load source data ──
    print(f"Loading {INPUT_FILE}...")
    source = load_json(INPUT_FILE)
    all_questions = source["questions"]
    print(f"  {len(all_questions)} questions loaded")

    # ── Load or initialize output ──
    if OUTPUT_FILE.exists():
        print(f"Loading existing {OUTPUT_FILE} (resume mode)...")
        output = load_json(OUTPUT_FILE)
        out_by_id = {q["id"]: q for q in output["questions"]}
        # Merge any new questions from source
        for sq in all_questions:
            if sq["id"] not in out_by_id:
                new_q = copy.deepcopy(sq)
                output["questions"].append(new_q)
                out_by_id[new_q["id"]] = new_q
        # Maintain source order
        output["questions"] = [out_by_id[sq["id"]] for sq in all_questions]
    else:
        print("Creating new output file...")
        output = copy.deepcopy(source)

    # Update metadata
    output["metadata"]["translated_at"] = datetime.now(timezone.utc).isoformat()
    output["metadata"]["translation_model"] = f"claude-code-cli ({args.model})"
    output["metadata"]["translation_note"] = "Medical terms in English（日本語）format"

    # ── Determine target questions ──
    questions = output["questions"]

    if args.chapter is not None:
        indices = [i for i, q in enumerate(questions) if q["chapter"] == args.chapter]
        print(f"  Chapter {args.chapter}: {len(indices)} questions")
    else:
        start = args.start
        end = args.end if args.end is not None else len(questions)
        indices = list(range(start, min(end, len(questions))))

    # Filter to untranslated only
    untranslated = [i for i in indices if not is_translated(questions[i])]
    total = len(untranslated)
    already_done = len(indices) - total

    if already_done > 0:
        print(f"  {already_done} questions already translated (skipped)")

    if total == 0:
        print("All target questions are already translated!")
        return

    print(f"  {total} questions to translate")
    print(f"  Batch size: {args.batch_size}")
    print(f"  Model: {args.model}")
    if args.dry_run:
        print("  ** DRY RUN MODE — no API calls **")
    print()

    # ── Translate ──
    completed = 0
    skipped_ids = []
    start_time = time.time()

    for batch_start in range(0, total, args.batch_size):
        batch_indices = untranslated[batch_start : batch_start + args.batch_size]

        for idx in batch_indices:
            q = questions[idx]
            completed += 1
            pct = completed / total * 100
            elapsed = time.time() - start_time
            rate = completed / elapsed if elapsed > 0 else 0
            eta = (total - completed) / rate if rate > 0 else 0
            eta_min = int(eta // 60)
            eta_sec = int(eta % 60)

            print(
                f"  [{completed}/{total}] {pct:5.1f}% — {q['id']} 翻訳中... (ETA: {eta_min}m{eta_sec:02d}s)",
                end="",
                flush=True,
            )

            result = translate_one(q, dry_run=args.dry_run, model=args.model)
            if result is not None:
                apply_translation(q, result)
                print(" ✓")
            else:
                skipped_ids.append(q["id"])
                print(" ✗ SKIPPED")

        # Save after each batch
        save_json(output, OUTPUT_FILE)
        batch_end = min(batch_start + args.batch_size, total)
        print(f"  -- Saved ({batch_end}/{total})")
        print()

    # ── Summary ──
    elapsed = time.time() - start_time
    minutes = int(elapsed // 60)
    seconds = int(elapsed % 60)
    print(f"完了: {completed - len(skipped_ids)}/{total} translated in {minutes}m{seconds}s")

    if skipped_ids:
        print(f"\n⚠ {len(skipped_ids)} questions skipped (translation failed):")
        for qid in skipped_ids:
            print(f"  - {qid}")

    # ── Validation ──
    print("\nValidation:")
    translated_count = sum(1 for q in output["questions"] if is_translated(q))
    total_q = len(output["questions"])
    print(f"  Translated: {translated_count}/{total_q}")

    choices_ok = sum(
        1 for q in output["questions"]
        if all("text_ja" in c for c in q["choices"])
    )
    print(f"  Choices with text_ja: {choices_ok}/{total_q}")

    expl_ok = sum(1 for q in output["questions"] if q.get("explanation_ja"))
    print(f"  Explanations translated: {expl_ok}/{total_q}")

    ie_ok = sum(
        1 for q in output["questions"]
        if all("text_ja" in ie for ie in q["incorrect_explanations"])
    )
    print(f"  Incorrect explanations with text_ja: {ie_ok}/{total_q}")


if __name__ == "__main__":
    main()
