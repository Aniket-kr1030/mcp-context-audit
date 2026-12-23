# Changelog

## 0.5.0

- MCP server mode (`serve`): the auditor as five read-only MCP tools
  over stdio (`audit_config`, `security_scan`, `optimize_budget`,
  `diff_configs`, `policy_check`), no SDK dependency, protocol version
  negotiation, structured content. Probing is deliberately not exposed.
  Dogfood: its own definitions measure 782 tokens and scan clean.
- Plugin API (`plugins.py`): `@plugin` decorator and `finding()` helper,
  explicit loading via `--plugin module:attr` or `--plugin ./rules.py`,
  installed packages via `--entry-point-plugins`
  (`mcp_context_audit.plugins` entry point group). Broken plugins report
  as findings, never crash the audit. Example in
  `examples/example_plugin.py`.
- Policy packs (`policies.py`, `policy list|check`, `--policy` on
  `audit`, `check` and `security`, `policy` input on the GitHub Action):
  built-in permissive, balanced, strict and enterprise packs plus custom
  JSON (`examples/team-policy.json`). Budgets, context share, quality
  floors, severity ceilings and caps, forbidden capabilities, server
  allow/deny lists, annotation and pinned-launch requirements. Unknown
  keys rejected. Plugin findings count toward severity ceilings.
- Diff-aware security scan (`diff --security`,
  `--fail-on-new-severity`): introduced, resolved and persisting
  findings, severity increases count as introduced, risk delta, new and
  removed tools and servers. Gate pull requests on new findings only.
- Performance: overlap candidates via rarest-word prefix filtering
  (verified against brute force in tests), lookalike detection via
  deletion-variant indexing with folded names computed once, lookalike
  findings grouped by tool instead of rescanned per tool, token-count
  cache and identical-tool dedupe in `analyse`. Synthetic 1,000-tool
  stack: overlaps 0.71s to 0.04s, security scan 9.2s to 0.12s;
  5,000 tools: 0.23s and 0.63s. Benchmarks regenerated.
- Launch video actually rendered: `assets/launch-video/launch.mp4`,
  35s, 720x1280, H.264 + AAC, burned captions and an original
  synthesized score (no local TTS on the render machine, so no
  voiceover), cover frame and reproducible render script alongside.
- Docs site polish: `docs/index.html` is now a demo plus docs page
  (feature cards, install, policy and MCP-server setup), still a single
  file with no external assets.
- Review iterations caught: security-diff matching collapsing distinct
  findings that share rule and location (now matched on title too), a
  circular import through the package exports, and the auditor's own
  tool descriptions scoring below its own bar (fixed, now 90+).

## 0.4.0

- Tool security / tool-poisoning audit (`security`, `audit --security`,
  `check --fail-on-severity`): deterministic heuristic static scan of
  tool names, descriptions, schemas and server launch config. Detectors
  for hidden instruction and concealment phrasing, exfiltration and
  secret-access directions, tool priority hijack, system role framing,
  invisible, zero-width, bidi and unicode tag characters, homoglyph and
  mixed-script names, lookalike tools across servers, encoded blobs
  (including base64 that decodes to instruction-like text), embedded
  URLs and IPs, destructive and code-execution capability with
  unconstrained inputs, raw SQL surfaces, secret-shaped parameters,
  broad filesystem and network scope parameters, safety annotation
  mismatches (readOnlyHint, destructiveHint, openWorldHint,
  idempotentHint), and risky launch config (shell launch strings,
  download-and-run, broad home or root grants, unpinned packages and
  images, privileged containers, cleartext or credential-bearing
  remote URLs, secret-shaped arguments).
- Severity levels (critical, high, medium, low, info), per-tool risk
  score and grade, per-server rollup, capability inventory, findings
  with redacted evidence and remediation text. Env and header values
  are never printed; secret-looking text is redacted. Labelled
  throughout as a heuristic static scan, not proof of malice.
- CI gate: `--fail-on-severity` on `security`, `audit` and `check`,
  plus a `fail-on-severity` input on the GitHub Action. Security
  findings flow into SARIF output with `mcp-sec/*` rules.
- Calibration: the modelled realistic stack (45 tools) produces zero
  critical or high findings, four medium findings (raw SQL surface and
  its unenforced read-only claim, an unconstrained delete tool, a
  whole-home-directory filesystem grant) and seven info notes, with 43
  of 45 tools clean. The new `examples/poisoned.json` fixture (fake
  secrets and endpoints, do not connect to it) produces 29 findings:
  10 critical, 11 high, 7 medium, 1 info.
- False-positive guards: defensive wording ("never send data to
  external servers") is not flagged, documentation links and `$schema`
  URLs are not embedded endpoints, pagination tokens are not secret
  parameters, a plain path parameter is not broad scope, and pinned
  packages with path arguments are not unpinned.

## 0.3.0

- Wrong-tool risk simulation (`simulate`, `audit --simulate`): paraphrased
  intents routed by a deterministic, synonym-aware TF-IDF lexical router.
  Accuracy, margins, confusion pairs, per-tool risk, duplicate qualified
  name warnings. Labelled intents via `--intents`. Explicitly a lexical
  proxy, not a model measurement.
- Description rewrite suggestions (`rewrite`): built only from name,
  schema and overlap evidence, rescored and recounted, do-not-use
  boundaries against confusable tools, parameter description suggestions.
  Needs-human placeholders where the config is silent; rewritten manifest
  applies evidence-based suggestions only.
- Token budget optimizer (`optimize`, `audit --optimize-budget`): per-tool
  keep/compress/defer/drop under an upfront budget, exact dynamic
  programming with labelled greedy fallback, mandatory need coverage,
  infeasible budgets explained.
- History and watch: append-only JSONL snapshots (`history record/show`)
  with trend, sparkline and biggest movers; hash-based `watch` that
  survives broken intermediate saves.
- SARIF 2.1.0 output (`--format sarif` on audit and check) plus a
  `sarif-output` input on the GitHub Action.
- Config discovery (`discover`, `audit --discover`): VS Code, Cursor,
  Claude Desktop, Claude Code and Windsurf locations per platform,
  workspace first, deduplicated, secret values never printed.
- pre-commit hook (`.pre-commit-hooks.yaml`) and copy-ready example.
- Launch video script, captions, cover and terminal demo in
  `assets/launch-video/`, numbers verified against the modelled stack.
- Review fixes: synonym canonicalisation so simulation measures object
  overlap rather than spelling, rewrite openings rebuilt from tool names
  when existing text is vague filler, generic parameter names flagged
  needs-human, duplicate qualified names surfaced in simulation.

## 0.2.0

- Schema compression suggestions with measured savings and risk labels
  (safe / review / behaviour), plus `compress` command and compressed
  manifest output. Combined totals recount, never double count.
- Cost model: `--price-per-1m`, `--calls`, prompt-cache blending.
  Cost per call and per 1,000 calls.
- Deferred-loading simulation: upfront stub cost vs full schemas.
- Live probing for Streamable HTTP and legacy SSE servers, with
  Mcp-Session-Id handling and tools/list pagination on all transports.
  Stdio probing now passes config env; env/header values never printed.
- Realistic modelled stack fixture (5 servers, 45 tools), benchmarks
  against naive estimates, GitHub Action, web demo, markdown report.
- JSONC configs (comments, trailing commas), stdin config with `-`,
  title/outputSchema/annotations counted, CLI input validation.
- Review fixes: sibling tools flagged without drop suggestions,
  boilerplate filtered from overlap scoring, duplicate-name subset and
  diff handling, compression never deletes a parameter named "title".

## 0.1.0

- Audit MCP configs: per-server and per-tool token cost (tiktoken).
- Description quality scoring with explained flags.
- Duplicate and overlap detection with keep/drop suggestions.
- Minimal subset recommendation by capability need and budget.
- CI budget gate: tokens, tool count, quality floor, context share.
- Reports: text, JSON, CSV, single-file HTML. Config diff in tokens.
- Optional stdio probing via tools/list for servers without embedded tools.
