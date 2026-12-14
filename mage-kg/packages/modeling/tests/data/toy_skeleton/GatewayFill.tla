---- MODULE GatewayFill ----
EXTENDS GatewayState

\* The agent's module, the one file of the specification it writes: its own constants,
\* variables and actions, the guard and effect of each generated action, the bounds and
\* the properties. Code writes this stub once, when the file is absent.
\* @model GatewayFill Gateway::Gateway

\* The agent's constants and variables (none yet), with their @model and @code ties.
agentVars == <<>>
AgentInit == TRUE

\* @code HandleCharge_answer TODO
HandleCharge_answer_Guard(p) == TRUE
HandleCharge_answer_Effect(p) == UNCHANGED agentVars

\* @code HandleCharge_takeCharge TODO
HandleCharge_takeCharge_Guard(p, m) == TRUE
HandleCharge_takeCharge_Effect(p, m) == UNCHANGED agentVars

\* @code ch_charges_charge TODO
\* @code ch_charges_ok TODO

\* The agent's own actions (steps inside an action the model does not show).
AgentNext == FALSE

\* The properties, each with @model and @requirement or @unstated ties.
====
