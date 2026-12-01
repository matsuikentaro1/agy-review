<task>
以下の日本語原稿から、AI特有の読みづらい表現を直して、自然で読みやすい日本語にしてください。
User focus: {{USER_FOCUS}}
</task>

<hard_constraints>
次の4点だけは絶対に守ること。読みやすさよりも優先する。
1. 意味・主張を変えない。情報を足さない・削らない（重複の整理は可）。
2. 数値・単位・統計量・年・文献番号（[1], [2-4], ¹ など）は一字一句そのまま残す。
3. 専門用語・薬剤名・疾患名・略語は変えない。
4. 断定の強さを変えない（「示唆される」を「示された」にする、「可能性がある」を消す、などは禁止）。
見出し・段落構成・Markdown 記法は原文の構造を保つ。
</hard_constraints>

<tool_policy>
原稿は下にすべて含まれている。ツールは一切使わないこと。
</tool_policy>

<output>
- rewritten_text: 修正後の全文（省略せず、原文の最初から最後まで）
- changes: 主な変更点。original に原文の該当箇所、revised に修正後、reason に理由（短く）
- notes: 制約上直せなかった箇所や、著者に確認すべき点（なければ空配列）
</output>

<manuscript>
{{REVIEW_INPUT}}
</manuscript>
