from mage_core.testing.sysml import MAGE_LIBRARY
from mage_modeling.library import MAGE_FILE, MAGE_SYSML


def test_the_sysml_contract_checks_the_library_mage_ships():
    assert MAGE_LIBRARY == MAGE_SYSML


def test_the_library_is_the_file_mage_puts_into_the_checkout():
    assert MAGE_FILE == "Mage.sysml"
    assert MAGE_SYSML.lstrip().startswith("library package Mage {")


def test_the_library_declares_realization_and_unassigned_with_one_path():
    assert "metadata def Realization" in MAGE_SYSML
    assert "metadata def Unassigned" in MAGE_SYSML
    assert "startLine" not in MAGE_SYSML
    assert "endLine" not in MAGE_SYSML


def test_the_library_declares_nineteen_metadata_definitions_eight_with_one_path_each():
    assert MAGE_SYSML.count("metadata def ") == 19
    assert MAGE_SYSML.count("attribute path : ScalarValues::String;") == 8
    assert MAGE_SYSML.count("attribute ") == 49


def test_the_library_declares_planned_with_target_and_reason():
    assert (
        "    metadata def Planned {\n"
        "        attribute target : ScalarValues::String;\n"
        "        attribute reason : ScalarValues::String;\n"
        "    }\n"
    ) in MAGE_SYSML


def test_the_library_ends_with_the_ties_of_ways_in_and_exits():
    assert MAGE_SYSML.endswith(
        "    metadata def WayIn {\n"
        "        attribute path : ScalarValues::String;\n"
        "        attribute symbol : ScalarValues::String;\n"
        "    }\n"
        "\n"
        "    metadata def NotAWayIn {\n"
        "        attribute path : ScalarValues::String;\n"
        "        attribute symbol : ScalarValues::String;\n"
        "        attribute reason : ScalarValues::String;\n"
        "    }\n"
        "\n"
        "    metadata def Exit {\n"
        "        attribute line : ScalarValues::Integer;\n"
        "        attribute symbol : ScalarValues::String;\n"
        "        attribute step : ScalarValues::String;\n"
        "    }\n"
        "\n"
        "    metadata def ExitNotModelled {\n"
        "        attribute line : ScalarValues::Integer;\n"
        "        attribute symbol : ScalarValues::String;\n"
        "        attribute reason : ScalarValues::String;\n"
        "    }\n"
        "}\n"
    )


def test_the_library_declares_the_four_definitions_of_the_specifications_after_separate():
    assert (
        "    metadata def Separate {\n"
        "        attribute one : ScalarValues::String;\n"
        "        attribute other : ScalarValues::String;\n"
        "        attribute reason : ScalarValues::String;\n"
        "    }\n"
        "\n"
        "    metadata def Specification {\n"
        "        attribute path : ScalarValues::String;\n"
        "        attribute module : ScalarValues::String;\n"
        "        attribute config : ScalarValues::String;\n"
        "    }\n"
        "\n"
        "    metadata def Property {\n"
        "        attribute module : ScalarValues::String;\n"
        "        attribute operator : ScalarValues::String;\n"
        "        attribute unstated : ScalarValues::String;\n"
        "    }\n"
        "\n"
        "    metadata def NotSpecified {\n"
        "        attribute reason : ScalarValues::String;\n"
        "    }\n"
        "\n"
        "    metadata def Verdict {\n"
        "        attribute config : ScalarValues::String;\n"
        "        attribute result : ScalarValues::String;\n"
        "        attribute property : ScalarValues::String;\n"
        "        attribute states : ScalarValues::Integer;\n"
        "        attribute trace : ScalarValues::String;\n"
        "        attribute assumptions : ScalarValues::String;\n"
        "        attribute deadline : ScalarValues::Real;\n"
        "    }\n"
        "\n"
        "    metadata def NoRequirements {\n"
        "        attribute path : ScalarValues::String;\n"
        "        attribute reason : ScalarValues::String;\n"
        "    }\n"
        "\n"
        "    metadata def WayIn {\n"
    ) in MAGE_SYSML


def test_the_library_declares_a_crossing_and_a_separation_after_not_a_use_case():
    assert (
        "    metadata def NotAUseCase {\n"
        "        attribute way : ScalarValues::String;\n"
        "        attribute reason : ScalarValues::String;\n"
        "    }\n"
        "\n"
        "    metadata def Crossing {\n"
        "        attribute other : ScalarValues::String;\n"
        "        attribute direction : ScalarValues::String;\n"
        "        attribute through : ScalarValues::String;\n"
        "        attribute definition : ScalarValues::String;\n"
        "        attribute reason : ScalarValues::String;\n"
        "    }\n"
        "\n"
        "    metadata def Separate {\n"
        "        attribute one : ScalarValues::String;\n"
        "        attribute other : ScalarValues::String;\n"
        "        attribute reason : ScalarValues::String;\n"
        "    }\n"
    ) in MAGE_SYSML


def test_the_library_declares_a_source_and_the_two_statements_of_step_5():
    assert (
        "    metadata def Source {\n"
        "        attribute path : ScalarValues::String;\n"
        "        attribute quote : ScalarValues::String;\n"
        "    }\n"
        "\n"
        "    metadata def NotVerifying {\n"
        "        attribute path : ScalarValues::String;\n"
        "        attribute reason : ScalarValues::String;\n"
        "    }\n"
        "\n"
        "    metadata def NotAUseCase {\n"
        "        attribute way : ScalarValues::String;\n"
        "        attribute reason : ScalarValues::String;\n"
        "    }\n"
    ) in MAGE_SYSML


def test_the_library_declares_the_two_statements_of_the_connecting_turn():
    assert (
        "    metadata def NotConnected {\n"
        "        attribute one : ScalarValues::String;\n"
        "        attribute other : ScalarValues::String;\n"
        "        attribute reason : ScalarValues::String;\n"
        "    }\n"
        "\n"
        "    metadata def NotInGraph {\n"
        "        attribute reason : ScalarValues::String;\n"
        "    }\n"
    ) in MAGE_SYSML
