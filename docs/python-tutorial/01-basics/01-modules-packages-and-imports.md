# Modules, packages, and imports

A **module** is one `.py` file. A **package** is a folder of modules that Python can import. SIS is one package named `sis`, living under `src/sis/`.

## The `src` layout

Application code is not at the repository root. It sits in `src/sis/`. The packaging config tells the build backend to look there:

```39:40:pyproject.toml
[tool.hatch.build.targets.wheel]
packages = ["src/sis"]
```

`packages = ["src/sis"]` means: when someone installs this project, the importable package is `sis`, taken from `src/sis`. Tests and scripts import `from sis.config import Settings` rather than `from src.sis.config`.

The project also pins the language version:

```6:6:pyproject.toml
requires-python = ">=3.12"
```

and records the interpreter in `.python-version` (`3.12.10`). You will see 3.12 syntax throughout, including `list[str]` instead of `List[str]`.

## `__init__.py` makes a folder a package

```1:3:src/sis/__init__.py
"""Service Impact Store package."""

__version__ = "0.1.0"
```

The docstring is the package's short description. `__version__` is a normal module-level name. The smoke test imports it:

```1:5:tests/test_skeleton.py
from sis import __version__


def test_package_imports() -> None:
    assert __version__ == "0.1.0"
```

Some package markers are empty files, for example `src/sis/api/__init__.py` and `src/sis/graph/__init__.py`. An empty `__init__.py` still marks the folder as a package, so `import sis.api.app` works.

## Re-exports

`src/sis/models/__init__.py` imports names from sibling modules and lists them in `__all__`. That lets other files write `from sis.models import EntityDocument` instead of `from sis.models.entity import EntityDocument`.

```1:12:src/sis/models/__init__.py
"""Re-export all domain models."""

from sis.models.common import (
    LEVEL_ORDER,
    EdgeType,
    EntityLevel,
    RedundancyMode,
    RuntimeRole,
    Severity,
    SourceRef,
    utc_now,
)
```

`__all__` (lines 66–117 of the same file) is the public list. Tools and `from sis.models import *` use it. Everyday code in this repo usually imports the names it needs explicitly.

## Import styles you will see

Absolute imports from the package root are the house style:

```11:13:src/sis/db.py
from pymongo.operations import IndexModel, SearchIndexModel

from sis.config import Settings
```

Standard library first, then third-party, then `sis.*`. Ruff's `I` rule (isort) enforces that grouping; see [03-advanced/10-packaging-and-tooling.md](../03-advanced/10-packaging-and-tooling.md).

Almost every module starts with:

```3:3:src/sis/config.py
from __future__ import annotations
```

That future import postpones evaluation of annotations. It is why a function can mention a type that is only imported for type checkers, and why quotes around annotations are rarely needed. Details are in [08-type-hints-basics.md](08-type-hints-basics.md).

Relative imports (`from .common import utc_now`) are not used. Absolute `sis.` imports keep paths stable when files move.

## Entry points

`pyproject.toml` also registers a console script:

```19:20:pyproject.toml
[project.scripts]
sis-mcp = "sis.mcp.server:main"
```

After install, `sis-mcp` calls `main()` in `src/sis/mcp/server.py`. The worker is started as a module instead: `python -m sis.worker.main`, which runs the block at the bottom of that file:

```186:187:src/sis/worker/main.py
if __name__ == "__main__":
    main()
```

`__name__ == "__main__"` is true only when the file is executed, not when it is imported. That guard keeps `main()` from running during tests that import the module.

## Try this

Open `src/sis/ingestion/runner.py` and list every `from sis...` import. Which packages does the runner depend on? Then read the same list in `src/sis/api/app.py` and notice how the API is a composition root: it imports many packages and wires them together.

Hints: [../exercises.md](../exercises.md#01-basics01-modules-packages-and-imports).

## Further reading

- [Python tutorial: Modules](https://docs.python.org/3/tutorial/modules.html)
- [Python reference: The import system](https://docs.python.org/3/reference/import.html)
- [PEP 8: Imports](https://peps.python.org/pep-0008/#imports)
- [Hatchling: src layout is a packaging convention documented by PyPA](https://packaging.python.org/en/latest/discussions/src-layout-vs-flat-layout/)
- Next: [Functions](02-functions.md)
