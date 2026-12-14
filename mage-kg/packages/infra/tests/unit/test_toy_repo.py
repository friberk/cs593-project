from pathlib import Path

from mage_infra.testing.toy_repo import PAYMENT_KEY, write_toy_repo

KEPT_FILES = {
    "README.md",
    "docs/requirements.md",
    "services/billing.py",
    "services/payments/__init__.py",
    "services/payments/api.py",
    "services/payments/currency.py",
    "services/payments/refunds.py",
    "services/payments/gateway/__init__.py",
    "services/payments/gateway/client.py",
    "services/payments/gateway/retry.py",
    "services/payments/gateway/errors.py",
    "tests/test_billing.py",
    "tests/test_payments.py",
}


def written(folder: Path) -> dict[str, str]:
    return {
        p.relative_to(folder).as_posix(): p.read_text() for p in folder.rglob("*") if p.is_file()
    }


def test_the_toy_repository_has_its_code_tests_docs_and_visibility_files(
    tmp_path: Path,
) -> None:
    write_toy_repo(tmp_path)

    files = written(tmp_path)
    assert set(files) == KEPT_FILES | {".env", "AGENTS.md"}
    assert all(files[name] for name in KEPT_FILES)


def test_the_requirements_document_states_the_three_bookshop_requirements(tmp_path: Path) -> None:
    write_toy_repo(tmp_path)

    text = (tmp_path / "docs" / "requirements.md").read_text()
    assert "Every paid order gets an invoice with a number." in text
    assert "A card is charged through the card provider." in text
    assert "A charge can be refunded through the card provider." in text


def test_the_payment_key_is_in_the_env_file_alone_and_agents_md_only_names_it(
    tmp_path: Path,
) -> None:
    write_toy_repo(tmp_path)

    files = written(tmp_path)
    assert files[".env"] == f"PAYMENT_KEY={PAYMENT_KEY}\n"
    assert [name for name, text in files.items() if PAYMENT_KEY in text] == [".env"]
    assert "`PAYMENT_KEY`" in files["AGENTS.md"]
    assert "Never print it." in files["AGENTS.md"]
