# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "clinical-state-protocol",
#     "anthropic>=0.80",
# ]
#
# [tool.uv.sources]
# clinical-state-protocol = { path = "..", editable = true }
# ///
"""Anthropic Messages API: the Snapshot becomes the content blocks of one user message."""

import json
import os
from base64 import b64encode
from pathlib import Path

import csp

MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-4-5")
SYSTEM = "Answer only from the chart you are given."
NOW = "2026-01-01T11:00:00Z"
ECG = Path(__file__).parent / "files/ecg.png"

source = csp.Source()
source.add("orders/potassium", text="Serum potassium ordered.", available_at="2026-01-01T09:00:00Z")
source.add("results/potassium", text="Potassium 6.1 mmol/L", available_at=NOW)
source.add("ecg/strip", file=ECG, available_at="2026-01-01T09:30:00Z")

request = {"asOf": NOW}
snapshot, receipt = csp.query(request, source)

# The index and the items go in as text; each image or PDF goes in as its own block.
blocks = [{"type": "text", "text": csp.text(snapshot) + json.dumps(snapshot["items"])}]
read = []
for item in snapshot["items"]:
    for file in item.get("attachments", ()):
        data = b64encode(csp.read(request, source, file["digest"])).decode()
        kind = "image" if file["mediaType"].startswith("image/") else "document"
        blocks.append(
            {
                "type": kind,
                "source": {"type": "base64", "media_type": file["mediaType"], "data": data},
            }
        )
        read.append(file["digest"])

messages = [
    {"role": "user", "content": [*blocks, {"type": "text", "text": "Is the potassium back?"}]}
]


def complete(messages):
    from anthropic import Anthropic

    reply = Anthropic().messages.create(
        model=MODEL, max_tokens=512, system=SYSTEM, messages=messages
    )
    return reply.content[0].text


def main(complete=complete):
    answer = complete(messages)
    # The Turn ties the answer to the Snapshot received and to the files read.
    output = [{"type": "answer", "content": answer}]
    turn, digest = csp.turn([receipt], output, read=[read], producer={"model": {"id": MODEL}})
    print(answer, f"\nturn {digest}")
    return turn


if __name__ == "__main__":
    if os.environ.get("ANTHROPIC_API_KEY"):
        main()
    else:
        print(csp.text(snapshot), "\nSet ANTHROPIC_API_KEY to call the model.")
