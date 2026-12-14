---
name: mage-modeling
description: "Use when writing or repairing the files of a MAGE model: SysML v2 for the system, its parts, behavior, test cases and requirements, and TLA+ for each part's specification. A reference for the form each file must take."
metadata:
  mage-managed: "true"
---

# Writing a MAGE model

**Not for a session MAGE started.** MAGE also starts sessions of its own, each for one piece of its
own work. If the first message of this session begins `Piece of work:` or `Review of the piece of
work:`, follow that message and do not use this skill.

A MAGE model is a set of SysML v2 files, checked by OpenSysML and by MAGE's own exact checks, and a
TLA+ specification of each part, checked by SANY and TLC. It is written in eight passes, each
building on the last:

1. **system**: the system as a whole, what lies outside it and its main parts, each with the code
   that realizes it;
2. **structure**: the pieces inside each part, and how they connect;
3. **behavior**: what each part does at its ports;
4. **verification**: each part's tests as verification cases;
5. **requirements**: the use cases and the cited requirements, with `satisfy` and `verify`;
6. **specification**: a TLA+ specification of each part;
7. **verdicts**: which code attaches to the model, computed by MAGE;
8. **views**: computed by MAGE from the model.

The last two are written by code, not by you. For the others, MAGE's own authors wrote down what each
pass asks for and what a finished file looks like. Those files are the reference. They are in the
`references/stages/` folder beside this file, and you read the ones for the pass you work on.

## The stage files

Each pass has an introduction (`intro`), the task, a rubric that says what a finished file must
satisfy, and forms: files that show the exact shape the checks accept. Read the rubric before you
call a file done.

**System**
- `references/stages/system-intro.md`: what the first pass writes and why.
- `references/stages/system-task.md`: the steps of the task.
- `references/stages/system-rubric.md`: what a finished system file must satisfy.

**Structure**
- `references/stages/structure-cut-intro.md`, `references/stages/structure-cut-task.md`, `references/stages/structure-cut-rubric.md`: cutting a part into
  pieces, each with the code that realizes it.
- `references/stages/structure-connect-intro.md`, `references/stages/structure-connect-task.md`, `references/stages/structure-connect-rubric.md`:
  connecting the pieces of one part, each tie backed by the code.

**Behavior**
- `references/stages/behavior-intro.md`, `references/stages/behavior-task.md`, `references/stages/behavior-rubric.md`: what a part does at its ports.
- `references/stages/behavior-behavior-only.md`: keep to what SysML itself offers.
- `references/stages/behavior-libraries.md`: the standard libraries that may be used, and no others.
- `references/stages/behavior-form.md`: a worked file.

**Verification**
- `references/stages/verification-intro.md`, `references/stages/verification-task.md`, `references/stages/verification-rubric.md`: a part's tests as
  verification cases.
- `references/stages/verification-cases-only.md`: write the cases, not the requirements they verify.
- `references/stages/verification-form.md` and `references/stages/verification-system-form.md`: worked files for a part and for the
  system.

**Requirements**
- `references/stages/requirements-intro.md`, `references/stages/requirements-task.md`, `references/stages/requirements-rubric.md`: use cases and cited
  requirements.
- `references/stages/requirements-what.md`: what the system is for, and what SysML offers to say it.
- `references/stages/requirements-form.md`: a worked file.

**Specification**
- `references/stages/specification-intro.md`, `references/stages/specification-task.md`, `references/stages/specification-rubric.md`: a TLA+
  specification of one part, from its model and its code.
- `references/stages/specification-language.md`: the TLA+ that SANY accepts and TLC can check.
- `references/stages/specification-working.md`: which files you may edit, and how to treat a fault in the rest.
- `references/stages/specification-form.md` and `references/stages/specification-decision-form.md`: worked files, the second for a
  decision on an attribute.

Some of these files hold a few lines that MAGE fills in with facts about the model at hand (the
names of a part's files, for example). When you read one by itself, read such a line as "the facts
of the model you are working on".

## Sibling skills for SysML v2 and TLA+

MAGE also ships three language and analysis skills in its skills folder:

- `mage-sysml-v2`: SysML v2 syntax, action and state behavior, verification cases, and requirements.
- `mage-spec-generation`: writing `<N>Fill.tla` state, actions, faults, bounds, properties, and trace triage.
- `mage-code-analysis`: deciding what to specify, shared state, cross-part messages, and implicit state machines.

Where one of MAGE's `references/stages/` files and a sibling skill differ, the stage file is what
MAGE's checks hold you to.

## Rules that hold for every pass

- Write only the files your pass owns. A fault you find in a file you may not change is reported,
  not worked around.
- Every part definition and port definition has a `doc`, and each child part has a distinct name not
  colliding with its enclosing parent part or system name.
- Every `import` uses explicit `private import` visibility (use `::*` only for allowed standard
  libraries such as `private import ScalarValues::*;`, never for model packages), and cross-file
  names are fully qualified (`Pkg::Element`).
- A `@Mage::Realization` pattern is repo-relative with no line numbers (`src/payments/**/*.py`) so it
  covers every kept file of the part.
- A claim cites an exact, verbatim substring from a kept file of the repository; a verification case
  quotes the line where the test asserts, verifies, or checks a raised error rather than setup code.
- Behavior covers every incoming port action and documents or branches every exit path unless stated
  as intentionally omitted.
