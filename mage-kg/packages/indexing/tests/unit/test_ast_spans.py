"""Unit tests for tree-sitter AST span and exit extraction (`mage_indexing.ast_spans`)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from mage_core.index.graph import NodeExit, NodeObservation
from mage_indexing.ast_spans import TreeSitterSpec, enrich_extraction
from mage_indexing.graphify_adapter import (
    GRAPH_FILE,
    GraphifyPatchError,
    build_index,
    read_graph,
)

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")


def _specs() -> dict[str, TreeSitterSpec]:
    return {
        ".py": TreeSitterSpec(
            ts_module="tree_sitter_python",
            ts_language_fn="language",
            class_types=frozenset({"class_definition"}),
            function_types=frozenset({"function_definition"}),
            body_field="body",
            function_boundary_types=frozenset({"function_definition"}),
        ),
        ".java": TreeSitterSpec(
            ts_module="tree_sitter_java",
            ts_language_fn="language",
            class_types=frozenset({"class_declaration", "interface_declaration"}),
            function_types=frozenset({"method_declaration", "constructor_declaration"}),
            body_field="body",
            function_boundary_types=frozenset({"method_declaration", "constructor_declaration"}),
        ),
        ".js": TreeSitterSpec(
            ts_module="tree_sitter_javascript",
            ts_language_fn="language",
            class_types=frozenset({"class_declaration"}),
            function_types=frozenset(
                {"function_declaration", "method_definition", "generator_function_declaration"}
            ),
            body_field="body",
            function_boundary_types=frozenset(
                {
                    "function_declaration",
                    "method_definition",
                    "function_expression",
                    "arrow_function",
                    "generator_function",
                    "generator_function_declaration",
                }
            ),
        ),
        ".ts": TreeSitterSpec(
            ts_module="tree_sitter_typescript",
            ts_language_fn="language_typescript",
            class_types=frozenset({"class_declaration", "interface_declaration"}),
            function_types=frozenset(
                {"function_declaration", "method_definition", "method_signature"}
            ),
            body_field="body",
            function_boundary_types=frozenset(
                {
                    "function_declaration",
                    "method_definition",
                    "function_expression",
                    "arrow_function",
                }
            ),
        ),
        ".cs": TreeSitterSpec(
            ts_module="tree_sitter_c_sharp",
            ts_language_fn="language",
            class_types=frozenset({"class_declaration"}),
            function_types=frozenset({"method_declaration"}),
            body_field="body",
            body_fallback_child_types=("declaration_list",),
            function_boundary_types=frozenset({"method_declaration"}),
        ),
        ".cpp": TreeSitterSpec(
            ts_module="tree_sitter_cpp",
            ts_language_fn="language",
            class_types=frozenset({"class_specifier", "struct_specifier"}),
            function_types=frozenset({"function_definition"}),
            body_field="body",
            function_boundary_types=frozenset({"function_definition"}),
        ),
        ".go": TreeSitterSpec(
            ts_module="tree_sitter_go",
            ts_language_fn="language",
            class_types=frozenset({"type_spec", "type_declaration"}),
            function_types=frozenset({"function_declaration", "method_declaration"}),
            body_field="body",
            function_boundary_types=frozenset(
                {"function_declaration", "method_declaration", "func_literal"}
            ),
        ),
        ".rs": TreeSitterSpec(
            ts_module="tree_sitter_rust",
            ts_language_fn="language",
            class_types=frozenset({"struct_item", "enum_item", "trait_item"}),
            function_types=frozenset({"function_item"}),
            body_field="body",
            function_boundary_types=frozenset({"function_item", "closure_expression"}),
        ),
    }


def _enrich_file(
    tmp_path: Path,
    rel: str,
    code: str,
    nodes: list[dict[str, Any]],
    *,
    test_files: frozenset[str] = frozenset(),
) -> dict[str, dict[str, Any]]:
    target = tmp_path / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(code, encoding="utf-8")
    extraction: dict[str, Any] = {"nodes": nodes, "edges": []}
    enrich_extraction(extraction, tmp_path, _specs(), test_files=test_files)
    return {n["id"]: n for n in extraction["nodes"]}


def test_python_spans_exits_nested_functions_and_ignores_comments_and_docstrings(
    tmp_path: Path,
) -> None:
    code = '''\
@dec
def outer(x):
    """return 999
    raise RuntimeError("docstring")
    """
    # return 888
    msg = "throw return except"
    def inner():
        return 1
    g = lambda y: y + 1
    try:
        if x < 0:
            raise ValueError("neg")
        return inner()
    except ValueError:
        return -1


@dataclass
class Box:
    def save(self, item):
        self.items.append(
            item
        )
'''
    nodes = [
        {"id": "f", "label": "a.py", "source_file": "a.py", "source_location": "L1"},
        {
            "id": "outer",
            "label": "outer()",
            "source_file": "a.py",
            "source_location": "L2",
            "_callable": True,
        },
        {
            "id": "inner",
            "label": "inner()",
            "source_file": "a.py",
            "source_location": "L8",
            "_callable": True,
        },
        {
            "id": "box",
            "label": "Box",
            "source_file": "a.py",
            "source_location": "L20",
            "_callable": True,
            "_callable_class": True,
        },
        {
            "id": "save",
            "label": ".save()",
            "source_file": "a.py",
            "source_location": "L21",
            "_callable": True,
        },
    ]
    by_id = _enrich_file(tmp_path, "a.py", code, nodes)

    assert "end_line" not in by_id["f"]
    assert by_id["outer"]["end_line"] == 16
    assert by_id["outer"]["exits"] == [
        {"line": 13, "kind": "throw", "text": 'raise ValueError("neg")'},
        {"line": 14, "kind": "return", "text": "return inner()"},
        {"line": 15, "kind": "catch", "text": "except ValueError:"},
        {"line": 16, "kind": "return", "text": "return -1"},
    ]
    assert by_id["inner"]["end_line"] == 9
    assert by_id["inner"]["exits"] == [{"line": 9, "kind": "return", "text": "return 1"}]
    assert by_id["box"]["end_line"] == 24
    assert "exits" not in by_id["box"]
    assert by_id["save"]["end_line"] == 24
    assert by_id["save"]["exits"] == [
        {"line": 22, "kind": "end", "text": "self.items.append("},
    ]


def test_java_annotations_lambdas_catch_throw_and_void_end(tmp_path: Path) -> None:
    code = """\
class Service {
    @PostMapping("/run")
    public String handle(int x) {
        // return "comment";
        String s = "throw return";
        Runnable r = () -> {
            return;
        };
        try {
            if (x < 0) {
                throw new IllegalArgumentException();
            }
            return "ok";
        } catch (RuntimeException ex) {
            return "err";
        }
    }

    void update(Owner o) {
        save(o);
    }
}
"""
    nodes = [
        {
            "id": "svc",
            "label": "Service",
            "source_file": "Service.java",
            "source_location": "L1",
            "_callable": True,
            "_callable_class": True,
        },
        {
            "id": "handle",
            "label": ".handle()",
            "source_file": "Service.java",
            "source_location": "L2",
            "_callable": True,
        },
        {
            "id": "update",
            "label": ".update()",
            "source_file": "Service.java",
            "source_location": "L19",
            "_callable": True,
        },
    ]
    by_id = _enrich_file(tmp_path, "Service.java", code, nodes)

    assert by_id["svc"]["end_line"] == 22
    assert by_id["handle"]["end_line"] == 17
    assert by_id["handle"]["exits"] == [
        {"line": 11, "kind": "throw", "text": "throw new IllegalArgumentException();"},
        {"line": 13, "kind": "return", "text": 'return "ok";'},
        {"line": 14, "kind": "catch", "text": "} catch (RuntimeException ex) {"},
        {"line": 15, "kind": "return", "text": 'return "err";'},
    ]
    assert by_id["update"]["end_line"] == 21
    assert by_id["update"]["exits"] == [{"line": 20, "kind": "end", "text": "save(o);"}]


def test_try_where_all_branches_terminate_has_no_end_exit(tmp_path: Path) -> None:
    code = """\
def f():
    try:
        return 1
    except ValueError:
        return 2
"""
    by_id = _enrich_file(
        tmp_path,
        "t.py",
        code,
        [
            {
                "id": "f",
                "label": "f()",
                "source_file": "t.py",
                "source_location": "L1",
                "_callable": True,
            }
        ],
    )
    assert by_id["f"]["exits"] == [
        {"line": 3, "kind": "return", "text": "return 1"},
        {"line": 4, "kind": "catch", "text": "except ValueError:"},
        {"line": 5, "kind": "return", "text": "return 2"},
    ]


def test_js_and_ts_arrow_functions_expression_bodies_and_nested_callbacks(tmp_path: Path) -> None:
    js_code = """\
const expr = (x) => x + 1;
const block = (items) => {
    const mapped = items.map((y) => {
        return y + 1;
    });
    if (!mapped.length) {
        throw new Error("empty");
    }
    return mapped;
};
const obj = {
    method: (a) => {
        return a;
    }
};
"""
    js_nodes = [
        {
            "id": "expr",
            "label": "expr()",
            "source_file": "app.js",
            "source_location": "L1",
            "_callable": True,
        },
        {
            "id": "block",
            "label": "block()",
            "source_file": "app.js",
            "source_location": "L2",
            "_callable": True,
        },
        {"id": "obj", "label": "obj", "source_file": "app.js", "source_location": "L11"},
    ]
    js_by_id = _enrich_file(tmp_path, "app.js", js_code, js_nodes)

    assert js_by_id["expr"]["end_line"] == 1
    assert js_by_id["expr"]["exits"] == [
        {"line": 1, "kind": "return", "text": "const expr = (x) => x + 1;"}
    ]
    assert js_by_id["block"]["end_line"] == 10
    assert js_by_id["block"]["exits"] == [
        {"line": 7, "kind": "throw", "text": 'throw new Error("empty");'},
        {"line": 9, "kind": "return", "text": "return mapped;"},
    ]
    assert "end_line" not in js_by_id["obj"]

    ts_code = """\
interface Greeter {
    greet(name: string): string;
}
class Impl implements Greeter {
    greet(name: string): string {
        return name;
    }
}
"""
    ts_nodes = [
        {
            "id": "iface",
            "label": "Greeter",
            "source_file": "app.ts",
            "source_location": "L1",
            "_callable": True,
            "_callable_class": True,
        },
        {
            "id": "sig",
            "label": ".greet()",
            "source_file": "app.ts",
            "source_location": "L2",
            "_callable": True,
        },
        {
            "id": "cls",
            "label": "Impl",
            "source_file": "app.ts",
            "source_location": "L4",
            "_callable": True,
            "_callable_class": True,
        },
        {
            "id": "impl_greet",
            "label": ".greet()",
            "source_file": "app.ts",
            "source_location": "L5",
            "_callable": True,
        },
    ]
    ts_by_id = _enrich_file(tmp_path, "app.ts", ts_code, ts_nodes)
    assert ts_by_id["iface"]["end_line"] == 3
    assert ts_by_id["sig"]["end_line"] == 2
    assert ts_by_id["sig"].get("exits", []) == []
    assert ts_by_id["cls"]["end_line"] == 8
    assert ts_by_id["impl_greet"]["end_line"] == 7
    assert ts_by_id["impl_greet"]["exits"] == [
        {"line": 6, "kind": "return", "text": "return name;"}
    ]


def test_csharp_cpp_go_and_rust_spans_and_exits(tmp_path: Path) -> None:
    cs_code = """\
class C {
    public int Arrow(int x) => x + 1;
    public void Run(int x) {
        Func<int, int> fn = y => { return y; };
        try {
            if (x == 0) throw new Exception();
        } catch (Exception) {
            return;
        }
    }
}
"""
    cs_by_id = _enrich_file(
        tmp_path,
        "A.cs",
        cs_code,
        [
            {
                "id": "arrow",
                "label": ".Arrow()",
                "source_file": "A.cs",
                "source_location": "L2",
                "_callable": True,
            },
            {
                "id": "run",
                "label": ".Run()",
                "source_file": "A.cs",
                "source_location": "L3",
                "_callable": True,
            },
        ],
    )
    assert cs_by_id["arrow"]["end_line"] == 2
    assert cs_by_id["arrow"]["exits"] == [
        {"line": 2, "kind": "return", "text": "public int Arrow(int x) => x + 1;"}
    ]
    assert cs_by_id["run"]["end_line"] == 10
    assert cs_by_id["run"]["exits"] == [
        {"line": 5, "kind": "end", "text": "try {"},
        {"line": 6, "kind": "throw", "text": "if (x == 0) throw new Exception();"},
        {"line": 7, "kind": "catch", "text": "} catch (Exception) {"},
        {"line": 8, "kind": "return", "text": "return;"},
    ]

    cpp_code = """\
class Box {
public:
    int* ptrFn(int x) {
        auto lam = []() { return 1; };
        try {
            if (x == 0) throw 1;
        } catch (...) {
            return nullptr;
        }
        return &x;
    }
};
"""
    cpp_by_id = _enrich_file(
        tmp_path,
        "a.cpp",
        cpp_code,
        [
            {
                "id": "box",
                "label": "Box",
                "source_file": "a.cpp",
                "source_location": "L1",
                "_callable": True,
                "_callable_class": True,
            },
            {
                "id": "ptr",
                "label": ".ptrFn()",
                "source_file": "a.cpp",
                "source_location": "L3",
                "_callable": True,
            },
        ],
    )
    assert cpp_by_id["box"]["end_line"] == 12
    assert cpp_by_id["ptr"]["end_line"] == 11
    assert cpp_by_id["ptr"]["exits"] == [
        {"line": 6, "kind": "throw", "text": "if (x == 0) throw 1;"},
        {"line": 7, "kind": "catch", "text": "} catch (...) {"},
        {"line": 8, "kind": "return", "text": "return nullptr;"},
        {"line": 10, "kind": "return", "text": "return &x;"},
    ]

    go_code = """\
package p
type Svc struct{}
func (s *Svc) Run(x int) int {
    fn := func() int { return 0 }
    _ = fn
    return x
}
func Helper() {
    println(1)
}
"""
    go_by_id = _enrich_file(
        tmp_path,
        "a.go",
        go_code,
        [
            {
                "id": "svc",
                "label": "Svc",
                "source_file": "a.go",
                "source_location": "L2",
                "_callable": True,
                "_callable_class": True,
            },
            {
                "id": "run",
                "label": ".Run()",
                "source_file": "a.go",
                "source_location": "L3",
                "_callable": True,
            },
            {
                "id": "helper",
                "label": "Helper()",
                "source_file": "a.go",
                "source_location": "L8",
                "_callable": True,
            },
        ],
    )
    assert go_by_id["svc"]["end_line"] == 2
    assert go_by_id["run"]["end_line"] == 7
    assert go_by_id["run"]["exits"] == [{"line": 6, "kind": "return", "text": "return x"}]
    assert go_by_id["helper"]["end_line"] == 10
    assert go_by_id["helper"]["exits"] == [{"line": 9, "kind": "end", "text": "println(1)"}]

    rust_code = """\
struct Svc;
impl Svc {
    fn run(&self, x: i32) -> i32 {
        let c = || { return 0; };
        if x < 0 {
            return -1;
        }
        return x;
    }
}
fn notify() {
    println!("hi");
}
"""
    rust_by_id = _enrich_file(
        tmp_path,
        "a.rs",
        rust_code,
        [
            {"id": "svc", "label": "Svc", "source_file": "a.rs", "source_location": "L1"},
            {"id": "run", "label": ".run()", "source_file": "a.rs", "source_location": "L3"},
            {"id": "notify", "label": "notify()", "source_file": "a.rs", "source_location": "L11"},
        ],
    )
    assert rust_by_id["svc"]["end_line"] == 1
    assert rust_by_id["run"]["end_line"] == 9
    assert rust_by_id["run"]["exits"] == [
        {"line": 6, "kind": "return", "text": "return -1;"},
        {"line": 8, "kind": "return", "text": "return x;"},
    ]
    assert rust_by_id["notify"]["end_line"] == 13
    assert rust_by_id["notify"]["exits"] == [{"line": 12, "kind": "end", "text": 'println!("hi");'}]


def test_build_index_and_read_graph_round_trip_across_languages(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "out"
    files = {
        "app/pay.py": (
            "@dec\ndef charge(x):\n    if x <= 0:\n        raise ValueError('bad')\n    return x\n"
        ),
        "app/Svc.java": ("class Svc {\n    int run(int x) {\n        return x;\n    }\n}\n"),
        "app/fn.ts": ("export const add = (a: number, b: number): number => a + b;\n"),
        "app/main.go": ("package main\nfunc Ping() {\n    println(1)\n}\n"),
        "app/lib.rs": ("pub fn work(x: i32) -> i32 {\n    return x;\n}\n"),
    }
    for rel, content in files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    build_index(repo, out, on_phase=lambda _phase: None)
    graph = read_graph(out / GRAPH_FILE)
    by_label = {n.label: n for n in graph.nodes}

    assert by_label["charge()"].line == 2
    assert by_label["charge()"].end_line == 5
    assert by_label["charge()"].exits == (
        NodeExit(4, "throw", "raise ValueError('bad')"),
        NodeExit(5, "return", "return x"),
    )

    assert by_label["Svc"].line == 1
    assert by_label["Svc"].end_line == 5
    assert by_label[".run()"].line == 2
    assert by_label[".run()"].end_line == 4
    assert by_label[".run()"].exits == (NodeExit(3, "return", "return x;"),)

    assert by_label["add()"].line == 1
    assert by_label["add()"].end_line == 1
    assert by_label["add()"].exits == (
        NodeExit(1, "return", "export const add = (a: number, b: number): number => a + b;"),
    )

    assert by_label["Ping()"].line == 2
    assert by_label["Ping()"].end_line == 4
    assert by_label["Ping()"].exits == (NodeExit(3, "end", "println(1)"),)

    assert by_label["work()"].line == 1
    assert by_label["work()"].end_line == 3
    assert by_label["work()"].exits == (NodeExit(2, "return", "return x;"),)


def test_tree_sitter_spec_raises_graphify_patch_error_when_config_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from graphify import extract  # pyright: ignore[reportMissingTypeStubs]
    from mage_indexing.graphify_adapter import tree_sitter_specs

    tree_sitter_specs.cache_clear()
    try:
        monkeypatch.delattr(extract, "_PYTHON_CONFIG")
        with pytest.raises(GraphifyPatchError, match="_PYTHON_CONFIG"):
            tree_sitter_specs()
    finally:
        tree_sitter_specs.cache_clear()


def test_python_observations_assert_raises_verify_nesting_and_top_level(tmp_path: Path) -> None:
    code = '''\
assert VERSION == 2
# assert commented_out
msg = "pytest.raises(ValueError) in string"

def test_outer(m):
    """
    assert in_docstring
    """
    assert x == 1
    def helper():
        assert helper_ok
    with pytest.raises(ValueError):
        bad()
    with raises(KeyError):
        bad()
    pytest.fail("bad")
    m.assert_called()
    m.assert_called_once()
    m.assert_called_with(1)
    m.assert_called_once_with(1)
    m.assert_any_call(1)
    m.assert_has_calls([])
    m.assert_not_called()

class TestUnit:
    def test_unit(self):
        self.assertEqual(1, 1)
        self.assertRaises(TypeError, bad)
'''
    nodes = [
        {
            "id": "f",
            "label": "test_shop.py",
            "source_file": "tests/test_shop.py",
            "source_location": "L1",
        },
        {
            "id": "outer",
            "label": "test_outer()",
            "source_file": "tests/test_shop.py",
            "source_location": "L5",
            "_callable": True,
        },
        {
            "id": "helper",
            "label": "helper()",
            "source_file": "tests/test_shop.py",
            "source_location": "L10",
            "_callable": True,
        },
        {
            "id": "cls",
            "label": "TestUnit",
            "source_file": "tests/test_shop.py",
            "source_location": "L25",
            "_callable": True,
            "_callable_class": True,
        },
        {
            "id": "unit",
            "label": ".test_unit()",
            "source_file": "tests/test_shop.py",
            "source_location": "L26",
            "_callable": True,
        },
    ]
    by_id = _enrich_file(
        tmp_path,
        "tests/test_shop.py",
        code,
        nodes,
        test_files=frozenset({"tests/test_shop.py"}),
    )

    assert by_id["f"]["observations"] == [
        {"line": 1, "kind": "assert", "text": "assert VERSION == 2"},
    ]
    assert by_id["helper"]["observations"] == [
        {"line": 11, "kind": "assert", "text": "assert helper_ok"},
    ]
    assert by_id["outer"]["observations"] == [
        {"line": 9, "kind": "assert", "text": "assert x == 1"},
        {"line": 12, "kind": "raises", "text": "with pytest.raises(ValueError):"},
        {"line": 14, "kind": "raises", "text": "with raises(KeyError):"},
        {"line": 16, "kind": "assert", "text": 'pytest.fail("bad")'},
        {"line": 17, "kind": "verify", "text": "m.assert_called()"},
        {"line": 18, "kind": "verify", "text": "m.assert_called_once()"},
        {"line": 19, "kind": "verify", "text": "m.assert_called_with(1)"},
        {"line": 20, "kind": "verify", "text": "m.assert_called_once_with(1)"},
        {"line": 21, "kind": "verify", "text": "m.assert_any_call(1)"},
        {"line": 22, "kind": "verify", "text": "m.assert_has_calls([])"},
        {"line": 23, "kind": "verify", "text": "m.assert_not_called()"},
    ]
    assert "observations" not in by_id["cls"]
    assert by_id["unit"]["observations"] == [
        {"line": 27, "kind": "assert", "text": "self.assertEqual(1, 1)"},
        {"line": 28, "kind": "raises", "text": "self.assertRaises(TypeError, bad)"},
    ]


def test_java_observations_assertions_verifications_and_expected_exceptions(tmp_path: Path) -> None:
    code = """\
class OwnerControllerTests {
    @Test
    void showsTheOwner() throws Exception {
        mockMvc.perform(get("/owners/1"))
            .andExpect(status().isOk())
            .andExpect(model().attributeExists("owner"));
        assertThat(owners.findById(1)).isNotNull();
        Assert.assertTrue(true);
        Assertions.assertEquals(1, 1);
        assert x > 0;
        // assertEquals(1, 2);
        String msg = "verify(owners).findById(1);";
        verify(owners).findById(1);
        Mockito.verify(owners).save(owner);
        fail("boom");
    }

    @Test(expected = IllegalStateException.class)
    void refusesAMissingOwner() {
        controller.show(99);
    }

    @Test
    void throwsOnNull() {
        assertThrows(NullPointerException.class, () -> controller.show(null));
        assertEquals("x", name);
    }
}
"""
    nodes = [
        {
            "id": "cls",
            "label": "OwnerControllerTests",
            "source_file": "src/test/OwnerControllerTests.java",
            "source_location": "L1",
            "_callable": True,
            "_callable_class": True,
        },
        {
            "id": "shows",
            "label": ".showsTheOwner()",
            "source_file": "src/test/OwnerControllerTests.java",
            "source_location": "L2",
            "_callable": True,
        },
        {
            "id": "refuses",
            "label": ".refusesAMissingOwner()",
            "source_file": "src/test/OwnerControllerTests.java",
            "source_location": "L18",
            "_callable": True,
        },
        {
            "id": "throws",
            "label": ".throwsOnNull()",
            "source_file": "src/test/OwnerControllerTests.java",
            "source_location": "L23",
            "_callable": True,
        },
    ]
    by_id = _enrich_file(
        tmp_path,
        "src/test/OwnerControllerTests.java",
        code,
        nodes,
        test_files=frozenset({"src/test/OwnerControllerTests.java"}),
    )

    assert by_id["shows"]["observations"] == [
        {"line": 5, "kind": "assert", "text": ".andExpect(status().isOk())"},
        {"line": 6, "kind": "assert", "text": '.andExpect(model().attributeExists("owner"));'},
        {"line": 7, "kind": "assert", "text": "assertThat(owners.findById(1)).isNotNull();"},
        {"line": 8, "kind": "assert", "text": "Assert.assertTrue(true);"},
        {"line": 9, "kind": "assert", "text": "Assertions.assertEquals(1, 1);"},
        {"line": 10, "kind": "assert", "text": "assert x > 0;"},
        {"line": 13, "kind": "verify", "text": "verify(owners).findById(1);"},
        {"line": 14, "kind": "verify", "text": "Mockito.verify(owners).save(owner);"},
        {"line": 15, "kind": "assert", "text": 'fail("boom");'},
    ]
    assert by_id["refuses"]["observations"] == [
        {"line": 18, "kind": "raises", "text": "@Test(expected = IllegalStateException.class)"},
    ]
    assert by_id["throws"]["observations"] == [
        {
            "line": 25,
            "kind": "raises",
            "text": "assertThrows(NullPointerException.class, () -> controller.show(null));",
        },
        {"line": 26, "kind": "assert", "text": 'assertEquals("x", name);'},
    ]


def test_js_ts_csharp_cpp_go_and_rust_observations_and_non_test_exclusion(tmp_path: Path) -> None:
    ts_code = """\
export function testCalc() {
    // expect(1).toBe(2);
    expect(1).toBe(1);
    assertThrows(() => boom());
    fail("bad");
}
"""
    ts_by_id = _enrich_file(
        tmp_path,
        "tests/calc.test.ts",
        ts_code,
        [
            {
                "id": "fn",
                "label": "testCalc()",
                "source_file": "tests/calc.test.ts",
                "source_location": "L1",
                "_callable": True,
            }
        ],
        test_files=frozenset({"tests/calc.test.ts"}),
    )
    assert ts_by_id["fn"]["observations"] == [
        {"line": 3, "kind": "assert", "text": "expect(1).toBe(1);"},
        {"line": 4, "kind": "raises", "text": "assertThrows(() => boom());"},
        {"line": 5, "kind": "assert", "text": 'fail("bad");'},
    ]

    cs_code = """\
class T {
    public void TestAdd() {
        Assert.AreEqual(2, 1 + 1);
        Assert.IsTrue(true);
    }
}
"""
    cs_by_id = _enrich_file(
        tmp_path,
        "Tests.cs",
        cs_code,
        [
            {
                "id": "fn",
                "label": ".TestAdd()",
                "source_file": "Tests.cs",
                "source_location": "L2",
                "_callable": True,
            }
        ],
        test_files=frozenset({"Tests.cs"}),
    )
    assert cs_by_id["fn"]["observations"] == [
        {"line": 3, "kind": "assert", "text": "Assert.AreEqual(2, 1 + 1);"},
        {"line": 4, "kind": "assert", "text": "Assert.IsTrue(true);"},
    ]

    cpp_code = """\
void test_math() {
    ASSERT_EQ(2, 1 + 1);
    EXPECT_TRUE(true);
    assert(1 == 1);
}
"""
    cpp_by_id = _enrich_file(
        tmp_path,
        "test_math.cpp",
        cpp_code,
        [
            {
                "id": "fn",
                "label": "test_math()",
                "source_file": "test_math.cpp",
                "source_location": "L1",
                "_callable": True,
            }
        ],
        test_files=frozenset({"test_math.cpp"}),
    )
    assert cpp_by_id["fn"]["observations"] == [
        {"line": 2, "kind": "assert", "text": "ASSERT_EQ(2, 1 + 1);"},
        {"line": 3, "kind": "assert", "text": "EXPECT_TRUE(true);"},
        {"line": 4, "kind": "assert", "text": "assert(1 == 1);"},
    ]

    go_code = """\
package p
func TestRun(t *testing.T) {
    t.Errorf("bad")
    t.Fatal("die")
    assert.Equal(t, 1, 1)
    require.NoError(t, err)
}
"""
    go_by_id = _enrich_file(
        tmp_path,
        "run_test.go",
        go_code,
        [
            {
                "id": "fn",
                "label": "TestRun()",
                "source_file": "run_test.go",
                "source_location": "L2",
                "_callable": True,
            }
        ],
        test_files=frozenset({"run_test.go"}),
    )
    assert go_by_id["fn"]["observations"] == [
        {"line": 3, "kind": "assert", "text": 't.Errorf("bad")'},
        {"line": 4, "kind": "assert", "text": 't.Fatal("die")'},
        {"line": 5, "kind": "assert", "text": "assert.Equal(t, 1, 1)"},
        {"line": 6, "kind": "assert", "text": "require.NoError(t, err)"},
    ]

    rs_code = """\
fn test_ok() {
    assert!(1 > 0);
    assert_eq!(2, 1 + 1);
    assert_ne!(1, 2);
}
"""
    rs_by_id = _enrich_file(
        tmp_path,
        "tests/ok.rs",
        rs_code,
        [{"id": "fn", "label": "test_ok()", "source_file": "tests/ok.rs", "source_location": "L1"}],
        test_files=frozenset({"tests/ok.rs"}),
    )
    assert rs_by_id["fn"]["observations"] == [
        {"line": 2, "kind": "assert", "text": "assert!(1 > 0);"},
        {"line": 3, "kind": "assert", "text": "assert_eq!(2, 1 + 1);"},
        {"line": 4, "kind": "assert", "text": "assert_ne!(1, 2);"},
    ]

    # Non-test files are ignored for observations even when they contain `assert`
    prod_by_id = _enrich_file(
        tmp_path,
        "app/prod.py",
        "def check(x):\n    assert x > 0\n",
        [
            {
                "id": "fn",
                "label": "check()",
                "source_file": "app/prod.py",
                "source_location": "L1",
                "_callable": True,
            }
        ],
        test_files=frozenset({"tests/test_other.py"}),
    )
    assert "observations" not in prod_by_id["fn"]


def test_build_index_and_read_graph_extracts_observations_for_test_files_only(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "out"
    files = {
        "app/pay.py": "def charge(x):\n    assert x > 0\n    return x\n",
        "tests/test_pay.py": (
            "def test_charge():\n"
            "    assert charge(1) == 1\n"
            "    with pytest.raises(ValueError):\n"
            "        charge(0)\n"
        ),
        "src/test/PayTests.java": (
            "class PayTests {\n"
            "    @Test(expected = IllegalArgumentException.class)\n"
            "    void badInput() {\n"
            "        pay(0);\n"
            "    }\n"
            "}\n"
        ),
        "tests/main_test.go": (
            'package main\nfunc TestPing(t *testing.T) {\n    t.Fatal("fail")\n}\n'
        ),
    }
    for rel, content in files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    build_index(repo, out, on_phase=lambda _phase: None)
    graph = read_graph(out / GRAPH_FILE)
    by_label = {n.label: n for n in graph.nodes}

    assert by_label["charge()"].observations == ()
    assert by_label["test_charge()"].observations == (
        NodeObservation(2, "assert", "assert charge(1) == 1"),
        NodeObservation(3, "raises", "with pytest.raises(ValueError):"),
    )
    assert by_label[".badInput()"].observations == (
        NodeObservation(2, "raises", "@Test(expected = IllegalArgumentException.class)"),
    )
    assert by_label["TestPing()"].observations == (NodeObservation(3, "assert", 't.Fatal("fail")'),)


def test_top_level_assertions_without_functions_attach_to_file_node(tmp_path: Path) -> None:
    by_id = _enrich_file(
        tmp_path,
        "tests/test_top.py",
        "assert VERSION == 2\n",
        [{"id": "f", "label": "test_top.py", "source_file": "tests/test_top.py"}],
        test_files=frozenset({"tests/test_top.py"}),
    )
    assert by_id["f"]["observations"] == [
        {"line": 1, "kind": "assert", "text": "assert VERSION == 2"},
    ]
