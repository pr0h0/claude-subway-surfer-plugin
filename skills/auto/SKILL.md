---
name: auto
description: Turn automatic video generation after every response on or off, or show the brainrot config.
argument-hint: on | off | status
disable-model-invocation: true
allowed-tools: [Bash]
---

Run this and reply with the one line it prints:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/brainrot.py" auto $ARGUMENTS
```
