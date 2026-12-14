---- MODULE Gateway ----
EXTENDS GatewayFill

\* Written by code from the model: one action per accept and send of each performed
\* action definition. The module every check of the specification runs.
\* @model Gateway Gateway::Gateway
\* @files Gateway services/payments/gateway/**

\* @model HandleCharge_answer Gateway::HandleCharge::answer
\* action answer send ok via charges
HandleCharge_answer(p) ==
    /\ ((step_HandleCharge[p] = "takeCharge"))
    /\ ch_charges_ok' = ch_charges_ok \cup {[req |-> cur_HandleCharge[p], val |-> attr_HandleCharge_ok[p]]}
    /\ step_HandleCharge' = [step_HandleCharge EXCEPT ![p] = "answer"]
    /\ UNCHANGED <<cur_HandleCharge, attr_HandleCharge_ok, ch_charges_charge, env_charges_charge>>
    /\ HandleCharge_answer_Guard(p)
    /\ HandleCharge_answer_Effect(p)

\* @model HandleCharge_takeCharge Gateway::HandleCharge::takeCharge
\* action takeCharge accept charge : Gateway::Charge via charges
HandleCharge_takeCharge(p) ==
    /\ ((step_HandleCharge[p] = "answer") \/ (step_HandleCharge[p] = "start"))
    /\ step_HandleCharge' = [step_HandleCharge EXCEPT ![p] = "takeCharge"]
    /\ UNCHANGED <<attr_HandleCharge_ok, ch_charges_ok, env_charges_charge>>
    /\ \E m \in ch_charges_charge :
        /\ m.req \notin {cur_HandleCharge[q] : q \in HandleChargeInst}
        /\ ch_charges_charge' = ch_charges_charge \ {m}
        /\ cur_HandleCharge' = [cur_HandleCharge EXCEPT ![p] = m.req]
        /\ HandleCharge_takeCharge_Guard(p, m)
        /\ HandleCharge_takeCharge_Effect(p, m)

\* The most messages of one request the environment sends into each element coming
\* in: one for each accept of it along one run of an action, MaxRepeats for one in a
\* loop of the run.
Budget_charges_charge == 1

Env_charges_charge == \E r \in Req :
    /\ HandleChargeInst /= {}
    /\ env_charges_charge[r] < Budget_charges_charge
    /\ [req |-> r] \notin ch_charges_charge
    /\ ch_charges_charge' = ch_charges_charge \cup {[req |-> r]}
    /\ env_charges_charge' = [env_charges_charge EXCEPT ![r] = @ + 1]
    /\ UNCHANGED <<step_HandleCharge, cur_HandleCharge, attr_HandleCharge_ok, ch_charges_ok>> /\ UNCHANGED agentVars
EnvTake_charges_ok == \E m \in ch_charges_ok : ch_charges_ok' = ch_charges_ok \ {m}
    /\ UNCHANGED <<step_HandleCharge, cur_HandleCharge, attr_HandleCharge_ok, ch_charges_charge, env_charges_charge>> /\ UNCHANGED agentVars

GenInit ==
    /\ step_HandleCharge = [p \in HandleChargeInst |-> "start"]
    /\ cur_HandleCharge = [p \in HandleChargeInst |-> NoReq]
    /\ attr_HandleCharge_ok = [p \in HandleChargeInst |-> FALSE]
    /\ ch_charges_charge = {}
    /\ ch_charges_ok = {}
    /\ env_charges_charge = [r \in Req |-> 0]
Init == GenInit /\ AgentInit

ModelNext ==
    \/ \E p \in HandleChargeInst : HandleCharge_answer(p) \/ HandleCharge_takeCharge(p)
PartNext == ModelNext \/ AgentNext
EnvNext ==
    \/ Env_charges_charge
    \/ EnvTake_charges_ok
vars == <<genVars, agentVars>>
Spec == Init /\ [][PartNext \/ EnvNext]_vars

\* The hold: the agent's own actions change none of structVars.
AgentKeepsGenerated == [][AgentNext => UNCHANGED structVars]_vars
====
