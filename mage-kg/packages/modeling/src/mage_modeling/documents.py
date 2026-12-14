"""Which kept non-code repository paths are documents: pure, exact, by path alone; no IO."""

from pathlib import PurePosixPath

_DOCUMENT_EXTENSIONS = frozenset(
    {
        ".md",
        ".markdown",
        ".txt",
        ".rst",
        ".adoc",
        ".asciidoc",
        ".html",
        ".htm",
        ".tex",
        ".org",
        ".pdf",
        ".docx",
        ".rtf",
    }
)

_DOCUMENT_NAMES = frozenset(
    {
        "readme",
        "changelog",
        "changes",
        "history",
        "news",
        "notes",
        "todo",
        "contributing",
        "requirements",
        "spec",
        "design",
        "manual",
        "usage",
        "install",
        "faq",
    }
)

_EXCLUDED_NAMES = frozenset({"license", "licence", "copying", "notice", "authors"})


def is_document(path: str) -> bool:
    """Whether a kept non-code repository path is a document that a requirement may cite.

    Decided from the path alone (MAGE reads no file for it):
    - a document by extension (any case): `.md`, `.markdown`, `.txt`, `.rst`, `.adoc`, `.asciidoc`,
      `.html`, `.htm`, `.tex`, `.org`, `.pdf`, `.docx`, `.rtf`;
    - or by name with no extension, any case: `README`, `CHANGELOG`, `CHANGES`, `HISTORY`, `NEWS`,
      `NOTES`, `TODO`, `CONTRIBUTING`, `REQUIREMENTS`, `SPEC`, `DESIGN`, `MANUAL`, `USAGE`,
      `INSTALL`, `FAQ`;
    - never a document whatever its extension: a licence or notice (`LICENSE`, `LICENCE`,
      `COPYING`, `NOTICE`, `AUTHORS`, with or without an extension), or a `requirements.txt` style
      dependency list (`requirements*.txt` at any depth, `constraints*.txt`), since they state
      nothing the software must do;
    - a web page (`.html`, `.htm`) is a document only when its path says it is documentation, in
      this order: Javadoc's own files, `package.html` and `overview.html`, anywhere (also under
      `src/main/resources`, where 52_lagoon keeps them); else never one under a folder named
      `templates`, `static`, `public`, `resources`, `webapp` or `assets` (any case), which is a web
      asset (spring-petclinic's Thymeleaf templates); else one under a folder named `doc`, `docs`
      or `documentation` (any case), or at the repository's top; any other web page is no document
      (a renamed `packageOff.html` included, which Javadoc does not read).
    """
    if not path or path.endswith("/"):
        return False
    parsed = PurePosixPath(path)
    name = parsed.name.lower()
    if not name:
        return False
    if name.split(".", 1)[0] in _EXCLUDED_NAMES:
        return False
    if name.endswith(".txt") and name.startswith(("requirements", "constraints")):
        return False
    suffix = parsed.suffix.lower()
    if not suffix:
        return name in _DOCUMENT_NAMES
    if suffix in _WEB_PAGES:
        return _documents_the_code(parsed)
    return suffix in _DOCUMENT_EXTENSIONS


_WEB_PAGES = frozenset({".html", ".htm"})
_JAVADOC_FILES = frozenset({"package.html", "overview.html"})
_WEB_ASSET_FOLDERS = frozenset({"templates", "static", "public", "resources", "webapp", "assets"})
_DOCUMENTATION_FOLDERS = frozenset({"doc", "docs", "documentation"})

_NON_TEXT_ASSET_EXTENSIONS = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".bmp",
        ".tif",
        ".tiff",
        ".avif",
        ".svg",
        ".woff",
        ".woff2",
        ".ttf",
        ".eot",
        ".otf",
        ".jar",
        ".war",
        ".ear",
        ".zip",
        ".tar",
        ".gz",
        ".tgz",
        ".bz2",
        ".xz",
        ".7z",
        ".class",
        ".pyc",
        ".pyo",
        ".so",
        ".dylib",
        ".dll",
        ".exe",
        ".bin",
        ".o",
        ".a",
        ".lib",
        ".wasm",
        ".mp3",
        ".mp4",
        ".wav",
        ".ogg",
        ".webm",
        ".mov",
        ".avi",
        ".mkv",
        ".pdf",
        ".doc",
        ".docx",
        ".xls",
        ".xlsx",
        ".ppt",
        ".pptx",
        ".sqlite",
        ".db",
    }
)


def is_non_text_asset(path: str) -> bool:
    """Whether `path` is a binary or image asset by its extension (case-insensitive)."""
    if not path or path.endswith("/"):
        return False
    return PurePosixPath(path).suffix.lower() in _NON_TEXT_ASSET_EXTENSIONS


def _documents_the_code(page: PurePosixPath) -> bool:
    """Whether a web page is documentation, by its path (see `is_document`)."""
    if page.name.lower() in _JAVADOC_FILES:
        return True
    folders = {folder.lower() for folder in page.parts[:-1]}
    if folders & _WEB_ASSET_FOLDERS:
        return False
    return not folders or bool(folders & _DOCUMENTATION_FOLDERS)
