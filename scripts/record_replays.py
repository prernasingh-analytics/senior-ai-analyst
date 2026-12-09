"""Record the four demo investigations (real MCP tool calls on real data) for the landing page replays.

    python scripts/record_replays.py      -> site/replays.js
"""
import asyncio
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import demo  # noqa: E402


async def main():
    out = {}
    for key, p in demo.PLAYBOOKS.items():
        events = [ev async for ev in demo.investigate(p["question"], session_id=f"replay-{key}")]
        out[key] = {"question": p["question"], "events": events}
        ans = next(e for e in events if e["type"] == "answer")
        print(f"{key:<14} {sum(e['type'] == 'tool_call' for e in events):>2} tool calls  traced {ans['trace']['traced']}/{ans['trace']['numbers']}")
    js = (f"// Recorded {date.today()} by scripts/record_replays.py: demo-mode investigations through the MCP server.\n"
          f"window.REPLAYS = {json.dumps(out, ensure_ascii=False, separators=(',', ':'))};\n")
    (ROOT / "site" / "replays.js").write_text(js)
    print(f"site/replays.js {len(js) / 1024:.0f} KB")


asyncio.run(main())
