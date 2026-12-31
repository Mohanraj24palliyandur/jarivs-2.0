"""
Dependency-free test runner for J.A.R.V.I.S.

The suite is written for pytest, but this machine may not have network access to
install it.  This runner implements the small subset of pytest the tests use
(fixtures, ``tmp_path``, ``monkeypatch``, ``mark.parametrize``) so the suite can
always be executed:

    python tests/run_tests.py            # run everything
    python tests/run_tests.py memory     # only modules whose name contains "memory"

When pytest *is* installed, prefer ``python -m pytest tests``.
"""

from __future__ import annotations

import importlib
import inspect
import os
import sys
import traceback
import types
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = TESTS_DIR.parent

for entry in (str(PROJECT_ROOT), str(TESTS_DIR)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from _tmpdirs import cleanup, make_temp_dir  # noqa: E402


# --------------------------------------------------------------------------- #
# Minimal `pytest` stand-in
# --------------------------------------------------------------------------- #
class _Skipped(Exception):
    pass


class _Parametrize:
    def __init__(self, argnames, argvalues):
        self.argnames = argnames
        self.argvalues = argvalues


class _Mark:
    @staticmethod
    def parametrize(argnames, argvalues, **_kwargs):
        def decorator(function):
            function._parametrize = _Parametrize(argnames, argvalues)
            return function

        return decorator

    @staticmethod
    def skip(_reason=""):
        def decorator(function):
            function._skip = True
            return function

        return decorator


class _Fixture:
    def __init__(self, function, autouse=False, scope="function"):
        self.function = function
        self.autouse = autouse
        self.scope = scope
        self.name = function.__name__


def _fixture(*args, **kwargs):
    """Support both @pytest.fixture and @pytest.fixture(scope='session')."""
    if len(args) == 1 and callable(args[0]) and not kwargs:
        return _Fixture(args[0])

    def decorator(function):
        return _Fixture(
            function,
            autouse=kwargs.get("autouse", False),
            scope=kwargs.get("scope", "function"),
        )

    return decorator


class _Raises:
    def __init__(self, expected):
        self.expected = expected
        self.value = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            raise AssertionError(f"DID NOT RAISE {self.expected}")
        if not issubclass(exc_type, self.expected):
            return False
        self.value = exc
        return True


def _install_pytest_shim() -> None:
    if "pytest" in sys.modules:
        return
    shim = types.ModuleType("pytest")
    shim.fixture = _fixture
    shim.mark = _Mark()
    shim.raises = lambda expected, **_kw: _Raises(expected)
    shim.approx = lambda value, **_kw: value

    def _skip(reason=""):
        raise _Skipped(reason)

    shim.skip = _skip
    sys.modules["pytest"] = shim


class MonkeyPatch:
    """Small subset of pytest's monkeypatch."""

    def __init__(self):
        self._undo = []

    def setattr(self, target, name, value):
        self._undo.append((target, name, getattr(target, name, None), hasattr(target, name)))
        setattr(target, name, value)

    def setenv(self, name, value):
        self._undo.append((os.environ, name, os.environ.get(name), name in os.environ))
        os.environ[name] = value

    def delenv(self, name, raising=True):
        self.setenv(name, "")
        os.environ.pop(name, None)

    def undo(self):
        for target, name, old, existed in reversed(self._undo):
            if existed:
                setattr(target, name, old)
            else:
                try:
                    delattr(target, name)
                except AttributeError:
                    pass
        self._undo.clear()


# --------------------------------------------------------------------------- #
# Fixture resolution
# --------------------------------------------------------------------------- #
class _CaseContext:
    """Per-test resources: temporary directories and monkeypatch handles."""

    def __init__(self):
        self.temp_dirs = []
        self.monkeypatches = []

    def tmp_path(self) -> Path:
        path = make_temp_dir("jarvis-tmp-")
        self.temp_dirs.append(path)
        return path

    def monkeypatch(self) -> MonkeyPatch:
        patch = MonkeyPatch()
        self.monkeypatches.append(patch)
        return patch

    def cleanup(self) -> None:
        for patch in reversed(self.monkeypatches):
            patch.undo()
        for path in self.temp_dirs:
            cleanup(path)
        self.temp_dirs.clear()
        self.monkeypatches.clear()


def _collect_fixtures(module) -> dict:
    return {name: obj for name, obj in vars(module).items() if isinstance(obj, _Fixture)}


def _resolve(name: str, fixtures: dict, cache: dict, context: _CaseContext):
    """Resolve one argument name to a value."""
    if name in cache:
        return cache[name]
    if name in fixtures:
        fixture = fixtures[name]
        value = _invoke(fixture.function, fixtures, cache, context)
        cache[name] = value
        return value
    if name == "tmp_path":
        return context.tmp_path()
    if name == "monkeypatch":
        return context.monkeypatch()
    raise RuntimeError(f"No fixture or builtin named {name!r}")


def _invoke(function, fixtures: dict, cache: dict, context: _CaseContext):
    kwargs = {}
    for parameter in inspect.signature(function).parameters:
        kwargs[parameter] = _resolve(parameter, fixtures, cache, context)
    return function(**kwargs)


def _expand_parametrize(function):
    """Yield dicts of extra kwargs, one per parametrised case."""
    parametrize = getattr(function, "_parametrize", None)
    if parametrize is None:
        yield {}
        return

    argnames = parametrize.argnames
    if isinstance(argnames, str):
        argnames = [name.strip() for name in argnames.split(",")]

    for values in parametrize.argvalues:
        if len(argnames) == 1:
            values = (values,)
        yield dict(zip(argnames, values))


# --------------------------------------------------------------------------- #
# Runner
# --------------------------------------------------------------------------- #
def run(module_filter: str | None = None) -> int:
    _install_pytest_shim()
    os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")

    import conftest

    conftest_fixtures = _collect_fixtures(conftest)

    # Session-scoped fixtures are built once, then shared.
    session_cache: dict = {}
    session_context = _CaseContext()
    for fixture in conftest_fixtures.values():
        if fixture.autouse and fixture.scope == "session":
            try:
                session_cache[fixture.name] = _invoke(
                    fixture.function, conftest_fixtures, session_cache, session_context
                )
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    passed = failed = skipped = 0
    failures = []

    for path in sorted(TESTS_DIR.glob("test_*.py")):
        if module_filter and module_filter.lower() not in path.stem.lower():
            continue

        try:
            module = importlib.import_module(path.stem)
        except Exception:  # noqa: BLE001
            failed += 1
            failures.append((path.stem, traceback.format_exc()))
            continue

        fixtures = {**conftest_fixtures, **_collect_fixtures(module)}

        for name, function in sorted(vars(module).items()):
            if not (name.startswith("test_") and callable(function)):
                continue
            if getattr(function, "_skip", False):
                skipped += 1
                continue

            for case in _expand_parametrize(function):
                label = f"{path.stem}::{name}"
                if case:
                    label += "[" + "-".join(str(value)[:22] for value in case.values()) + "]"

                context = _CaseContext()
                cache = dict(session_cache)
                kwargs = dict(case)

                try:
                    for parameter in inspect.signature(function).parameters:
                        if parameter not in kwargs:
                            kwargs[parameter] = _resolve(parameter, fixtures, cache, context)

                    function(**kwargs)
                    passed += 1
                    print(f"  PASS  {label}")
                except _Skipped:
                    skipped += 1
                    print(f"  SKIP  {label}")
                except Exception:  # noqa: BLE001
                    failed += 1
                    failures.append((label, traceback.format_exc()))
                    print(f"  FAIL  {label}")
                finally:
                    context.cleanup()

    print("\n" + "=" * 60)
    for label, trace in failures:
        print(f"\n--- {label} ---")
        print(trace.rstrip())
    print("=" * 60)
    print(f"RESULT: {passed} passed, {failed} failed, {skipped} skipped")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(run(sys.argv[1] if len(sys.argv) > 1 else None))
