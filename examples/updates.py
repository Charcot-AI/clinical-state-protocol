# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "clinical-state",
# ]
#
# [tool.uv.sources]
# clinical-state = { path = "..", editable = true }
# ///
"""Updates: a result arrives while the agent runs, and the next model call reads it."""

import csp

DAY = "2026-01-01T"
clock = {"now": f"{DAY}10:00:00Z"}
source = csp.Source(clock=lambda: clock["now"])
source.add("orders/potassium", text="Serum potassium ordered.")


def deliver(reference, text):
    """What a webhook does: one more version in the source, stamped by the source clock."""
    return source.add(reference, text=text)


def refresh(held=None):
    """Query before a model call; report whether the items differ from the held Receipt."""
    snapshot, receipt = csp.query({"asOf": clock["now"]}, source)
    # The Snapshot digest covers asOf, so only the item list tells whether the state changed.
    changed = held is None or receipt["items"] != held["items"]
    return snapshot, receipt, changed


if __name__ == "__main__":
    first, held, _ = refresh()
    print(csp.text(first))

    clock["now"] = f"{DAY}11:00:00Z"
    deliver("results/potassium", "Potassium 6.1 mmol/L")
    # The Snapshot already handed to the agent is a value; it still holds one item.
    print(f"held: {len(first['items'])} item\n")

    for now in (f"{DAY}11:00:05Z", f"{DAY}11:00:10Z"):
        clock["now"] = now
        snapshot, receipt, changed = refresh(held)
        if changed:
            held = receipt
            print(csp.text(snapshot))
        else:
            print(f"{now}: unchanged, keep the context")
