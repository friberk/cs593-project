import mage_indexing


def test_mage_indexing_exposes_version() -> None:
    assert mage_indexing.__version__ == "0.1.0"
