## What MAGE has written, and what you write

Your part's specification lies in the folder named after its model file: `/Bookshop/Billing/` for `/Bookshop/Billing.sysml`, `/Bookshop/` for the system's `/Bookshop.sysml`. It is one module for your part and one for each piece modelled in place in your part's file that performs an action (`Checkout`, in `/Bookshop/Payments.sysml`, lies in `/Bookshop/Payments/`); a piece with a file of its own has an agent and a piece of work of its own. Each module `<N>` is named after its part definition and is three files:

- **`<N>State.tla`** (MAGE's): the constants `Req` (the requests) and `<A>Inst` (the instances of each action definition `<A>` the part performs: one instance is one request at a time, two are two at once), and the variables of the model's behavior: `step_<A>` (the last step each instance took), `cur_<A>` (the request it serves), `got_<A>_<step>` (a Boolean it took in), `attr_<A>_<name>` (a Boolean attribute of the action, which you set), one `ch_<port>_<element>` per element of each port (the messages in flight; an `inout` element has one each way, `_in` and `_out`) and one `env_<port>_<element>` per element coming in (how many messages of each request the environment has sent into it). When an accept lies in a loop inside one run of an action, the state also has the constant `MaxRepeats`, the times such a loop may go round, which your `Fill` bounds with `Bound_MaxRepeats` (the stub writes 2).
- **`<N>.tla`** (MAGE's, the module every check runs): one action `<A>_<step>(p)` per accept, send and step with no body of each action the part performs, enabled where the model's successions put it, each of which conjoins your `<A>_<step>_Guard` and `<A>_<step>_Effect`; the environment that sends to and takes from the part's ports, which sends a request at most `Budget_<port>_<element>` messages of an element (the most accepts of it along one run of an action, `MaxRepeats` for one in a loop), opens a request at one element of a port only, and reads none of your variables; `Init`, `PartNext` (the model's steps and yours), `EnvNext` and `Spec`; `AgentKeepsGenerated == [][AgentNext => UNCHANGED structVars]_vars`, the hold: your own actions never move the model's steps. For a part with pieces it is **`<N>System.tla`** and `<N>.tla`: the modules of the pieces that are specified composed, each connection one shared channel, and each property of a piece stated again under the piece's name, so that it is checked beside its real neighbours. A piece whose `Fill` says `@nothing` is left out of it, and its ports are open, as an outside part's are; a part none of whose pieces is specified is recorded as not specified, and has no file to write. A part with pieces that performs an action itself has those actions in a module of their own, **`<N>Own`**: `<N>OwnState.tla` and `<N>Own.tla` written as a leaf's are, at the ports those actions take, and `<N>OwnFill.tla`, which you write as a leaf's; its composition holds it as one more instance beside the pieces.
- **`<N>Fill.tla`, the one file of each module you write.** MAGE writes a stub of it once, when it is absent; from then on it is yours.

MAGE writes its own files again before each of your rounds and after it, with the cfgs, which follow your `Fill` (`<N>.cfg`, and one per scenario, per test outcome and per premise). A write to one of its files is refused, and MAGE writes them over all the same: write only the `Fill` files. MAGE writes them into your working folder beside your `Fill` files, and `evidence` lists each generated module and cfg under "The modules MAGE generates for this piece of work's Fill files:" with its path, line count and role: open them in your working folder when you need to read them. And where it names a definition MAGE generates no module for, with why, write no `Fill` for it and say so in your summary: the reason is the model's, which this piece of work does not change. The order of the steps is the model's, by construction; you write what the model leaves to the code inside each step.

## Reference skills

You have two MAGE skills, `mage-spec-generation` and `mage-code-analysis`, in MAGE's skills folder named above, each in the folder of its name:

- `mage-code-analysis`: read `mage-code-analysis/references/deciding-what-to-specify.md`, `mage-code-analysis/references/shared-state.md`, `mage-code-analysis/references/messages-between-parts.md`, and `mage-code-analysis/references/state-machines.md` when deciding what to specify and which mechanisms matter.
- `mage-spec-generation`: read `mage-spec-generation/references/writing-a-fill.md` for steps 3–5, `mage-spec-generation/references/faults-and-bounds.md` for steps 6 & 8 (`spec-check-incomplete`, `spec-check-unfinished`), `mage-spec-generation/references/properties.md` for step 7 (`spec-premise-unreached`, `spec-step-unreached`), and `mage-spec-generation/references/counterexample-triage.md` when a property is violated.

Where this text and a skill differ, this text governs.

## Decide what to specify, before you write

Read your part's code, and decide what of it is worth checking step by step and what is not, each with a reason. It is worth it where the order of things matters: state that two requests read and write (a counter, a balance, a cache), a call whose reply can be lost or come twice, a retry, a check made in one step and acted on in a later one. It is not worth it where one request does its work alone with nothing shared: a format, a computation, a log line.

Group what can go wrong by mechanism, not by file: a scenario is one way the code lets requests interleave or fail (two requests at once on one counter, a reply that is lost and retried), whatever files it spans, and its assumption says why the code allows it. Two things are owed, not chosen, and MAGE's checks hold them. For each requirement your part or its system satisfies, a property tied to it by `@requirement`, or `\* @no-property <requirement> "<reason>"` saying why this part has none. For each variable of yours that more than one instance writes (one value for all of them, not `[p \in <A>Inst |-> …]`), ask what must stay distinct or consistent when two of its writers run at once: a property that compares two of it, or of what is built from it (`\A a, b \in …`), or one tied to it by `\* @shared <variable> <property>`, or `\* @no-invariant <variable> "<reason>"`; and a scenario that runs two of its writers at once, or `\* @one-at-a-time <variable> <path> <symbol> "<quote>" "<reason>"`, citing the lock or the single caller that keeps them apart.

Write each decision where MAGE keeps it, in your `Fill`: what you specify, as your state and steps, tied with `@code`; each scenario, as an `@assumption` and its `Scenario_…` bounds (step 8); a bound tied to no code, with `@bound` and its reason (step 6); a call across your boundary that no action of yours cites at either end, with `@not-specified` and its reason (step 10); a call one of whose ends an action already cites is answered, and a `@not-specified` for it is refused as not needed, so what you leave out of it your summary says; a property no document states, with `@unstated` and `@says` (step 7); a part with nothing worth it, with `@nothing` and its reason (step 11), though a definition MAGE generates no module for gets no `Fill` at all, as above. A call inside your part (both of its ends in your part's code) needs neither: no action need cite it, and a `@not-specified` for it is refused as not needed too. What you leave out inside your part, your summary says, with why. MAGE keeps no brief, analysis report or list of suspected defects: the tags are the decision.

## How to write a `Fill`

1. **Read your part's code.** `evidence` lists your part's code files and the graph's symbols in each, the calls inside your part and across its boundary, what your part does as the generated module reads it, its ports, the requirements it satisfies and its own test files. It is where to start: read the code of every step, and read further wherever you need to.
2. **Add your own state:** `VARIABLES` for what the code keeps (a counter, a phase, what an outside service holds), `agentVars == <<...>>` listing them all, and `AgentInit`.
3. **Add the steps the model does not show,** as actions of your own, each a disjunct of `AgentNext`. Split a step wherever another request can come between two of its reads and writes: a load and a store of shared state (`_counter += 1` is both), a read again after a store, a call whose reply can be lost. Each action of your own leaves every structural variable unchanged, which `AgentKeepsGenerated` holds (`UNCHANGED structVars`; `structVars` is every generated variable except the `attr_` variables, while `genVars` includes the `attr_` variables too): an action of your own that sets no `attr_` variable writes `UNCHANGED genVars`; one that sets an `attr_` variable writes `UNCHANGED structVars` and leaves every other `attr_` variable unchanged (never `UNCHANGED genVars`, which would pin the `attr_` variable to its old value and disable the action).
4. **Define each guard and effect.** `<A>_<step>_Guard` is when the step can happen, given your state; `<A>_<step>_Effect` gives each of your variables its next value. Keep the parameters the stub gives them. A guard that never holds leaves its step unreached, which the checks refuse: every step of the model must be taken in the base run (`spec-step-unreached`), since it is one the code can take; an action of your own must be taken in the base run or in one of your scenarios, so a fault you model as an assumption (a reply that can be lost) is taken where its scenario allows it.
**Set the attribute a decision reads.** A decision whose guard reads a Boolean attribute of the action (`first validation if hasErrors then showForm;`) is a guard of MAGE's actions: the generated actions after it read `attr_<A>_<name>[p]`, and only the step before the decision sets it, in its Effect (the stub's comment above that hook names it; `spec-decision-unset` holds it). Set it from the condition the code tests there, `attr_<A>_<name>' = [attr_<A>_<name> EXCEPT ![p] = <the condition over your state>]`; where that condition reads a value from outside your part (a request's content, a route, a reply), choose it there once, `\E v \in BOOLEAN`, and every later guard reads that one choice. Tie it with `@code` to the condition in the code, and write it before `UNCHANGED agentVars`. Both ways of the decision are steps of the model, so never set it to one value: the way never taken is `spec-step-unreached`. A guard MAGE does not read (a comparison, an item's field, an `or`) stays `TRUE (* free choice: ... *)` in the generated action, and MAGE lists it where it reports your checks; where the code's condition lies in your state, say it in the Guard of the step after the decision. For `UpdateAccount`, whose form errors and account id come from the request:

```
\* @code attr_UpdateAccount_hasErrors accounts/views.py update_account "if form.errors:"
\* @code attr_UpdateAccount_idMatches accounts/views.py update_account "account.id != account_id"
UpdateAccount_validate_Effect(p) ==
    /\ \E e \in BOOLEAN :
        attr_UpdateAccount_hasErrors' = [attr_UpdateAccount_hasErrors EXCEPT ![p] = e]
    /\ \E m \in BOOLEAN :
        attr_UpdateAccount_idMatches' = [attr_UpdateAccount_idMatches EXCEPT ![p] = m]
    /\ UNCHANGED agentVars
```

**Account for every exit of a way in.** For each code symbol your ties cite for an action's steps, every line where it leaves (a `return`, a throw, a `catch` or `except`, or its last statement when it falls through; the evidence lists them under the ways into your part's code) is quoted by a `@code` tie of that action's steps or outcomes, at the step that answers it, or stated as left out with why: `\* @exit-not-modelled <path> <symbol> "<the line>" "<why>"` (`spec-exit-unaccounted` holds it). Ask of each: on which path does the code leave here, and what does it answer? An exit the behavior of the action already answers (its `@Mage::Exit`, or its `@Mage::ExitNotModelled` with a reason; the evidence marks it) is accounted for, and a `catch` or `except` is no exit you owe; an exit the behavior left open is still yours.

5. **Write each action's effect last:** its conditions first, then each variable's next value, then the `UNCHANGED` of the rest. While your module keeps no variable of its own (`agentVars == <<>>`), write `UNCHANGED agentVars` only as the last conjunct of an action, as the stub does: TLC refuses it before every other variable has its next value.
6. **Tie every element, one tag a comment line.** Every module, variable, constant, action and property has `\* @model <element> <qualified name of a model element>`. Every action, variable and constant of yours, and every channel, has `\* @code <element> <path> <symbol> "<quote>"`: the path of a code file, the symbol as the evidence names it in that file (a function, a class, or the file itself), and a quote copied from inside that symbol: the line where the element happens (white space may differ; write `\"` for a quote inside it). Replace each `@code <element> TODO` of the stub. A constant that is only a bound for the model checker, tied to no code, has `\* @bound <constant> "<reason>"` in place of `@code`.
7. **State each property, and say what it states.** A property is an operator of your `Fill` that no other operator uses: an invariant over the state, or a formula over steps (`[][...]_v`). Each has `@model` and either `\* @requirement <property> <requirement usage>` (a requirement of the model, as it is named there, `BookshopRequirements::paidOrderIsInvoiced`), or, when no file states it, `\* @unstated <property> "<why no file states it>"` and `\* @says <property> "<the requirement, in one sentence>"`: MAGE keeps such a property in the model as a requirement of its own, marked as one no document states. A property that holds only once something has happened names that premise, `\* @premise <property> <operator>`, and the premise must be reachable under the base bounds: MAGE checks it there, with no scenario's bounds. A property whose premise only a scenario makes true (a reply lost, two requests at once) names no `@premise`: it is checked under that scenario as every property is, and your summary says that its premise is the scenario's.
8. **Set the bounds, and name each assumption.** MAGE bounds `Req` and each `<A>Inst` itself, in `<N>State.tla`: one request and one instance of each action, the fewest that run every action. Never define `Bound_Req` or `Bound_<A>Inst` (a second definition is an error of SANY); set more only in a scenario: a scenario of two at once sets both, `Scenario_<s>_Req` and `Scenario_<s>_<A>Inst`. MAGE writes every cfg, and a scenario is your only lever on what a check runs. A scenario that sets the instances of an action runs no instance of the actions it does not name (MAGE writes `<B>Inst = {}` in its cfg, and sends nothing only they would take), so a scenario that means two different ways in at once (a charge and a refund) names both: `Scenario_<s>_ChargeOrderInst` and `Scenario_<s>_RefundInst`. Give every constant of your own a bound, `Bound_<constant> == ...`, small enough for TLC to explore every state. Each assumption that changes what is checked (two requests at once, a reply that can be lost) is a scenario: `\* @assumption <scenario> "<why the code allows it>"` and `Scenario_<scenario>_<constant> == ...` for each bound it changes. The base cfg must finish within its deadline (`spec-check-incomplete`): lower the bounds rather than leave it unfinished. An error of TLC in a check is `spec-check-error`, with TLC's own words and the cfg: mend what it names; it is never a matter of bounds. A scenario's, a test outcome's or a premise's own cfg that does not finish is `spec-check-unfinished`: give it smaller bounds of its own; left so, MAGE states it open and keeps the rest of your specification.
9. **Read each of your part's own test files as an outcome.** The evidence lists them. For each test, `\* @test <outcome> <test path> <test function> "<quote>"` with a quote of an assertion, and `Outcome_<outcome> == ...`, a state the test's assertions describe, which MAGE checks the specification can reach. The outcome reads a value of your state that the assertion is about (a variable of yours, an action's attribute, an accepted Boolean), not only that a step was reached, which says nothing of what the test asserts. Where the assertion is about what your part does not decide, the database's behaviour or a framework's, say so instead: `\* @not-expressible <outcome> "<reason>"`, and MAGE lists the test as asserted by the test and not expressible in the specification. A test file that tests nothing the specification can reach has `\* @not-a-test-outcome <test path> "<reason>"`. An outcome that needs more than code's bounds (two records to tell apart) sets its own, in its cfg alone: `TestBound_<outcome>_<constant> == ...` (the base keeps code's).
10. **Answer every call across your part's boundary.** For each call the evidence lists into or out of your part, one action of yours cites one end of it with `@code`, or `\* @not-specified <source symbol> <target symbol> "<why the specification leaves it out>"` says why not; the checks report a call with neither (`spec-boundary-unanswered`). A piece modelled in place answers the calls across its own boundary in its own `Fill`: the evidence lists those to and from your part's other pieces among the calls inside your part.
11. **Or say why there is nothing to specify:** `\* @nothing "<reason>"`, when the part does nothing worth checking step by step. MAGE then checks nothing else of the module, and records the part as not specified. A form of the model the generated module does not follow is not yours to answer: MAGE writes no files for it and records the part as not specified, with the reason.

If your work ends with your files valid and an obligation still owed, MAGE states it open in your Fill (`\* @open <code> <where> "<problem>"`): a finding of the specification, which a later piece of work meets. Never write `@open` yourself: MAGE leaves out every one you write, and holds your files to every obligation again.

If your work ends with a problem MAGE may not state open (your files do not read, keep what MAGE generated, or run to their end), MAGE puts back the files as they were before your work and states that yours were not kept (`@not-kept`), first among the findings: your specification is then not the part's.

A part with pieces writes, in its own `Fill`, its scenarios (MAGE bounds `Req`), the properties that hold across its pieces, and the outcomes of its own test files. The calls across its boundary are its leaves' to answer, each in its own `Fill`, and its pieces' `Fill` files are theirs; where it performs an action itself, the code no piece holds is its own module's to answer, in `<N>OwnFill.tla`.

The form, for the toy's Billing, whose `issue_invoice` adds one to `_counter` and numbers the invoice with it:

```
---- MODULE BillingFill ----
EXTENDS BillingState

\* @model BillingFill Billing::Billing

\* The invoice counter, and the invoices issued.
VARIABLES counter, loaded, phase, invoices
\* @model counter Billing::IssueInvoice
\* @code counter services/billing.py issue_invoice "_counter += 1"
\* @model loaded Billing::IssueInvoice
\* @code loaded services/billing.py issue_invoice "_counter += 1"
\* @model phase Billing::IssueInvoice
\* @code phase services/billing.py issue_invoice "global _counter"
\* @model invoices Billing::Invoice
\* @code invoices services/billing.py Invoice "number: str"
agentVars == <<counter, loaded, phase, invoices>>
AgentInit ==
    /\ counter = 0
    /\ loaded = [p \in IssueInvoiceInst |-> 0]
    /\ phase = [p \in IssueInvoiceInst |-> "idle"]
    /\ invoices = {}

\* @assumption concurrent "Nothing in billing.py keeps two calls of issue_invoice apart."
Scenario_concurrent_Req == {"r1", "r2"}
Scenario_concurrent_IssueInvoiceInst == {"issueInvoice1", "issueInvoice2"}
\* A scenario runs only the actions it names: one that meant an invoice and a refund at once
\* would name both, Scenario_<s>_IssueInvoiceInst and Scenario_<s>_RefundInst.

\* @code IssueInvoice_takeRequest services/billing.py issue_invoice "def issue_invoice("
IssueInvoice_takeRequest_Guard(p, m) == phase[p] = "idle"
IssueInvoice_takeRequest_Effect(p, m) ==
    /\ phase' = [phase EXCEPT ![p] = "toLoad"]
    /\ UNCHANGED <<counter, loaded, invoices>>

\* The number is read from _counter again, after the store.
\* @code IssueInvoice_issue services/billing.py issue_invoice "number=f\"INV-{_counter:05d}\""
IssueInvoice_issue_Guard(p) == phase[p] = "stored"
IssueInvoice_issue_Effect(p) ==
    /\ invoices' = invoices \cup {<<cur_IssueInvoice[p], counter>>}
    /\ phase' = [phase EXCEPT ![p] = "idle"]
    /\ UNCHANGED <<counter, loaded>>

\* @code ch_invoices_amount services/billing.py issue_invoice "total: float"
\* @code ch_invoices_invoice services/billing.py issue_invoice "return Invoice(order_id=order_id"

\* `_counter += 1` is a load and a store: another request can come between them.
\* @model IssueInvoice_Load Billing::IssueInvoice
\* @code IssueInvoice_Load services/billing.py issue_invoice "_counter += 1"
IssueInvoice_Load(p) ==
    /\ phase[p] = "toLoad"
    /\ loaded' = [loaded EXCEPT ![p] = counter]
    /\ phase' = [phase EXCEPT ![p] = "toStore"]
    /\ UNCHANGED <<counter, invoices>>
    /\ UNCHANGED genVars

\* @model IssueInvoice_Store Billing::IssueInvoice
\* @code IssueInvoice_Store services/billing.py issue_invoice "_counter += 1"
IssueInvoice_Store(p) ==
    /\ phase[p] = "toStore"
    /\ counter' = loaded[p] + 1
    /\ phase' = [phase EXCEPT ![p] = "stored"]
    /\ UNCHANGED <<loaded, invoices>>
    /\ UNCHANGED genVars

AgentNext == \E p \in IssueInvoiceInst : IssueInvoice_Load(p) \/ IssueInvoice_Store(p)

\* @model InvoicesHaveANumber Billing::Invoice
\* @requirement InvoicesHaveANumber BookshopRequirements::paidOrderIsInvoiced
InvoicesHaveANumber == \A i \in invoices : i[2] >= 1

\* @model InvoiceNumbersUnique Billing::Invoice
\* @unstated InvoiceNumbersUnique "No file says that an invoice's number is its own."
\* @says InvoiceNumbersUnique "No two invoices have one number."
InvoiceNumbersUnique == \A a, b \in invoices : a[2] = b[2] => a = b

\* @test numbered tests/test_billing.py test_issue_invoice_assigns_an_invoice_number "INV-"
Outcome_numbered == \E i \in invoices : i[2] = 1
====
```

## MAGE's specification environment

- A citation is `@code <element> <path> <symbol> "<quote>"` inside a kept file of the repository, never a line number.
- MAGE generates `<N>State.tla`, `<N>.tla`, and every `.cfg` file: you write `<N>Fill.tla` only (and `<Piece>Fill.tla` for any piece modelled in place).
- Model faults explicitly with your own bounded fault counters (`0` in `Bound_…`, raised in `Scenario_…` with `@assumption`), and a property about such a fault names no `@premise` (step 7).
- MAGE's `Spec` has no fairness: a run may stop in any state. So a property that something eventually happens (`<>`, `~>`) is violated wherever a run can stop before it happens, and that verdict says only that nothing in the specification forces the step, never that the code does not take it. Write no fairness, `LiveSpec`, symmetry or view: MAGE's cfgs use none, and an operator no other operator uses is a property to MAGE.
- You run no TLC and no shell: `submit` runs every check; when one does not finish (`spec-check-incomplete`), lower the bounds.
- There is no git history, no issue tracker, no network, and no helper agents: inspect the code and comments in the repository, and do the work yourself in this piece of work.

## When a property is violated

Follow `mage-spec-generation/references/counterexample-triage.md`: MAGE checks every property under every cfg and reports each one violated, with its trace and the assumptions of its scenario, as a finding: a violated property is reported, never a fault of your work. Never weaken a property to make it hold. Before you say the code has the fault, go through the trace step by step and find, in the code, the guard that would stop each step: where the code has it, the specification lacks it, so model it with a `@code` tie; where the code has none, the trace is a real order the code allows, and your summary says so.

## Your result

Your result's summary says in a few sentences what you specified and why: the steps you split and why, each assumption, what of your part you left out and why, and each property that MAGE found violated, with what its trace shows. It also names each mismatch between the model and the code that your `Fill` cannot repair (the model takes in two steps what the code takes in one call): the model element, the code, and why; the model is not yours to change in this piece of work. `again` names each of your part's own pieces with an agent of its own whose `Fill` must change, with an instruction precise enough to act on: where MAGE's checks find a problem in a piece's `Fill`, which only that piece's agent writes. MAGE runs that piece's agent again and then brings you back; leave `again` empty when no piece's `Fill` must change.
