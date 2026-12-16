# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "clinical-state-protocol",
#     "openai>=2.0",
# ]
#
# [tool.uv.sources]
# clinical-state-protocol = { path = "..", editable = true }
# ///
"""Any OpenAI-compatible endpoint: the Snapshot becomes one user message."""

import json
import os
from base64 import b64encode
from pathlib import Path

import csp

# Another provider is a different URL, key and model name. For OpenRouter:
# OPENAI_BASE_URL=https://openrouter.ai/api/v1 OPENAI_MODEL=openai/gpt-4.1-mini
MODEL = os.environ.get("OPENAI_MODEL", "gpt-4.1-mini")
NOW = "2026-01-01T11:00:00Z"
ECG = Path(__file__).parent / "files/ecg.png"

source = csp.Source()
source.add("orders/potassium", text="Serum potassium ordered.", available_at="2026-01-01T09:00:00Z")
source.add("results/potassium", text="Potassium 6.1 mmol/L", available_at=NOW)
source.add("ecg/strip", file=ECG, available_at="2026-01-01T09:30:00Z")

request = {"asOf": NOW}
snapshot, receipt = csp.query(request, source)

# The index and the items go in as text; each image or PDF goes in as its own part.
parts = [{"type": "text", "text": csp.text(snapshot) + json.dumps(snapshot["items"])}]
read = []
for item in snapshot["items"]:
    for file in item.get("attachments", ()):
        data = b64encode(csp.read(request, source, file["digest"])).decode()
        url = f"data:{file['mediaType']};base64,{data}"
        if file["mediaType"].startswith("image/"):
            parts.append({"type": "image_url", "image_url": {"url": url}})
        else:
            file_part = {"filename": item["reference"], "file_data": url}
            parts.append({"type": "file", "file": file_part})
        read.append(file["digest"])

messages = [
    {"role": "system", "content": "Answer only from the chart you are given."},
    {"role": "user", "content": [*parts, {"type": "text", "text": "Is the potassium back?"}]},
]


def complete(messages):
    from openai import OpenAI

    # The client reads OPENAI_API_KEY and OPENAI_BASE_URL, so a key only goes where it is sent.
    client = OpenAI()
    return client.chat.completions.create(model=MODEL, messages=messages).choices[0].message.content


def main(complete=complete):
    answer = complete(messages)
    # The Turn ties the answer to the Snapshot received and to the files read.
    output = [{"type": "answer", "content": answer}]
    turn, digest = csp.turn([receipt], output, read=[read], producer={"model": {"id": MODEL}})
    print(answer, f"\nturn {digest}")
    return turn


if __name__ == "__main__":
    if os.environ.get("OPENAI_API_KEY"):
        main()
    else:
        print(csp.text(snapshot), "\nSet OPENAI_API_KEY to call the model.")
