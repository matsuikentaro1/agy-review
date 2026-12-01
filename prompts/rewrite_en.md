<task>
Edit the manuscript below so that it is easier to read for readers of a medical journal.
User focus: {{USER_FOCUS}}
</task>

<hard_constraints>
1. Do not change the meaning. Do not add or remove information (merging true duplicates is fine).
2. Keep every number, unit, statistic, year, and citation marker ([1], [2-4], (5), superscripts) exactly as written.
3. Do not change technical terms, drug names, disease names, or abbreviations.
4. Never make a claim stronger: do not drop hedges, do not turn association into causation, do not add intensifiers (strong, robust, clearly, markedly …). Softening wording that overstates the evidence is allowed, but list every such edit in changes.
Keep the heading and paragraph structure and the Markdown syntax of the original.
</hard_constraints>

<tool_policy>
The whole manuscript is provided below. Do not call any tools.
</tool_policy>

<output>
- rewritten_text: the full edited text, from the first line to the last, with nothing omitted
- changes: the main edits. original = the original passage, revised = your version, reason = a short reason written in Japanese
- notes: points the author should check (written in Japanese; empty array if none)
</output>

<manuscript>
{{REVIEW_INPUT}}
</manuscript>
