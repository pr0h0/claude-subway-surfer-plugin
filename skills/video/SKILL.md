---
name: video
description: Render Claude's previous response as a narrated, captioned gameplay-background video and play it.
disable-model-invocation: true
allowed-tools: [Bash]
---

Run exactly this, then reply with one line: the video path it printed (or the error/install hint it printed). Do not summarize or repeat the previous response.

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/brainrot.py" render --previous
```
