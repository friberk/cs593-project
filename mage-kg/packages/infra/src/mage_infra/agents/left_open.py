"""What a piece of work stopped in its first phase leaves open (ADR 0054), for a work run in a
session (`mage_infra.agents.work`)."""

from mage_core.agents import TurnRequest

from mage_infra.agents import image
from mage_infra.agents.image import Image
from mage_infra.agents.record import Record
from mage_infra.agents.submission import allowed


async def state_open(
    request: TurnRequest, record: Record, before: Image, last: Image
) -> str | None:
    """Code states open what the files of the last typed submission (`last`, which the checkout
    holds) still owe (`TurnRequest.open_obligations`). When it cannot (a problem it may not state
    open is left), a piece of work that is not put back is left as it is (None); one that is (a
    specification, `TurnRequest.puts_back`) keeps the agent's own files in the record
    (`not_kept`), is put back to `before`, and is asked again. What was stated, as the outcome's
    feedback; None when the work is not ended so."""
    assert request.open_obligations is not None
    opened = await request.open_obligations(request.checkout)
    blocking = opened.blocking
    if not opened.ends and not request.puts_back:
        return None
    if not opened.ends:
        record.not_kept = {
            path: data.decode("utf-8", errors="replace")
            for path, data in sorted(last.items())
            if allowed(request, path) and data != before.get(path)
        }
        image.put_back(request.checkout, before)
        record.put_back = True
        opened = await request.open_obligations(request.checkout, not_kept=blocking)
    if not opened.ends:
        return None
    record.opened = list(opened.stated)
    over = (
        " over the files as they were before it: the agent's files were not kept, for "
        + "; ".join(blocking or ("a problem MAGE may not state open",))
        if record.put_back
        else ""
    )
    owed = "\n".join(f"- {line}" for line in opened.stated) or "- nothing"
    return f"MAGE ended the piece of work with what it still owed stated open{over}:\n{owed}"
