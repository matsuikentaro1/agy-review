#!/usr/bin/env python3
"""agy_review.py — Antigravity CLI (agy) にレビューさせて結果を Markdown で出力する。

標準ライブラリのみで動作する。使い方は SKILL.md を参照。

レビュー対象の決定:
  --files を指定        → 指定ファイル（コード・文書・原稿など）を全文レビュー
  指定なし & git 管理下 → --scope に従って git 差分をレビュー
      auto         : 作業ツリーに変更があれば working-tree、なければ branch
      working-tree : HEAD との差分（ステージ済み・未ステージ・未追跡ファイルを含む）
      branch       : <base>...HEAD の差分（--base 省略時は main / master を自動検出）

agy 呼び出しの要点（2026-12 検証済み、agy 1.5.13）:
  - 内容はプロンプトへ埋め込み、stdin の stream-json で渡す（コマンドライン長 32KB 制限の回避）
    入力形式: {"event":"user","message":{"content":"..."}}
  - --mode plan で編集・コマンド実行を禁止（レビュー専用）
  - --json-schema で構造化出力。結果は result.structured_output に入る
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
PROMPT_DIR = SKILL_DIR / "prompts"
SCHEMA_PATH = SKILL_DIR / "schemas" / "review-output.schema.json"

DEFAULT_MODEL = "gemini-4-neon-high"
# 480s + 猶予120s = 600s で、Claude Code の Bash 前景上限（600000ms）内に収める。
# これより長くすると Bash 側が先に打ち切り、agy.exe が孤立プロセスとして残りうる。
DEFAULT_TIMEOUT_SEC = 480
DEFAULT_MAX_CHARS = 600_000
UNTRACKED_FILE_MAX_BYTES = 200_000
SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}
SEVERITY_LABEL = {"critical": "🔴 critical", "high": "🟠 high", "medium": "🟡 medium", "low": "⚪ low"}


class ReviewError(Exception):
    """利用者に表示して終了すべきエラー。"""


# ---------------------------------------------------------------- utilities

# core.quotepath=false: Git for Windows 既定では日本語パスが "\345..." と8進エスケープされ、
# ファイルを開けずに黙って欠落するため必ず無効化する。
GIT_BASE = ["git", "-c", "core.quotepath=false"]


def git_proc(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            [*GIT_BASE, *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace"
        )
    except OSError as e:
        raise ReviewError(f"git を実行できない: {e}")


def run_git(args: list[str], cwd: Path) -> str:
    proc = git_proc(args, cwd)
    if proc.returncode != 0:
        raise ReviewError(f"git {' '.join(args)} が失敗: {proc.stderr.strip()}")
    return proc.stdout


def git_toplevel(cwd: Path) -> Path | None:
    """git 管理下ならリポジトリのルート、管理外（または git 不在）なら None。"""
    try:
        proc = git_proc(["rev-parse", "--show-toplevel"], cwd)
    except ReviewError:
        return None
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    return Path(proc.stdout.strip())


def read_text_file(path: Path) -> str | None:
    """テキストとして読めればその内容、バイナリなら None。読めない（ロック等）なら OSError。"""
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    if b"\x00" in data[:8192]:
        return None
    for enc in ("utf-8-sig", "cp932"):  # utf-8-sig は BOM なし UTF-8 も読める
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def number_lines(text: str) -> str:
    return "\n".join(f"{i:>5}: {line}" for i, line in enumerate(text.splitlines(), start=1))


def find_agy() -> str:
    override = os.environ.get("AGY_BIN")
    if override:
        p = os.path.expanduser(override)
        m = re.match(r"^/([a-zA-Z])/(.*)$", p)  # Git Bash 形式 /c/Users/... → C:/Users/...
        if os.name == "nt" and m:
            p = f"{m.group(1).upper()}:/{m.group(2)}"
        if not Path(p).is_file():
            raise ReviewError(f"AGY_BIN={override} が存在しない。")
        return p
    found = shutil.which("agy")
    if found:
        return found
    home = Path.home()
    cands = [home / "AppData/Local/agy/bin/agy.exe"] if os.name == "nt" else [home / ".local/bin/agy"]
    for cand in cands:
        if cand.is_file():
            return str(cand)
    raise ReviewError(
        "agy が見つからない。Antigravity CLI を導入し `agy` に PATH を通すか、"
        "環境変数 AGY_BIN で実行ファイルを指定すること。"
    )


# ---------------------------------------------------------- target builders

def build_files_target(files: list[str], cwd: Path) -> tuple[str, str, str, list[str]]:
    """(kind, label, review_input, manifest) を返す。manifest は送信内容の一覧（dry-run 監査用）。"""
    blocks: list[str] = []
    manifest: list[str] = []
    names: list[str] = []
    skipped: list[str] = []
    code_suffixes = {
        ".py", ".js", ".mjs", ".ts", ".tsx", ".jsx", ".sh", ".ps1", ".r", ".R", ".sql",
        ".go", ".rs", ".java", ".c", ".cpp", ".h", ".cs", ".rb", ".php", ".json", ".yml", ".yaml", ".toml",
    }
    has_code = False
    for f in files:
        p = (cwd / f).resolve() if not Path(f).is_absolute() else Path(f)
        if not p.is_file():
            raise ReviewError(f"ファイルが存在しない: {f}")
        try:
            text = read_text_file(p)
        except OSError as e:
            raise ReviewError(f"ファイルを読めない（他アプリでロック中？）: {f}: {e}")
        if text is None:
            skipped.append(f)
            continue
        has_code = has_code or p.suffix in code_suffixes
        names.append(f)
        manifest.append(f"送信: {f} ({p.stat().st_size:,} bytes)")
        blocks.append(f'<file path="{f}">\n{number_lines(text)}\n</file>')
    if skipped:
        raise ReviewError(
            "バイナリファイルは直接レビューできない: "
            + ", ".join(skipped)
            + "\n  .docx / .pdf は pandoc 等で Markdown に変換してから渡すこと。"
        )
    kind = "code" if has_code else "document"
    label = f"指定ファイル {len(names)} 件: " + ", ".join(names)
    return kind, label, "\n\n".join(blocks), manifest


def detect_default_base(cwd: Path) -> str:
    for ref in ("origin/HEAD", "main", "master", "origin/main", "origin/master"):
        if git_proc(["rev-parse", "--verify", "--quiet", ref], cwd).returncode == 0:
            return ref
    raise ReviewError("base ブランチを自動検出できない。--base <ref> で指定すること。")


# 外部 diff ツール（WinMerge 等）の起動によるハングや ANSI 色コード混入を防ぐ
DIFF_FLAGS = ["--no-color", "--no-ext-diff", "--no-textconv"]


def build_git_target(scope: str, base: str | None, root: Path) -> tuple[str, str, str, list[str]]:
    """root はリポジトリのルート。サブディレクトリから実行されても対象範囲を揃えるため。"""
    status = run_git(["status", "--short", "--untracked-files=all"], root)
    if scope == "auto":
        scope = "working-tree" if status.strip() else "branch"

    if scope == "working-tree":
        if not status.strip():
            raise ReviewError("作業ツリーに変更がない（レビュー対象なし）。")
        has_head = git_proc(["rev-parse", "--verify", "--quiet", "HEAD"], root).returncode == 0
        diff = run_git(["diff", *DIFF_FLAGS, "HEAD"] if has_head else ["diff", *DIFF_FLAGS, "--cached"], root)
        changed = run_git(["diff", "--name-only", "HEAD"] if has_head else ["diff", "--name-only", "--cached"],
                          root).splitlines()
        untracked = [x for x in run_git(["ls-files", "-z", "--others", "--exclude-standard"], root).split("\0") if x]
        manifest = [f"差分: {c}" for c in changed if c]
        parts = [f"<git_status>\n{status}</git_status>", f"<diff>\n{diff}</diff>"]
        for rel in untracked:
            p = root / rel
            try:
                size = p.stat().st_size
                text = None if size > UNTRACKED_FILE_MAX_BYTES else read_text_file(p)
            except OSError:
                size, text = -1, None
            if text is None:
                reason = "大きすぎる" if size > UNTRACKED_FILE_MAX_BYTES else ("読めない" if size < 0 else "バイナリ")
                manifest.append(f"省略（{reason}）: {rel}")
                parts.append(f'<untracked_file path="{rel}" note="{reason}ため省略" />')
                continue
            manifest.append(f"送信（未追跡）: {rel} ({size:,} bytes)")
            parts.append(f'<untracked_file path="{rel}">\n{number_lines(text)}\n</untracked_file>')
        return ("code", "作業ツリーの未コミット変更（HEAD との差分＋未追跡ファイル）",
                "\n\n".join(parts), manifest)

    if scope == "branch":
        base = base or detect_default_base(root)
        diff = run_git(["diff", *DIFF_FLAGS, f"{base}...HEAD"], root)
        if not diff.strip():
            raise ReviewError(f"{base}...HEAD に差分がない（レビュー対象なし）。")
        log = run_git(["log", "--oneline", f"{base}..HEAD"], root)
        manifest = [f"差分: {c}" for c in run_git(["diff", "--name-only", f"{base}...HEAD"], root).splitlines() if c]
        return ("code", f"ブランチ差分 {base}...HEAD",
                f"<commits>\n{log}</commits>\n\n<diff>\n{diff}</diff>", manifest)

    raise ReviewError(f"未知の --scope: {scope}")


# ------------------------------------------------------------- agy runner

def build_prompt(mode: str, kind: str, label: str, focus: str, review_input: str) -> str:
    template = (PROMPT_DIR / f"{mode}.md").read_text(encoding="utf-8")
    return (
        template.replace("{{TARGET_KIND}}", kind)
        .replace("{{TARGET_LABEL}}", label)
        .replace("{{USER_FOCUS}}", focus or "（指定なし）")
        .replace("{{REVIEW_INPUT}}", review_input)
    )


def run_agy(prompt: str, model: str, effort: str | None, timeout_sec: int, cwd: Path,
            schema: Path = SCHEMA_PATH) -> dict:
    cmd = [
        find_agy(),
        "--mode", "plan",
        "--model", model,
        "--input-format", "stream-json",
        "--output-format", "stream-json",
        "--json-schema", str(schema),
        "--disable-slash-commands",
        "--print-timeout", f"{timeout_sec}s",
    ]
    if effort:
        cmd += ["--effort", effort]
    stdin_line = json.dumps({"event": "user", "message": {"content": prompt}}, ensure_ascii=False) + "\n"
    try:
        proc = subprocess.run(
            cmd, input=stdin_line, cwd=cwd, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout_sec + 120,
        )
    except subprocess.TimeoutExpired:
        raise ReviewError(f"agy が {timeout_sec + 120} 秒以内に終了しなかった。")
    except OSError as e:
        raise ReviewError(f"agy を起動できない: {e}")

    result = None
    for line in proc.stdout.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("event") == "result":
            result = ev.get("result")
    if result is None:
        tails = []
        for name, text in (("stderr", proc.stderr), ("stdout", proc.stdout)):
            if text and text.strip():
                tails.append(f"[{name}]\n" + "\n".join(text.strip().splitlines()[-10:]))
        raise ReviewError(f"agy の結果イベントを取得できない（exit={proc.returncode}）。\n" + "\n".join(tails))
    return result


def is_success(result: dict, required_key: str = "verdict") -> bool:
    """render() と終了コードで同じ成功判定を使う。"""
    return result.get("status") == "SUCCESS" and isinstance(result.get("structured_output"), dict) \
        and required_key in result["structured_output"]


# ------------------------------------------------------------ rewrite mode

REWRITE_SCHEMA_PATH = SKILL_DIR / "schemas" / "rewrite-output.schema.json"
NUM_RE = re.compile(r"\d+(?:[.,]\d+)*")
# [3] / [4-6] 形式と (8) / (12,13) / (14-16) 形式（日本語誌に多い）の両方。NFKC 後に適用する
CITE_RE = re.compile(r"\[\s*\d+(?:\s*[-–,、]\s*\d+)*\s*\]|\(\s*\d+(?:\s*[-–,、]\s*\d+)*\s*\)")
# 断定の強さを担う表現（正規表現）。修正後に減っていたら「ヘッジが削られた」疑いとして警告する
HEDGES = {
    "ja": ["可能性", "示唆", "考えられ", "かもしれ", "と思われ", "推察", "推測", "傾向", "限定的", "否定できない", "であろう",
           "関連"],
    "en": [r"\bmay\b", r"\bmight\b", r"\bcould\b", r"\bsuggest\w*", r"\bpossib\w*", r"\b(?:un)?likely\b",
           r"\bappear\w*", r"\bpotential\w*", r"\bperhaps\b", r"\bindicat\w*", r"\buncertain\w*", r"\bassociat\w*"],
}
# 因果を断定する表現。修正後に増えていたら「関連→因果」への書き換えの疑いとして警告する
CAUSALS = {
    "ja": ["引き起こ", "もたらし", "もたらす", "原因であ", "原因とな", "によって生じ", "に起因"],
    "en": [r"\bcaus\w*", r"\bleads? to\b", r"\bled to\b", r"\bresult(?:s|ed)? in\b", r"\bdue to\b",
           r"\bbecause\b", r"\beffect of\b", r"\bdemonstrat\w*", r"\bprove[sd]?\b", r"\bconfirm\w*", r"\bshow(?:s|ed|n)?\b"],
}


# 強調語。修正後に増えていたら「主張が強まった」疑いとして警告する（誇張を弱める方向の減少は警告しない）
INTENSIFIERS = {
    "ja": ["強い", "強く", "顕著", "明確", "明らか", "著し", "大きく", "極めて", "非常に"],
    "en": [r"\bstrong\w*", r"\brobust\w*", r"\bmarked(?:ly)?\b", r"\bsubstantial\w*", r"\bclear(?:ly)?\b",
           r"\bdramatic\w*", r"\bstriking\w*", r"\bconsiderabl\w*", r"\bhighly\b", r"\bsignificant(?:ly)?\b"],
}


def detect_lang(text: str) -> str:
    """かな・漢字の比率で日本語か英語かを判定する。"""
    letters = [ch for ch in text if ch.isalpha()]
    if not letters:
        return "en"
    cjk = sum(1 for ch in letters if "぀" <= ch <= "ヿ" or "一" <= ch <= "鿿")
    return "ja" if cjk / len(letters) > 0.2 else "en"


def _count(pattern: str, text: str, lang: str) -> int:
    if lang == "ja":
        return text.count(pattern)
    return len(re.findall(pattern, text, flags=re.IGNORECASE))


def _label(pattern: str) -> str:
    return pattern.replace(r"\b", "").replace(r"\w*", "…").replace("(?:", "(")


def _counter(items: list[str]) -> dict[str, int]:
    c: dict[str, int] = {}
    for x in items:
        c[x] = c.get(x, 0) + 1
    return c


def _diff_multiset(a: dict[str, int], b: dict[str, int]) -> list[str]:
    """a にあって b で減ったもの（個数付き）。"""
    return [f"{k}×{a[k] - b.get(k, 0)}" if a[k] - b.get(k, 0) > 1 else k
            for k in a if a[k] > b.get(k, 0)]


def verify_rewrite(original: str, revised: str, lang: str = "ja") -> list[str]:
    """数値・文献番号・ヘッジ表現・分量を機械照合し、警告文のリストを返す。"""
    o, r = unicodedata.normalize("NFKC", original), unicodedata.normalize("NFKC", revised)
    warns: list[str] = []
    on, rn = _counter(NUM_RE.findall(o)), _counter(NUM_RE.findall(r))
    if (lost := _diff_multiset(on, rn)):
        warns.append("数値が消えた/減った: " + ", ".join(lost))
    if (added := _diff_multiset(rn, on)):
        warns.append("数値が増えた（原文にない）: " + ", ".join(added))
    oc, rc = _counter(CITE_RE.findall(o)), _counter(CITE_RE.findall(r))
    if oc != rc:
        warns.append(f"文献番号が不一致: 原文のみ {_diff_multiset(oc, rc)} / 修正文のみ {_diff_multiset(rc, oc)}")
    for h in HEDGES[lang]:
        a, b = _count(h, o, lang), _count(h, r, lang)
        if b < a:
            warns.append(f"ヘッジ表現「{_label(h)}」が {a}→{b} 回に減少（断定が強まっていないか確認）")
    for c in CAUSALS[lang]:
        a, b = _count(c, o, lang), _count(c, r, lang)
        if b > a:
            warns.append(f"因果表現「{_label(c)}」が {a}→{b} 回に増加（関連を因果に言い換えていないか確認）")
    for x in INTENSIFIERS[lang]:
        a, b = _count(x, o, lang), _count(x, r, lang)
        if b > a:
            warns.append(f"強調語「{_label(x)}」が {a}→{b} 回に増加（主張が強まっていないか確認）")
    ratio = len(r) / max(len(o), 1)
    if ratio < 0.7:
        warns.append(f"分量が原文の {ratio:.0%} に減少（出力の途中切れ・内容削除の疑い）")
    elif ratio > 1.3:
        warns.append(f"分量が原文の {ratio:.0%} に増加（情報の追加の疑い）")
    return warns


# ------------------------------------------------- sentence-pair alignment
# 書き換え前後の文を「内容で」対応づけ、変更された文のペアを Claude の検証用に列挙する。
# 位置（n 文目どうし）で対応づけると、文の結合・分割が1つあるだけで以降がすべてずれるため使わない。

_ABBR_EN = re.compile(r"\b(?:e\.g|i\.e|et al|vs|cf|approx|Fig|Figs|Eq|No|Dr|Ref|Refs|resp)\.", re.IGNORECASE)


def split_sentences(par: str, lang: str) -> list[str]:
    """段落を文に分ける。行（見出し・箇条書き）単位で先に分ける。"""
    out: list[str] = []
    for line in par.split("\n"):
        line = line.strip()
        if not line:
            continue
        if lang == "ja":
            parts = re.split(r"(?<=[。！？])", line)
        else:
            # 略語の「.」を一時退避。小数点（2.14）は直後が空白でないので区切られない
            prot = _ABBR_EN.sub(lambda m: m.group(0).replace(".", "\0"), line)
            parts = [x.replace("\0", ".") for x in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\[(\"'])", prot)]
        out.extend(x.strip() for x in parts if x.strip())
    return out


def _paragraphs(text: str) -> list[str]:
    return [x for x in re.split(r"\n\s*\n", text.strip()) if x.strip()]


def _norm_key(s: str) -> str:
    """比較用の正規化（全角半角・空白の差だけを無視する）。"""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", s)).strip()


def _loose_key(s: str) -> str:
    """句読点・記号・空白も無視した比較キー（句読点だけの変更を目印として拾うため）。"""
    return "".join(ch for ch in unicodedata.normalize("NFKC", s).lower()
                   if not (ch.isspace() or unicodedata.category(ch).startswith("P")))


def _sim(a: str, b: str) -> float:
    import difflib
    return difflib.SequenceMatcher(None, _loose_key(a), _loose_key(b), autojunk=False).ratio()


# 変更ブロック内で試す区切り方（原文の文数, 修正文の文数）。結合・分割は3文まで
_SHAPES = [(1, 1), (2, 1), (1, 2), (3, 1), (1, 3), (2, 2), (1, 0), (0, 1)]


def _sub_align(sa: list[str], sb: list[str], joiner: str) -> list[tuple[int, int, int, int, float]]:
    """変更ブロック内を、内容の一致が最大になる区切り方で分ける（動的計画法）。
    戻り値: [(i1, i2, j1, j2, 類似度)]。結合・分割は1つのまとまりとして扱う。"""
    n, m = len(sa), len(sb)
    if n * m > 400:  # 長すぎるブロックは分けずに1まとまりで返す
        return [(0, n, 0, m, _sim(joiner.join(sa), joiner.join(sb)))]
    NEG = float("-inf")
    best = [[NEG] * (m + 1) for _ in range(n + 1)]
    back: list[list[tuple | None]] = [[None] * (m + 1) for _ in range(n + 1)]
    best[0][0] = 0.0
    for i in range(n + 1):
        for j in range(m + 1):
            if best[i][j] == NEG:
                continue
            for da, db in _SHAPES:
                ni, nj = i + da, j + db
                if ni > n or nj > m:
                    continue
                if da and db:
                    s = _sim(joiner.join(sa[i:ni]), joiner.join(sb[j:nj]))
                    score = s - 0.05 * (da + db - 2)  # 大きなまとまりにはわずかに罰点
                else:
                    s, score = 0.0, 0.0                # 削除・追加
                if best[i][j] + score > best[ni][nj]:
                    best[ni][nj] = best[i][j] + score
                    back[ni][nj] = (i, j, s)
    segs = []
    i, j = n, m
    while (i, j) != (0, 0):
        pi_, pj, s = back[i][j]
        segs.append((pi_, i, pj, j, s))
        i, j = pi_, pj
    return list(reversed(segs))


def align_pairs(original: str, revised: str, lang: str) -> tuple[list[dict], str | None]:
    """変更された箇所を [{"para", "kind", "original", "revised", "shape", "sim"}] で返す。
    1) 段落ごとに対応づける（段落数が変わったときだけ全文で）
    2) 句読点を無視したキーで、変わっていない文を目印にする（句読点だけの変更は別ペアにする）
    3) 目印の間の変更ブロックは、結合・分割を考慮した最適な区切りで細分する"""
    import difflib
    joiner = "" if lang == "ja" else " "
    po, pr = _paragraphs(original), _paragraphs(revised)
    note = None
    if len(po) != len(pr):
        note = f"段落数が変わった（{len(po)}→{len(pr)}）。段落の境界を無視して全文で対応づけた"
        po, pr = ["\n".join(po)], ["\n".join(pr)]
    pairs: list[dict] = []
    for pi, (a, b) in enumerate(zip(po, pr), start=1):
        sa, sb = split_sentences(a, lang), split_sentences(b, lang)
        sm = difflib.SequenceMatcher(None, [_loose_key(x) for x in sa], [_loose_key(x) for x in sb],
                                     autojunk=False)
        for op, i1, i2, j1, j2 in sm.get_opcodes():
            if op == "equal":
                for k in range(i2 - i1):
                    if _norm_key(sa[i1 + k]) != _norm_key(sb[j1 + k]):
                        pairs.append({"para": pi, "kind": "句読点のみ", "original": sa[i1 + k],
                                      "revised": sb[j1 + k], "shape": "1→1", "sim": 1.0})
                continue
            for x1, x2, y1, y2, s in _sub_align(sa[i1:i2], sb[j1:j2], joiner):
                o_txt, r_txt = joiner.join(sa[i1 + x1:i1 + x2]), joiner.join(sb[j1 + y1:j1 + y2])
                kind = "変更" if o_txt and r_txt else ("削除" if o_txt else "追加")
                pairs.append({"para": pi, "kind": kind, "original": o_txt, "revised": r_txt,
                              "shape": f"{x2 - x1}→{y2 - y1}", "sim": round(s, 2)})
    return pairs, note


def write_pairs_file(path: Path, pairs: list[dict], note: str | None) -> None:
    lines = ["# 変更文ペア（Claude の正確さ検証用）", ""]
    if note:
        lines += [f"> ⚠ {note}", ""]
    lines += ["判定は 採用可 / 要確認 / 採用非推奨 のいずれか。観点は SKILL.md「正確さの検証」を参照。", ""]
    for i, p in enumerate(pairs, start=1):
        low = "・⚠ 類似度が低い（対応づけ違いか、大幅な書き換え）" if p["kind"] == "変更" and p["sim"] < 0.5 else ""
        lines += [f"## P{i}（第{p['para']}段落・{p['kind']}・{p['shape']}文・類似度 {p['sim']}{low}）", "",
                  f"- 原文: {p['original'] or '（なし）'}", f"- 修正: {p['revised'] or '（なし）'}",
                  "- 判定: ", "- 理由: ", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def render_rewrite(result: dict, src: str, out_path: Path | None, warns: list[str], model: str,
                   pairs: list[dict] | None = None, pairs_path: Path | None = None,
                   pairs_note: str | None = None) -> str:
    out = ["# agy 推敲（rewrite）", f"- 対象: {src}"]
    usage = result.get("usage") or {}
    out.append(f"- モデル: `{model}` / 所要 {float(result.get('duration_seconds') or 0):.0f} 秒 / "
               f"トークン {usage.get('total_tokens', '?')}")
    if not is_success(result, "rewritten_text"):
        out.append("\n## ⚠ 構造化結果を取得できなかった")
        out.append(f"- status: {result.get('status')} / error: {result.get('error', '')}")
        if result.get("response"):
            out.append("\n### agy の生応答\n\n" + result["response"].strip()[:3000])
        return "\n".join(out)
    so = result["structured_output"]
    out.append(f"- 修正後全文: `{out_path}`")
    out.append("\n## 機械照合（数値・文献番号・ヘッジ・分量）")
    out.extend([f"- ⚠ {w}" for w in warns] or ["- ✅ 問題なし"])
    if pairs is not None:
        n_del = sum(1 for p in pairs if p["kind"] == "削除")
        n_add = sum(1 for p in pairs if p["kind"] == "追加")
        out.append(f"\n## 変更文ペア（{len(pairs)} 件）→ Claude が全件の正確さを判定すること")
        out.append(f"- 一覧: `{pairs_path}`")
        if pairs_note:
            out.append(f"- ⚠ {pairs_note}")
        if n_del:
            out.append(f"- ⚠ 対応する修正文のない「削除」が {n_del} 件（情報の脱落を疑う）")
        if n_add:
            out.append(f"- ⚠ 原文に対応のない「追加」が {n_add} 件（情報の追加を疑う）")
    changes = so.get("changes") or []
    out.append(f"\n## 主な変更点（{len(changes)} 件）")
    for i, c in enumerate(changes, start=1):
        out.append(f"\n{i}. {c.get('reason', '')}")
        out.append(f"   - 原文: {c.get('original', '')}")
        out.append(f"   - 修正: {c.get('revised', '')}")
    if so.get("notes"):
        out.append("\n## agy からの注記")
        out.extend(f"- {n}" for n in so["notes"])
    return "\n".join(out)


def run_rewrite(args, cwd: Path) -> int:
    if not args.files or len(args.files) != 1:
        raise ReviewError("rewrite モードは --files に原稿ファイルを1つだけ指定すること。")
    src = Path(args.files[0])
    p = src if src.is_absolute() else cwd / src
    if not p.is_file():
        raise ReviewError(f"ファイルが存在しない: {src}")
    try:
        original = read_text_file(p)
    except OSError as e:
        raise ReviewError(f"ファイルを読めない（他アプリでロック中？）: {src}: {e}")
    if original is None:
        raise ReviewError(f"バイナリファイル: {src}。.docx は pandoc で Markdown に変換してから渡すこと。")

    lang = detect_lang(original) if args.lang == "auto" else args.lang
    template_name = "rewrite.md" if lang == "ja" else "rewrite_en.md"
    template = (PROMPT_DIR / template_name).read_text(encoding="utf-8")
    no_focus = "（指定なし）" if lang == "ja" else "(none)"
    prompt = template.replace("{{USER_FOCUS}}", args.focus or no_focus).replace("{{REVIEW_INPUT}}", original)
    out_path = Path(args.out) if args.out else p.with_name(f"{p.stem}.agy-rewrite{p.suffix}")
    # 出力が途中で切れない目安（日本語は1文字あたりのトークンが多いため閾値を低くする）。実測ではなく保守的な目安
    limit = 15000 if lang == "ja" else 40000
    if args.dry_run:
        print(f"[dry-run] mode=rewrite lang={lang} model={args.model}")
        print(f"[dry-run] 送信: {src} ({len(original):,} 文字) → 出力先: {out_path}")
        if len(original) > limit:
            print(f"[dry-run] ⚠ {limit:,} 文字超。出力が途中で切れる恐れがあるため、章ごとに分割を推奨。")
        return 0

    result = run_agy(prompt, args.model, args.effort, args.timeout, cwd, REWRITE_SCHEMA_PATH)
    warns: list[str] = []
    pairs = pairs_note = None
    pairs_path = out_path.with_name(f"{out_path.stem}.pairs.md")
    if is_success(result, "rewritten_text"):
        revised = result["structured_output"]["rewritten_text"]
        warns = verify_rewrite(original, revised, lang)
        pairs, pairs_note = align_pairs(original, revised, lang)
        try:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(revised, encoding="utf-8")
            write_pairs_file(pairs_path, pairs, pairs_note)
        except OSError as e:
            print(f"agy-review: 修正文の保存に失敗: {e}\n--- 修正後全文 ---\n{revised}", file=sys.stderr)
    print(render_rewrite(result, str(src), out_path, warns, args.model, pairs, pairs_path, pairs_note))
    if args.json_out:
        try:
            Path(args.json_out).parent.mkdir(parents=True, exist_ok=True)
            Path(args.json_out).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError as e:
            print(f"agy-review: 警告: --json-out の保存に失敗: {e}", file=sys.stderr)
    return 0 if is_success(result, "rewritten_text") else 3


# --------------------------------------------------------------- rendering

def render(result: dict, mode: str, label: str, model: str) -> str:
    out: list[str] = []
    title = "agy 辛口レビュー (adversarial)" if mode == "adversarial" else "agy レビュー"
    out.append(f"# {title}")
    out.append(f"- 対象: {label}")
    usage = result.get("usage") or {}
    duration = float(result.get("duration_seconds") or 0)
    out.append(
        f"- モデル: `{model}` / 所要 {duration:.0f} 秒 / "
        f"トークン {usage.get('total_tokens', '?')} / conversation `{result.get('conversation_id', '?')}`"
    )

    so = result.get("structured_output")
    if not is_success(result):
        out.append("\n## ⚠ 構造化結果を取得できなかった")
        out.append(f"- status: {result.get('status')} / error: {result.get('error', '')}")
        if result.get("denied_actions"):
            out.append(f"- 拒否されたツール操作: {result['denied_actions']}")
        if result.get("response"):
            out.append("\n### agy の生応答\n")
            out.append(result["response"].strip())
        return "\n".join(out)

    verdict = so.get("verdict", "?")
    verdict_label = "✅ approve（重大な問題なし）" if verdict == "approve" else "⚠ needs-attention（要対応）"
    out.append(f"\n## 判定: {verdict_label}\n")
    out.append(so.get("summary", "").strip())

    findings = sorted(so.get("findings") or [], key=lambda f: SEVERITY_ORDER.get(f.get("severity"), 9))
    out.append(f"\n## 指摘事項（{len(findings)} 件）")
    if not findings:
        out.append("\n指摘なし。")
    for i, f in enumerate(findings, start=1):
        loc = f"{f.get('file')}:{f.get('line_start')}"
        if f.get("line_end") and f.get("line_end") != f.get("line_start"):
            loc += f"-{f.get('line_end')}"
        out.append(f"\n### {i}. [{SEVERITY_LABEL.get(f.get('severity'), f.get('severity'))}] {f.get('title')}")
        out.append(f"- 箇所: `{loc}`　確信度: {f.get('confidence')}")
        out.append(f"- 内容: {f.get('body')}")
        out.append(f"- 推奨対応: {f.get('recommendation')}")

    steps = so.get("next_steps") or []
    if steps:
        out.append("\n## 次のステップ")
        out.extend(f"- {s}" for s in steps)
    return "\n".join(out)


# -------------------------------------------------------------------- main

def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

    ap = argparse.ArgumentParser(description="agy (Antigravity CLI) によるレビュー")
    ap.add_argument("--mode", choices=["standard", "adversarial", "rewrite"], default="standard")
    ap.add_argument("--lang", choices=["auto", "ja", "en"], default="auto",
                    help="rewrite モードの言語（既定: かな・漢字の比率で自動判定）")
    ap.add_argument("--out", help="rewrite モードの修正後全文の保存先（既定: <原稿名>.agy-rewrite.<拡張子>）")
    ap.add_argument("--files", nargs="+", metavar="PATH", help="レビューするファイル（指定時は git 差分を使わない）")
    ap.add_argument("--scope", choices=["auto", "working-tree", "branch"], default="auto")
    ap.add_argument("--base", help="branch スコープの比較元 ref")
    ap.add_argument("--model", default=os.environ.get("AGY_REVIEW_MODEL", DEFAULT_MODEL))
    ap.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max"])
    ap.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_SEC, help="agy の制限時間（秒）")
    ap.add_argument("--max-chars", type=int, default=DEFAULT_MAX_CHARS, help="プロンプト上限文字数")
    ap.add_argument("--json-out", help="agy の結果 JSON の保存先（任意）")
    ap.add_argument("--dry-run", action="store_true", help="agy を呼ばず、組み立てたプロンプトの概要だけ表示")
    # 位置引数にすると可変長の --files に飲み込まれるため、必ずオプションで受け取る
    ap.add_argument("--focus", default="", help="重点的に見てほしい観点（自由記述）")
    args = ap.parse_args()

    cwd = Path.cwd()
    try:
        if args.mode == "rewrite":
            return run_rewrite(args, cwd)
        if args.files:
            kind, label, review_input, manifest = build_files_target(args.files, cwd)
        else:
            root = git_toplevel(cwd)
            if root is None:
                raise ReviewError("git 管理外のフォルダ（または git 未導入）。--files でレビュー対象ファイルを指定すること。")
            kind, label, review_input, manifest = build_git_target(args.scope, args.base, root)

        prompt = build_prompt(args.mode, kind, label, args.focus, review_input)
        if len(prompt) > args.max_chars:
            raise ReviewError(
                f"プロンプトが {len(prompt):,} 文字で上限 {args.max_chars:,} を超過。"
                "--files で対象を絞るか、--max-chars を引き上げること。"
            )
        if args.dry_run:
            print(f"[dry-run] mode={args.mode} kind={kind} model={args.model}")
            print(f"[dry-run] 対象: {label}")
            print(f"[dry-run] プロンプト {len(prompt):,} 文字")
            print("[dry-run] 送信内容（機密ファイルが含まれていないか確認すること）:")
            for m in manifest:
                print(f"  - {m}")
            return 0

        result = run_agy(prompt, args.model, args.effort, args.timeout, cwd)
        # 結果表示を先に行い、JSON 保存の失敗で数分かけたレビューを失わないようにする
        print(render(result, args.mode, label, args.model))
        if args.json_out:
            try:
                out_path = Path(args.json_out)
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            except OSError as e:
                print(f"agy-review: 警告: --json-out の保存に失敗: {e}", file=sys.stderr)
        return 0 if is_success(result) else 3
    except ReviewError as e:
        print(f"agy-review: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
