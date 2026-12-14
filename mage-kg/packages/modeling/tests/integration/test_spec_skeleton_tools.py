"""The toy's leaf skeletons, as code writes them (`packages/modeling/tests/data/toy_skeleton`,
which `test_spec_skeleton.py` holds `leaf_files` to), read by the real TLA+ tools: SANY parses
each part's modules, and TLC checks each part with its stub as code writes it, before any agent
has filled it in.

The tools are the `tla2tools.jar` that ships with `mage_infra` and the Java mise gives the
repository. Each run is in a fresh folder. The `SpecChecker` adapter (g4.3) is not used: these
tests hold the generated text, not the adapter.
"""

import shutil
import subprocess
from pathlib import Path

import pytest
from mage_infra.specs import default_jar

TOY_FILES = Path(__file__).parents[1] / "data" / "toy_skeleton"
JAR = default_jar()
REPOSITORY = Path(__file__).parents[4]
LEAVES = {
    "Billing": ("IssueInvoiceInst",),
    "Gateway": ("HandleChargeInst",),
    "Checkout": ("ChargeOrderInst", "RefundInst"),
}


def _java() -> str:
    java = shutil.which("java")
    assert java is not None, "no java on the path: mise gives it to the repository"
    assert JAR.is_file(), f"no {JAR}: it ships with mage_infra"
    return java


def _copy(part: str, folder: Path) -> Path:
    for file in TOY_FILES.glob(f"{part}*.tla"):
        shutil.copy(file, folder / file.name)
    return folder / f"{part}.tla"


def _tool(folder: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    # run from the repository, so that mise's `java` resolves; the modules are found through the
    # library path, never through the working folder
    command = [_java(), f"-DTLA-Library={folder}", "-cp", str(JAR), *arguments]
    return subprocess.run(
        command, cwd=REPOSITORY, capture_output=True, text=True, timeout=300, check=False
    )


@pytest.mark.parametrize("part", sorted(LEAVES))
def test_sany_reads_each_leaf_of_the_toy(part: str, tmp_path: Path) -> None:
    module = _copy(part, tmp_path)
    read = _tool(tmp_path, "tla2sany.SANY", str(module))
    assert read.returncode == 0, read.stdout + read.stderr
    assert "*** Errors" not in read.stdout, read.stdout
    assert f"Semantic processing of module {part}\n" in read.stdout


@pytest.mark.parametrize("part", sorted(LEAVES))
def test_tlc_takes_every_step_of_a_leaf_whose_stub_the_agent_has_not_filled(
    part: str, tmp_path: Path
) -> None:
    module = _copy(part, tmp_path)
    constants = "\n".join(f"    {c} <- Bound_{c}" for c in ("Req", *LEAVES[part]))
    config = tmp_path / f"{part}.cfg"
    config.write_text(
        f"SPECIFICATION Spec\nCONSTANTS\n{constants}\nPROPERTY AgentKeepsGenerated\n"
        "CHECK_DEADLOCK FALSE\n"
    )
    run = _tool(
        tmp_path,
        "tlc2.TLC",
        "-workers",
        "1",
        "-coverage",
        "1",
        "-metadir",
        str(tmp_path / "states"),
        "-config",
        str(config),
        str(module),
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert "Model checking completed. No error has been found." in run.stdout, run.stdout
    taken = [line for line in run.stdout.splitlines() if line.startswith("<") and " line " in line]
    actions = {line[1:].split(" ", 1)[0]: line.rsplit(" ", 1)[-1] for line in taken}
    assert actions, run.stdout
    unreached = sorted(a for a, counts in actions.items() if counts.startswith("0:"))
    assert unreached == ["AgentNext"], run.stdout  # the stub's `AgentNext == FALSE`, and no step
