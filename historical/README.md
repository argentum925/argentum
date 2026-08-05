# historical/

This directory preserves working documents inherited from **DigiByte Core**, the
codebase argentum was re-ported onto. They describe DigiByte's own development
process — not argentum's — so they are kept out of the active `doc/`, `reports/`,
and `test/` trees, but retained here for provenance rather than deleted.

Nothing in the build, the tests, or the runtime consults these files. They are a
record of where the tree came from.

The layout mirrors the original paths, under this root:

- `historical/doc/ai/` — AI-assisted PR / issue drafts and response templates
- `historical/doc/v8.26_AI/` — test-fix prompt template
- `historical/doc/merge/` — the DigiByte-to-Bitcoin-v26 merge spec and prompt
- `historical/doc/btc-upstream-merge.md` — guide for merging Bitcoin upstream into DigiByte
- `historical/doc/DANDELION_INFO.md` — DigiByte's v8.22.2 Dandelion++ guide, describing the
  implementation argentum was re-ported from. argentum's own has diverged; `doc/DANDELION_INFO.md`
  documents what this tree runs
- `historical/reports/` — DigiByte multi-algo / fee / Dandelion / feature analysis and RPC-audit reports
- `historical/test/DIGISWARM_AI/` — DigiByte's DIGISWARM test-fix prompts and progress trackers
