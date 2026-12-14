"""`Notices.quiet`: the settle barrier's wait for "no notice for a while"."""

import asyncio

from mage_core.testing.watching import Notices
from mage_core.watching import WatchNotice

_QUIET_S = 0.05


async def test_quiet_returns_when_no_notice_arrives() -> None:
    notices = Notices()

    await notices.quiet(_QUIET_S)

    assert notices.received == []


async def test_a_notice_during_the_wait_starts_the_quiet_period_again() -> None:
    notices = Notices()
    late = WatchNotice(("/work/repo/a.txt",), "live")
    asyncio.get_running_loop().call_later(_QUIET_S / 2, notices, late)

    await notices.quiet(_QUIET_S)

    assert notices.received == [late]
