"""The id port: prefixed, sortable identifiers for repositories and runs. No IO."""

from typing import Protocol


class Ids(Protocol):
    def new(self, prefix: str) -> str:
        """`<prefix>_` followed by 26 characters of lowercase Crockford base32.

        Ids sort by creation time, and are monotonic within one millisecond.
        """
        ...
