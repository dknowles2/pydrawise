import json
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta

from pydrawise.diagnostics import REDACTED, redacted_dump
from pydrawise.schema import (
    _SENSITIVE_FIELD_METADATA,
    Controller,
    ControllerWaterUseSummary,
    CustomSensorTypeEnum,
    User,
    Zone,
)


def test_redacts_account_and_controller_identity(user: User):
    dump = redacted_dump(user)

    assert dump["id"] == REDACTED
    assert dump["customer_id"] == REDACTED
    assert dump["name"] == REDACTED
    assert dump["email"] == REDACTED

    [controller] = dump["controllers"]
    assert controller["name"] == REDACTED
    assert controller["hardware"]["serial_number"] == REDACTED

    # The dump keeps the values that identify *equipment* and not a person,
    # because they make the dump useful.
    assert controller["id"] == 9876
    assert controller["software_version"] == "s0"
    assert controller["hardware"]["model"]["name"] == "HPC 10"
    assert [sensor["name"] for sensor in controller["sensors"]] == [
        "Rain sensor ",
        "Flow meter",
    ]


def test_dump_is_json_serializable(user: User, zone: Zone):
    # We do not set `default`, because Home Assistant uses its own encoder for
    # diagnostics data. That encoder must not need to know about timedelta,
    # datetime or the pydrawise types.
    dump = json.loads(json.dumps(redacted_dump({"user": user, "zone": zone})))

    [controller] = dump["user"]["controllers"]
    assert controller["last_contact_time"] == "2023-01-01T00:00:00"
    assert controller["status"]["actual_water_time"]["value"] == 600.0
    assert controller["sensors"][0]["model"]["sensor_type"] == "LEVEL_CLOSED"

    assert dump["zone"]["name"] == "Zone A"
    assert dump["zone"]["status"]["suspended_until"] == "2023-01-01T00:00:00"
    advanced = dump["zone"]["watering_settings"]["advanced_program"]
    assert advanced["run_time_group"]["duration"] == 1200.0
    assert advanced["applies_to_zones"][0]["name"] == "Front Lawn"


def test_extra_redact(controller: Controller, zone: Zone):
    dump = redacted_dump(
        {"controller": controller, "zone": zone}, extra_redact=["name"]
    )

    assert dump["controller"]["hardware"]["model"]["name"] == REDACTED
    assert dump["controller"]["sensors"][0]["name"] == REDACTED
    assert dump["zone"]["name"] == REDACTED
    # Only the field with this name changes.
    assert dump["controller"]["id"] == 9876
    # Raw JSON (from legacy.LegacyHydrawise) has no dataclass fields to mark as
    # sensitive. Thus, `extra_redact` also applies to the keys of a mapping.
    assert redacted_dump({"relay": {"name": "Zone A"}}, extra_redact=["name"]) == {
        "relay": {"name": REDACTED}
    }


def test_conversions():
    summary = ControllerWaterUseSummary(
        total_active_time=timedelta(minutes=5),
        active_time_by_zone_id={1: timedelta(minutes=2)},
        total_use=3.5,
        unit="gal",
    )
    assert redacted_dump(summary) == {
        "total_active_time": 300.0,
        "active_time_by_zone_id": {1: 120.0},
        "total_use": 3.5,
        "total_active_use": None,
        "total_inactive_use": None,
        "active_use_by_zone_id": {},
        "unit": "gal",
    }
    assert redacted_dump(CustomSensorTypeEnum.FLOW) == "FLOW"
    assert redacted_dump(datetime(2023, 1, 1, 12, 30)) == "2023-01-01T12:30:00"
    assert redacted_dump(time(6, 0)) == "06:00:00"
    assert redacted_dump(timedelta(seconds=90)) == 90.0
    assert redacted_dump((1, {2}, True, None, "x")) == [1, [2], True, None, "x"]
    # Keys that JSON does not permit become strings.
    assert redacted_dump({(1, 2): "x"}) == {"[1, 2]": "x"}
    # An unknown type becomes a description and does not cause an error.
    assert redacted_dump(Ellipsis) == "Ellipsis"
    # If you pass a dataclass *type*, the dump contains the type and not its
    # fields.
    assert redacted_dump(User).endswith("User'>")


@dataclass
class _CallerData:
    """Represents an object from the caller that contains pydrawise objects."""

    controllers: dict[int, Controller] = field(default_factory=dict)
    secret: str | None = field(default=None, metadata={_SENSITIVE_FIELD_METADATA: True})


def test_walks_foreign_dataclasses(controller: Controller):
    dump = redacted_dump(_CallerData(controllers={controller.id: controller}))

    assert dump["controllers"][9876]["hardware"]["serial_number"] == REDACTED
    # A sensitive field without a value stays None. This shows that the API sent
    # no value, and it does not show private data.
    assert dump["secret"] is None
    assert redacted_dump(_CallerData(secret="s3cret"))["secret"] == REDACTED
