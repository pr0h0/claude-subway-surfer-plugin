# brainrot — Claude responses as narrated gameplay videos

Turns Claude Code's last response into a vertical video: TTS narration, burned-in captions, gameplay footage behind it. Then opens it.

## Install
```bash
sudo apt install ffmpeg            # required
pipx install edge-tts              # best voice (online); falls back to piper / espeak-ng / say
```
In Claude Code:
```
/plugin marketplace add /home/pr0h0/Projects/claude-subway-surfer-plugin
/plugin install brainrot@brainrot-local
```

## Use
- `/brainrot:video` — render the previous response and play it
- `/brainrot:auto on|off|status` — auto-render after every response (Stop hook, runs detached, never blocks)

## Background footage
Drop your own gameplay clips (`.mp4/.mkv/.webm/.mov`) into `~/.config/claude-brainrot/backgrounds/`.
Videos are a fast-cut montage (`cut_every`, default 4s) of random segments from your clips plus the Pexels pool.
No clips at all = procedural animated background.

### Pexels (free stock footage)
Set `PEXELS_API_KEY` (env var, `pexels_api_key` in config, or a `.env` in the plugin root or `~/.config/claude-brainrot/`).
Each render pulls one fresh portrait clip (parkour, skating, slime, drone racing… see `pexels_queries`) into
`~/.cache/claude-brainrot/pexels`, a rotating pool of `pexels_cache_max`=30. Offline or bad key → cached clips are used.

## Captions
Short-form style: 1–3 uppercase words at a time, Anton font (bundled, OFL), pop-in bounce, white/yellow/green cycle.
With edge-tts, captions are synced per sentence.

## Config — `~/.config/claude-brainrot/config.json`
| key | default |
|---|---|
| `auto` | `false` |
| `background_dir` | `~/.config/claude-brainrot/backgrounds` |
| `output_dir` | `~/Videos/claude-brainrot` (keeps last `keep`=20) |
| `tts` | `auto` (`edge-tts`, `piper`, `espeak-ng`, `espeak`, `say`) |
| `voice` | edge-tts voice (`en-US-GuyNeural`), piper `.onnx` path, or espeak voice |
| `player` | `""` = xdg-open/open; e.g. `"mpv --really-quiet --ontop"` |
| `size` | `720x1280` |
| `max_chars` / `min_chars` | `2500` / `40` |

Auto-mode render errors go to `/tmp/claude-brainrot.log`.
