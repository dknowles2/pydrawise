# AGENTS.md

This file tells AI coding agents (Claude Code, Codex, Cursor, etc.) how to work with the code in
this repository.

## What this is

Pydrawise is an async Python 3 library for the Hydrawise sprinkler controller API. It has no
official relationship with Hydrawise or Hunter. It requires Python 3.11 or later.

## Commands

Use `uv` to manage the dependencies. `pytest`, `ruff`, `mypy` and `pre-commit` are not dependencies
of the project itself. They are in the `dev` dependency group in `pyproject.toml`. This is the
default group, so `uv sync` and `uv run` install it automatically:

```sh
uv sync
```

Then use these commands:

```sh
uv run pytest                              # all the tests
uv run pytest tests/test_hybrid.py         # one file
uv run pytest tests/test_hybrid.py::test_get_user   # one test
uv run pytest -k throttl                   # tests with this text in the name
uv run pytest --cov --cov-report=term-missing       # with coverage (same as CI)

uv run ruff check .                        # lint (same as CI)
uv run ruff format .                       # format

uv run mypy .                              # check types (same as CI; pydrawise/ and tests/)
```

The mypy configuration is in `[tool.mypy]` in `pyproject.toml`. The rules for the library are more
strict than the rules for the tests. In `pydrawise.*`, every function must have complete type
annotations (`disallow_untyped_defs`). The tests get only the basic checks.

mkdocs and mkdocstrings make the docs from the docstrings (see "Documentation" below):

```sh
uv sync --extra docs
uv run mkdocs build --strict               # fails on all warnings, such as broken cross-references
uv run mkdocs serve                        # local preview
```

`setuptools_scm` generates `pydrawise/_version.py` when you build or install the package. Git ignores
this file. Do not edit it. It is normal that a new checkout does not contain it.

## Writing style

Write docs, docstrings and comments in plain English. For technical text, such as comments, prefer
ASD-STE100 (Simplified Technical English):

- Write short sentences. Put one idea in each sentence.
- Use the active voice and common words.
- Do not use idioms, metaphors or unnecessary jargon.

## Architecture

### Four clients

The abstract class `HydrawiseBase` (`pydrawise/base.py`) defines the shared interface. The three
asynchronous clients implement it:

- `client.Hydrawise` uses the GraphQL API. This is the default client, and it has all the features.
- `hybrid.HybridClient` uses the GraphQL API until its `Throttler` has no tokens left. Then it uses
  the REST API and caches the results. It is for applications that poll frequently, such as Home
  Assistant, and that must stay below the Hydrawise GraphQL rate limits.
- `rest.RestClient` uses only the REST v1 API. This API cannot do everything in `HydrawiseBase`, so
  these methods always `raise NotImplementedError`: `get_controller`, `get_zone`,
  `delete_zone_suspension`, `get_sensors`, `update_master_valve`, `get_water_flow_summary`,
  `get_watering_report`, `get_water_use_summary` and `set_standard_program_days`.

The fourth client, `legacy.LegacyHydrawise`, is synchronous and does not implement `HydrawiseBase`.
It stays compatible with [hydrawiser](https://github.com/ptcryan/hydrawiser). Its properties return
raw REST JSON in dicts, and not the `schema` dataclasses.

Each asynchronous client has a `BaseAuth` class in `auth.py` (`Auth`, `RestAuth` or `HybridAuth`).
This class keeps the credentials and sends the low-level requests.

If you add a method to `HydrawiseBase`, also add it to the three asynchronous clients. If a client
cannot support the method, raise `NotImplementedError` there. For an example, search for
`get_sensors` in `base.py`, `client.py`, `hybrid.py` and `rest.py`.

### pydantic reads the API data, through a local `@_dataclass`

`schema.py` does not use `dataclasses.dataclass` directly. Each type uses the `@_dataclass` decorator
from that module. This decorator calls `pydantic.dataclasses.dataclass` with a shared configuration:

- `alias_generator=to_camel` reads the camelCase names from the API.
- `validate_by_name` lets the REST code create these types with snake_case keyword arguments.

The result is a real dataclass. Thus, `schema_utils.get_selectors` can read its fields with
`dataclasses.fields`.

You must follow these three rules. If you do not, the code does not work correctly:

- **Use `_optional_field` when the API can send bad data for a field.** The Hydrawise API frequently
  sends `null`, or an object with missing data, where its schema specifies a value. For an
  `_optional_field`, `@_dataclass` catches the `ValidationError`, removes the key, and validates the
  data again. The field then gets its default value. For a plain `field()`, a `null` causes an error.
  `_optional_field` describes the data that the API sends. It does not mean that the Python value can
  be `None`.
- **Use `Annotated` type aliases for fields that need a conversion.** These are `_Minutes`,
  `_Seconds`, `_Timestamp`, `_HourMinute` and `_GqlDateTime`. Do not use field metadata for this. Each
  alias has a `BeforeValidator`, which does not change a value that is already converted. Thus,
  `Zone.from_json` and `Controller.from_json` can give `timedelta` and `datetime` values to the
  constructor.
- **Add a `_WireType` marker if the API sends a GraphQL object but the Python type is native.**
  `_GqlDateTime` has this marker because the GraphQL type `DateTime` is an object and not a scalar.
  `schema_utils._wire_type` reads the marker, and the query then selects `{ value timestamp }`. If you
  forget the marker, the query does not select the sub-fields, and there is no error. A field that
  comes from a scalar does not need the marker.

Union fields keep the order of their declaration. `schema_utils._fields` makes a list and not a set,
because this order sets the order of the inline fragments in the query text. Do not change it to a
set.

### The schema types are for GraphQL and REST

The dataclasses in `schema.py` (`Zone`, `Controller`, `Sensor`, etc.) contain data from GraphQL
responses. `Zone` and `Controller` can also read REST v1 JSON, with their `from_json` and
`update_with_json` methods. Thus, `HybridClient` can add REST data to an object that came from
GraphQL.

`Zone.update_with_json` has a `trust_suspension_sentinel` flag. The REST API sends the same special
value for a suspended zone and for a zone that a rain sensor stops. If a caller already has better
data from GraphQL, it sets the flag to `False`. If it did not, the suspension status could change at
each poll. For more details, see the comment in `Zone.update_with_json`.

`DSL_SCHEMA` is used to build the GraphQL queries. Python creates it at import time from
`hydrawise.graphql`. That file is the correct reference for the types and fields in the API. The
dataclasses in `schema.py` contain only some of them, and we maintain them manually.

### The code generates the GraphQL field selections

`schema_utils.get_selectors()` reads the fields of a dataclass, and makes the list of GraphQL fields
to request. It also does this for nested dataclasses. For a `Union` field, it makes one inline fragment
for each type.

Use the `skip_fields` argument to remove fields that are slow to get. A path with dots, such as
`"zones.past_runs"`, skips a field only in that part of the query (see `parse_skip`).

Thus, the client methods rarely select GraphQL fields manually. If you add a field to a dataclass in
`schema.py`, the queries usually include it automatically, unless it is in `skip_fields`.

### Sensitive fields and diagnostics dumps

`diagnostics.redacted_dump` converts objects into data that JSON can store, for bug reports. We added
it for the Home Assistant [diagnostics
rule](https://developers.home-assistant.io/docs/core/integration-quality-scale/rules/diagnostics).

`schema.py` marks the fields to hide with `_sensitive_field(...)` or
`_optional_field(..., sensitive=True)`. The dump includes all other fields. Thus, if you add a field
that identifies an account or hardware, you must mark it. You do not have to mark a field because it
has a converted type (`timedelta`, `Enum`, etc.). The dump code already converts these types.

The dump hides these fields:

- Account: `User.id`, `User.customer_id`, `User.name` and `User.email`.
- Controller: `Controller.name` and `ControllerHardware.serial_number`.

The dump intentionally shows the names and IDs of zones and sensors, because they help to find the
cause of a schedule problem. To hide them, a caller can use `extra_redact`.

### Mutations

`client.Hydrawise._mutation()` handles the results of all mutations:

- If `status` is `"ERROR"`, it raises `MutationError`.
- If `status` is `"WARNING"`, it writes a debug log message and returns normally.
- If the response is a false value and not a dict, it raises `MutationError`.

New methods that use mutations must call `_mutation()`. Do not write this logic again.

## Documentation

- `docs/index.md` is a symlink to `README.md`. Edit `README.md`.
- The files in `docs/reference/` are short. Each one contains `::: pydrawise.<module>` and a list of
  `filters`, and mkdocstrings adds the docstrings of that module. If you add a public module, also add
  a file for it. `mkdocs build --strict` finds broken links, but it does not find a missing page. Thus,
  look at the navigation menu in the generated docs.
- `docs/usage.md` contains examples that we write manually. No test runs them. If you change a method
  signature, also update the examples.
- For cross-references in the docs, use `[Text][fully.qualified.path]` (mkdocs-autorefs). If the target
  is not in the docs, `mkdocs build --strict` fails. This is how we find spelling errors in the paths.

## Release notes

`.github/workflows/release-drafter.yml` updates the draft release after each push to `main`. It also
runs daily, to add Dependabot auto-merges, which do not start the workflow. The daily run does nothing
if the draft is current.

First, Release Drafter makes a list of the merged pull requests. Then
`scripts/humanize_release_notes.py` asks Claude to write a description from the list and from the pull
request descriptions. Last, Release Drafter saves the description and the list together. Each update
writes the notes again, so manual edits to a draft are lost at the next merge.

The script uses a Claude subscription through the Claude Code CLI, and not an API key. It needs the
repository secret `CLAUDE_CODE_OAUTH_TOKEN`. To make this token, run `claude setup-token`. The token is
valid for one year.

## Testing conventions

- To mock HTTP requests, use `MockServer` in `tests/conftest.py`. This is a real aiohttp `TestServer`,
  and you add the responses to it. Do not use `aioresponses` or `responses`. Use `MockServer` for new
  tests of `Auth`, `RestAuth` and `HybridAuth`.
- `tests/conftest.py` sets the timezone of the test process to UTC (`os.environ["TZ"] = "UTC"`). Some
  tests compare UTC offsets and epoch timestamps that come from datetimes without a timezone. Before
  you remove this setting, make sure that these tests pass on a computer that does not use UTC.
- `pytest-asyncio` runs in `auto` mode (`[tool.pytest.ini_options]` in `pyproject.toml`). Thus,
  `async def test_*` functions do not need the `@pytest.mark.asyncio` marker.
- In CI, the tests fail if the coverage is less than 99% (`--cov-fail-under=99`). The coverage is now
  only a little more than 99%. The coverage does not include `pydrawise/_version.py`, because it is a
  generated file.
