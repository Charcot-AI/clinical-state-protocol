# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "clinical-state-protocol",
# ]
#
# [tool.uv.sources]
# clinical-state-protocol = { path = "..", editable = true }
# ///
"""Quickstart: the same question at 10:00 and at 11:00 gets two different answers."""

import csp

DAY = "2026-01-01T"
source = csp.Source()
source.add("orders/potassium", text="Serum potassium ordered.", available_at=f"{DAY}09:00:00Z")
# The sample is from 09:00, but nobody could read the result before 11:00.
source.add(
    "results/potassium",
    text="Potassium 6.1 mmol/L",
    valid_time=f"{DAY}09:00:00Z",
    available_at=f"{DAY}11:00:00Z",
)

for hour in ("10", "11"):
    snapshot, receipt = csp.query({"asOf": f"{DAY}{hour}:00:00Z"}, source)
    print(csp.text(snapshot))
