#!/usr/bin/env bash
# Terminal footage for the launch video. Run from the repo root after
# `pip install .`. Numbers match script.md.
set -euo pipefail
mcp-context-audit audit examples/fixtures/realistic-stack.json --compress --deferred
mcp-context-audit simulate examples/fixtures/realistic-stack.json
mcp-context-audit optimize examples/fixtures/realistic-stack.json --budget 4000 --need search
mcp-context-audit check examples/fixtures/realistic-stack.json --budget 11000 --min-score 60
