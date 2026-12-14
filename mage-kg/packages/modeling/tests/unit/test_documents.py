"""Which kept non-code paths are documents: pure, exact, by path alone."""

import pytest
from mage_modeling.documents import is_document


@pytest.mark.parametrize(
    "path",
    [
        "README.md",
        "docs/requirements.md",
        "guide.markdown",
        "notes.txt",
        "docs/spec.rst",
        "manual.adoc",
        "docs/design.asciidoc",
        "src/main/java/pkg/package.html",
        "docs/overview.htm",
        "paper/architecture.tex",
        "docs/notes.org",
        "specs/protocol.pdf",
        "docs/functional-spec.docx",
        "docs/legacy.rtf",
        "DOCS/ARCHITECTURE.MD",
        "docs/sub/Guide.TXT",
        ".github/CONTRIBUTING.md",
    ],
)
def test_a_file_with_a_document_extension_is_a_document(path: str) -> None:
    assert is_document(path)


@pytest.mark.parametrize(
    "path",
    [
        "README",
        "CHANGELOG",
        "CHANGES",
        "HISTORY",
        "NEWS",
        "NOTES",
        "TODO",
        "CONTRIBUTING",
        "REQUIREMENTS",
        "SPEC",
        "DESIGN",
        "MANUAL",
        "USAGE",
        "INSTALL",
        "FAQ",
        "readme",
        "ReadMe",
        "docs/CHANGELOG",
        "sub/dir/Design",
        "nested/faq",
    ],
)
def test_an_extensionless_document_name_in_any_case_is_a_document(path: str) -> None:
    assert is_document(path)


@pytest.mark.parametrize(
    "path",
    [
        "LICENSE",
        "LICENSE.txt",
        "LICENSE.md",
        "docs/LICENSE.rst",
        "LICENSE.Apache-2.0.txt",
        "LICENCE",
        "LICENCE.md",
        "licence.txt",
        "COPYING",
        "COPYING.txt",
        "legal/COPYING.html",
        "NOTICE",
        "NOTICE.txt",
        "third_party/Notice.md",
        "AUTHORS",
        "AUTHORS.md",
        "authors.txt",
    ],
)
def test_a_licence_or_notice_is_never_a_document(path: str) -> None:
    assert not is_document(path)


@pytest.mark.parametrize(
    "path",
    [
        "requirements.txt",
        "requirements-dev.txt",
        "requirements_test.txt",
        "deploy/requirements-prod.txt",
        "ci/nested/REQUIREMENTS.TXT",
        "constraints.txt",
        "constraints-py314.txt",
        "packaging/constraints_linux.txt",
        "CONSTRAINTS.TXT",
    ],
)
def test_a_dependency_or_constraints_list_is_never_a_document(path: str) -> None:
    assert not is_document(path)


@pytest.mark.parametrize(
    "path",
    [
        "docs/requirements.md",
        "REQUIREMENTS",
        "docs/requirements.rst",
        "requirements.adoc",
        "docs/my-requirements.txt",
        "docs/system_constraints.txt",
    ],
)
def test_requirements_documents_are_not_mistaken_for_dependency_lists(path: str) -> None:
    assert is_document(path)


@pytest.mark.parametrize(
    "path",
    [
        ".editorconfig",
        ".gitattributes",
        ".gitignore",
        ".env",
        ".README",
        ".md",
        ".txt",
        "sub/.gitignore",
        "gradle/wrapper/gradle-wrapper.jar",
        "gradlew",
        "gradlew.bat",
        "mvnw",
        "mvnw.cmd",
        "Dockerfile",
        ".devcontainer/Dockerfile",
        ".devcontainer/devcontainer.json",
        "application.properties",
        "montserrat-webfont.eot",
        "montserrat-webfont.ttf",
        "montserrat-webfont.woff",
        "favicon.png",
        "spring-logo.svg",
        "schema.sql",
        "docker-compose.yml",
        "petclinic.css",
        "header.scss",
        "build.xml",
        "pyproject.toml",
        "README.py",
        "DESIGN.png",
        "SPEC.json",
        "src/main/resources/default-site.vm",
        "src/main/resources/lagoon.mf",
        "src/main/resources/nu/staldal/lagoon/filestorage/FileStorage",
        "src/main/resources/style/imageindex.xsl",
        "src/test/jmeter/petclinic_test_plan.jmx",
        "Bookshop.sysml",
        "",
        "docs/",
    ],
)
def test_non_document_files_and_dotfiles_are_not_documents(path: str) -> None:
    assert not is_document(path)


# A web page is documentation only where its path says so (2026-11-30): spring-petclinic's twelve
# Thymeleaf templates are no document, while the package.html files of 41_follow, 23_jwbf and
# 52_lagoon (the last under src/main/resources) are.


@pytest.mark.parametrize(
    "path",
    [
        "src/main/java/ghm/follow/package.html",  # 41_follow
        "src/main/java/net/sourceforge/jwbf/core/package.html",  # 23_jwbf
        "src/test/java/net/sourceforge/jwbf/core/contentRep/package.html",  # 23_jwbf
        "src/main/resources/nu/staldal/xmlutil/package.html",  # 52_lagoon
        "src/main/java/overview.html",
        "docs/guide.html",
        "doc/api/index.htm",
        "documentation/setup.HTML",
        "index.html",
    ],
)
def test_a_web_page_that_is_documentation_is_a_document(path: str) -> None:
    assert is_document(path)


@pytest.mark.parametrize(
    "path",
    [
        "src/main/resources/templates/owners/ownerDetails.html",  # spring-petclinic
        "src/main/resources/templates/welcome.html",
        "src/main/resources/static/index.html",
        "public/index.html",
        "src/main/webapp/WEB-INF/views/home.htm",
        "web/assets/page.html",
        "src/main/resources/report.html",
        "src/main/java/net/sourceforge/jwbf/core/contentRep/packageOff.html",  # 23_jwbf
        "src/ui/page.html",
        "docs/templates/page.html",  # a web asset's folder decides first
    ],
)
def test_a_web_page_that_is_not_documentation_is_no_document(path: str) -> None:
    assert not is_document(path)
