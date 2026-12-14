# Behavioral Models in SysML v2 (`action def`, `calc def`, `state def`)

In MAGE's `behavior` pass, `action def` captures how each part interacts across its ports so later
passes can derive a TLA+ specification. Read this alongside `SKILL.md` (which shows general
OpenSysML token flows and calculations) and `mage-modeling/references/stages/behavior-task.md`.

## MAGE Reactive `action def` Form (`perform`, `accept`, `send`, `decide`, Loop-Back)

```sysml
package Billing {
    item def Invoice {
        attribute number : ScalarValues::String;
    }

    port def InvoicePort {
        doc /* Takes an order amount and returns an invoice. */
        in attribute amount : ScalarValues::Real;
        out item invoice : Invoice;
    }

    part def Billing {
        doc /* Issues invoices. */
        port invoices : InvoicePort;
    }
}

package Gateway {
    item def Charge {
        attribute amount : ScalarValues::Real;
    }

    port def ChargePort {
        doc /* Charges a card and answers whether it succeeded. */
        in item charge : Charge;
        out attribute ok : ScalarValues::Boolean;
    }

    part def Gateway {
        doc /* Talks to the card provider. */
        port charges : ChargePort;
    }
}

package Payments {
    item def OrderToPay {
        attribute amount : ScalarValues::Real;
    }

    port def PaymentRequestPort {
        doc /* Takes an order to pay, and answers whether it was paid. */
        in item order : OrderToPay;
        out attribute paid : ScalarValues::Boolean;
    }

    part def Checkout {
        doc /* Charges an order's card, and asks billing for the invoice of a paid order. */
        port paymentRequests : PaymentRequestPort;
        port gateway : ~Gateway::ChargePort;
        port invoices : ~Billing::InvoicePort;
        perform action payOrder : PayOrder {
            in port paymentRequests = Checkout::paymentRequests;
            in port gateway = Checkout::gateway;
            in port invoices = Checkout::invoices;
        }
    }

    action def PayOrder {
        doc /* Way in: an order to pay arriving at paymentRequests. Converts its amount to the
               settling currency, charges the card through the gateway and, only when the
               charge succeeded, asks billing for the invoice; answers whether it was paid. */
        @Mage::Realization { path = "services/payments/api.py"; }
        @Mage::WayIn { path = "services/payments/api.py"; symbol = "charge_order"; }
        @Mage::Exit { line = 24; symbol = "charge_order"; step = "answer"; }
        @Mage::Exit { line = 25; symbol = "charge_order"; step = "askInvoice"; }
        in port paymentRequests : PaymentRequestPort;
        in port gateway : ~Gateway::ChargePort;
        in port invoices : ~Billing::InvoicePort;
        action takeOrder accept order : OrderToPay via paymentRequests;
        action convertAmount;
        action askCharge send new Gateway::Charge(amount = takeOrder.order.amount) via gateway;
        action takeOutcome accept ok : ScalarValues::Boolean via gateway;
        decide charged;
        action askInvoice send takeOrder.order.amount via invoices;
        action takeInvoice accept invoice : Billing::Invoice via invoices;
        action answer send takeOutcome.ok via paymentRequests;
        first start then takeOrder;
        first takeOrder then convertAmount;
        first convertAmount then askCharge;
        first askCharge then takeOutcome;
        first takeOutcome then charged;
        first charged if takeOutcome.ok then askInvoice;
        first charged if not takeOutcome.ok then answer;
        first askInvoice then takeInvoice;
        first takeInvoice then answer;
        first answer then takeOrder;
    }
}
```

## MAGE `behavior` Pass Rules vs. General OpenSysML Actions

- **Reactive loop-back instead of `done` (`action-no-return`):** While standalone OpenSysML
  actions finish with `then done;` (such as `Demo::Double` in `SKILL.md`), a MAGE `behavior`
  `action def` that accepts on a port starts with `first start then <firstAccept>;` and loops its
  final step back (`first answer then takeOrder;`), never exiting to `done`.
- **Every `accept` / `send` goes through a declared `in port` (`step-not-through-port`,
  `accept-not-an-item`, `send-not-an-item`):** Always name an `in port` parameter on the
  `action def` (`via gateway`) and use items or attributes declared on that `port def`.
- **Do not hardcode a Boolean or enum field inside `new` (`send-constant-field`):** Never pin a
  Boolean or enum field of a `send new ...` payload to one constant literal unless another `decide`
  branch sends a different value — even when code has only one outcome, pass an accepted value or
  omit that field from `new`.
- **Bind every `perform` port explicitly:** Inside `part def`, write
  `perform action <name> : <ActionDef> { in port <p> = <OwnerPart>::<p>; ... }`.
- **Summarize internal work instead of modeling internal calculations:** In MAGE's `behavior` pass,
  keep steps for port interactions (`accept`, `send`), `decide` branches that alter port
  interactions, named state changes, or retry wait-and-repeat loops. Summarize pure internal work
  (validation math, formatting, conversions) in `doc` or as a bodyless step (`action convertAmount;`),
  without adding `calc def`, internal `attribute`s, or `assign` steps for local computation.
- **Account for ways in and exits:** Annotate multi-path ways in with `@Mage::WayIn` (or
  `@Mage::NotAWayIn` on the `part def`) and account for every handler exit with `@Mage::Exit` (or
  `@Mage::ExitNotModelled`).
- **General OpenSysML `calc def` vs. `action def`:** Outside MAGE's port-only `behavior` pass,
  `return` declares a `calc def` result while `out` + `assign y := ...;` declares an `action def`
  output (see `Demo::Margin` and `Demo::Double` in `SKILL.md`).

## `state def` — Strictly Where Code Names Explicit States

Write a `state def` in MAGE's `behavior` pass **only** when the implementation explicitly declares
a named state enum or state machine. Never synthesize `state def` elements from implicit booleans or
database columns during `behavior` (discover implicit lifecycles later during `specification` via
`mage-code-analysis/references/state-machines.md`).

```sysml
package Devices {
    private import ScalarValues::*;
    private import SI::*;

    enum def DoorState {
        closed;
        open;
    }

    state def Lamp {
        entry; then off;
        state off;
        accept after 10 [s] then on;    // leaves the state declared just before it
        state on;
    }
}
```

- **OpenSysML state-machine rules:** Never declare a state named `start` or `done`; every
  `state def` inherits them. Begin with `entry; then <first-state>;`, and avoid non-standard
  `choice`, `junction`, or `history` pseudostates.
- **State-machine review checks:** Before finishing a `state def`:
  1. **Reachability:** Verify every declared state is reachable from `entry` along valid
     transitions (no unreachable dead states).
  2. **No transition conflicts:** Verify that for any state and arriving event/trigger, at most one
     outgoing transition guard can hold unless priority resolves them.
  3. **False or unresolvable guards:** Confirm that when a transition's guard evaluates false — or
     references a condition missing from the evaluation context — the machine remains in its current
     state rather than partially transitioning (unlike an intentionally unguarded SysML transition
     such as `Lamp`'s `accept after`).

Sourced/adapted from: <https://github.com/Open-MBEE/OpenSysML>, <https://github.com/ashfordeou/aero-agent-skills>
