"""Data dumps without sensitive values, for bug reports and Home Assistant diagnostics."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence, Set
from dataclasses import Field, fields, is_dataclass
from datetime import date, datetime, time, timedelta
from enum import Enum
from typing import Any, Final

from .schema import _SENSITIVE_FIELD_METADATA

#: Text that replaces the value of each sensitive field.
REDACTED: Final = "**REDACTED**"


def redacted_dump(obj: Any, *, extra_redact: Iterable[str] = ()) -> Any:
    """Converts an object into data that JSON can store, without sensitive values.

    This function also converts all the objects that `obj` contains. A dataclass
    becomes a dict, and the keys are the field names. A `datetime`, `date` or
    `time` becomes an ISO 8601 string. A `timedelta` becomes a number of
    seconds. An `Enum` becomes its value. The function also converts containers
    and dataclasses that are not part of pydrawise. Thus, you can pass your own
    object that contains pydrawise objects, such as the data of a Home Assistant
    coordinator.

    `REDACTED` replaces the value of each sensitive field. The sensitive fields
    identify the account (user ID, customer ID, name and email) or the
    controller (name and hardware serial number). The names and IDs of zones and
    sensors stay in the dump. They help you find the cause of a schedule
    problem, and they do not identify the account.

    This function does not send API requests. It uses only the objects that you
    give to it, so it has no effect on the Hydrawise rate limits.

    :param obj: The object to dump. Usually, this is a `User` or a list of
        `Controller` objects.
    :param extra_redact: Names of more fields to redact, at all levels of the
        data. For example, `extra_redact=["name"]` redacts every name in the
        dump, and this includes zone and sensor names.
    :rtype: A value that JSON can store. A dataclass or mapping becomes a dict.
        Any other container becomes a list. All other values become a string,
        number, boolean or None.
    """
    return _dump(obj, frozenset(extra_redact))


def _dump(obj: Any, redact: frozenset[str]) -> Any:
    """Does the work of `redacted_dump`, and calls itself for nested objects.

    :meta private:
    """
    if obj is None or isinstance(obj, bool | int | float | str):
        return obj
    if isinstance(obj, Enum):
        return _dump(obj.value, redact)
    if isinstance(obj, datetime | date | time):
        return obj.isoformat()
    if isinstance(obj, timedelta):
        return obj.total_seconds()
    if is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: _dump_field(obj, f, redact) for f in fields(obj)}
    if isinstance(obj, Mapping):
        return _dump_mapping(obj, redact)
    if isinstance(obj, Sequence | Set):
        return [_dump(item, redact) for item in obj]
    # pydrawise does not know this type. People read the dump, so write a
    # description of the value. Do not cause an error.
    return str(obj)


def _dump_mapping(obj: Mapping[Any, Any], redact: frozenset[str]) -> dict[Any, Any]:
    """Dumps a mapping, and redacts the values of the keys in `redact`.

    `extra_redact` contains field names, but it also applies to the keys of a
    mapping. This is necessary for raw JSON, such as the data from
    `legacy.LegacyHydrawise`. Raw JSON has no dataclass fields, so nothing marks
    its sensitive values.

    :meta private:
    """
    ret = {}
    for key, value in obj.items():
        dumped_key = _dump_key(key, redact)
        ret[dumped_key] = REDACTED if dumped_key in redact else _dump(value, redact)
    return ret


def _dump_field(obj: Any, f: Field[Any], redact: frozenset[str]) -> Any:
    """Dumps one dataclass field, and redacts it if it is sensitive.

    If a sensitive field is None, it stays None and does not become `REDACTED`.
    This shows that the API sent no value, and it does not show private data.

    :meta private:
    """
    value = getattr(obj, f.name)
    if value is None:
        return None
    if f.metadata.get(_SENSITIVE_FIELD_METADATA) or f.name in redact:
        return REDACTED
    return _dump(value, redact)


def _dump_key(key: Any, redact: frozenset[str]) -> str | int | float | bool | None:
    """Dumps a mapping key. JSON permits only simple values as keys.

    :meta private:
    """
    dumped = _dump(key, redact)
    if dumped is None or isinstance(dumped, bool | int | float | str):
        return dumped
    return str(dumped)
