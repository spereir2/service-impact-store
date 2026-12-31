# Packaging and tooling

SIS is a Python 3.12 project managed with **uv**, linted with **Ruff**, and type-checked with **mypy** in strict mode. This chapter is about the files that make those tools work.

## `pyproject.toml`

```1:6:pyproject.toml
[project]
name = "service-impact-store"
version = "0.1.0"
description = "Prototype telecom Service Impact Store: three-zone MongoDB assurance graph, multi-engine SIA projections, outage event envelopes, freshness guarantees, and RAG estimation."
readme = "README.md"
requires-python = ">=3.12"
```

Runtime dependencies include FastAPI, httpx, mcp, numpy, prometheus-client, pydantic, pydantic-settings, pymongo, and uvicorn.

Optional extras:

```22:24:pyproject.toml
[project.optional-dependencies]
voyage = ["voyageai>=0.3.0"]
local-embed = ["sentence-transformers>=3.0.0"]
```

Install them with `uv sync --extra voyage` or `uv sync --extra local-embed`. The default hash embedder needs neither.

Development tools live in a dependency group:

```26:33:pyproject.toml
[dependency-groups]
dev = [
    "mypy>=1.14.0",
    "pytest>=8.3.0",
    "pytest-asyncio>=0.25.0",
    "ruff>=0.9.0",
    "testcontainers>=4.9.0",
]
```

## uv

`uv.lock` pins exact versions. Typical commands from the root README:

```bash
uv sync
uv run ruff check
uv run mypy src
uv run pytest
```

`uv run` executes inside the project environment. `uv sync --frozen --no-dev` in the Dockerfile installs from the lockfile without resolving anew and without dev tools.

## Ruff

```48:54:pyproject.toml
[tool.ruff]
target-version = "py312"
line-length = 100
src = ["src", "tests"]

[tool.ruff.lint]
select = ["E", "F", "I", "UP", "B", "SIM"]
```

Selected rule families:

- `E` / `F` — pycodestyle errors and Pyflakes.
- `I` — import sorting.
- `UP` — pyupgrade, keeping syntax current for 3.12.
- `B` — flake8-bugbear.
- `SIM` — flake8-simplify.

## mypy

```59:64:pyproject.toml
[tool.mypy]
python_version = "3.12"
strict = true
mypy_path = "src"
packages = ["sis"]
warn_unused_ignores = true
```

Strict mode turns on a bundle of checks, including disallowing untyped function definitions. `mypy_path = "src"` matches the src layout.

Some third-party packages lack complete stubs. Those modules are allowed to miss imports:

```66:68:pyproject.toml
[[tool.mypy.overrides]]
module = ["pymongo.*", "bson.*", "testcontainers.*", "voyageai.*", "sentence_transformers.*", "mcp.*"]
ignore_missing_imports = true
```

## `py.typed`

`src/sis/py.typed` is an empty marker file. [PEP 561](https://peps.python.org/pep-0561/) says a package that ships this file is declaring that its inline type hints are meant for checkers. Downstream users of `sis` can then type-check against it.

## Hatchling

```35:40:pyproject.toml
[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/sis"]
```

The build backend packages `src/sis` into a wheel. You rarely invoke it by hand; `uv sync` installs the project in editable form for local work.

## Try this

Run `uv run ruff check` and `uv run mypy src`. Then open `pyproject.toml` and explain why `mypy src` is enough to type-check the package, given `packages = ["sis"]` and `mypy_path = "src"`.

Hints: [../exercises.md](../exercises.md#03-advanced10-packaging-and-tooling).

## Further reading

- [uv documentation](https://docs.astral.sh/uv/)
- [Ruff documentation](https://docs.astral.sh/ruff/)
- [mypy strict mode](https://mypy.readthedocs.io/en/stable/existing_code.html#introduce-strict-optional-and-other-strictness-flags)
- [PEP 561: Distributing and packaging type information](https://peps.python.org/pep-0561/)
- [pyproject.toml specification](https://packaging.python.org/en/latest/specifications/pyproject-toml/)
- Next: [Docker and Compose](11-docker-and-compose.md)
