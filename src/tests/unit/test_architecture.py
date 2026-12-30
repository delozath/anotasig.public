"""Reglas ejecutables de dependencia para la arquitectura hexagonal."""

import ast
from pathlib import Path


SOURCE = Path(__file__).parents[2] / "anotasig"


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            prefix = "." * node.level
            imported.add(prefix + (node.module or ""))
    return imported


def _core_files() -> tuple[Path, ...]:
    packages = tuple(
        (SOURCE / name).rglob("*.py")
        for name in ("domain", "ports", "application")
    )
    package_files = tuple(path for paths in packages for path in paths)
    return package_files


def test_core_and_ports_do_not_import_qt_or_concrete_adapters():
    forbidden = (
        "PyQt6",
        "anotasig.adapters",
        "anotasig.qt_",
        ".adapters",
        ".qt_",
    )
    violations = []
    for path in _core_files():
        for imported in _imports(path):
            if imported.startswith(forbidden):
                violations.append(f"{path.relative_to(SOURCE)} -> {imported}")
    assert violations == []


def test_qt_uses_annotation_input_port_not_storage_or_transactions():
    qt_app = SOURCE / "adapters" / "inbound" / "qt" / "app.py"
    imports = _imports(qt_app)
    assert "anotasig.application.active_annotations" not in imports
    assert "anotasig.application.marker_definition_transactions" not in imports
    assert "anotasig.ports.annotation_storage" not in imports

    tree = ast.parse(qt_app.read_text(encoding="utf-8"), filename=str(qt_app))
    window = next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "StudyAppWindow"
    )
    constructor = next(
        node
        for node in window.body
        if isinstance(node, ast.FunctionDef) and node.name == "__init__"
    )
    argument_names = [argument.arg for argument in constructor.args.args]
    assert "annotation_application" in argument_names
    assert "annotation_storage" not in argument_names

    class_source = ast.get_source_segment(
        qt_app.read_text(encoding="utf-8"), window
    )
    assert class_source is not None
    for forbidden_name in (
        "AnnotationStorage",
        "_annotation_storage",
        "activate_annotations",
        "apply_marker_definition_transaction",
        "apply_marker_definition_create_transaction",
    ):
        assert forbidden_name not in class_source


def test_marker_panel_imports_commands_from_the_input_port():
    marker_types = SOURCE / "adapters" / "inbound" / "qt" / "marker_types.py"
    imports = _imports(marker_types)
    assert "anotasig.ports.annotation_application" in imports
    assert "anotasig.application.marker_definition_transactions" not in imports


def test_root_contains_only_bootstrap_and_thin_qt_launchers():
    expected = {
        "__init__.py",
        "__main__.py",
        "qt_app.py",
        "qt_shell.py",
        "qt_study_view.py",
        "qt_viewer.py",
    }
    assert {path.name for path in SOURCE.glob("*.py")} == expected

    launchers = {
        "qt_app.py": "anotasig.adapters.inbound.qt.app",
        "qt_shell.py": "anotasig.adapters.inbound.qt.shell",
        "qt_study_view.py": "anotasig.adapters.inbound.qt.study_view",
        "qt_viewer.py": "anotasig.adapters.inbound.qt.viewer",
    }
    for filename, target in launchers.items():
        path = SOURCE / filename
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        definitions = tuple(
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        )
        assert definitions == ()
        imports = tuple(
            node
            for node in tree.body
            if isinstance(node, ast.ImportFrom)
        )
        assert len(imports) == 1
        assert imports[0].module == target
        assert [(alias.name, alias.asname) for alias in imports[0].names] == [
            ("main", None)
        ]


def test_application_and_qt_implementations_live_in_their_hexagonal_packages():
    application = SOURCE / "application"
    assert {path.name for path in application.glob("*.py")} == {
        "__init__.py",
        "active_annotations.py",
        "annotation_application.py",
        "annotation_transactions.py",
        "marker_definition_templates.py",
        "marker_definition_transactions.py",
        "opening.py",
    }

    qt = SOURCE / "adapters" / "inbound" / "qt"
    assert {path.name for path in qt.glob("*.py")} == {
        "__init__.py",
            "app.py",
            "interval_editor.py",
            "marker_types.py",
        "render_cache.py",
        "channel_visibility_dialog.py",
        "shell.py",
        "study_view.py",
        "viewer.py",
    }
