"""Browsing folders to choose a repository. No IO beyond the ports."""

from mage_core.browse import DirectoryListing
from mage_core.usecases.ports import AppPorts


async def browse(ports: AppPorts, path: str | None) -> DirectoryListing:
    """The visible sub-folders of `path`, or of the start folder when it is `None`, with the
    places. Raises what `DirectoryBrowser.list_all` raises."""
    return await ports.browser.list_all(path)
