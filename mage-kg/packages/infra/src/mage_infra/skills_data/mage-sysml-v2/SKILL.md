---
name: mage-sysml-v2
description: MAGE SysML v2 textual notation reference; use only inside MAGE derivation sessions or when explicitly authoring MAGE .sysml artifacts.
metadata:
  mage-managed: "true"
---

# Writing SysML v2 models for OpenSysML

OpenSysML implements the OMG SysML v2 and KerML textual notation and executes calculations,
actions, and state machines. Validate your model with MAGE's `check` tool (and `submit` when
finishing), and fix every error reported.

This skill presents general OpenSysML syntax across all constructs, plus MAGE-specific stage rules
in `references/`. Where a MAGE stage instruction (`mage-modeling/references/stages/*.md`) restricts
a construct further, the stage instruction governs.

## A complete, valid model

```sysml
package Demo {
    private import ScalarValues::*;     // Real, Integer, Boolean, String
    private import SI::*;               // units: m, s, kg, ...

    part def Wheel {
        attribute diameter : Real = 16.0;
    }
    part def Vehicle {
        attribute mass : Real default = 1500.0;     // `default` lets a usage override it
        attribute topSpeed : SpeedValue = 50 [m/s];
        part wheels : Wheel[4];
        constraint massOk { mass < 2000.0 }
    }
    part car : Vehicle;
    part truck : Vehicle { attribute :>> mass = 2500.0; }   // `:>>` redefines

    calc def Margin {
        in reading : Real;
        in threshold : Real;
        return : Real = threshold - reading;
    }

    action def Double {
        in x : Integer default = 21;
        out y : Integer;
        first start;
        then action compute { assign y := x * 2; }
        then done;
    }

    requirement def LightEnough {
        subject v : Vehicle;
        require constraint { v.mass < 2000.0 }
    }
    requirement light : LightEnough;
    part checks {
        assert satisfy light by car;
        assert satisfy light by truck;
    }

    state def Lamp {
        entry; then off;
        state off;
        accept after 10 [s] then on;    // leaves the state declared just before it
        state on;
    }
}
```

## Rules that matter

- **Imports are explicit and per file.** `Real`, `Integer`, `String`, and `Boolean` need
  `private import ScalarValues::*;`; units need `private import SI::*;`. An unresolved name is an
  error, and the diagnostic suggests the import. A root-level import serves only its own file. For
  MAGE's allowed library list and qualified cross-package names, read `references/syntax.md`.
- **`=` binds, `default =` defaults.** A value written with `=` is fixed for every feature that
  redefines it, so overriding it later (`in x = 5;` in a subaction, `:>> mass = ...` in a usage) is an
  error. Write `default =` wherever a value must be overridable.
- **Results belong to calculations.** `return` declares a calculation's (or constraint's) result; in
  an action write `out`. An action that specializes a calc or case inherits its result as an output.
- **Actions are token flows.** Standalone actions start with `first start;`, chain with
  `then action ...;`, and finish with `then done;`. Assign with `assign y := expr;`. A performed
  subaction (`then action d : Double { in x = 5; }`, with `x` declared `default`) exposes its
  outputs to later steps as `d.y`. Branch with `then decide; if cond then a; else b;` and give
  each branch target its own continuation. Note: in MAGE's `behavior` pass, actions that accept on
  a port loop back to their initial `accept` instead of `done` — read `references/behavior.md`.
- **Do not declare a state named `start` or `done`;** every state machine inherits them. Write
  `entry; then <first-state>;` for the initial transition.
- **Sequences are `(1, 2, 3)`,** not `[1, 2, 3]`; brackets hold units (`50 [m/s]`) and
  multiplicities (`Wheel[4]`).
- **Qualify names from outside a package:** `Demo::Vehicle::mass`, `Demo::car.mass`.
- **A feature with no value is not zero.** Evaluated at model level it is `<undetermined>`; on an
  object it is `<unset>`. Give a value or `default` to anything a check reads.
- **Several files form one model**; each file still imports what it uses.
- **Portability:** OpenSysML accepts a few notations of its own (for example the `choice`,
  `junction`, and `history` pseudostates) with a warning naming the standard spelling. Prefer the
  standard spelling across MAGE models.

## The fix loop

1. Validate (`check`, and `submit` when finishing). MAGE's `check` reports each OpenSysML
   parse/semantic error with its file, line, and message (most messages state what to write
   instead).
2. Fix the first error first; later errors are often consequences of it.
3. Repeat until `check` reports zero errors.

## MAGE stage references

- **[references/syntax.md](references/syntax.md)** — MAGE's allowed libraries, qualified cross-file
  references, ports, `~PortDef` conjugation, named connections, `bind`, naming hygiene, and
  structural annotations (`model structural elements as part def / part`).
- **[references/behavior.md](references/behavior.md)** — MAGE's reactive `action def` loop-back,
  `accept`/`send` via ports, `perform` port bindings, `@Mage::WayIn` / `@Mage::Exit`, and
  guard/reachability checks for `state def` when code explicitly names states.
- **[references/cases-and-requirements.md](references/cases-and-requirements.md)** — MAGE's tighter
  forms for `verification def` (`verification` pass) and `requirement def` / `use case def` /
  `satisfy` / `verify` (`requirements` pass).

Sourced/adapted from: <https://github.com/Open-MBEE/OpenSysML>
