"""Health probe for the job runner: DBOS is launched in this engine and its system database
answers."""

from mage_core.health import ComponentHealth

from mage_infra.jobs.dbos_runner import DbosJobRunner


class JobRunnerProbe:
    name = "jobs"

    def __init__(self, runner: DbosJobRunner) -> None:
        self._runner = runner

    async def check(self) -> ComponentHealth:
        """Errors from DBOS propagate: `check_all` logs them and reports the component down."""
        if not self._runner.running:
            return ComponentHealth(self.name, False, "not running")
        await self._runner.ping()
        return ComponentHealth(self.name, True)
