# agy-review

Get an independent second opinion from **Google Antigravity CLI (`agy`, Gemini)** inside [Claude Code](https://docs.anthropic.com/en/docs/claude-code).

This is a Claude Code skill — the Antigravity counterpart of the OpenAI Codex plugin's `/codex:review` and `/codex:adversarial-review`. It works on code **and** on prose (manuscripts, skill instructions, notes), and adds a rewrite mode for Japanese and English manuscripts in which Gemini rewrites and Claude verifies.

Work produced by Claude is hard for Claude itself to review: the same model tends to share the same blind spots. Handing the review to a different model family gives you a genuinely independent pass.

## Features

| Mode | What it does |
|---|---|
| `standard` (default) | Reports material problems: bugs, logic errors, contradictions, numbers that disagree across sections |
| `adversarial` | Challenges the approach itself and looks for the strongest reasons the work should not ship / be submitted yet |
| `rewrite` | Asks Gemini to make a Japanese or English manuscript easier to read (language detected automatically), under four hard constraints: keep the meaning, keep every number and citation number, keep technical terms, and never make a claim stronger. Softening an overstatement ("strongly associated" → "associated") is allowed but must be reported |

- **Targets**: arbitrary files (`--files`, no git needed) or a git diff (uncommitted working tree, or `<base>...HEAD`)
- **Structured output**: verdict / severity / `file:line` / confidence / recommendation, validated with a JSON schema
- **Rewrite safety check**: after a rewrite, the script mechanically compares the original and the revision and warns about lost or added numbers, mismatched citation numbers (`[3]`, `(4-6)`), fewer hedges (may, suggest, associated / 可能性, 示唆 …), more causal wording (cause, lead to, show / 引き起こす …), more intensifiers (strong, robust, clearly / 顕著, 明確 …), and large length changes (truncation or added content)
- **Accuracy verification (Gemini rewrites, Claude verifies)**: a rewrite can read better yet say something slightly different. The script aligns original and revised sentences **by content, not by position**, so merged, split, or re-punctuated sentences do not shift the rest of the alignment, and writes every changed pair to `<output>.pairs.md` (deletions, additions, punctuation-only edits, and low-similarity pairs are flagged). Claude must then judge every pair for changes in actor, comparison, population or condition, scope, referents, claim strength, and grammaticality, and label each one *accept / check / do not accept*. A second Gemini pass is deliberately not used for this: the rewriting model tends to share its own blind spots
- **Review-only**: never edits your files; Claude presents the findings and asks which ones to apply
- `--dry-run` lists exactly which files would be sent, so you can check for confidential content first
- Python standard library only; works on Windows (Git Bash), macOS, and Linux

## Terms of Service

The [Google Antigravity Additional Terms of Service](https://antigravity.google/terms), Section 6, list "using the Antigravity CLI in headless mode" and "calling it as a tool or subagent from another harness" among permitted uses. This skill only runs the unmodified `agy` CLI through its documented flags; it does not extract or reuse credentials and does not use `agy` as a raw model proxy.

**Intended use**: occasional, user-initiated review or rewrite tasks — one task handed to `agy` as a subagent, with each user signed in to their own Antigravity account. Do not use this skill in automated loops, as a model backend for another agent, or to share one account's entitlements among several people; those uses fall under the prohibitions in Section 6.

> **Data handling**: under Section 5 of the same terms, your inputs may be seen by human reviewers. Do **not** send unpublished data, patient information, confidential manuscripts, or secrets. Use `--dry-run` to see what will be sent.

## Requirements

- [Claude Code](https://docs.anthropic.com/en/docs/claude-code)
- [Google Antigravity CLI](https://antigravity.google/) (`agy`), signed in once interactively (headless mode cannot complete the sign-in flow)
- Python 3.9+
- `git` (only for diff review)
- Optional: [pandoc](https://pandoc.org/) to convert `.docx` manuscripts to Markdown

## Installation

```bash
git clone https://github.com/matsuikentaro1/agy-review.git
cp -r agy-review ~/.claude/skills/agy-review
```

If `agy` is not on your `PATH`, set `AGY_BIN` to the executable (e.g. `~/AppData/Local/agy/bin/agy.exe` on Windows).

## Usage

Just ask Claude Code, for example:

- "agyでこのファイルをレビューして" / "Have agy review this file"
- "agyで辛口レビューして" / "Run an adversarial review with agy"
- "agyで推敲して" / "Make this draft easier to read with agy"

Or run the script directly:

```bash
SKILL=~/.claude/skills/agy-review/scripts/agy_review.py

# Review files (no git needed)
python3 "$SKILL" --files draft.md analysis.py

# Review uncommitted changes in a git repository
python3 "$SKILL"

# Adversarial review of a branch, with a focus
python3 "$SKILL" --mode adversarial --scope branch --base main --focus "data loss on partial failure"

# Rewrite a manuscript (Japanese or English; convert .docx first)
pandoc manuscript.docx -t gfm -o manuscript.md
python3 "$SKILL" --mode rewrite --files manuscript.md --out manuscript.agy-rewrite.md
# -> manuscript.agy-rewrite.md (full text) and manuscript.agy-rewrite.pairs.md (changed sentence pairs to verify)
```

| Option | Default | Description |
|---|---|---|
| `--mode` | `standard` | `standard` / `adversarial` / `rewrite` |
| `--files` | — | Files to review (rewrite mode: exactly one) |
| `--scope` | `auto` | `auto` / `working-tree` / `branch` (git mode) |
| `--base` | auto-detected | Base ref for branch scope |
| `--focus` | — | Extra focus for the reviewer (always pass it with this flag; `--files` is variadic) |
| `--model` | `gemini-4-neon-high` | Any model from `agy models` (or env `AGY_REVIEW_MODEL`) |
| `--effort` | — | `low` … `max` |
| `--timeout` | `480` | agy time limit in seconds (the script adds 120 s of grace) |
| `--lang` | `auto` | Rewrite language: `auto` / `ja` / `en` |
| `--out` | `<name>.agy-rewrite.<ext>` | Output path for rewrite mode (the pair list is written next to it) |
| `--json-out` | — | Save the raw agy result JSON |
| `--dry-run` | — | Show what would be sent, without calling agy |

Exit codes: `0` success, `2` usage error (nothing to review, missing file, binary file, agy not found …), `3` agy answered but returned no structured result.

## Lessons from testing

- In a first test on a ~5,200-character Japanese review article, the rewrite mode made 27 changes and every mechanical check passed, yet **2 of the 27 changes degraded the text** (a phrase deleted as "redundant" removed what a finding was associated with; an active-voice conversion broke the subject–predicate agreement).
- In an English test, the rewrite fixed long subjects and "…, respectively" constructions and softened "strongly associated" and "robust", reporting both, but also introduced two ambiguities that no mechanical check could catch: "which suggests" became a participial "…, suggesting", and "An evaluation … by the faculty was not conducted" became a sentence that can be read two ways. This is why the sentence-pair verification by Claude is mandatory.
- Gemini models are recommended. `agy` also offers Claude models, but reviewing Claude's work with Claude defeats the purpose of a second opinion.

## Implementation notes (verified with agy 1.5.13)

- `-p` requires its value immediately: `agy -p --mode plan "…"` treats `--mode` as the prompt. This skill avoids `-p` entirely.
- Long prompts are sent on stdin with `--input-format stream-json --output-format stream-json`, one line of `{"event":"user","message":{"content":"…"}}`, to avoid the ~32 KB Windows command-line limit.
- `--mode plan` denies tool use, so all content is embedded in the prompt and the prompt tells the model not to call tools.
- The structured result is in `result.structured_output`.

## License

MIT
