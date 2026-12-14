"""How a scaffold's edit that the SysML tool refused is put to the agent whose turn it completes:
what code adds, where, what the tool said, and what the agent can do. No IO."""

from typing import assert_never

from mage_core.sysml import (
    AddBind,
    AddConnection,
    AddPackage,
    AddPart,
    AddPartDef,
    AddPerform,
    AddPort,
    AddRequirement,
    AddSatisfy,
    AddVerify,
    ModelEdit,
)


def described(edit: ModelEdit) -> str:
    """What the edit adds, and where, in the words of SysML."""
    match edit:
        case AddPart():
            return f"the part usage `{edit.name} : {edit.type}` in `{edit.owner}`"
        case AddPartDef():
            return f"the part definition `{edit.name}` in `{edit.owner}`"
        case AddPackage():
            return f"the package `{edit.name}` in `{edit.document}`"
        case AddPort():
            typed = f"~{edit.type}" if edit.conjugated else edit.type
            return f"the port `{edit.name} : {typed}` in `{edit.owner}`"
        case AddBind():
            return f"the bind `{edit.inner} = {edit.outer}` in `{edit.owner}`"
        case AddConnection():
            return (
                f"the connection `{edit.name}` from `{edit.source}` to `{edit.target}` in "
                f"`{edit.owner}`"
            )
        case AddPerform():
            return f"the perform `{edit.name}` of `{edit.action}` in `{edit.owner}`"
        case AddRequirement():
            return f"the requirement `{edit.name} : {edit.definition}` in `{edit.owner}`"
        case AddSatisfy():
            return f"`satisfy {edit.requirement} by {edit.by}` in `{edit.owner}`"
        case AddVerify():
            return f"`verify {edit.requirement}` in the case `{edit.case}`"
        case _:
            assert_never(edit)


def refused_edit(edit: ModelEdit | None, reason: str) -> str:
    """The problem's message for an edit of a scaffold that OpenSysML refused for `reason`
    (`edit` None: the tool named none of the scaffold's edits)."""
    what = "to your model" if edit is None else described(edit)
    if isinstance(edit, (AddPart, AddPerform, AddRequirement)):
        definition = (
            edit.type
            if isinstance(edit, AddPart)
            else edit.action
            if isinstance(edit, AddPerform)
            else edit.definition
        )
        repair = (
            f"This is MAGE's generated name or reference: rename the definition `{definition}` "
            "in your files and update its references, or declare a valid usage of it yourself "
            "so MAGE need not add one."
        )
    else:
        repair = "Change what in your files stands in its way, or write it yourself."
    return (
        f"MAGE's code adds {what} when your work ends, and OpenSysML refuses it: {reason}. {repair}"
    )
