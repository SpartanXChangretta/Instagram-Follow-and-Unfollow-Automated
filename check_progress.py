"""Quick progress check - safe to run any time even with main script running; does not affect anything"""
import json
import time
from pathlib import Path

state = json.loads((Path(__file__).parent / "state.json").read_text(encoding="utf-8"))
now = time.time()
hour = sum(1 for t in state["actions"] if t > now - 3600)
day = sum(1 for t in state["actions"] if t > now - 86400)
print(f"unfollowed so far:    {len(state['unfollowed'])}")
print(f"actions last hour:    {hour} (cap 40)")
print(f"actions last 24h:     {day} (cap 150)")
           