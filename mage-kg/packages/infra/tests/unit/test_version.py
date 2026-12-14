import mage_infra


def test_mage_infra_exposes_version() -> None:
    assert mage_infra.__version__ == "0.1.0"
