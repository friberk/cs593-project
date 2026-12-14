import mage_core


def test_mage_core_exposes_version() -> None:
    assert mage_core.__version__ == "0.1.0"
