"""Functions that use the GraphQL schema."""

from __future__ import annotations

from collections import namedtuple
from collections.abc import Iterator
from dataclasses import fields, is_dataclass
from functools import cache
from types import NoneType, UnionType
from typing import (
    TYPE_CHECKING,
    Any,
    Union,
    get_args,
    get_origin,
    get_type_hints,
)

from gql.dsl import DSLField, DSLInlineFragment
from pydantic import TypeAdapter

from .schema import DSL_SCHEMA, _graphql_type_name, _WireType

if TYPE_CHECKING:
    from _typeshed import DataclassInstance

#: Field metadata key. A field with this key is not included in GraphQL queries.
SKIP_FIELD_METADATA = "pydrawise_skip_field"


@cache
def _adapter(cls: Any) -> TypeAdapter[Any]:
    """Returns a cached validator for the given type.

    It takes a long time to create a TypeAdapter, because pydantic must build a
    validator. Thus, we do not create a new one for each API response.

    :meta private:
    """
    return TypeAdapter(cls)


def deserialize(cls: Any, payload: Any) -> Any:
    """Converts JSON data from a GraphQL response into Python objects.

    :meta private:
    """
    return _adapter(cls).validate_python(payload)


_Field = namedtuple("_Field", ["name", "types"])


def _wire_type(annotation: Any) -> Any | None:
    """Returns the GraphQL type of an annotation, if it is not the same as the Python type.

    This function also examines the members of a union. For example, the type of
    `ZoneStatus.suspended_until` is `_GqlDateTime | None`, but the query must
    still select the fields of the `DateTime` object.

    :meta private:
    """
    for metadata in getattr(annotation, "__metadata__", ()):
        if isinstance(metadata, _WireType):
            return metadata.graphql_type
    if get_origin(annotation) in (Union, UnionType):
        for arg in get_args(annotation):
            if (found := _wire_type(arg)) is not None:
                return found
    return None


def _fields(
    cls: DataclassInstance | type[DataclassInstance], skip: list[str]
) -> Iterator[_Field]:
    """Returns a _Field object for each field of the given dataclass.

    :meta private:
    """
    hints = get_type_hints(cls)
    # These are the same type hints, but with their Annotated metadata. The
    # metadata contains the GraphQL type of the field.
    annotated_hints = get_type_hints(cls, include_extras=True)
    for f in fields(cls):
        if f.name in skip:
            continue

        if f.metadata.get(SKIP_FIELD_METADATA):
            continue

        if (wire_type := _wire_type(annotated_hints[f.name])) is not None:
            yield _Field(f.name, [wire_type])
            continue

        field_type = hints[f.name]
        origin = get_origin(field_type)

        # `X | Y` and `Union[X, Y]` can have different origins. Before Python 3.14, the
        # origin of `X | Y` is types.UnionType, and the origin of `Union[X, Y]` is
        # typing.Union. schema.py uses both forms. If we examine only typing.Union, the
        # query does not include the sub-fields of some union fields, and there is no
        # error.
        if origin is Union or origin is UnionType:
            # Remove None from Optional fields. Keep the order of the types in the
            # declaration. This order sets the order of the inline fragments, so the
            # query text is always the same.
            field_types = [t for t in get_args(field_type) if t is not NoneType]

            # If this is a union of two or more types, yield all of them.
            if len(field_types) > 1:
                yield _Field(f.name, field_types)
                continue

            # If only one type is left after we remove None, it can still be a list.
            # Continue with the usual steps below.
            [field_type] = field_types
            origin = get_origin(field_type)

        if origin is list:
            # Get the type of the list items. We assume that all items have the same
            # type.
            [field_type] = get_args(field_type)

        yield _Field(f.name, [field_type])


@cache
def _get_selectors_cached(
    cls: type[DataclassInstance],
    skip_fields: tuple[str, ...],
) -> tuple[DSLField, ...]:
    """Does the work of get_selectors, and caches the result.

    skip_fields is a tuple because the LRU cache needs arguments that are
    hashable.

    :meta private:
    """
    ret = []
    skip_now, skip_later = parse_skip(list(skip_fields))
    for f in _fields(cls, skip_now):
        dsl_field = getattr(getattr(DSL_SCHEMA, _graphql_type_name(cls)), f.name)
        if len(f.types) == 1:
            [f_type] = f.types
            if is_dataclass(f_type):
                f_skip = tuple(skip_later.get(f.name, []))
                ret.append(dsl_field.select(*_get_selectors_cached(f_type, f_skip)))  # type: ignore[arg-type]
            else:
                ret.append(dsl_field)
        else:
            # This is a union. Add an inline fragment for each type.
            sel_args = []
            for f_type in f.types:
                if not is_dataclass(f_type):
                    raise NotImplementedError
                sel_args.append(
                    DSLInlineFragment()
                    .on(getattr(DSL_SCHEMA, _graphql_type_name(f_type)))
                    .select(*_get_selectors_cached(f_type, ()))  # type: ignore[arg-type]
                )
            ret.append(dsl_field.select(*sel_args))
    return tuple(ret)


def get_selectors(
    cls: DataclassInstance | type[DataclassInstance],
    skip_fields: list[str] | None = None,
) -> list[DSLField]:
    """Makes the GraphQL selectors for the given dataclass.

    :meta private:
    """
    cls_type = cls if isinstance(cls, type) else type(cls)
    return list(_get_selectors_cached(cls_type, tuple(skip_fields or [])))


def parse_skip(skip: list[str] | None = None) -> tuple[list[str], dict[str, list[str]]]:
    """Divides a list of fields to skip into (skip_now, skip_later).

    skip_now is the list of fields to skip at the current level. skip_later is
    the list of fields to skip at lower levels.

    :meta private:
    """
    now: list[str] = []
    later: dict[str, list[str]] = {}
    for item in skip or []:
        field, _, descendants = item.partition(".")
        if descendants:
            later.setdefault(field, []).append(descendants)
        else:
            now.append(field)
    return now, later
