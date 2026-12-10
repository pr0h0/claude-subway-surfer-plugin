import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from brainrot import clean

cases = {
    "Saved to `/home/pr0h0/Videos/claude-brainrot/brainrot-20261210-134116.mp4` now": "Saved to brainrot mp4 now",
    "See scripts/brainrot.py:42 for it": "See brainrot py line 42 for it",
    "Cache in ~/.cache/claude-brainrot/pexels/": "Cache in pexels folder",
    "toggle on/off and and/or stay": "toggle on/off and and/or stay",
    "commit a1b2c3d4e fixed id 1b089317-1722-4059-9337-7dd1b0d9f0cf": "commit fixed id an ID",
    "put it in fonts/ at 120px, took 150ms and 19MB": "put it in fonts at 120 pixels, took 150 milliseconds and 19 megabytes",
    "took 2026 ms, id 123456789": "took 2026 milliseconds, id a long number",
}
for src, want in cases.items():
    got = clean(src, 9999)
    assert got == want, f"{src!r}\n  got  {got!r}\n  want {want!r}"
print("ok", len(cases))
