# Structural Syntax, Libraries, Ports, and Connections in MAGE

MAGE validates every `.sysml` file with OpenSysML and MAGE's own exact checks. Every declaration
belongs inside a `package` (nothing top-level outside packages), and structural elements are always
written as `part def` and `part`.

## MAGE Structural Pattern (`item def`, `port def`, `~`, `bind`, `connection`, `dependency`)

```sysml
package Billing {
    port def InvoicePort {
        doc /* Takes an order amount and returns the invoice reference. */
        in attribute amount : ScalarValues::Real;
        out attribute invoice : ScalarValues::String;
    }

    part def Billing {
        doc /* Issues invoices for paid orders. */
        @Mage::Realization { path = "services/billing/**/*.py"; }
        port invoices : InvoicePort;
    }
}

package Gateway {
    enum def ChargeStatus {
        authorized;
        declined;
    }

    item def Charge {
        attribute amount : ScalarValues::Real;
    }

    port def ChargePort {
        doc /* Charges a card and reports the charge status. */
        in item charge : Charge;
        out attribute ok : ScalarValues::Boolean;
        out attribute status : ChargeStatus;
    }

    part def Gateway {
        doc /* Calls the external card provider. */
        @Mage::Realization { path = "services/gateway/**/*.py"; }
        port charges : ChargePort;
    }
}

package Payments {
    private import ScalarValues::*;

    port def PaymentRequestPort {
        doc /* Takes a payment amount and answers whether it was paid. */
        in attribute amount : Real;
        out attribute paid : Boolean;
    }

    part def Checkout {
        doc /* Charges an order through the gateway and requests an invoice from billing. */
        @Mage::Realization { path = "services/payments/checkout.py"; }
        port paymentRequests : PaymentRequestPort;
        port gateway : ~Gateway::ChargePort;
        port invoices : ~Billing::InvoicePort;
    }

    part def CurrencyHelper {
        doc /* Shared currency conversion helper with no runtime port traffic. */
    }

    part def Payments {
        doc /* Coordinates card charging through Gateway and invoice issuance through Billing. */
        @Mage::Realization { path = "services/payments/**/*.py"; }
        port paymentRequests : PaymentRequestPort;
        port invoices : ~Billing::InvoicePort;
        part checkout : Checkout;
        part gateway : Gateway::Gateway;
        bind checkout.paymentRequests = paymentRequests;
        bind checkout.invoices = invoices;
        connection charging connect checkout.gateway to gateway.charges;
    }

    dependency currencyLib from Checkout to CurrencyHelper;
}
```

## Imports, Allowed Libraries, and Qualified Names

- **`private import` only (`import-not-private`):** Every `import` must declare `private import`;
  `public import` and `protected import` fail `import-not-private`, and bare `import` without
  visibility is an OpenSysML syntax error.
- **Allowed standard libraries only (`mage-modeling/references/stages/behavior-libraries.md`,
  `library-not-allowed`, `package-named-as-library`):** Bring in only `ScalarValues`, `ISQ`, `SI`,
  `Collections`, and `Base` (plus `Mage` and the model's own packages) in every pass; `Actions` is
  allowed **only** starting in the `behavior` pass (importing `Actions` earlier fails
  `library-not-allowed`). Never declare a model package named after any allowed, view, or spec
  library name (such as `Actions`, `Views`, `SysML`, or `VerificationCases`).
- **No wildcard imports of model packages (`import-wildcard`):** Use `::*` only for allowed
  standard libraries (`private import ScalarValues::*;`). Reference elements of another model
  package with qualified names (`Gateway::ChargePort`, `Billing::InvoicePort`), because MAGE names
  each part's package and its `part def` identically (`package Billing { part def Billing { ... } }`).

## Ports, Conjugation, Connections, Binds, and Realizations

- **Port ownership and direction:** Declare a `port def` on the providing part (the callee) with
  `in` for what arrives at that part and `out` for what leaves it (or `inout` when bidirectional).
  Give each distinct incoming or outgoing item type its own `item def` rather than reusing one item
  type twice in the same direction.
- **Conjugate the consumer end (`~PortDef`):** Where a requesting part takes a port defined on
  another part, conjugate its port type with `~`, as `port invoices : ~Billing::InvoicePort;`.
- **Name every connection:** Write `connection <name> connect a.p to b.q;` (or
  `interface <name> : <InterfaceDef> connect a.p to b.q;`) so MAGE can attach stable element ids.
- **Expose sub-part ports outward:** Use `bind child.p = p;` to wire a piece's port out through its
  enclosing `part def`, and `dependency <name> from A to B;` for compile-time or library usage where
  no messages flow at runtime.
- **Realizations and MAGE structural statements (`realization-outside`):** Give every `part def`
  and `port def` a `doc /* ... */`. Attach `@Mage::Realization { path = "..."; }` (repo-relative
  paths or glob patterns with no line numbers) to definitions that realize repository code files —
  never attach `@Mage::Realization` to `<System>Context` outside services or actors
  (`realization-outside`), and `port def`s do not require `@Mage::Realization`. Where MAGE connects
  structure to the code graph, use `@Mage::Crossing`, `@Mage::Separate`, `@Mage::NotConnected`,
  `@Mage::NotInGraph`, or `@Mage::Unassigned` as the stage instructions specify.

## Authoring Hygiene and Naming Rules

- **Put hyphens and leading digits in short names:** Never place a hyphen or leading digit inside a
  declared identifier; place it in angle short names instead (`<'SYS-INT-0142'> TrackLatency`).
- **Use `doc /* ... */`, not `//`, for preserved documentation:** Document every `part def`,
  `port def`, and formal element in `doc /* ... */` blocks.
- **Fix findings at their source:** Repair a diagnostic at the element that caused it rather than
  relocating an element somewhere a check does not look.
- **Do not collide with generated specification module suffixes (`part-name-collides`):** In MAGE, a
  part package and its primary `part def` share a name (`Payments::Payments`), which is valid;
  however, never give a part a name formed as `<OtherPart><SpecSuffix>` (`State`, `System`, `Fill`,
  `Own`, `OwnState`, `OwnFill`) colliding with MAGE's generated TLA+ module names.
- **Core OpenSysML rules:** Keep `default =` on any overridable attribute (`:>>`), use `(a, b)` for
  sequences and `[4]` / `[m/s]` for multiplicities/units, and initialize any feature read by checks
  (uninitialized values are `<unset>` / `<undetermined>`, never `0` — see `SKILL.md`).

Sourced/adapted from: <https://github.com/Open-MBEE/OpenSysML>, <https://github.com/ddunnock/sysmlkit>
