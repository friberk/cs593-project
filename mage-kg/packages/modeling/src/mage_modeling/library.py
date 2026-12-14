"""MAGE's SysML library: the metadata that links a model to the code (spec sections 5 and 9.4a),
the two statements of the connecting turn, `NotConnected` and `NotInGraph` (the graph-first
design, section 6.4), a requirement's `Source` and the two statements of step 5, `NotVerifying`
and `NotAUseCase` (the requirements and views design, section 4.5). `NotAUseCase` names the
action definition as its `way` (in), since `action` is a keyword of SysML. `Crossing` answers
one crossing of a part's boundary (the other side as the evidence names it, the direction, the
port usage that carries it as `through`, since `port` is a keyword of SysML, and the port
definition that types that port, or why nothing passes), and
`Separate` says why two pieces are separate pieces; both are written inside the part's own
`part def`, as `NotConnected` is.

MAGE puts `MAGE_FILE` into the checkout of the model and protects it with a deny-write rule. The
text is plain SysML v2: a `library package`, so it is a library the model uses and not one of the
model's own packages (MAGE adds no ids to it, and its definitions are not the model's elements).
"""

MAGE_FILE = "Mage.sysml"

MAGE_SYSML = """\
library package Mage {
    metadata def Realization {
        attribute path : ScalarValues::String;
    }

    metadata def Unassigned {
        attribute path : ScalarValues::String;
    }

    metadata def Planned {
        attribute target : ScalarValues::String;
        attribute reason : ScalarValues::String;
    }

    metadata def NotConnected {
        attribute one : ScalarValues::String;
        attribute other : ScalarValues::String;
        attribute reason : ScalarValues::String;
    }

    metadata def NotInGraph {
        attribute reason : ScalarValues::String;
    }

    metadata def Source {
        attribute path : ScalarValues::String;
        attribute quote : ScalarValues::String;
    }

    metadata def NotVerifying {
        attribute path : ScalarValues::String;
        attribute reason : ScalarValues::String;
    }

    metadata def NotAUseCase {
        attribute way : ScalarValues::String;
        attribute reason : ScalarValues::String;
    }

    metadata def Crossing {
        attribute other : ScalarValues::String;
        attribute direction : ScalarValues::String;
        attribute through : ScalarValues::String;
        attribute definition : ScalarValues::String;
        attribute reason : ScalarValues::String;
    }

    metadata def Separate {
        attribute one : ScalarValues::String;
        attribute other : ScalarValues::String;
        attribute reason : ScalarValues::String;
    }

    metadata def Specification {
        attribute path : ScalarValues::String;
        attribute module : ScalarValues::String;
        attribute config : ScalarValues::String;
    }

    metadata def Property {
        attribute module : ScalarValues::String;
        attribute operator : ScalarValues::String;
        attribute unstated : ScalarValues::String;
    }

    metadata def NotSpecified {
        attribute reason : ScalarValues::String;
    }

    metadata def Verdict {
        attribute config : ScalarValues::String;
        attribute result : ScalarValues::String;
        attribute property : ScalarValues::String;
        attribute states : ScalarValues::Integer;
        attribute trace : ScalarValues::String;
        attribute assumptions : ScalarValues::String;
        attribute deadline : ScalarValues::Real;
    }

    metadata def NoRequirements {
        attribute path : ScalarValues::String;
        attribute reason : ScalarValues::String;
    }

    metadata def WayIn {
        attribute path : ScalarValues::String;
        attribute symbol : ScalarValues::String;
    }

    metadata def NotAWayIn {
        attribute path : ScalarValues::String;
        attribute symbol : ScalarValues::String;
        attribute reason : ScalarValues::String;
    }

    metadata def Exit {
        attribute line : ScalarValues::Integer;
        attribute symbol : ScalarValues::String;
        attribute step : ScalarValues::String;
    }

    metadata def ExitNotModelled {
        attribute line : ScalarValues::Integer;
        attribute symbol : ScalarValues::String;
        attribute reason : ScalarValues::String;
    }
}
"""
