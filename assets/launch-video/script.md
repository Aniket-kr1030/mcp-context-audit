# Launch video: mcp-context-audit (Day 2)

Format: 35 second vertical 9:16 (720x1280 or 1080x1920), dark terminal
cinematic, amber accent, calm voiceover, original electronic score low
under voice. No people, no company logos, no em dashes in on-screen text.
Every number below is real output from the bundled modelled stack
(5 servers, 45 tools, descriptions paraphrased, labelled as modelled).

## Hook (0-3s)

Visual: black screen. A context window bar fills from the left in amber
before any prompt appears. Cursor blinks in the remaining space.

On-screen: YOUR TOOLS ATE 8% OF THE WINDOW. YOU TYPED NOTHING.

Voiceover: "Your MCP tools eat context before your first prompt."

## The measure (3-11s)

Visual: terminal. `mcp-context-audit audit realistic-stack.json` runs.
Server rows land one by one: github, filesystem, postgres, brave-search,
memory. Counter settles.

On-screen: 5 SERVERS. 45 TOOLS. 10,242 TOKENS.

Voiceover: "Five common servers. Forty-five tools. Ten thousand tokens,
gone before you type."

## The confusion (11-19s)

Visual: two tool cards slide together, edit_file and
create_or_update_file, descriptions highlight overlapping words. A
routing arrow wobbles between them, then picks the wrong one. Red tick.

On-screen: WRONG-TOOL SIMULATION: 84 OF 86 ROUTED RIGHT. 1 PAIR CONFUSED.

Voiceover: "Worse, near-duplicate tools are how models pick the wrong
tool. So it simulates that too."

## The fix (19-29s)

Visual: budget slider drags to 4,000. Tool cards compress, some fold
into one-line stubs, none disappear. Counter: 10,242 to 4,000. A green
CI gate check stamps PASS.

On-screen: OPTIMIZER: 4,000 TOKEN BUDGET. 93% UTILITY KEPT. CI GATE: PASS.

Voiceover: "Give it a budget. It compresses, defers, and gates the total
in CI so it cannot grow back."

## Close (29-35s)

Visual: repo name types itself. Day line under it. Context bar now
mostly empty, cursor confident.

On-screen: mcp-context-audit. OPEN SOURCE.
Day 2 of bullying GPUs into doing useful work.

Voiceover: "mcp-context-audit. Open source. Day two of bullying GPUs
into doing useful work."

## Shot list

1. Context bar filling, black background, amber fill, blinking cursor.
2. Terminal audit run, rows landing on beat, counter to 10,242.
3. Two confusable tool cards, overlap highlight, wrong routing arrow.
4. Budget slider to 4,000, cards compress and fold, CI PASS stamp.
5. Repo name type-on, day line, empty context bar.

## Production notes

- Terminal footage: run `terminal-demo.sh` in this folder and screen
  record, or recreate rows as motion graphics with exact numbers.
- Cover frame: `cover.svg` in this folder (export at 1080x1920).
- Captions: `captions.srt` in this folder, timed to the voiceover.
- Label the stack as modelled wherever 10,242 appears in a caption or
  post. The number is measured; the fixture descriptions are paraphrased.
- Voice: calm narrator, not a claim of Aniket's voice. If Aniket records
  a voice sample, re-render with acted delivery from that reference.
