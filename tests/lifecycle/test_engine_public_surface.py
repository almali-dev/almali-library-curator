"""Guard: the engine's shared surface is public (S7, AUD-014).

A private method belongs to its class. When another module needs one, the
method takes a public name instead of the underscore leaking across the
package, so a reader can tell an internal helper from a supported entry
point. This guard reads the package, not the tests: a test may still reach
for an internal helper when that helper is what it must pin.
"""

from __future__ import annotations

import ast
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[2] / "almali_library_curator"
ENGINE = PACKAGE / "lifecycle" / "engine.py"
ENGINE_CLASS = "LifecycleEngine"
ENGINE_MODULE = "almali_library_curator.lifecycle.engine"
# Named by other modules before the rename: they answer for the engine's
# stored request and its Plex key, so they are public on purpose.
SHARED = ("history_title", "rating_key", "request_by_id", "to_request")


def module_sources() -> list[Path]:
    """Every Python module of the package, the engine included."""
    return sorted(PACKAGE.rglob("*.py"))


def method_names(source: str, class_name: str = ENGINE_CLASS) -> set[str]:
    """Every method the class defines, dunders aside."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            for member in node.body:
                if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if not member.name.startswith("__"):
                        names.add(member.name)
    return names


def private_method_names(source: str, class_name: str = ENGINE_CLASS) -> set[str]:
    """The ``_``-prefixed half of :func:`method_names`."""
    return {name for name in method_names(source, class_name) if name.startswith("_")}


def cross_module_calls(source: str, private: set[str]) -> list[str]:
    """Reads or imports of a private engine name, as ``line: name``, in order."""
    found: set[tuple[int, str]] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Attribute) and node.attr in private:
            found.add((node.lineno, node.attr))
        elif isinstance(node, ast.ImportFrom) and node.module == ENGINE_MODULE:
            found.update((node.lineno, alias.name)
                         for alias in node.names if alias.name in private)
    return [f"{line}: {name}" for line, name in sorted(found)]


def test_the_scanner_reports_a_private_call_and_a_private_import():
    """The guard cannot pass by accident: it sees both shapes it forbids."""
    source = (
        "from almali_library_curator.lifecycle.engine import _history_title\n"
        "removal = engine._request_by_id(4)\n"
        "\n"
        "\n"
        "def read(engine):\n"
        "    return engine._to_request(row)\n"
    )
    assert cross_module_calls(source, {"_request_by_id", "_to_request", "_history_title"}) == [
        "1: _history_title",
        "2: _request_by_id",
        "6: _to_request",
    ]


def test_no_module_outside_the_engine_calls_one_of_its_private_methods():
    private = private_method_names(ENGINE.read_text(encoding="utf-8"))
    assert private, "the engine defines private helpers; an empty set reads as a clean scan"
    offenders = {
        str(path.relative_to(PACKAGE)): calls
        for path in module_sources()
        if path != ENGINE
        and (calls := cross_module_calls(path.read_text(encoding="utf-8"), private))
    }
    assert offenders == {}


def test_the_shared_engine_methods_are_public_and_keep_no_private_alias():
    names = method_names(ENGINE.read_text(encoding="utf-8"))
    assert set(SHARED) <= names
    assert not {f"_{name}" for name in SHARED} & names
