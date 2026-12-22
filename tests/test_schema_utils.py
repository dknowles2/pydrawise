from dataclasses import dataclass, field
from datetime import timedelta

from graphql import InlineFragmentNode

from pydrawise import schema_utils
from pydrawise.schema import (
    AdvancedWateringSettings,
    Controller,
    DateTime,
    ScheduledZoneRun,
    StandardWateringSettings,
    User,
    Zone,
    ZoneStatus,
)


def test_parse_skip():
    skip = ["a", "b.c", "b.d", "e.f.g"]
    want = ["a"], {"b": ["c", "d"], "e": ["f.g"]}
    assert schema_utils.parse_skip(skip) == want


def test_parse_skip_empty():
    assert schema_utils.parse_skip([]) == ([], {})
    assert schema_utils.parse_skip(None) == ([], {})


def _field_names(selectors):
    """Returns the GraphQL field names in a selection set.

    Top-level selectors are DSLField objects, and their .name is a string.
    Nested selectors are FieldNodes from graphql-core, and their .name is a
    NameNode.
    """
    return [s.name if isinstance(s.name, str) else s.name.value for s in selectors]


def test_get_selectors_includes_all_fields_by_default():
    names = _field_names(schema_utils.get_selectors(Zone))
    assert "id" in names
    assert "name" in names
    assert "scheduledRuns" in names


def test_get_selectors_accepts_an_instance():
    """get_selectors accepts a dataclass or an instance of a dataclass."""
    assert _field_names(schema_utils.get_selectors(Zone())) == _field_names(
        schema_utils.get_selectors(Zone)
    )


def test_get_selectors_skips_named_fields():
    names = _field_names(schema_utils.get_selectors(Zone, ["scheduledRuns"]))
    assert "scheduledRuns" in names, (
        "skip matches the dataclass field name, not the alias"
    )

    names = _field_names(schema_utils.get_selectors(Zone, ["scheduled_runs"]))
    assert "scheduledRuns" not in names
    assert "id" in names


def test_get_selectors_skips_descendant_fields_only_under_their_parent():
    """A skip with a dot removes a field in one part of the query, and not in the other parts."""
    controllers = next(
        s
        for s in schema_utils.get_selectors(User, ["controllers.zones"])
        if s.name == "controllers"
    )
    assert "zones" not in _field_names(controllers.selection_set.selections)

    # Without the skip, the same part of the query keeps the field.
    controllers = next(
        s for s in schema_utils.get_selectors(User) if s.name == "controllers"
    )
    assert "zones" in _field_names(controllers.selection_set.selections)


def test_get_selectors_expands_unions_into_inline_fragments():
    """Zone.watering_settings is a Union, so the query has one fragment for each type."""
    settings = next(
        s for s in schema_utils.get_selectors(Zone) if s.name == "wateringSettings"
    )
    selections = settings.selection_set.selections
    assert all(isinstance(s, InlineFragmentNode) for s in selections)
    type_names = [
        s.type_condition.name.value
        for s in selections
        if isinstance(s, InlineFragmentNode) and s.type_condition is not None
    ]
    # Use the declaration order, not the order of a set. The query text must
    # always be the same.
    assert type_names == ["AdvancedWateringSettings", "StandardWateringSettings"]


def test_get_selectors_is_cached_per_skip_list():
    """Identical calls use the cache. A call with a different skip list does not."""
    first = schema_utils.get_selectors(Controller)
    assert schema_utils.get_selectors(Controller) == first
    assert schema_utils.get_selectors(Controller, ["zones"]) != first


def test_fields_omits_fields_marked_skip():
    """A field with SKIP_FIELD_METADATA is not in the query.

    No type in schema.py uses this now. Thus, this test uses its own
    dataclasses, and does not use get_selectors.
    """

    @dataclass
    class Thing:
        kept: int = 0
        skipped: int = field(
            default=0, metadata={schema_utils.SKIP_FIELD_METADATA: True}
        )
        kept_falsy_marker: int = field(
            default=0, metadata={schema_utils.SKIP_FIELD_METADATA: False}
        )

    assert [f.name for f in schema_utils._fields(Thing, [])] == [
        "kept",
        "kept_falsy_marker",
    ]


def test_fields_drops_none_from_optional_fields():
    """`X | None` gives only X, so the selector uses the fields of X."""

    @dataclass
    class Thing:
        maybe: Zone | None = None

    [f] = schema_utils._fields(Thing, [])
    assert f.types == [Zone]


def test_fields_honors_the_skip_list():
    @dataclass
    class Thing:
        a: int = 0
        b: int = 0

    assert [f.name for f in schema_utils._fields(Thing, ["b"])] == ["a"]


def test_fields_yields_both_members_of_a_real_union():
    """A union of two dataclasses is a field with more than one type."""
    [f] = [f for f in schema_utils._fields(Zone, []) if f.name == "watering_settings"]
    assert set(f.types) == {AdvancedWateringSettings, StandardWateringSettings}


def test_fields_reports_the_graphql_wire_type():
    """If a field comes from a GraphQL object, the result is the type of that object.

    ScheduledZoneRun.start_time is a datetime in Python, but the API sends a
    DateTime object. Thus, the selector must select the fields of that object.
    """
    [f] = [
        f for f in schema_utils._fields(ScheduledZoneRun, []) if f.name == "start_time"
    ]
    assert f.types == [DateTime]


def test_fields_looks_through_optional_for_a_wire_type():
    """The type of ZoneStatus.suspended_until is `_GqlDateTime | None`."""
    [f] = [
        f for f in schema_utils._fields(ZoneStatus, []) if f.name == "suspended_until"
    ]
    assert f.types == [DateTime]


def test_fields_reports_converted_scalars_as_leaves():
    """If a field comes from a scalar, it has no sub-fields in the query."""
    by_name = {f.name: f.types for f in schema_utils._fields(ScheduledZoneRun, [])}
    assert by_name["duration"] == [timedelta]
    assert by_name["remaining_time"] == [timedelta]


def test_get_selectors_sub_selects_a_wire_type():
    """A field that comes from a DateTime selects the fields of that object."""
    start_time = next(
        s for s in schema_utils.get_selectors(ScheduledZoneRun) if s.name == "startTime"
    )
    assert _field_names(start_time.selection_set.selections) == ["value", "timestamp"]
