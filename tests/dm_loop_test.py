"""Checks the Claude DM conversation loop with a fake API client (no key needed):
tool calls run on the table, every tool_use gets a tool_result, host questions get relayed."""
import os, sys, threading, time, random
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
from tq import campaign as cp
from tq.table import Table
from tq.simhub import SimHub
from tq.dm import ClaudeDM

class Block(dict):
    def model_dump(self, **kw): return dict(self)

class Usage: input_tokens = 100; output_tokens = 50; cache_read_input_tokens = 0

class Resp:
    def __init__(self, blocks, stop="tool_use"):
        self.content = [Block(b) for b in blocks]; self.stop_reason = stop; self.usage = Usage()

n = [0]
def tu(name, **inp):
    n[0] += 1
    return {"type": "tool_use", "id": f"t{n[0]}", "name": name, "input": inp}

SCRIPT = [
    [tu("narrate", text="Fog rolls in over Saltmere.", title="The Drowned Lantern"), tu("move_to_scene", scene="docks")],
    [{"type": "thinking", "thinking": "The party should meet Dell first.", "signature": "SIG123"},
     {"type": "text", "text": "Dell waves you over."}, tu("offer_choices", prompt="What now?", options=["Talk to Dell", "Watch Tobin"])],
    [tu("ability_check", character="Bren", skill="insight", dc=13, reason="Tobin's story")],
    [tu("reveal_secret", id="tobin_spy"), tu("note", text="Party suspects Tobin."), tu("move_to_scene", scene="lighthouse")],
    [tu("start_combat", encounter="bandits", surprise="foes")],
    [tu("offer_choices", prompt="Next?", options=["Search", "Leave"])],
    [tu("bogus_tool", x=1), tu("damage", character="Nobody", amount=3)],
    [tu("end_adventure", outcome="success", epilogue="The light burns again.")],
]

class FakeMessages:
    def __init__(self): self.calls = []
    def create(self, **kw):
        msgs = kw["messages"]
        # every assistant tool_use must be answered in the next user message
        for i, m in enumerate(msgs):
            if m["role"] == "assistant":
                ids = {b["id"] for b in m["content"] if b["type"] == "tool_use"}
                if ids:
                    nxt = msgs[i + 1]["content"]
                    got = {b["tool_use_id"] for b in nxt if isinstance(b, dict) and b.get("type") == "tool_result"}
                    assert ids == got, (ids, got)
        assert msgs[0]["role"] == "user"
        # the system prompt must never change during a game (thinking blocks are bound to it)
        if self.calls:
            assert kw["system"] == self.calls[0]["system"], "system prompt changed mid-game"
        last = max(i for i, m in enumerate(msgs) if m["role"] == "assistant") if any(m["role"] == "assistant" for m in msgs) else -1
        for i, m in enumerate(msgs):
            if m["role"] == "assistant":
                for b in m["content"]:
                    if b["type"] == "thinking":
                        assert i == last, "an old thinking block was sent back"
                        assert b.get("thinking") and b.get("signature") == "SIG123", b
        self.calls.append(dict(kw, system=[dict(s) for s in kw["system"]]))
        step = len(self.calls) - 1
        return Resp(SCRIPT[step] if step < len(SCRIPT) else [tu("end_adventure", outcome="success", epilogue="x")])

class FakeClient:
    def __init__(self): self.messages = FakeMessages()

random.seed(1)
camp = cp.load(os.path.join(os.path.dirname(__file__), "..", "campaigns", "drowned_lantern.yaml"))
st = cp.CampaignState()
hub = SimHub(3, speed=0.02, log=lambda s: None)
host = []
t = Table(hub, pace=0.02, log=lambda s: None, host_log=host.append)
t.join(2)
client = FakeClient()
dm = ClaudeDM(t, camp, st, client=client)
# the host types a question while the first vote is open
def typer():
    while not any("[VOTE]" in h for h in host):
        time.sleep(0.01)
    t.commands.put("Can we see the lighthouse from here?")
threading.Thread(target=typer, daemon=True).start()
done = threading.Event()
def go():
    dm.run(); done.set()
threading.Thread(target=go, daemon=True).start()
assert done.wait(120), "DM loop did not finish"
calls = client.messages.calls
flat = [b for c in calls for m in c["messages"] for b in (m["content"] if isinstance(m["content"], list) else [{"type": "text", "text": m["content"]}])]
relayed = any("Can we see the lighthouse" in str(b) for b in flat)
results = [b for b in flat if b.get("type") == "tool_result"]
print("API calls:", len(calls), " tool results seen:", len(results), " question relayed:", relayed)
print("secrets:", st.secrets, " fought:", st.fought, " notes:", st.notes, " ended:", st.ended)
print("unknown tool handled:", any("Unknown tool bogus_tool" in str(b) for b in flat),
      " bad name handled:", any("No character called" in str(b) for b in flat))
assert relayed and st.ended == "success" and "bandits" in st.fought
print("DM LOOP OK")
