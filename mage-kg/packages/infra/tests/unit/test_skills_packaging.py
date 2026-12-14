"""Unit tests for canonical `<repo_root>/skills/`, `mage_infra.skills`, and `plugin/`."""

from __future__ import annotations

import importlib
import json
import re
from pathlib import Path
from typing import cast

import pytest
from mage_modeling.stages import prompts

REPO_ROOT = Path(__file__).resolve().parents[4]
SKILLS_ROOT = REPO_ROOT / "skills"
SKILLS_DATA_ROOT = REPO_ROOT / "packages" / "infra" / "src" / "mage_infra" / "skills_data"
PLUGIN_ROOT = REPO_ROOT / "plugin"
PLUGIN_SKILLS_ROOT = PLUGIN_ROOT / "skills"
STAGE_PROMPTS_ROOT = (
    REPO_ROOT / "packages" / "modeling" / "src" / "mage_modeling" / "stages" / "prompts"
)
EXPECTED_SKILLS = (
    "mage",
    "mage-modeling",
    "mage-sysml-v2",
    "mage-spec-generation",
    "mage-code-analysis",
    "mage-design",
)
USER_SKILLS = ("mage", "mage-modeling", "mage-design")
DERIVATION_SKILLS = ("mage-sysml-v2", "mage-spec-generation", "mage-code-analysis")
ADAPTED_MAGE_WORKFLOWS = frozenset(
    {
        "mage/references/workflows/pr-conformance-review.md",
        "mage/references/workflows/code-first-reconciliation.md",
        "mage/references/workflows/governance-checks.md",
    }
)

_INSIDE = re.compile(
    r"\b(turn|grader|direct|packet|phase|receipt|ACP|module|class)\b", re.IGNORECASE
)
_FRONT_MATTER = re.compile(
    r"^---\n"
    r"name: (?P<name>[^\n]+)\n"
    r"description: (?P<description>[^\n]+)\n"
    r'metadata:\n  mage-managed: "true"\n'
    r"---\n",
)
_MD_LINK = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
_AUTOLINK = re.compile(r"<https://[^>]+>")


def _skill_text(name: str) -> str:
    return (SKILLS_ROOT / name / "SKILL.md").read_text(encoding="utf-8")


def _tree_bytes(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and path.name != ".DS_Store"
    }


def test_canonical_skills_directory_layout_has_exact_six_skills() -> None:
    found = sorted(
        entry.name
        for entry in SKILLS_ROOT.iterdir()
        if entry.is_dir() and (entry / "SKILL.md").is_file()
    )
    assert found == sorted(EXPECTED_SKILLS)


def _parse_front_matter(text: str, name: str) -> tuple[str, str]:
    match = _FRONT_MATTER.match(text)
    assert match is not None, f"{name}/SKILL.md missing required block front matter"
    front_block = text[4:].split("\n---\n", 1)[0]
    yaml_mod = importlib.import_module("yaml")
    raw_parsed: object = yaml_mod.safe_load(front_block)
    assert isinstance(raw_parsed, dict), (
        f"{name}/SKILL.md front matter must parse as a YAML mapping"
    )
    parsed = cast("dict[str, object]", raw_parsed)
    assert parsed.get("name") == name
    assert parsed.get("metadata") == {"mage-managed": "true"}
    description = parsed.get("description")
    assert isinstance(description, str)
    assert description.strip()
    raw_description = match["description"].strip()
    if ": " in raw_description:
        assert raw_description.startswith(('"', "'")), (
            f"{name}/SKILL.md description containing ': ' must be quoted in YAML"
        )
        assert raw_description.endswith(raw_description[0]), (
            f"{name}/SKILL.md description containing ': ' must close its YAML quote"
        )
    return raw_description, description


@pytest.mark.parametrize("name", EXPECTED_SKILLS)
def test_skill_front_matter_has_name_description_and_two_line_block_marker(name: str) -> None:
    text = _skill_text(name)
    raw_description, description = _parse_front_matter(text, name)

    assert description.strip()
    assert not raw_description.startswith("{")


@pytest.mark.parametrize("name", USER_SKILLS)
def test_user_skills_have_ignore_guard_and_plain_language(name: str) -> None:
    text = _skill_text(name)
    normalized = " ".join(text.split())
    _, description = _parse_front_matter(text, name)

    assert description.startswith("Use when")
    assert "Piece of work:" in normalized
    assert "Review of the piece of work:" in normalized
    assert _INSIDE.findall(text) == []


@pytest.mark.parametrize("name", DERIVATION_SKILLS)
def test_derivation_skills_omit_ignore_guard(name: str) -> None:
    normalized = " ".join(_skill_text(name).split())

    assert "Piece of work:" not in normalized
    assert "Review of the piece of work:" not in normalized


def test_mage_skill_preserves_engine_startup_and_recovery_guidance() -> None:
    text = " ".join(_skill_text("mage").split())

    assert "must be running" not in text
    assert "start MAGE's engine themselves" in text
    assert "could not be started" in text
    assert "`mage daemon`" in text


def test_mage_skill_links_workflow_playbooks_and_uses_plain_language() -> None:
    expected_workflows = (
        "code-first-reconcile.md",
        "code-first-reconciliation.md",
        "defect-hunting.md",
        "explore-and-impact.md",
        "governance-checks.md",
        "pr-conformance-review.md",
    )
    workflows_dir = SKILLS_ROOT / "mage" / "references" / "workflows"
    assert workflows_dir.is_dir(), "expected skills/mage/references/workflows/ directory"

    actual_workflows = tuple(sorted(p.name for p in workflows_dir.iterdir() if p.is_file()))
    assert actual_workflows == expected_workflows

    mage_text = _skill_text("mage")
    assert "Model-Map-First" in mage_text
    linked_targets = {
        raw_target.strip().split()[0].split("#", 1)[0] for raw_target in _MD_LINK.findall(mage_text)
    }
    for filename in expected_workflows:
        rel_target = f"references/workflows/{filename}"
        assert rel_target in linked_targets, f"skills/mage/SKILL.md must link {rel_target}"
        workflow_path = workflows_dir / filename
        workflow_text = workflow_path.read_text(encoding="utf-8")
        assert workflow_text.strip(), f"{rel_target} must not be empty"
        assert _INSIDE.findall(workflow_text) == [], (
            f"internal vocabulary leaked in {rel_target}: {_INSIDE.findall(workflow_text)}"
        )


def test_mage_design_skill_covers_draft_lifecycle_links_references_and_provenance() -> None:
    expected_refs = (
        "magicgrid-process.md",
        "model-artifact-checklist.md",
    )
    refs_dir = SKILLS_ROOT / "mage-design" / "references"
    assert refs_dir.is_dir(), "expected skills/mage-design/references/ directory"

    actual_refs = tuple(sorted(p.name for p in refs_dir.iterdir() if p.is_file()))
    assert actual_refs == expected_refs

    design_text = _skill_text("mage-design")
    linked_targets = {
        raw_target.strip().split()[0].split("#", 1)[0]
        for raw_target in _MD_LINK.findall(design_text)
    }
    for filename in expected_refs:
        rel_target = f"references/{filename}"
        assert rel_target in linked_targets, f"skills/mage-design/SKILL.md must link {rel_target}"
        ref_text = (refs_dir / filename).read_text(encoding="utf-8")
        assert ref_text.strip(), f"{rel_target} must not be empty"
        assert _INSIDE.findall(ref_text) == [], (
            f"internal vocabulary leaked in mage-design/{rel_target}: {_INSIDE.findall(ref_text)}"
        )

    for required in (
        "Model-Map-First",
        "@Mage::Planned",
        "draft_open",
        "draft_check",
        "draft_diff",
        "draft_approve",
        "draft_reconcile",
        "derive",
        'scope="drifted"',
        "mage-code-analysis/references/deciding-what-to-specify.md",
    ):
        assert required in design_text, f"skills/mage-design/SKILL.md missing {required!r}"

    provenance = json.loads(
        (REPO_ROOT / "docs/research/2026-12-06-skills-audit-provenance.json").read_text(
            encoding="utf-8"
        )
    )
    adapted_paths = {
        path for repo in provenance["upstream_repositories"] for path in repo.get("adapted_in", [])
    }
    expected_provenance = {
        "mage-design/SKILL.md",
        *(f"mage-design/references/{name}" for name in expected_refs),
    }
    assert expected_provenance <= adapted_paths


def test_mage_modeling_skill_references_stages_and_siblings() -> None:
    text = _skill_text("mage-modeling")

    unnamed = sorted(name for name in prompts.NAMES if f"`references/stages/{name}.md`" not in text)
    assert unnamed == []

    named = set(re.findall(r"`references/stages/((?:[a-z]+-)+[a-z]+)\.md`", text))
    assert named == set(prompts.NAMES)

    bare_stages = re.findall(r"`(?!references/stages/)(?:[a-z]+-)+[a-z]+\.md`", text)
    assert bare_stages == []

    assert "are not installed with this skill" not in text
    assert "mage-sysml-v2" in text
    assert "mage-spec-generation" in text
    assert "mage-code-analysis" in text
    assert "../" not in text
    assert "LEARNED.md" not in text
    assert "VENDORED.md" not in text
    assert "Apache-2.0" not in text


def test_retired_vendoring_and_learned_artifacts_are_absent() -> None:
    banned_names = {"VENDORED.md", "LEARNED.md", "LICENSE", "NOTICE.md"}
    present = [
        path.relative_to(SKILLS_ROOT).as_posix()
        for path in sorted(SKILLS_ROOT.rglob("*"))
        if path.is_file() and (path.name in banned_names or path.name.startswith("LICENSE."))
    ]
    assert present == []
    assert (REPO_ROOT / "docs/research/2026-12-06-skills-audit-provenance.json").is_file()


def test_retained_reference_inventory_and_pruned_suites() -> None:
    sysml_refs = sorted(p.name for p in (SKILLS_ROOT / "mage-sysml-v2" / "references").iterdir())
    assert sysml_refs == [
        "behavior.md",
        "cases-and-requirements.md",
        "syntax.md",
    ]
    spec_refs = sorted(
        p.name for p in (SKILLS_ROOT / "mage-spec-generation" / "references").iterdir()
    )
    assert spec_refs == [
        "counterexample-triage.md",
        "faults-and-bounds.md",
        "properties.md",
        "writing-a-fill.md",
    ]
    code_refs = sorted(
        p.name for p in (SKILLS_ROOT / "mage-code-analysis" / "references").iterdir()
    )
    assert code_refs == [
        "deciding-what-to-specify.md",
        "messages-between-parts.md",
        "shared-state.md",
        "state-machines.md",
    ]
    stage_files = sorted(
        p.stem for p in (SKILLS_ROOT / "mage-modeling" / "references" / "stages").iterdir()
    )
    assert stage_files == sorted(prompts.NAMES)

    retired_names = (
        "opensysml-cli",
        "opensysml-go",
        "opensysml-java",
        "opensysml-julia",
        "opensysml-matlab",
        "opensysml-node",
        "opensysml-python",
        "opensysml-rust",
        "examples",
        "harness-generation",
        "bug-classification",
        "bug-confirmation",
        "validation-workflow",
        "tla-checking-workflow",
        "tla-trace-workflow",
        "incremental-modeling",
        "writing-modeling-guidance",
        "specular-lite",
        "workflow-overview.md",
        "bft-analysis.md",
        "bug-archaeology.md",
        "modeling-brief-format.md",
        "brief-coverage-checklist.md",
        "instrumentation-spec-format.md",
        "trace-spec-pattern.md",
        "guide.md",
        "base-spec-methodology.md",
        "mc-spec-pattern.md",
        "liveness-pattern.md",
        "deep-analysis.md",
        "concurrent-analysis.md",
        "distributed-analysis.md",
        "LEARNED.md",
        "LICENSE",
        "NOTICE.md",
        "VENDORED.md",
    )
    all_parts = {
        part for path in SKILLS_ROOT.rglob("*") for part in path.relative_to(SKILLS_ROOT).parts
    }
    for retired in retired_names:
        assert retired not in all_parts, f"retired item unexpectedly present: {retired}"


def test_zero_broken_or_cross_skill_links_and_valid_attribution_footers() -> None:
    md_files = sorted(SKILLS_ROOT.rglob("*.md"))
    assert md_files, "expected markdown files under skills/"
    broken: list[str] = []

    for md_file in md_files:
        rel = md_file.relative_to(SKILLS_ROOT)
        skill_dir = (SKILLS_ROOT / rel.parts[0]).resolve()
        content = md_file.read_text(encoding="utf-8")
        assert "../" not in content, f"cross-skill '../' link forbidden in {rel}"
        for raw_target in _MD_LINK.findall(content):
            target = raw_target.strip().split()[0]
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            path_part = target.split("#", 1)[0]
            if not path_part:
                continue
            resolved = (md_file.parent / path_part).resolve()
            if not resolved.is_relative_to(skill_dir) or not resolved.exists():
                broken.append(f"{rel} -> {raw_target}")
        if (
            rel.parts[0] in DERIVATION_SKILLS
            or rel.parts[0] == "mage-design"
            or rel.as_posix() in ADAPTED_MAGE_WORKFLOWS
        ):
            footer = content.rstrip().splitlines()[-1]
            assert footer.startswith("Sourced/adapted from: "), (
                f"{rel} must end with 'Sourced/adapted from: <https://...>'"
            )
            assert "_Sourced/adapted from:" not in content
            assert "<Sourced/adapted from:" not in content
            urls = _AUTOLINK.findall(footer)
            assert urls, f"{rel} attribution footer must use '<https://...>' autolinks"

    assert broken == []


def test_legacy_skill_directories_and_specular_module_are_removed() -> None:
    assert not (REPO_ROOT / "packages/modeling/src/mage_modeling/skills").exists()
    assert not (REPO_ROOT / "packages/infra/src/mage_infra/agents/specular.py").exists()
    assert not (REPO_ROOT / "packages/infra/src/mage_infra/agents/specular").exists()
    assert not (REPO_ROOT / "packages/infra/src/mage_infra/agents/skills").exists()


def test_byte_parity_across_stage_prompts_canonical_skills_and_skills_data() -> None:
    expected_stages = {
        filename: body.encode("utf-8") for filename, body in prompts.rendered().items()
    }
    actual_stages = {
        p.name: p.read_bytes()
        for p in sorted((SKILLS_ROOT / "mage-modeling" / "references" / "stages").iterdir())
        if p.is_file()
    }
    assert actual_stages == expected_stages
    for filename, content in actual_stages.items():
        assert b"{{value:" not in content, f"unrendered placeholder in {filename}"
    assert _tree_bytes(SKILLS_DATA_ROOT) == _tree_bytes(SKILLS_ROOT)
    assert _tree_bytes(PLUGIN_SKILLS_ROOT) == _tree_bytes(SKILLS_ROOT)


def test_root_marketplace_points_to_plugin_and_legacy_root_manifests_are_absent() -> None:
    assert not (REPO_ROOT / ".claude-plugin" / "plugin.json").exists()
    assert not (REPO_ROOT / ".mcp.json").exists()
    assert not (REPO_ROOT / ".claude-plugin" / ".mcp.json").exists()
    assert not (REPO_ROOT / "hooks.json").exists()
    assert not (PLUGIN_ROOT / "agents").exists()

    marketplace_path = REPO_ROOT / ".claude-plugin" / "marketplace.json"
    marketplace = json.loads(marketplace_path.read_text(encoding="utf-8"))
    assert isinstance(marketplace["name"], str)
    assert marketplace["name"]
    plugins = marketplace["plugins"]
    mage_entry = next(item for item in plugins if item["name"] == "mage")
    assert mage_entry["source"] == "./plugin"
    assert (REPO_ROOT / mage_entry["source"]).resolve() == PLUGIN_ROOT.resolve()


def test_claude_plugin_bundle_manifests_and_hooks_are_valid() -> None:
    manifest_path = PLUGIN_ROOT / ".claude-plugin" / "plugin.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    assert manifest["name"] == "mage"
    assert manifest["mcpServers"] == {"mage": {"command": "mage", "args": ["mcp"]}}
    assert "skills" not in manifest
    assert "hooks" not in manifest
    hook_profile = manifest["userConfig"]["hook_profile"]
    assert hook_profile["type"] == "string"
    assert hook_profile["default"] == "guided"
    assert set(hook_profile["options"]) == {"off", "advisory", "guided", "strict"}
    assert hook_profile["description"] == (
        "Hook enforcement profile: off, advisory, guided, or strict"
    )

    hooks_payload = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    hooks = hooks_payload["hooks"]
    assert {"SessionStart", "PreToolUse", "PostToolUse", "Stop"} <= set(hooks)

    session_start_commands = [
        handler["command"]
        for group in hooks["SessionStart"]
        for handler in group["hooks"]
        if re.search(group.get("matcher") or ".*", "compact")
    ]
    assert "mage hook session-start --host claude" in session_start_commands

    pre_tool_routes = {
        group["matcher"]: [handler["command"] for handler in group["hooks"]]
        for group in hooks["PreToolUse"]
    }
    assert set(pre_tool_routes) == {
        "Grep|Glob|Read",
        "Edit|Write|MultiEdit",
        ".*__draft_approve$",
    }
    assert pre_tool_routes["Grep|Glob|Read"] == ["mage hook pre-read --host claude"]
    assert pre_tool_routes["Edit|Write|MultiEdit"] == ["mage hook pre-edit --host claude"]
    assert pre_tool_routes[".*__draft_approve$"] == ["mage hook pre-edit --host claude"]
    assert any(
        re.search(matcher, "mcp__mage__draft_approve")
        and pre_tool_routes[matcher] == ["mage hook pre-edit --host claude"]
        for matcher in pre_tool_routes
    )

    post_tool_commands = [
        handler["command"] for group in hooks["PostToolUse"] for handler in group["hooks"]
    ]
    assert "mage hook post-tool --host claude" in post_tool_commands

    stop_commands = [handler["command"] for group in hooks["Stop"] for handler in group["hooks"]]
    assert "mage hook stop --host claude" in stop_commands


def test_antigravity_plugin_bundle_manifests_and_hooks_are_valid() -> None:
    manifest = json.loads((PLUGIN_ROOT / "plugin.json").read_text(encoding="utf-8"))
    assert manifest["name"] == "mage"

    mcp_config = json.loads((PLUGIN_ROOT / "mcp_config.json").read_text(encoding="utf-8"))
    assert mcp_config["mcpServers"] == {"mage": {"command": "mage", "args": ["mcp"]}}

    hooks_payload = json.loads((PLUGIN_ROOT / "hooks.json").read_text(encoding="utf-8"))
    mage_hooks = hooks_payload["mage"]
    assert {"SessionStart", "PreToolUse", "PostToolUse", "Stop"} <= set(mage_hooks)

    # Antigravity SessionStart and Stop are flat lists of handler dicts (no matcher/hooks wrapper).
    for flat_event, expected_cmd in (
        ("SessionStart", "mage hook session-start --host agy"),
        ("Stop", "mage hook stop --host agy"),
    ):
        raw_handlers = mage_hooks[flat_event]
        assert isinstance(raw_handlers, list)
        handlers = cast("list[dict[str, object]]", raw_handlers)
        assert handlers
        assert all("hooks" not in item and "matcher" not in item for item in handlers)
        assert any(item["command"] == expected_cmd for item in handlers)

    # Antigravity PreToolUse and PostToolUse use grouped {matcher, hooks} objects.
    pre_tool_groups = mage_hooks["PreToolUse"]
    assert any(
        re.search(group["matcher"], "view_file")
        and [h["command"] for h in group["hooks"]] == ["mage hook pre-read --host agy"]
        for group in pre_tool_groups
    )
    assert any(
        re.search(group["matcher"], "write_to_file")
        and re.search(group["matcher"], "edit_file")
        and [h["command"] for h in group["hooks"]] == ["mage hook pre-edit --host agy"]
        for group in pre_tool_groups
    )
    assert any(
        re.search(group["matcher"], "mcp__mage__draft_approve")
        and [h["command"] for h in group["hooks"]] == ["mage hook pre-edit --host agy"]
        for group in pre_tool_groups
    )

    post_tool_groups = mage_hooks["PostToolUse"]
    assert any(
        [h["command"] for h in group["hooks"]] == ["mage hook post-tool --host agy"]
        for group in post_tool_groups
    )


def test_mage_infra_skills_api_resolves_packaged_root_and_deterministic_digests() -> None:
    from mage_infra.skills import (
        CANONICAL_SKILLS,
        canonical_skill_names,
        packaged_skills_root,
        skill_digest,
    )

    assert CANONICAL_SKILLS == EXPECTED_SKILLS
    assert canonical_skill_names() == EXPECTED_SKILLS

    root = packaged_skills_root()
    assert root.is_dir()
    assert sorted(
        entry.name for entry in root.iterdir() if entry.is_dir() and (entry / "SKILL.md").is_file()
    ) == sorted(EXPECTED_SKILLS)

    whole_a = skill_digest()
    whole_b = skill_digest()
    assert whole_a == whole_b
    assert len(whole_a) == 64

    per_skill = {name: skill_digest(name) for name in EXPECTED_SKILLS}
    assert len(set(per_skill.values())) == len(EXPECTED_SKILLS)
    for name, digest in per_skill.items():
        assert len(digest) == 64
        assert digest == skill_digest(name)

    with pytest.raises(ValueError, match="unknown"):
        skill_digest("nonexistent-skill")


def test_code_first_reconciliation_specifies_drifted_scope_and_parts() -> None:
    text = (SKILLS_ROOT / "mage/references/workflows/code-first-reconciliation.md").read_text(
        encoding="utf-8"
    )
    assert 'derive(repository=..., scope="drifted")' in text
    assert "parts=[...]" in text
