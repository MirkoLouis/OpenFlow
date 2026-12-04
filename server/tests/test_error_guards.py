"""Guards for raw string codes and non-taxonomy raises in the backend, plus CLI mapping."""

import ast
from pathlib import Path

import pytest
from typer.testing import CliRunner

from openflow.cli import app
from openflow.core import error_catalog
from openflow.core.error_catalog import AREAS, CATALOG, ErrorSpec
from openflow.core.errors import spec_for_status

PACKAGE_ROOT = Path(__file__).resolve().parent.parent / "openflow"
# Directories (and the CLI module) whose raises must stay inside the taxonomy.
RAISE_SCOPES = ("services", "api", "repositories", "core", "cli.py")
CATALOG_MODULE = PACKAGE_ROOT / "core" / "error_catalog.py"


def parse_file(path: Path) -> ast.Module:
    """Parse one source file."""
    return ast.parse(path.read_text(), filename=str(path))


def package_files() -> list[Path]:
    """Every python file of the openflow package."""
    return sorted(PACKAGE_ROOT.rglob("*.py"))


def raise_scope_files() -> list[Path]:
    """The python files whose raise statements the taxonomy guard covers."""
    files: list[Path] = []
    # A scope is either a directory (recursive) or a single module.
    for scope in RAISE_SCOPES:
        target = PACKAGE_ROOT / scope
        files.extend(sorted(target.rglob("*.py")) if target.is_dir() else [target])
    return files


def called_name(node: ast.expr) -> str | None:
    """The last identifier of a call target (`f` for `f()` and `mod.f()`), else None."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def is_error_catalog_attribute(node: ast.expr) -> bool:
    """True for `error_catalog.<NAME>`."""
    return (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "error_catalog"
    )


def annotation_name(annotation: ast.expr | None) -> str | None:
    """The last identifier of a return annotation (`AppError`, `typer.Exit`), else None."""
    if annotation is None:
        return None
    return called_name(annotation)


def taxonomy_helper_names(files: list[Path]) -> set[str]:
    """Names of functions annotated `-> AppError` or `-> typer.Exit`: callers raise their result."""
    names: set[str] = set()
    # Helpers like moves.missing_permission and cli.fail_with return what the caller raises.
    for path in files:
        for node in ast.walk(parse_file(path)):
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            if annotation_name(node.returns) in {"AppError", "Exit"}:
                names.add(node.name)
    return names


def test_no_string_codes_in_app_error_calls() -> None:
    """The first argument of every AppError(...) is a registered spec, never a literal code."""
    offenders: list[str] = []
    for path in package_files():
        for node in ast.walk(parse_file(path)):
            if not isinstance(node, ast.Call) or called_name(node.func) != "AppError":
                continue
            spec_argument = node.args[0] if node.args else None
            # A spec given by keyword is as good as a positional one.
            if spec_argument is None:
                spec_argument = next((kw.value for kw in node.keywords if kw.arg == "spec"), None)
            # Allowed: error_catalog.<NAME>, a variable bound to a spec, or a spec-returning call.
            allowed = spec_argument is not None and (
                is_error_catalog_attribute(spec_argument)
                or isinstance(spec_argument, ast.Name | ast.Call)
            )
            if not allowed:
                offenders.append(f"{path.relative_to(PACKAGE_ROOT)}:{node.lineno}")
    assert not offenders, f"AppError needs an error_catalog spec as first argument: {offenders}"


def is_taxonomy_raise(node: ast.Raise, helpers: set[str]) -> bool:
    """True when the raise is bare, a re-raise of a variable, or raises a taxonomy error."""
    exception = node.exc
    # A bare `raise` re-raises the active exception.
    if exception is None:
        return True
    # `raise await helper(...)` is the same as `raise helper(...)`.
    if isinstance(exception, ast.Await):
        exception = exception.value
    # `raise error` / `raise conflict from error`: a variable, not an exception class.
    if isinstance(exception, ast.Name):
        return not exception.id[:1].isupper()
    if not isinstance(exception, ast.Call):
        return False
    name = called_name(exception.func)
    return name in {"AppError", "Exit"} or name in helpers


def test_no_non_taxonomy_raises() -> None:
    """Only AppError, typer.Exit, AppError helpers and re-raises appear in application code."""
    # The catalog validates its own integrity with ValueError; it cannot import AppError.
    files = [path for path in raise_scope_files() if path != CATALOG_MODULE]
    helpers = taxonomy_helper_names(files)
    offenders: list[str] = []
    for path in files:
        for node in ast.walk(parse_file(path)):
            if isinstance(node, ast.Raise) and not is_taxonomy_raise(node, helpers):
                offenders.append(f"{path.relative_to(PACKAGE_ROOT)}:{node.lineno}")
    assert not offenders, f"raise a catalog AppError instead: {offenders}"


def referenced_spec_constants() -> set[str]:
    """Spec constant names used anywhere in the package outside the catalog module."""
    names: set[str] = set()
    for path in package_files():
        if path == CATALOG_MODULE:
            continue
        for node in ast.walk(parse_file(path)):
            # error_catalog.NAME
            if is_error_catalog_attribute(node):
                assert isinstance(node, ast.Attribute)
                names.add(node.attr)
            # from openflow.core.error_catalog import NAME
            if isinstance(node, ast.ImportFrom) and node.module == "openflow.core.error_catalog":
                names.update(alias.name for alias in node.names)
    return names


def test_every_catalog_spec_is_used() -> None:
    """No dead codes: each spec is referenced (the status mapping references the http.* ones)."""
    constants = {
        name: value for name, value in vars(error_catalog).items() if isinstance(value, ErrorSpec)
    }
    unused = sorted(set(constants) - referenced_spec_constants())
    assert not unused, f"unused catalog specs: {unused}"


def test_catalog_modules_are_known_areas() -> None:
    """Every spec's module is one of the areas declared in the catalog."""
    unknown = sorted(spec.code for spec in CATALOG.values() if spec.module not in AREAS)
    assert not unknown, f"specs with an undeclared module: {unknown}"


def test_every_http_status_maps_to_a_registered_spec() -> None:
    """Whatever status Starlette raises, the resulting spec is the registered one."""
    for status_code in range(100, 600):
        spec = spec_for_status(status_code)
        assert CATALOG[spec.code] is spec, status_code


def test_cli_error_format_and_exit_code(cli_database_env: None) -> None:
    """A second seed-demo prints `Error [demo.exists]: ...` and exits 5 (conflict)."""
    runner = CliRunner()
    first = runner.invoke(app, ["seed-demo"])
    assert first.exit_code == 0, first.output
    second = runner.invoke(app, ["seed-demo"])
    assert second.exit_code == 5
    assert second.stderr.startswith("Error [demo.exists]:")
    assert "Traceback" not in second.stdout and "Traceback" not in second.stderr.splitlines()[0]


def test_cli_database_unreachable_exit_6(monkeypatch: pytest.MonkeyPatch) -> None:
    """A closed database port is dependency.database_unavailable and exit 6, no traceback."""
    monkeypatch.setenv(
        "MIGRATION_DATABASE_URL", "postgresql+psycopg://u:p@127.0.0.1:1/openflow_test"
    )
    result = CliRunner().invoke(app, ["seed-demo"])
    assert result.exit_code == 6
    assert result.stderr.startswith("Error [dependency.database_unavailable]:")
    assert "Traceback" not in result.stdout
    assert "Traceback" not in result.stderr.splitlines()[0]
