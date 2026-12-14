"""The poller: a small fictional repository, and a model of it, written for the convergence of the
specification pass (`mtk-dq6.49`). It has the SHAPE that made a real run's specification pass not
converge (a timer that polls a build site, a counter of failed polls, a decision on the status the
site answers, devices switched on and off, and several ways in), and nothing of that repository's
code or model.

- `write_poller_repo(folder)` writes the repository (Python, one part's code and a test file);
  `index_poller_repo(root)` writes and indexes it, as `toy_repo.index_toy_repo` does the toy's.
- `POLLER_MODEL` is the model as the behavior and the later passes leave it: the system `Lamp`
  with one leaf, `Poller`, which performs four actions: `Poll` (a tick of the timer asks the site,
  takes its status, counts a failure and switches the lamp by a decision on an attribute),
  `Report` (a console asks the count), `Reset` (a console sets the count back) and `Configure`
  (a console sets the site). `POLLER` is the leaf's definition.
- `script(*tries)` is the poller's specification as the scripted agent plays it
  (`mage_infra.testing.agent_script`): each try's edits of the Fill (`BROKEN`, `MENDED`, `MET`),
  then a submit.
"""

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from mage_indexing.graphify_adapter import DIGESTS_FILE, GRAPH_FILE, REPORT_FILE, build_index
from mage_modeling.library import MAGE_FILE, MAGE_SYSML

from mage_infra.agents.work import STOPPED
from mage_infra.testing import agent_script
from mage_infra.testing.agent_script import Script, Step
from mage_infra.testing.toy_repo import ToyIndex

POLLER = "Poller::Poller"
POLLER_FILE = "Lamp/Poller.sysml"
POLLER_FOLDER = "Lamp/Poller"

CODE: dict[str, str] = {
    "lamp/poller.py": '''\
"""Polls a build site on a timer and switches a lamp by what it answers."""

from lamp.site import BuildSite
from lamp.devices import Lamp

_failures = 0


class Poller:
    def __init__(self, site: BuildSite, lamp: Lamp) -> None:
        self.site = site
        self.lamp = lamp

    def tick(self) -> None:
        global _failures
        status = self.site.status()
        if status.failing:
            _failures += 1
            self.lamp.off()
        else:
            self.lamp.on()

    def report(self) -> int:
        return _failures

    def reset(self) -> None:
        global _failures
        _failures = 0

    def configure(self, url: str) -> None:
        self.site = BuildSite(url)
''',
    "lamp/site.py": '''\
"""A build site, asked for the status of its last build."""

from dataclasses import dataclass


@dataclass
class Status:
    failing: bool


class BuildSite:
    def __init__(self, url: str) -> None:
        self.url = url

    def status(self) -> Status:
        return Status(failing=self.url.endswith("/broken"))
''',
    "lamp/devices.py": '''\
"""The lamp the poller switches."""


class Lamp:
    def __init__(self) -> None:
        self.lit = False

    def on(self) -> None:
        self.lit = True

    def off(self) -> None:
        self.lit = False
''',
    "tests/test_poller.py": """\
from lamp.devices import Lamp
from lamp.poller import Poller
from lamp.site import BuildSite


def test_a_failing_build_switches_the_lamp_off():
    lamp = Lamp()
    Poller(BuildSite("http://ci/broken"), lamp).tick()
    assert lamp.lit is False
""",
}


def write_poller_repo(folder: Path) -> None:
    """Write the poller's repository into `folder`."""
    for path, text in CODE.items():
        target = folder / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


def index_poller_repo(root: Path) -> ToyIndex:
    """Write the poller's repository into `root / "repository"` and index it with graphify into
    `root / "index"` (filter graphify's `stat index switched from cache root` warning)."""
    write_poller_repo(root / "repository")
    report = build_index(root / "repository", root / "index", on_phase=lambda phase: None)
    digests = json.loads((root / "index" / DIGESTS_FILE).read_text(encoding="utf-8"))
    return ToyIndex(
        repository=root / "repository",
        kept=frozenset(report.walk.kept),
        graph_file=root / "index" / GRAPH_FILE,
        report_file=root / "index" / REPORT_FILE,
        digests=digests,
    )


LAMP = """\
package Lamp {
    part def Lamp {
        doc /* A lamp that shows whether the last build on a build site failed. */
        part poller : Poller::Poller;
    }
}
"""

POLLER_SYSML = """\
package Poller {
    item def Tick;
    item def StatusRequest;
    item def Status;
    item def LampOn;
    item def LampOff;
    item def CountRequest;
    item def ResetRequest;
    item def SiteUrl;

    port def TimerPort {
        doc /* The timer's ticks. */
        in item tick : Tick;
    }
    port def SitePort {
        doc /* The build site: it is asked for its status, and answers it. */
        in item ask : StatusRequest;
        out item status : Status;
    }
    port def LampPort {
        doc /* Switches the lamp. */
        out item on : LampOn;
        out item off : LampOff;
    }
    port def CountPort {
        doc /* The console asks how many polls failed. */
        in item count : CountRequest;
        out attribute failures : ScalarValues::Integer;
    }
    port def ResetPort {
        doc /* The console sets the count back. */
        in item reset : ResetRequest;
        out attribute done : ScalarValues::Boolean;
    }
    port def ConfigurePort {
        doc /* The console sets the build site. */
        in item site : SiteUrl;
        out attribute configured : ScalarValues::Boolean;
    }

    action def Poll {
        doc /* Way in: a tick of the timer asks the site and switches the lamp. */
        in port timer : TimerPort;
        in port site : ~SitePort;
        in port lamp : LampPort;
        action takeTick accept tick : Tick via timer;
        action askSite send new StatusRequest() via site;
        action takeStatus accept status : Status via site;
        attribute failing : ScalarValues::Boolean;
        action countFailure;
        decide outcome;
        action switchOff send new LampOff() via lamp;
        action switchOn send new LampOn() via lamp;
        first start then takeTick;
        first takeTick then askSite;
        first askSite then takeStatus;
        first takeStatus then countFailure;
        first countFailure then outcome;
        first outcome if failing then switchOff;
        first outcome if not failing then switchOn;
        first switchOff then takeTick;
        first switchOn then takeTick;
    }
    action def Report {
        doc /* Way in: the console asks how many polls failed. */
        in port console : CountPort;
        action takeQuestion accept count : CountRequest via console;
        action answer send 0 via console;
        first start then takeQuestion;
        first takeQuestion then answer;
        first answer then takeQuestion;
    }
    action def Reset {
        doc /* Way in: the console sets the count of failures back. */
        in port console : ResetPort;
        action takeOrder accept reset : ResetRequest via console;
        action clear;
        action answer send true via console;
        first start then takeOrder;
        first takeOrder then clear;
        first clear then answer;
        first answer then takeOrder;
    }
    action def Configure {
        doc /* Way in: the console sets the build site to poll. */
        in port console : ConfigurePort;
        action takeSite accept site : SiteUrl via console;
        action answer send true via console;
        first start then takeSite;
        first takeSite then answer;
        first answer then takeSite;
    }

    part def Poller {
        doc /* Polls a build site on a timer, counts failed builds and switches a lamp. */
        @Mage::Realization { path = "lamp/**"; }
        port timer : TimerPort;
        port site : ~SitePort;
        port lamp : LampPort;
        port counts : CountPort;
        port resets : ResetPort;
        port settings : ConfigurePort;
        perform action poll : Poll {
            in port timer = Poller::timer;
            in port site = Poller::site;
            in port lamp = Poller::lamp;
        }
        perform action report : Report { in port console = Poller::counts; }
        perform action reset : Reset { in port console = Poller::resets; }
        perform action configure : Configure { in port console = Poller::settings; }
    }
}
"""

POLLER_MODEL: dict[str, str] = {
    MAGE_FILE: MAGE_SYSML,
    "Lamp.sysml": LAMP,
    POLLER_FILE: POLLER_SYSML,
}
"""The poller's model, by path, as the behavior pass leaves it."""

# --- the poller's specification as the scripted agent plays it ------------------------------------

POLLER_FILL = f"{POLLER_FOLDER}/PollerFill.tla"
POLLER_TURN = "specification/Lamp/Poller/specification.after.0"
"""The message id of the poller's specification, as the flow names it."""
RESULT: dict[str, Any] = {"summary": "The poller, specified.", "again": []}
NO_OUTCOME = '\\* @not-a-test-outcome tests/test_poller.py "the lamp is a device outside"\n'
"""A statement that the poller's test checks no outcome the specification can reach: it meets one
of what the stub owes."""
BROKEN: Step = agent_script.edit(POLLER_FILL, "AgentNext == FALSE", "AgentNext == ")
"""Leaves the stub's `AgentNext` with no body, which SANY cannot read."""
MENDED: Step = agent_script.edit(POLLER_FILL, "AgentNext == ", "AgentNext == FALSE")
"""Gives `AgentNext` its body back, after `BROKEN`."""
MET: Step = agent_script.edit(POLLER_FILL, "====\n", f"{NO_OUTCOME}====\n")
"""States `NO_OUTCOME` before the Fill's end."""
REPAIR = "Repair them, then call `submit` again."


def script(*tries: Sequence[Step]) -> Script:
    """The poller's specification in one prompt of the scripted agent: each try's edits of the
    Fill, each followed by a submit of `RESULT`, which MAGE answers with what to repair, and the
    last with no further repair taken."""
    steps: list[Step] = []
    for number, edits in enumerate(tries, start=1):
        answer = REPAIR if number < len(tries) else STOPPED
        steps += [*edits, agent_script.submit(RESULT, expect=answer)]
    return {POLLER_TURN: [steps]}
