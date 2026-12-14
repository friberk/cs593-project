## What you write, in your own file

- **One action definition per way in, and only for a way in.** A way in is something that arrives at one of your part's ports, or at a port of one of your pieces modelled in place, and starts work: a request to a service, a web request to a controller, a call of a repository. Find the ways in from your ports and from the code behind them. The action definition is performed by your part, or by the piece modelled in place that the way in arrives at. A function the code calls with no port in between (building a payload, hashing, formatting, sleeping between attempts, classifying an error), gets no action definition of its own: a file with more action definitions than ways in does not pass, and the review names which to fold into a step of the action that calls them.
- **What passes between parts is `accept` and `send` through ports, and nothing else.** A call that returns is, for the called part, an accept and then a send on the same port; for the caller, a send and then an accept. Write no flow or message line between two parts: the structure's connections join them already.
- **The form.** In the Bookshop, the piece `Checkout`, which Payments models in place, takes payment for an order: it charges the card through the gateway and asks Billing for the invoice. Its port `paymentRequests` is one the agent of Payments added, on `Checkout` and on `part def Payments`, which binds the two:

```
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
    part def Payments {
        doc /* Takes payment for orders through the card provider, and refunds charges. */
        port paymentRequests : PaymentRequestPort;
        port invoices : ~Billing::InvoicePort;
        part checkout : Checkout;
        part gateway : Gateway::Gateway;
        bind checkout.paymentRequests = paymentRequests;
        bind checkout.invoices = invoices;
        connection charging connect checkout.gateway to gateway.charges;
    }
}
```

  The action definition takes the ports it works through as `in port` parameters, and the part or the piece performs it with each port bound on the `perform` line (MAGE writes that `perform` after your work when exactly one definition in your file has a port for each of the action's port parameters; write it yourself otherwise). Its steps are named actions joined by `first ... then ...;`, and a decision is a `decide` with one guarded succession for each way (`first charged if takeOutcome.ok then askInvoice;`). An action handles one arrival, from its accept to its answer, and then waits for the next: the last succession goes from the answer back to the accept. The way back from the answer to the accept is the form, not a step, and needs no code behind it. `convertAmount` is how work inside your part is written: the code converts the amount to the settling currency before the charge, and the model names that in one step with no body; the charge still sends the order's amount.
- **Conditions.** A send the code makes only on one way of a decision is on that way in the model, after the decision: the invoice is asked for only after a charge that succeeded, so `askInvoice` follows `charged` only on the way where `takeOutcome.ok` holds. A send the code always makes follows no decision. Never fix a Boolean or enumeration field of a `new` send to one literal (`send-constant-field`): where the code has several outcomes, pass the accepted value, add a `decide` with a send for each outcome, or leave the field out of the `new` where the action cannot know it.
- **Every way in and every exit is owed.** The evidence lists the ways into your part's code (a function another part calls, or that nothing in the graph calls), marks those with more than one path as owed, and lists the lines where each leaves. A way in with more than one path is an action of your behavior tied to it in its definition, `@Mage::WayIn { path = "<path>"; symbol = "<function>"; }`. An action may be several ways in, one `WayIn` each (a charge and a refund answered by one action). Your part says why its behavior does not model a way in, `@Mage::NotAWayIn { path = "<path>"; symbol = "<function>"; reason = "<why>"; }` in the part definition, only for a function that is truly no way in (`way-in-unmodelled`). Each owed exit of the way in (a `return`, a throw, or the end it falls through; a `catch` is no exit of its own, its return or throw is) is answered by the step a guarded succession out of a decision leads to, one step for each exit, `@Mage::Exit { line = <line>; symbol = "<function>"; step = "<step>"; }` in the action definition, or is stated with why the behavior does not model it, `@Mage::ExitNotModelled { line = <line>; symbol = "<function>"; reason = "<why>"; }` (`exit-unanswered`); `symbol` names the way in whose exit it is. `charge_order` raises on a decline (line 24) and returns the invoice (line 25), so `answer` answers one and `askInvoice` the other. Two exits with the same text are two exits: give each its own branch. Copy no code: the path, the function and the line are the evidence's.
- **A step exists only when it accepts or sends through a port, decides which way things go, changes a state the code names, or waits and repeats.** A decision is a step only where its ways differ in what is sent or accepted (a declined charge sends no invoice request). Everything else the code does between an accept and a send is your part's own work (a computation, a call inside the part, a helper, a format, a conversion, the way a value is derived, a decision that changes nothing at a port). Sum it up, never model it: in the action's `doc` and, where it helps, in one step with no body (`convertAmount`); never a step for each line or call of the code, and never an action definition, a calculation or an attribute for it. A send carries what the action accepted: for a value the code computes on the way (an id, a formatted number, a converted amount), send what it is made from, or leave that field out of the `new`, and say in the `doc` how the code makes it.
- **An accept takes one item the port definition has, whole** (`accept order : OrderToPay`), never a field of an item, and never an item field by field. An item is one call's arrival: a call with three arguments is one item definition that carries them as attributes, accepted in one step, never one accept for each argument (`item def InvoiceRequest { attribute orderId : String; attribute total : Real; attribute currency : String; }` beside the port definition, and `action takeRequest accept request : InvoiceRequest via invoices;`). Accept the items the port definition has, and leave the port definition as it is: another part is written against it at the same time. **A retry is one step that waits and repeats, with a succession back** to the attempt it repeats (`first waitAndRetry then attempt;`, on the way of the decision to try again); the delay, the count of attempts and the sleep are summed up in it.
- **Each action definition has a `doc`** that says which way in it is and sums up what the part does with it, and one `@Mage::Realization { path = "..."; }` for each code file it sums up: a whole file's path, never a place inside it.
- **Your pieces modelled in place are yours**: write their actions too. **Where the request arrives, the action is performed**: perform the action on the part whose code receives the request, whether or not it has pieces (a controller that holds a roster still receives its web requests), binding the action's ports to that part's ports; perform it on a piece only when the cited code forwards the entry to that piece. MAGE's specification does not follow a part's own action yet when the part has pieces: it says so as a finding, and specifies the pieces as before.
- **A piece that only holds data (an entity, a record, a value) gets no action for its getters and setters**: reading or setting a field of a data object does no work, and is no way in.
- **A part outside the system** (a database server, a browser) gets no behavior: it is a black box behind a port.
- **Only what the code does.** Every step is something the cited code does; where you are not sure, read the code. Tests are not a way in: they are not part of what the part does as the system runs.

## A port your behavior needs

Behavior is written against ports. Where a port definition in your own file has no items yet, give it the items that arrive and leave (`in item`, `out item`), one item for each arrival and each answer, with an `item def` for each.

Where the code has a way in for which your part has no port at all (a function your part exports that nothing in the repository calls; a web request that a framework hands to a controller), add the port definition, its items and the port usage in your own file.

Your pieces' agents worked before you, and a piece with an agent of its own may have added a port its behavior needs. Your pieces' ports are listed in your message under "How the code graph relates your pieces:", each with the definition that types it; read a piece's file for what that list does not show. For each port of a piece that nothing in your part connects or binds, do one of three things in your own file: connect it to another piece's port, bind it to a port on your own part def (add that port; MAGE writes the `bind` once both ports exist and no other port of that definition and direction is left unbound), or say in your summary why it stays open. Give a connection a name, because an unnamed one gets no id from MAGE: `connection <name> connect <a> to <b>;`. The exact checks hold the ties of your pieces as they held them in the structure (`evidence` lists them under "How the code graph relates your pieces:", with how each pair is tied): a connection between two pieces that the code graph does not relate is kept only with the reason inside it, where the code does join the two out of the graph's sight: `connection <name> connect <a> to <b> { @Mage::NotInGraph { reason = "<why>"; } }`. A `bind` (`bind checkout.paymentRequests = paymentRequests;`) needs no reason.

At the system, no such port of a main part stays open: where no other main part's port is joined to it in the code, bind it to a port on the system's part def that offers it (`port paymentRequests : Payments::PaymentRequestPort;` on `part def Bookshop`, with `bind payments.paymentRequests = paymentRequests;`). Name a part outside that uses the port only where the code or its documents name one (a browser for a web controller): then that part goes into the context package, connected to the system's port by a named connection, as the other outside parts are. Where the code shows only that the port can be called (a function the system exports, with no caller in the repository), the system offers the port and your summary says that its caller is not known: never invent a caller.

## What another part must change

Never edit another part's file: each file has one owner. Where a port definition of any other part (a piece of yours with an agent of its own included) lacks an item your action needs, write the action against what is there, and put the request in `requests`: the port definition, the direction as seen from it, the item's name and type, and the action of yours that needs it (`Billing::InvoicePort`, `in`, `settled`, `Billing::SettledAmount`, for `Payments::ChargeOrder`). MAGE carries each request to the part that owns the port definition and, after that part's agent has answered, runs your part again with the answer. You do not name the owner, copy the request or keep it in your notes.

When MAGE gives you a request for your own file, make the change, or decline it in `declined`, with a reason true of the code. When MAGE gives you the answer to a request of yours, use it in your action, or decline it in `declined` with a reason. MAGE checks both: the port definition has the item, or your action uses it, or the request is declined with a reason. When MAGE tells you the owner declined your request, keep your action written against what the port definition has.

Where a piece of yours with an agent of its own must change for your part's ports to fit (a port it lacks, which is no item an action of yours needs), name the piece in `again`, with an instruction precise enough to act on: which element, what is wrong, and what it must become. MAGE runs that piece's agent again with your instruction and then runs your part again.

`again` names only your part's own pieces, the ones your message lists under "The pieces with agents of their own". When what must change lies deeper, name the own piece that holds it, and say in the instruction where it is.

## What crosses your part's boundary

Call `evidence` and go through what it lists under "What crosses your part's boundary:": each crossing is another part, or code in no part, in one direction, with its examples, and the evidence shows how the structure answered it. A crossing the structure answered with a stated reason is answered: nothing more is owed for it. A crossing it answered by a reference needs no action either. For each crossing answered by a port, your summary names the action whose `accept` or `send` on that port accounts for it. The review opens both files of each example of a crossing, at most five, before it accepts the action. At the system the section is not there: the system itself has no boundary in the code, and there is no crossing to answer.

## Your notes and your result

What the structure pass published in your own file is fixed in this piece of work: keep every element it holds as it is (an enumeration's values, a doc, a type), and add beside it; the exact checks refuse a change (`published-changed`). A fault you find in it goes in your summary, with the element and why.

Your own file is your part's file. Your notes file is the one your message names, `<part path>.md` (`Bookshop/Payments.md`; the system's is `AGENTS.md`): you write it, whole, with `notes`, and no other.

Your result's summary names the ways in and their actions, the action whose `accept` or `send` on its port accounts for each crossing answered by a port, and each port of a piece you leave open and why. `again` names the pieces to do again, each with its instruction; leave it empty when no piece must change. `requests` and `declined` are as above.