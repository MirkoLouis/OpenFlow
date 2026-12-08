"""Guards for raw string codes and non-taxonomy raises in the backend, plus CLI mapping.

The guards are static (AST) checks with known bypasses: a string held in a variable and passed
to `AppError(code_variable)` counts as a spec variable, and re-raising a lowercase variable
(`raise error`) is allowed whatever it holds. Review catches those; the meta-tests below prove
the guards fire on the direct violations they are meant to stop.
"""

import ast
import json
import typing
from pathlib import Path

import pytest
from sqlalchemy.exc import DataError, ProgrammingError
from typer.testing import CliRunner

import openflow.cli
from openflow.cli import EXIT_CODES, app
from openflow.core import error_catalog
from openflow.core.error_catalog import AREAS, CATALOG, ErrorKind, ErrorSpec
from openflow.core.errors import as_app_error, spec_for_status

PACKAGE_ROOT = Path(__file__).resolve().parent.parent / "openflow"
# Directories (and the CLI module) whose raises must stay inside the taxonomy.
RAISE_SCOPES = ("services", "api", "repositories", "core", "worker", "cli.py")
CATALOG_MODULE = PACKAGE_ROOT / "core" / "error_catalog.py"
# Raises outside the taxonomy that are deliberate: (path, enclosing function, exception name).
# test_noop.run raises RuntimeError on request to exercise the worker's unexpected-error path.
ALLOWED_RAISES = (("worker/test_noop.py", "run", "RuntimeError"),)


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


def string_code_offenders(source: str, path: str) -> list[str]:
    """`path:line` of AppError(...) calls in the source whose first argument is not a spec."""
    offenders: list[str] = []
    for node in ast.walk(ast.parse(source, filename=path)):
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
            offenders.append(f"{path}:{node.lineno}")
    return offenders


def test_no_string_codes_in_app_error_calls() -> None:
    """The first argument of every AppError(...) is a registered spec, never a literal code."""
    assert package_files(), "no package files scanned"
    offenders: list[str] = []
    for path in package_files():
        offenders.extend(
            string_code_offenders(path.read_text(), str(path.relative_to(PACKAGE_ROOT)))
        )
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


def raise_offenders(source: str, path: str, helpers: set[str]) -> list[str]:
    """`path:line` of raise statements in the source that are outside the taxonomy."""
    return [
        f"{path}:{node.lineno}"
        for node in ast.walk(ast.parse(source, filename=path))
        if isinstance(node, ast.Raise) and not is_taxonomy_raise(node, helpers)
    ]


def allowed_raise_lines(source: str, path: str) -> set[int]:
    """Line numbers of the allowlisted raises (exact file, function and exception) in the source."""
    lines: set[int] = set()
    # Only raises of the named exception inside the named function qualify.
    for allowed_path, function_name, exception_name in ALLOWED_RAISES:
        if allowed_path != path:
            continue
        for function in ast.walk(ast.parse(source, filename=path)):
            if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            if function.name != function_name:
                continue
            lines.update(
                node.lineno
                for node in ast.walk(function)
                if isinstance(node, ast.Raise)
                and isinstance(node.exc, ast.Call)
                and called_name(node.exc.func) == exception_name
            )
    return lines


def test_allowed_raises_still_exist() -> None:
    """Each allowlist entry matches a real raise, so the entry cannot go stale."""
    for allowed_path, function_name, exception_name in ALLOWED_RAISES:
        source = (PACKAGE_ROOT / allowed_path).read_text()
        assert allowed_raise_lines(source, allowed_path), (function_name, exception_name)


def test_no_non_taxonomy_raises() -> None:
    """Only AppError, typer.Exit, AppError helpers and re-raises appear in application code."""
    # The catalog validates its own integrity with ValueError; it cannot import AppError.
    files = [path for path in raise_scope_files() if path != CATALOG_MODULE]
    helpers = taxonomy_helper_names(files)
    offenders: list[str] = []
    for path in files:
        relative = str(path.relative_to(PACKAGE_ROOT))
        allowed = allowed_raise_lines(path.read_text(), relative)
        offenders.extend(
            offender
            for offender in raise_offenders(path.read_text(), relative, helpers)
            if int(offender.rsplit(":", 1)[1]) not in allowed
        )
    assert not offenders, f"raise a catalog AppError instead: {offenders}"


@pytest.mark.parametrize("scope", RAISE_SCOPES)
def test_guard_scope_scans_a_non_empty_file_set(scope: str) -> None:
    """Each raise scope contributes files, so the guard cannot pass vacuously."""
    scanned = [
        path for path in raise_scope_files() if scope in path.relative_to(PACKAGE_ROOT).parts
    ]
    assert scanned, scope


def test_string_code_guard_fires_on_a_planted_snippet() -> None:
    """A literal code in AppError(...) is reported, a catalog spec is not."""
    assert string_code_offenders('raise AppError("some.code", "m")', "planted.py") == [
        "planted.py:1"
    ]
    assert string_code_offenders("raise AppError(error_catalog.MOVE_GATE_FAILED)", "ok.py") == []


def test_raise_guard_fires_on_planted_snippets() -> None:
    """A builtin exception raise is reported; taxonomy raises and re-raises are not."""
    bad = "def f():\n    raise ValueError('x')\n"
    good = (
        "def f():\n    raise AppError(error_catalog.MOVE_GATE_FAILED)\n"
        "def g():\n    try:\n        pass\n    except Exception as error:\n        raise error\n"
    )
    assert raise_offenders(bad, "planted.py", set()) == ["planted.py:2"]
    assert raise_offenders(good, "ok.py", set()) == []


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


# Specs registered ahead of the code that raises them (slice 3c, Tasks 3-5). Remove each
# name here as it gets referenced; the test below fails once an entry is no longer needed.
PENDING_SPECS: frozenset[str] = frozenset(
    {
        "EMAIL_NO_RECIPIENT",
        "EMAIL_TEMPLATE_MISSING",
        "EMAIL_TEMPLATE_ERROR",
        "DEPENDENCY_SMTP_UNAVAILABLE",
        "DEPENDENCY_SMTP_REJECTED",
        "DEPENDENCY_EMAIL_API_UNAVAILABLE",
        "DEPENDENCY_EMAIL_API_TIMEOUT",
    }
)

# Specs emitted by SQL, never referenced from Python: the claim function in migration 0003
# writes the background_job.lease_expired error itself.
DB_ONLY_SPECS = frozenset({"BACKGROUND_JOB_LEASE_EXPIRED"})


def test_every_catalog_spec_is_used() -> None:
    """No dead codes: each spec is referenced (the status mapping references the http.* ones)."""
    constants = {
        name: value for name, value in vars(error_catalog).items() if isinstance(value, ErrorSpec)
    }
    referenced = referenced_spec_constants()
    unused = sorted(set(constants) - referenced - PENDING_SPECS - DB_ONLY_SPECS)
    assert not unused, f"unused catalog specs: {unused}"
    # A pending entry that is now referenced (or no longer exists) must be dropped from the list.
    allowlisted = PENDING_SPECS | DB_ONLY_SPECS
    stale = sorted(allowlisted & referenced | allowlisted - constants.keys())
    assert not stale, f"stale PENDING_SPECS/DB_ONLY_SPECS entries: {stale}"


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


def app_error_lines(stderr: str) -> list[dict[str, object]]:
    """The JSON log lines of a CLI run's stderr that are app_error events."""
    events: list[dict[str, object]] = []
    for line in stderr.splitlines():
        if not line.startswith("{"):
            continue
        event = json.loads(line)
        if event.get("event") == "app_error":
            events.append(event)
    return events


def test_cli_unexpected_failure_is_logged_with_origin(
    cli_database_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unexpected exception logs one JSON app_error on stderr; the Error line stays short."""

    async def explode(*args: object, **kwargs: object) -> None:
        """Stand in for the seeding service failing in an unforeseen way."""
        raise RuntimeError("secret detail postgresql://user:pw@host/db")

    monkeypatch.setattr(openflow.cli, "seed_demo", explode)
    result = CliRunner().invoke(app, ["seed-demo"])
    assert result.exit_code == 1
    assert result.stdout == ""
    lines = app_error_lines(result.stderr)
    assert len(lines) == 1
    event = lines[0]
    assert event["code"] == "internal.unexpected" and event["level"] == "error"
    assert event["origin_function"] == "openflow.cli.seed_demo_in_database"
    assert event["request_id"] is None and event["org_id"] is None
    assert "RuntimeError" in str(event["exception"])
    error_line = next(line for line in result.stderr.splitlines() if line.startswith("Error ["))
    assert error_line == "Error [internal.unexpected]: Internal server error (RuntimeError)"
    assert "Traceback" not in error_line and "secret" not in error_line


@pytest.mark.parametrize("error_type", [ProgrammingError, DataError])
def test_cli_non_connectivity_database_errors_are_internal(
    cli_database_env: None, monkeypatch: pytest.MonkeyPatch, error_type: type[Exception]
) -> None:
    """In a CLI command, non-connectivity database errors are internal.unexpected, exit 1."""

    async def fail(*args: object, **kwargs: object) -> None:
        """Stand in for a query that the database rejected as a defect."""
        raise error_type("SELECT 1", {}, Exception("boom"))

    monkeypatch.setattr(openflow.cli, "seed_demo", fail)
    result = CliRunner().invoke(app, ["seed-demo"])
    assert result.exit_code == 1
    assert result.stderr.startswith("Error [internal.unexpected]:")
    assert as_app_error(error_type("SELECT 1", {}, Exception("x"))).code == "internal.unexpected"


@pytest.mark.parametrize(
    ("kind", "exit_code"),
    [
        ("validation", 2),
        ("not_found", 3),
        ("permission", 4),
        ("conflict", 5),
        ("dependency", 6),
        ("rate_limited", 7),
        ("internal", 1),
    ],
)
def test_every_error_kind_has_the_documented_exit_code(kind: ErrorKind, exit_code: int) -> None:
    """EXIT_CODES gives each kind its documented code."""
    assert EXIT_CODES[kind] == exit_code


def test_exit_code_table_covers_exactly_the_error_kinds() -> None:
    """No kind lacks an exit code and none is stale."""
    assert set(EXIT_CODES) == set(typing.get_args(ErrorKind))
