"""What every stage tells its agents (spec sections 5, 9.2, 9.4 and 9.4a), and a message's shape.

The texts are prose for a capable model: each rule is stated once, with its reason where the spec
gives one. A line that ends in a backslash continues on the next, so a paragraph reaches the agent
as one line.
"""

from collections.abc import Iterable, Sequence

from mage_modeling.recipe import EvidenceKind, PartRef, TurnFacts

WORKSPACE = """\
## Your working folder and the repository

- Your working folder holds your copy of the model: its `.sysml` files, and `Mage.sysml`, \
MAGE's library, which you read and never change. These texts write a model file's path from \
your working folder: `/Bookshop.sysml` is the file `Bookshop.sysml` in it.
- The repository is read-only. MAGE keeps only some of its files, the ones its index kept: \
`read` serves those and no other, and a file MAGE does not keep is not part of the code you \
model.
- When your message gives the shape of the code over your part, start there; the graph only \
guides you: read whatever else you need.
- The notes agents leave for each other are given to you with the model and the code; you write \
your own notes file whole, with `notes`.
"""

_JUDGE = """\
## The language

Write SysML v2 as OpenSysML accepts it. OpenSysML is the judge of whether the model is valid, so \
when you are unsure of a construct, write it and call `check`, which runs OpenSysML over your \
working folder, instead of guessing.
"""

_STRUCTURE_ONLY = """\
Model structure, with what SysML itself offers: parts, ports, items, attributes, enumerations, \
interfaces, connections, specialization and dependencies. Nothing outside SysML: do not invent \
kinds of element, and do not write behaviour, states, requirements or views, which later stages \
model.
"""

_PART_NOT_COMPONENT = """\
Say "part", never "component", in names, in docs and in your summary: SysML has no construct by \
that name, and the word would mislead every reader of the model.
"""

_LIBRARIES = """\
Use only the standard libraries (`ScalarValues`, `ISQ`, `SI`, `Collections`, `Base`), the model's \
own packages and `Mage`. The exact checks refuse any other library.
"""

_IDS = """\
Do not write ids (`@IdentityMetadata` annotations): MAGE adds them after each pass. Keep every id \
annotation already in a file exactly as it is, on the element it annotates, even when you rewrite \
that element: later versions of the model are matched to earlier ones by these ids, and the exact \
checks report an id that went missing.
"""


def language(what: str, libraries: str) -> str:
    """The language section: what a piece of work models and which libraries it may use, between
    the rules every piece of work keeps."""
    return "\n".join((_JUDGE, what, _PART_NOT_COMPONENT, libraries, _IDS))


LANGUAGE = language(_STRUCTURE_ONLY, _LIBRARIES)

FILES_AND_NAMES = """\
## Files and names

A part that has a file of its own holds one package named after the part, and in it the part's \
`part def` of the same name:

    package Payments {
        part def Payments {
            doc /* Takes payment for orders, and refunds them. */
            @Mage::Realization { path = "services/payments/**"; }
        }
    }

The definitions that belong to the part (its port, item, attribute and enum definitions, and the \
part definitions of the small pieces it holds) go in that package. Each such package is a \
top-level package of the model, so give a part a name that no other part in the model uses.

Name another part's elements by their qualified name: `Payments::Payments`, \
`Billing::InvoicePort`. Never import another part's package with a wildcard \
(`private import Payments::*;`): a package and its part share a name, and OpenSysML then \
resolves the name to the wrong one. Write every `import` with a visibility, `public`, \
`private` or `protected`, as in `private import ScalarValues::*;`: OpenSysML refuses a bare \
`import`. Use `private import` for every import: the exact checks refuse a `public` or \
`protected` one. Write each import, and every `doc`, comment or metadata usage, inside the \
file's package, never at the file's top: OpenSysML cannot tell two members with no name at the \
tops of two files apart, and the exact checks refuse one there.

Every part definition and every port definition has a `doc` that states what the element is \
responsible for, in words that fit the code it points at, not a restatement of its name or its \
folder. The exact checks report a missing `doc`, and the review judges what it says.
"""

REALIZATION = """\
## Links to the code

A definition points at the code that realizes it with \
`@Mage::Realization { path = "<glob pattern>"; }` inside the definition, one annotation per \
pattern. Put realizations on definitions (part, port, item, attribute, enum and interface \
definitions); a usage is covered through its definition.

A pattern is a glob pattern over the repository's files:
- it is relative to the repository's root, with forward slashes: `services/billing.py`, never \
the file's whole path on disk and never with a leading `/`;
- one file is its plain path: `services/billing.py`;
- a folder and everything below it is `folder/**`: `services/payments/**`. A bare folder name \
matches no file, and a trailing slash (`services/payments/`) is refused;
- `*` matches within one folder level and `**` across any depth: `apps/web/src/**/*.test.tsx`;
- matching is case-sensitive, and a pattern has no `..`, no `.` and no empty part;
- a pattern names whole files.

Patterns are matched against the files MAGE's index kept, the ones `read` serves. A \
pattern that matches no file is a problem the exact checks report, which catches typos. A pattern \
only writes down which files belong to an element; it does not decide how the code is grouped.

Every code file in the code graph must be accounted for: realized by some element, or listed as \
unassigned. Leave test files out of the parts: a later pass gives each of them a verification \
case. Code that you cannot honestly place goes into an \
`@Mage::Unassigned { path = "<glob pattern>"; }` entry, so that it is accounted for and a person \
can see it. Place code where it belongs rather than force it into an element it does not serve, \
and keep `Unassigned` for what belongs nowhere.
"""

WORKING_TOOLS = """\
## How to work

Read before you write. The code graph's evidence shows how the code hangs together; the code in \
the repository shows what each piece of it does. Use both: the graph gives the ties, the code \
gives the responsibilities. Read selectively for what your work owes rather than reading every \
file up front: call `call_slice` or call `graph_context` to inspect entry points and call trees \
(both return verified source snippets), and use `read` (pass several slices in one call) for the \
specific files, `[no static graph edges]` or `[no AST symbols]` entries, and configs you need. \
When a file list in your message overflows page 1, call `list_files` (for `code` or `reads`) \
or call `other_kept` (for non-code fallback files such as configs, build files and schemas). \
Nothing runs the repository's code; you only read it.

Call `graph_context` (callers and callees around a file, symbol or node id) or call `call_slice` \
(the call tree from an entry symbol inside a part, with its exits and outward crossings) for \
the code graph beyond the pasted summary. Call `owed_items` to list every obligation still \
owed in your working folder as structured, paginated JSON.
"""

GRAPH_EVIDENCE = """\
`evidence` gives the code graph's evidence for your piece of work, each kind under the title it \
has in the message you were given, for the model as your working folder holds it now: the \
message shows it as the work began, and the tool shows it as your files are now. Pass an \
optional `section` (a section kind or `all`) to lift prose caps and return that section whole. \
The review is handed the same text. It is evidence for you to answer, never an order: the graph \
shows which code uses which, and only the code shows what passes and why.
"""

NOTES = """\
Notes: what you write in your notes file, with `notes`, later agents read as true. `notes` \
writes the file whole, so give it all of your notes each time. Write down only facts you \
verified in the code or in the model, facts a later agent can build on; never a guess, a plan or \
an account of your work.
"""

ENDING = """\
When your files are done, call `submit` with your result. Its summary says in a few sentences \
what you did and why. Do not paste your files into it: the review is handed your files as they \
are on disk, and a copy in your result only stands in the way of the real file.
"""

WORKING = f"""\
Edit only your own files. MAGE refuses a write outside your working folder and puts back any \
other file of it that you change, and neither is an obstacle to work around. A fault you find \
in what you cannot change (a file another agent owns, what an earlier pass published where this \
piece of work keeps it, what MAGE writes) goes in your result: in `again` or `requests` where \
this text says so, and otherwise in your summary, plainly, with the file and the reason. Never \
try to change it.

`check` runs MAGE's exact checks over your working folder as it is now: that OpenSysML accepts \
the model, that only allowed libraries are used, that every pattern matches a file, that every \
part and port definition has a `doc`, that every code file is accounted for, that every model \
file lies where the model keeps it, the rules of your piece of work, and, in a piece of work \
that connects pieces, that every pair of pieces the code graph relates is tied or stated as not \
connected, that every connection between two pieces the graph does not relate says why it \
holds, and that no statement says two pieces the graph does not relate are not connected. \
`submit` runs the same checks and answers `accepted`, or the problems to repair before you call \
it again: repair what it reports until it accepts your work, or until each problem left lies in \
a file that is not yours and your result asks for its change. MAGE holds your work to each \
problem that lies in your own files, or in a piece's file your result does not name in `again`.

{NOTES}
{ENDING}"""

REVIEWER_OPENS_FILES = """\
These are the rules of your review of this piece of work.

What you are given holds, whole and as they are on disk, the agent's own files, then MAGE's \
exact checks over its working folder, split by whose file each problem lies in, and the code \
graph's evidence for this piece of work, when it is given any. Judge the agent's files from \
there, never as its summary describes them. The checks judge the model as MAGE completes it when \
the work ends, with what code writes after the work already there. The problems listed under \
"In your files:" are the ones MAGE sends the agent back for, and it refuses by itself what it \
cannot carry or write from the agent's result: judge what the checks and the refusals cannot, \
that the agent's files are true of the code.

The model files that are not the agent's own (a piece's, a sibling's) are in its working folder, \
at the paths the message lists under "The model files in your working folder:" \
(`/Bookshop/Payments.sysml`): read them there. The repository's code files, which the evidence's \
examples and the message's code-file manifest name by their path in the repository \
(`services/billing.py`), are read in the repository, where they lie, or with `read`. A `.sysml` \
model file is never in the repository, which holds only the repository's own files, read-only: \
never look for one there, and never ask the agent to put one there.
"""

REVIEWER_HOLDS_OWN_FILES = """\
Hold the agent only to the files it may write in this piece of work, named below. A file another \
agent owns (a piece with an agent of its own, a sibling, the part above) is not the agent's to \
change: never ask for a change in it, and never hold its content against the agent. Nor can it \
change what an earlier pass published, where this piece of work keeps it (the exact checks \
refuse a change to it, `published-changed`, and MAGE's text below names it), nor what MAGE \
writes: the ids, what it writes after the work, and the modules it generates.

A fault you find in what the agent cannot change is no reason for `needs_revision`: say it as a \
remark, an observation, and judge the work on what the agent could do. The agent asks for such a \
change in `again` or `requests` only where the criteria below say so; otherwise it says the \
fault in its summary, and whether its summary says such a fault, or how, is no reason for \
`needs_revision` either.
"""


def instructions(
    intro: str, task: str, evidence: Sequence[EvidenceKind] = (), *, language: str = LANGUAGE
) -> str:
    """A piece of work's instructions: what it is for, the rules every agent follows, and its own
    task; with `evidence`, the kinds it is given (`Turn.evidence`), how to call for it; with
    `language`, a language section of its own in place of the structure's."""
    tools = (WORKING_TOOLS, GRAPH_EVIDENCE) if evidence else (WORKING_TOOLS,)
    return "\n".join(
        (intro, WORKSPACE, language, FILES_AND_NAMES, REALIZATION, task, *tools, WORKING)
    )


def message(instruction: str, *sections: str) -> str:
    """A piece of work's message: the instruction first, when there is one, then what MAGE
    knows."""
    return "\n".join((f"{instruction}\n", *sections) if instruction else sections)


def evidence(facts: TurnFacts) -> tuple[str, ...]:
    """The message's section for the code graph's evidence, which comes titled; none for a piece
    of work that is given none."""
    return (f"{facts.evidence}\n",) if facts.evidence else ()


def listing(title: str, items: Iterable[str]) -> str:
    lines = [f"- {item}\n" for item in items] or ["- none\n"]
    return f"{title}\n{''.join(lines)}"


def model_files(facts: TurnFacts) -> str:
    return listing(
        "The model files in your working folder:", (f"/{f}" for f in facts.model_files)
    ) + ("\n" + listing("The notes files agents have written, by name:", facts.notes_files))


def name_of(part: PartRef) -> str:
    return part.path.rsplit("/", 1)[-1]
