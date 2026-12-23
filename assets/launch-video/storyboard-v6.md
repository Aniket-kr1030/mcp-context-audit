# mcp-context-audit launch film v6: storyboard

Presenter revision of v5. Preview only, not posted.
Format: vertical 1080x1920 and wide 1920x1080, about 42 seconds, 30fps.
Same black canvas, headlines and morphing card as v5, retimed to the v6
speech track. No numbers, no em dashes, no URL.

Audio-first: the 8 lines were generated first as calm premium female speech,
measured, and the presenter takes directed to speak the exact lines at those
timings; segment onsets are aligned to the speech in assembly. Character
lock identical every scene: female anime professional, long wavy brown hair,
light blue eyes, beauty mark under left eye, black sleeveless ribbed
high-neck top, waist-up medium shot, eye-level, soft key camera-left, subtle
blue rim, plain black background, no text. One action + one camera move per
scene, gesture on the stressed word only, stillness otherwise. The video
tool caps at 6 generations per request, so scenes were generated as 4 paired
takes (1-2, 3-4, 5-6, 7-8) with a hard cut between scenes.

Presenter inset: bottom right (vertical), bottom left (wide), never covering
headline, card or captions. Captions carry the exact narration.

| # | Camera / action | Headline | Narration |
|---|-----------------|----------|-----------|
| 1 | locked-off, slight smile, open palm on "cost" | mcp-context-audit / Know what your tools cost. | mcp-context-audit. Know what your tools cost, before your agent pays. |
| 2 | slow dolly in, glance aside then camera | Your tools speak first. / Before your first prompt. | Every MCP server loads its tool descriptions into context, before you even ask a question. |
| 3 | static, tap gesture on "measures" | Measured, tool by tool. / From your config, or the servers themselves. | It reads your config, or asks servers directly, and measures each tool with a real tokenizer. |
| 4 | slow pan right, three finger counts | Duplicates. Vague. Confusable. / The tools your model may mix up. | It finds duplicates, vague descriptions, and tools so similar your model may pick the wrong one. |
| 5 | static, sweeping hand | Compress. Defer. Drop. / Keep what you need. Shed the rest. | Then it shows how to compress, defer, or drop tools, without losing what you need. |
| 6 | slow dolly in, serious, palm stop on "flagged" | Trust, verified. / Hidden instructions, flagged early. | It also scans descriptions for hidden instructions, so poisoned tools are flagged before you trust them. |
| 7 | static, nod on "stops" | It stays lean. / A CI gate guards the budget. | And a CI gate stops tool context from quietly growing back. |
| 8 | locked-off, smile hold | Day two. / of bullying GPUs into doing useful work. | Day two of bullying GPUs into doing useful work. |

Project: workspace/video-projects/fd182b7f-154c-513a-8b60-2308c38cfc0c
(brief, refs, audio, takes, build scripts). Renderer: build/render_v6_base.py
+ build_v6.py there. Loudness about -16 LUFS, true peak below -1.5 dBTP.
