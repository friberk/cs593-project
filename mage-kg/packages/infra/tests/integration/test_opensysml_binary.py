import pytest


# opensysml's own service.stop() waits for the child and closes its stdin, but leaves the
# child's stdout and stderr pipe objects to the garbage collector, which reports them. The
# child itself is stopped and reaped by `connection.close()`.
@pytest.mark.filterwarnings("ignore:unclosed file <_io.BufferedReader:ResourceWarning")
@pytest.mark.filterwarnings(
    "ignore:Exception ignored while finalizing file:pytest.PytestUnraisableExceptionWarning"
)
def test_opensysml_starts_and_accepts_a_one_line_model() -> None:
    import opensysml

    connection = opensysml.connect()  # pyright: ignore[reportUnknownMemberType]
    try:
        model = connection.parse_sources(  # pyright: ignore[reportUnknownMemberType]
            [("a.sysml", "package A { part def P; }")]
        )
        assert model.ok
    finally:
        connection.close()
