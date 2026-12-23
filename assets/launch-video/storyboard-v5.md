# mcp-context-audit launch film v5: storyboard

Explainer revision of v4. Preview only, not posted.
Format: vertical 1080x1920 and wide 1920x1080 (reframed, not padded),
about 40 seconds, 30fps. Black canvas, white Inter type, one blue accent,
amber for findings, red only for the security flag, green for the CI gate.
One card shape morphs through every scene, never cut. Content swaps with a
short blur. Slow reveals, settled holds, slow push-in per scene.

Key changes from v4:
- The wordmark scene comes first: frame 0 opens on "mcp-context-audit"
  huge with "Know what your tools cost." and the narrator smiling to camera.
- Narration and on-screen text explain what it does and how it works.
- No numbers anywhere: no token counts, no percentages, no test counts,
  no version number, in voice, captions, headlines or cards.
- No em dashes, no URL.

Narrator: same female anime professional character as v4, inset bottom
right (vertical) and bottom left (wide), never covering text. Calm premium
female narration, sparse piano low underneath. Captions carry the exact
narration, bottom left (vertical) and beside the narrator (wide).

| # | Time | Headline | Card (same shape, morphing) | Narration |
|---|------|----------|-----------------------------|-----------|
| 1 | 0.0-5.2 | mcp-context-audit / Know what your tools cost. | audit, compress, defer, scan settle in with dots; "before your agent pays" | mcp-context-audit. Know what your tools cost, before your agent pays. |
| 2 | 5.2-10.6 | Your tools speak first. / Before your first prompt. | Tool list loads row by row; empty prompt box appears last | Every MCP server loads its tool descriptions into context, before you even ask a question. |
| 3 | 10.6-16.2 | Measured, tool by tool. / From your config, or the servers themselves. | Config card scanned row by row; measurement bars grow, checks land; "measured with a real tokenizer" | It reads your config, or asks servers directly, and measures each tool with a real tokenizer. |
| 4 | 16.2-21.5 | Duplicates. Vague. Confusable. / The tools your model may mix up. | Duplicate, vague and too-similar tools highlighted amber with tags | It finds duplicates, vague descriptions, and tools so similar your model may pick the wrong one. |
| 5 | 21.5-26.0 | Compress. Defer. Drop. / Keep what you need. Shed the rest. | Card rows compress, deferred tools dim behind, unneeded tool fades out | Then it shows how to compress, defer, or drop tools, without losing what you need. |
| 6 | 26.0-31.4 | Trust, verified. / Hidden instructions, flagged early. | Scan line sweeps the rows; unknown server flagged red; "Hidden instruction flagged." | It also scans descriptions for hidden instructions, so poisoned tools are flagged before you trust them. |
| 7 | 31.4-35.5 | It stays lean. / A CI gate guards the budget. | Context bar grows into a green gate and stops; check shield; "growth blocked, every merge" | And a CI gate stops tool context from quietly growing back. |
| 8 | 35.5-40.2 | Day two. / of bullying GPUs into doing useful work. | Quiet pill: mcp-context-audit, Know what your tools cost. | Day two of bullying GPUs into doing useful work. |

Direction notes:
- One idea per scene, settled hold before each morph.
- Frame 0 is composed and readable muted: wordmark, subtitle, narrator.
- Loudness about -16 LUFS integrated, true peak below -1.5 dBTP.
- Renderer: render_launch_v5.py in this folder.
