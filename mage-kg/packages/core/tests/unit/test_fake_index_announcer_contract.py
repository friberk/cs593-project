"""`RecordingIndexAnnouncer` (the graphify-era `IndexAnnouncer`'s fake) against its contract."""

import pytest
from mage_core.index.indexers import IndexAnnouncer
from mage_core.testing.index.indexers import (
    Announced,
    IndexAnnouncerContract,
    ReadAnnounced,
    RecordingIndexAnnouncer,
)


@pytest.fixture
def recording() -> RecordingIndexAnnouncer:
    return RecordingIndexAnnouncer()


class TestRecordingIndexAnnouncerContract(IndexAnnouncerContract):
    @pytest.fixture
    def announcer(self, recording: RecordingIndexAnnouncer) -> IndexAnnouncer:
        return recording

    @pytest.fixture
    def announced(self, recording: RecordingIndexAnnouncer) -> ReadAnnounced:
        async def read() -> Announced:
            return recording.settled, recording.progress

        return read
