## The language

Write TLA+ as SANY, its parser, accepts it, and keep within what TLC, its model checker, can check. SANY and TLC are the judges: MAGE reads every module of your specification with SANY and checks it with TLC under each of its cfgs: in this piece of work, those checks and the rules of the tags below are the rules of your work that `check` and `submit` run. Write no SysML in this piece of work: MAGE writes what your specification says into the model after this pass.

Say "part", never "component", in names, in comments and in your summary: SysML has no construct by that name, and the word would mislead every reader of the model.
