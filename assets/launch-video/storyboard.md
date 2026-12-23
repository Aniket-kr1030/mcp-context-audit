# mcp-context-audit v0.5.0 launch film v3: storyboard

Format: vertical 1080x1920 (Instagram) and wide 1920x1080 (LinkedIn/X), same
story reframed (wide: headline left, card right; vertical: headline top, card
centre). 36s, 30fps. Black canvas, white Inter type, one blue accent, red only
for the security flag. One card shape morphs through every scene, never cut.
Content swaps with a short blur. Closed-form springs, tiny overshoot at most.
Slow push-in per scene. A cursor clicks the action that drives each change.
No voiceover (no quality TTS available): burned captions carry the words.
Sparse original piano and ambient score, soft UI clicks synced to cursor
clicks, tick on number landings, near-silence before the wordmark.
Target loudness about -16 LUFS, true peak below -1 dBTP.
No em dashes anywhere. Repo is not public yet, so the film shows the name
only, never a URL.

Real numbers only, as briefed: 45 tools, 5 servers, 10,242 tokens upfront,
8.0% of 128k, compression saves 3,488 tokens (34%), deferred loading 1,081
upfront (89% saved), security scan catches poisoned tools, 203 tests.

| # | Time | Headline | Card (same shape, morphing) | Caption | Sound |
|---|------|----------|-----------------------------|---------|-------|
| 1 | 0.0-4.5 | Your tools speak first. / Before your first prompt. | Tool list: 5 server rows, header TOOL CONTEXT, footer 45 tools, 5 servers | 45 tools. 5 servers. Loaded before you type. | First piano note, soft |
| 2 | 4.5-9.0 | 10,242 / tokens, before your first prompt | Counter lands on 10,242, bar fills to 8.0% of a 128k window, Compress button | 10,242 tokens upfront. 8.0% of a 128k window. | Tick as counter lands, cursor click at 8.6 |
| 3 | 9.0-13.5 | Say less. Mean the same. | Card physically narrows, rows tighten, 3,488 tokens saved, 34% smaller, Defer loading button | Compression saves 3,488 tokens. That is 34%. | Soft whoosh on morph, click at 13.1 |
| 4 | 13.5-18.0 | Load tools when needed. | Deferred stack: 1,081 upfront in front, rest greyed behind, 89% saved upfront, Run scan button | Deferred loading: 1,081 tokens upfront. 89% saved. | Piano motif returns, click at 17.6 |
| 5 | 18.0-22.5 | Trust, verified. | Scan line sweeps the rows, one poisoned tool flagged and caught | The security scan catches poisoned tools. | Low note on flag, soft confirm tick |
| 6 | 22.5-26.5 | Built to be checked. | 203 counter, three check rows settle | 203 tests. Every claim checked. | Tick on 203 |
| 7 | 26.5-30.5 | Day 2. / of bullying GPUs into doing useful work. | v0.5.0 with audit, compress, defer, scan checklist | Day 2 of bullying GPUs into doing useful work. | Motif, warmer chord |
| 8 | 30.5-36.0 | mcp-context-audit / Know what your tools cost. | Card settles into a quiet pill under the wordmark, Aniket-kr1030, v0.5.0 | (none, wordmark holds) | Near-silence, final note, decay |

Direction notes:
- One idea per scene, settled hold at least 1.5s, exit is the morph itself.
- Frame 0 is composed and readable muted: headline plus tool list.
- Cursor appears only to cause a change, then leaves. Press scale and a thin
  ripple ring on each click. No particle bursts, no glows, no bounce.
- Wide version is reframed, not padded: type block left, card right,
  caption bottom left. Vertical keeps captions clear of platform UI zones.
