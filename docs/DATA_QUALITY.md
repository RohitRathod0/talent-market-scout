# Data-quality fixes

Sample 02 was re-run after six fixes (employer normalisation, pay by seniority, management-title
exclusion, comparative insights, skill canonicalisation, trace numbering), but each live run fetches
different postings. To isolate the code changes, the 256 postings analysed in the sample as it stood
before the fixes are replayed through both versions of the facts code, reusing the stored model
verdicts, seniority, skills and stated pay: no model or Adzuna calls. The old code reproduces the
old brief exactly. To reproduce, from the repo root:

```
python scripts/replay_fixes.py
```

| | Before | After |
|---|---|---|
| Relevant postings | 226 (132 title match, 94 model) | 211 (130 title match, 81 model) |
| Employers | 105 | 101 |
| Recommended band | $143k–$190k | $143k–$198k |
| Band basis | P25–P75 of 67 postings that disclose pay | P25–P75 of 35 senior postings that disclose pay (most common level; none requested) |
| Top 5 skills | Java 18, AI 11, Cloud infrastructure 7, Full Stack 7, .NET 6 | Java 18, AI 16, Cloud infrastructure 7, .NET 6, Distributed systems 6 |

- 14 manager or director titles had counted as relevant; one Oracle cross-post merged under the new
  employer key. "Chief" is not treated as a management word, so "Chief Software Engineer, Database
  Architecture" stays relevant.
- The overall median is unchanged ($169k); the band moves because it now comes from senior roles
  only (senior: 35 postings, median $173k; mid: 5 postings, median $135k), so it no longer mixes
  levels.
- AI gains 5 postings from variants ("AI tools", "Artificial Intelligence", "AI platforms" and
  others); Full Stack (7) is dropped as a label, not a skill.
