---- MODULE GatewayFill ----
EXTENDS GatewayState

\* The toy's Gateway, as the spike's agent filled it (spike v2, agent/Gateway.block2 and .block4).
\* @model GatewayFill Gateway::Gateway

\* One call of HandleCharge: RetryPolicy.run around _post, with the provider (outside the
\* system, no code) as a ledger of what it took. Faults are bounded by counters.
CONSTANTS MaxAttempts, Retryable, NonRetryable, ErrorLimit, LostLimit
\* @model MaxAttempts Gateway::HandleCharge
\* @code MaxAttempts services/payments/gateway/retry.py RetryPolicy "max_attempts: int = 3"
\* @model Retryable Gateway::HandleCharge
\* @code Retryable services/payments/gateway/errors.py is_retryable "return error.code in RETRYABLE"
\* @model NonRetryable Gateway::HandleCharge
\* @code NonRetryable services/payments/gateway/errors.py errors.py "\"card_expired\": \"the card has expired\""
\* @model ErrorLimit BookshopContext::CardProvider
\* @bound ErrorLimit "How many error answers the provider may give in one check: a bound of the model check, not of the code."
\* @model LostLimit BookshopContext::CardProvider
\* @bound LostLimit "How many replies may be lost in one check: a bound of the model check, not of the code."
\* The client is only built here; building it does nothing a spec could hold.
\* @not-specified charge_order CardProviderClient "Building the client only makes its RetryPolicy; the call that matters, charge, is specified."
\* @not-specified refund CardProviderClient "Building the client only makes its RetryPolicy; the call that matters, refund, is specified."
VARIABLES attempt, phase, ledger, errors, lost
\* @model attempt Gateway::HandleCharge
\* @code attempt services/payments/gateway/retry.py run "for attempt in range(1, self.max_attempts + 1):"
\* @model phase Gateway::HandleCharge
\* @code phase services/payments/gateway/client.py charge "body = self.retry.run(lambda: self._post(\"/charges\""
\* @model ledger BookshopContext::CardProvider
\* @code ledger services/payments/gateway/client.py _post "# In the real system this is an HTTPS call to PROVIDER_URL + path."
\* @model errors BookshopContext::CardProvider
\* @code errors services/payments/gateway/client.py _post "raise ProviderError(\"invalid_amount\", \"amount must be positive\")"
\* @model lost BookshopContext::CardProvider
\* @code lost services/payments/gateway/client.py _post "# In the real system this is an HTTPS call to PROVIDER_URL + path."
agentVars == <<attempt, phase, ledger, errors, lost>>
AgentInit ==
    /\ attempt = [p \in HandleChargeInst |-> 0]
    /\ phase = [p \in HandleChargeInst |-> "idle"]
    /\ ledger = [r \in Req |-> 0]
    /\ errors = 0 /\ lost = 0

\* @code HandleCharge_takeCharge services/payments/gateway/client.py charge "def charge(self, card_token: str, amount: float, currency: str) -> ChargeResult:"
\* @code HandleCharge_takeCharge services/payments/gateway/client.py refund "def refund(self, charge_id: str, amount: float, currency: str) -> ChargeResult:"
HandleCharge_takeCharge_Guard(p, m) == TRUE
HandleCharge_takeCharge_Effect(p, m) ==
    /\ phase' = [phase EXCEPT ![p] = "calling"]
    /\ attempt' = [attempt EXCEPT ![p] = 1]
    /\ UNCHANGED <<ledger, errors, lost>>

\* @code HandleCharge_answer services/payments/gateway/client.py charge "return ChargeResult(ok=True, charge_id=body[\"id\"])"
\* @code HandleCharge_answer services/payments/gateway/client.py charge "return ChargeResult(ok=False, reason=decline_reason(error.code))"
\* @code HandleCharge_answer services/payments/gateway/client.py charge "except ProviderError as error:"
\* @code HandleCharge_answer services/payments/gateway/client.py refund "except ProviderError as error:"
\* @code HandleCharge_answer services/payments/gateway/client.py refund "return ChargeResult(ok=False, reason=decline_reason(error.code))"
\* @code HandleCharge_answer services/payments/gateway/client.py refund "return ChargeResult(ok=True, charge_id=body[\"id\"])"
HandleCharge_answer_Guard(p) == phase[p] = "replied"
HandleCharge_answer_Effect(p) ==
    /\ phase' = [phase EXCEPT ![p] = "idle"]
    /\ UNCHANGED <<attempt, ledger, errors, lost>>

\* @code ch_charges_charge services/payments/gateway/client.py charge "def charge(self, card_token: str, amount: float, currency: str) -> ChargeResult:"
\* @code ch_charges_ok services/payments/gateway/client.py charge "return ChargeResult(ok=True, charge_id=body[\"id\"])"

Calling(p) == step_HandleCharge[p] = "takeCharge" /\ phase[p] = "calling"
Reply(p, okv) ==
    /\ attr_HandleCharge_ok' = [attr_HandleCharge_ok EXCEPT ![p] = okv]
    /\ phase' = [phase EXCEPT ![p] = "replied"]

\* @model Post_Ok Gateway::HandleCharge
\* @code Post_Ok services/payments/gateway/retry.py run "return call()"
\* @code Post_Ok services/payments/gateway/client.py _post "return {\"status\": \"ok\""
Post_Ok(p) ==
    /\ Calling(p)
    /\ ledger' = [ledger EXCEPT ![cur_HandleCharge[p]] = @ + 1]
    /\ Reply(p, TRUE)
    /\ UNCHANGED <<attempt, errors, lost>> /\ UNCHANGED structVars

\* The provider answers an error and took nothing.
\* @model Post_Error Gateway::HandleCharge
\* @code Post_Error services/payments/gateway/retry.py run "if attempt == self.max_attempts or not is_retryable(error):"
\* @code Post_Error services/payments/gateway/errors.py is_retryable "return error.code in RETRYABLE"
Post_Error(p, code) ==
    /\ Calling(p) /\ errors < ErrorLimit
    /\ errors' = errors + 1
    /\ IF attempt[p] = MaxAttempts \/ code \notin Retryable
          THEN Reply(p, FALSE) /\ UNCHANGED attempt
          ELSE /\ attempt' = [attempt EXCEPT ![p] = @ + 1]
               /\ UNCHANGED <<phase, attr_HandleCharge_ok>>
    /\ UNCHANGED <<ledger, lost>> /\ UNCHANGED structVars

\* The provider took it and the reply was lost: the client sees a retryable "timeout".
\* @model Post_ReplyLost BookshopContext::CardProvider
\* @code Post_ReplyLost services/payments/gateway/client.py _post "# In the real system this is an HTTPS call to PROVIDER_URL + path."
\* @code Post_ReplyLost services/payments/gateway/retry.py run "if attempt == self.max_attempts or not is_retryable(error):"
Post_ReplyLost(p) ==
    /\ Calling(p) /\ lost < LostLimit
    /\ lost' = lost + 1
    /\ ledger' = [ledger EXCEPT ![cur_HandleCharge[p]] = @ + 1]
    /\ IF attempt[p] = MaxAttempts
          THEN Reply(p, FALSE) /\ UNCHANGED attempt
          ELSE /\ attempt' = [attempt EXCEPT ![p] = @ + 1]
               /\ UNCHANGED <<phase, attr_HandleCharge_ok>>
    /\ UNCHANGED errors /\ UNCHANGED structVars

AgentNext == \E p \in HandleChargeInst :
    \/ Post_Ok(p)
    \/ \E c \in Retryable \cup NonRetryable : Post_Error(p, c)
    \/ Post_ReplyLost(p)

Bound_MaxAttempts == 3
Bound_Retryable == {"timeout"}
Bound_NonRetryable == {"card_expired"}
Bound_ErrorLimit == 3
Bound_LostLimit == 0
\* @assumption lostReply "one reply of the provider may be lost"
Scenario_lostReply_LostLimit == 1
\* @assumption twoCharges "nothing in client.py keeps two calls of charge apart, and the provider takes each request on its own; one error answer at most, to keep the check small"
Scenario_twoCharges_Req == {"r1", "r2"}
Scenario_twoCharges_HandleChargeInst == {"handleCharge1", "handleCharge2"}
Scenario_twoCharges_ErrorLimit == 1

\* What the provider takes is one ledger for every call at once: a request taken twice is what
\* two calls at once could do, and AtMostOneTakePerRequest asks it of each request.
\* @shared ledger AtMostOneTakePerRequest
\* @no-invariant errors "A budget of the provider's error answers in one check, a bound of the model check and no state of the code: nothing about it must hold across calls."
\* @no-invariant lost "A budget of the replies lost in one check, a bound of the model check and no state of the code: nothing about it must hold across calls."

\* @model AtMostOneTakePerRequest BookshopContext::CardProvider
\* @unstated AtMostOneTakePerRequest "No file says the provider takes a request once; the retry of a charge that may have been taken suggests it."
\* @says AtMostOneTakePerRequest "The card provider takes each charge at most once."
AtMostOneTakePerRequest == \A r \in Req : ledger[r] <= 1

\* @model OkMeansTaken Gateway::HandleCharge::answer
\* @requirement OkMeansTaken BookshopRequirements::cardIsChargedThroughProvider
OkMeansTaken ==
    \A p \in HandleChargeInst :
        (phase[p] = "replied" /\ attr_HandleCharge_ok[p]) => ledger[cur_HandleCharge[p]] >= 1

\* @model LedgerNeverShrinks BookshopContext::CardProvider
\* @unstated LedgerNeverShrinks "No file says the provider forgets nothing it took; a take is a charge of the card."
\* @says LedgerNeverShrinks "The card provider never forgets a charge it took."
LedgerNeverShrinks == [][\A r \in Req : ledger'[r] >= ledger[r]]_ledger

\* Gateway charges a card and answers; it never sees whether the order is invoiced.
\* @no-property BookshopRequirements::paidOrderIsInvoiced "Gateway only charges the card and answers ok; whether a paid order is invoiced is Checkout's and Billing's, stated in their modules and the bookshop's."
====
