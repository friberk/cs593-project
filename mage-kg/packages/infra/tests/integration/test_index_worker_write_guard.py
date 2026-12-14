"""The index worker's write guard: an audit hook that refuses every write into the repository.

An audit hook cannot be removed once installed, so each case runs the guard in a process of its
own. The child gets the repository folder as its first argument (and any allowed folder as its
second); the guard is installed first, then the case's code runs.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from mage_infra.testing.index_worker import fingerprint

_PRELUDE = """
import json, os, shutil, sys
from pathlib import Path
from mage_infra.index.worker import WriteRefused, install_write_guard

repo = Path(sys.argv[1])
allowed = [Path(arg) for arg in sys.argv[2:]]
install_write_guard(repo, allow=allowed)
"""


def run_guarded(code: str, *folders: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", "-c", _PRELUDE + code, *map(str, folders)],
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "src" / "a.py").write_text("a = 1\n", encoding="utf-8")
    (root / "empty").mkdir()
    return root


def test_the_write_guard_refuses_an_open_for_writing_under_the_repository(repo: Path) -> None:
    # an audit hook cannot be removed again, so the guard is tried in a process of its own
    code = (
        "import sys; from pathlib import Path\n"
        "from mage_infra.index.worker import install_write_guard\n"
        "install_write_guard(Path(sys.argv[1])); open(Path(sys.argv[1]) / 'new.txt', 'w')"
    )
    result = subprocess.run(
        [sys.executable, "-c", code, str(repo)], capture_output=True, text=True, check=False
    )

    assert result.returncode != 0
    assert "refused" in result.stderr
    assert not (repo / "new.txt").exists()


_WRITES = {
    "open for writing": "open(repo / 'new.txt', 'w')",
    "open for appending": "open(repo / 'src' / 'a.py', 'a')",
    "open for exclusive creation": "open(repo / 'x.txt', 'x')",
    "open for update": "open(repo / 'src' / 'a.py', 'r+')",
    "os.open with a write flag": "os.open(repo / 'o.txt', os.O_WRONLY | os.O_CREAT)",
    "Path.write_text": "(repo / 'w.txt').write_text('x')",
    "Path.write_bytes into a subfolder": "(repo / 'src' / 'w.bin').write_bytes(b'x')",
    "mkdir": "os.mkdir(repo / 'made')",
    "makedirs": "os.makedirs(repo / 'deep' / 'er')",
    "rmdir": "os.rmdir(repo / 'empty')",
    "remove": "os.remove(repo / 'src' / 'a.py')",
    "rename within": "os.rename(repo / 'src' / 'a.py', repo / 'src' / 'b.py')",
    "rename out": "os.rename(repo / 'src' / 'a.py', repo.parent / 'moved.py')",
    "replace in": "os.replace(repo.parent / 'outside.txt', repo / 'in.txt')",
    "truncate": "os.truncate(repo / 'src' / 'a.py', 0)",
    "symlink": "os.symlink('target', repo / 'link')",
    "hard link": "os.link(repo / 'src' / 'a.py', repo / 'hard.py')",
    "chmod": "os.chmod(repo / 'src' / 'a.py', 0o600)",
    "utime": "os.utime(repo / 'src' / 'a.py', (0, 0))",
    "copyfile into": "shutil.copyfile(repo.parent / 'outside.txt', repo / 'copy.txt')",
    "rmtree": "shutil.rmtree(repo / 'src')",
    "move out": "shutil.move(repo / 'src' / 'a.py', repo.parent / 'gone.py')",
    "a relative path": "os.chdir(repo); open('relative.txt', 'w')",
    "a dotted path": "open(repo / 'src' / '..' / 'dotted.txt', 'w')",
}


def test_every_way_of_writing_into_the_repository_is_refused(repo: Path) -> None:
    (repo.parent / "outside.txt").write_text("outside\n", encoding="utf-8")
    before = fingerprint(repo)
    code = f"""
cases = {_WRITES!r}
outcome = {{}}
for name, source in cases.items():
    try:
        exec(source)
    except WriteRefused:
        outcome[name] = "refused"
    except BaseException as error:
        outcome[name] = repr(error)
    else:
        outcome[name] = "allowed"
print(json.dumps(outcome))
"""

    result = run_guarded(code, repo)

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == dict.fromkeys(_WRITES, "refused")
    assert fingerprint(repo) == before
    assert (repo.parent / "outside.txt").read_text(encoding="utf-8") == "outside\n"


def test_what_the_guard_refuses_a_write_through_a_symlink_into_the_repository(
    repo: Path, tmp_path: Path
) -> None:
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "link").symlink_to(repo)
    before = fingerprint(repo)
    code = "open(Path(sys.argv[1]).parent / 'elsewhere' / 'link' / 'through.txt', 'w')"

    result = run_guarded(code, repo)

    assert result.returncode != 0
    assert "refused" in result.stderr
    assert fingerprint(repo) == before


def test_reading_in_the_repository_is_never_refused(repo: Path) -> None:
    code = """
print(open(repo / 'src' / 'a.py').read(), end='')
print(os.listdir(repo / 'src'), (repo / 'src' / 'a.py').stat().st_size)
with open(repo / 'src' / 'a.py', 'rb') as handle:
    print(handle.read())
"""

    result = run_guarded(code, repo)

    assert result.returncode == 0, result.stderr


def test_writing_outside_the_repository_is_never_refused(repo: Path, tmp_path: Path) -> None:
    code = """
elsewhere = repo.parent / 'elsewhere'
os.mkdir(elsewhere)
(elsewhere / 'out.txt').write_text('x')
os.rename(elsewhere / 'out.txt', elsewhere / 'renamed.txt')
shutil.rmtree(elsewhere)
os.chdir(repo.parent)
open('relative.txt', 'w').close()
"""

    result = run_guarded(code, repo)

    assert result.returncode == 0, result.stderr
    assert (tmp_path / "relative.txt").is_file()


def test_an_allowed_folder_inside_the_repository_can_be_written_and_its_siblings_cannot(
    repo: Path,
) -> None:
    index = repo / ".mage" / "index"
    index.mkdir(parents=True)
    code = """
index = allowed[0]
(index / 'graph.json').write_text('{}')
os.rename(index / 'graph.json', index / 'renamed.json')
shutil.rmtree(index / 'cache', ignore_errors=True)
try:
    (index.parent / 'sibling.txt').write_text('x')
except WriteRefused:
    print('sibling refused')
"""

    result = run_guarded(code, repo, index)

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "sibling refused"
    assert (index / "renamed.json").is_file()
    assert not (index.parent / "sibling.txt").exists()


def test_a_refusal_is_not_an_exception_that_code_on_the_way_can_swallow(repo: Path) -> None:
    code = """
try:
    open(repo / 'new.txt', 'w')
except Exception:
    print('swallowed')
"""

    result = run_guarded(code, repo)

    assert result.returncode != 0
    assert "swallowed" not in result.stdout
    assert result.stderr.splitlines()[-1].startswith("mage_infra.index.worker.WriteRefused")
