---- MODULE GatewayState ----
EXTENDS Naturals, FiniteSets

\* Written by code from the model: the constants and the generated variables.
\* @model GatewayState Gateway::Gateway
\* @files GatewayState services/payments/gateway/**
CONSTANTS Req, HandleChargeInst
NoReq == "none"

\* The base cfg's bounds of the constants code generates, code's (mtk-dq6.49): one
\* request and one instance of each action, the fewest that run every action. More is an
\* assumption: a scenario of the Fill sets more (`Scenario_<s>_Req`).
Bound_Req == {"r1"}
Bound_HandleChargeInst == {"handleCharge1"}

\* @model step_HandleCharge Gateway::HandleCharge
\* @model cur_HandleCharge Gateway::HandleCharge
\* @files step_HandleCharge services/payments/gateway/client.py
\* @files cur_HandleCharge services/payments/gateway/client.py
\* @files step_HandleCharge services/payments/gateway/retry.py
\* @files cur_HandleCharge services/payments/gateway/retry.py
\* @files step_HandleCharge services/payments/gateway/errors.py
\* @files cur_HandleCharge services/payments/gateway/errors.py
\* @model attr_HandleCharge_ok Gateway::HandleCharge::ok
\* @model ch_charges_charge Gateway::Gateway::charges
\* @model ch_charges_charge Gateway::ChargePort::charge
\* @model ch_charges_ok Gateway::Gateway::charges
\* @model ch_charges_ok Gateway::ChargePort::ok
\* @model env_charges_charge Gateway::Gateway::charges
\* @model env_charges_charge Gateway::ChargePort::charge
VARIABLES step_HandleCharge, cur_HandleCharge, attr_HandleCharge_ok, ch_charges_charge, ch_charges_ok, env_charges_charge
genVars == <<step_HandleCharge, cur_HandleCharge, attr_HandleCharge_ok, ch_charges_charge, ch_charges_ok, env_charges_charge>>
\* What the agent's own actions may not change: every generated variable but the action
\* definitions' own attributes (attr_), whose values the model leaves to the inside.
structVars == <<step_HandleCharge, cur_HandleCharge, ch_charges_charge, ch_charges_ok, env_charges_charge>>
====
