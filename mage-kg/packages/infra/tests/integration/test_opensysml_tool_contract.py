from collections.abc import AsyncIterator

import pytest
from mage_core.sysml import SysmlTool
from mage_core.testing.sysml import SysmlToolContract
from mage_infra.sysml import OpenSysmlTool


class TestOpenSysmlToolContract(SysmlToolContract):
    @pytest.fixture
    async def tool(  # pyright: ignore[reportIncompatibleMethodOverride] -- an async fixture
        self,
    ) -> AsyncIterator[SysmlTool]:
        tool = await OpenSysmlTool.start()
        yield tool
        await tool.close()
