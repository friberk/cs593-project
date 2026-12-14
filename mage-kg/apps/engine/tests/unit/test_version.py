import mage_engine


def test_mage_engine_exposes_version() -> None:
    assert mage_engine.__version__ == "0.1.0"
