"""Python types for the Hydrawise GraphQL API schema."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from dataclasses import field
from datetime import UTC, datetime, time, timedelta
from enum import Enum, auto
from importlib import resources
from typing import Annotated, Any, TypeVar, cast, dataclass_transform

from gql.dsl import DSLSchema
from graphql import build_ast_schema, parse
from pydantic import BeforeValidator, ConfigDict, ValidationError, model_validator
from pydantic.alias_generators import to_camel
from pydantic.dataclasses import dataclass as _pydantic_dataclass
from pydantic.dataclasses import is_pydantic_dataclass, rebuild_dataclass
from pydantic_core.core_schema import ValidatorFunctionWrapHandler

# The names in this file come from the GraphQL schema. Some of them do not follow the
# naming rules of pylint.
# pylint: disable=invalid-name

SCHEMA_TEXT = resources.files(__package__).joinpath("hydrawise.graphql").read_text()
DSL_SCHEMA = DSLSchema(build_ast_schema(parse(SCHEMA_TEXT)))


_T = TypeVar("_T")

# The Hydrawise API uses camelCase names, but these dataclasses use snake_case
# names. Thus, each type below has camelCase aliases for its fields. The types
# must also accept the snake_case names, because pydantic uses the same
# validator for the __init__ of a dataclass. The REST code (rest.py,
# Zone.from_json and Controller.from_json) creates these types with snake_case
# keyword arguments.
_PYDANTIC_CONFIG = ConfigDict(
    alias_generator=to_camel, validate_by_alias=True, validate_by_name=True
)

# Field metadata key that _optional_field sets. See fall_back_on_default.
_OPTIONAL_FIELD_METADATA = "pydrawise_optional"

# Field metadata key that _sensitive_field sets. _optional_field also sets it if
# its `sensitive` argument is True. The diagnostics module reads this key, and
# replaces the value of the field with a placeholder.
_SENSITIVE_FIELD_METADATA = "pydrawise_sensitive"


class _WireType:
    """Marks the GraphQL type that the API sends for a field.

    Use this marker only when the API sends a GraphQL object, but the Python
    field has a native type. For example, the API sends a `DateTime` object and
    the field is a `datetime`. `schema_utils.get_selectors` reads this marker.
    The marker tells it to select the sub-fields of the object, and not to use
    the field as a single value.

    :meta private:
    """

    def __init__(self, graphql_type: type) -> None:
        self.graphql_type = graphql_type


_GRAPHQL_TYPE_NAMES: dict[type, str] = {}


def _type_name(name: str) -> Callable[[type[_T]], type[_T]]:
    """Sets the name of the GraphQL type for a dataclass.

    This is necessary only when the names are different. If you do not use it,
    the GraphQL name is the class name.

    :meta private:
    """

    def decorate(cls: type[_T]) -> type[_T]:
        _GRAPHQL_TYPE_NAMES[cls] = name
        return cls

    return decorate


def _graphql_type_name(cls: Any) -> str:
    """Returns the name of the GraphQL type for a dataclass.

    :meta private:
    """
    return _GRAPHQL_TYPE_NAMES.get(cls, cls.__name__)


def _optional_field(*args: Any, sensitive: bool = False, **kwargs: Any) -> Any:
    """Declares a field that uses its default value when the API sends null.

    :param sensitive: Whether the field contains sensitive information. See
        `_sensitive_field`.

    :meta private:
    """
    metadata = {**kwargs.pop("metadata", {}), _OPTIONAL_FIELD_METADATA: True}
    if sensitive:
        metadata[_SENSITIVE_FIELD_METADATA] = True
    return field(*args, metadata=metadata, **kwargs)


def _sensitive_field(*args: Any, **kwargs: Any) -> Any:
    """Declares a field that contains sensitive information.

    `diagnostics.redacted_dump` replaces the value of this field with
    `diagnostics.REDACTED`. Thus, a user can attach a dump to a bug report, and
    the dump does not identify the account or the hardware.

    :meta private:
    """
    kwargs["metadata"] = {
        **kwargs.get("metadata", {}),
        _SENSITIVE_FIELD_METADATA: True,
    }
    return field(*args, **kwargs)


def _optional_field_names(cls: type) -> frozenset[str]:
    """Returns the names of the fields on `cls` that _optional_field declared.

    This function runs before pydantic processes the class, so
    `dataclasses.fields` is not available. At this time, the Field objects are
    still class attributes. The names of inherited fields come from the base
    classes, which pydantic has already processed.

    :meta private:
    """
    names = {
        name
        for name, value in vars(cls).items()
        if isinstance(value, dataclasses.Field)
        and value.metadata.get(_OPTIONAL_FIELD_METADATA)
    }
    for base in cls.__mro__[1:]:
        names |= getattr(base, "_pydrawise_optional_fields", frozenset())
    return frozenset(names)


@dataclass_transform(field_specifiers=(field, _optional_field, _sensitive_field))
def _dataclass(cls: type[_T]) -> type[_T]:
    """Declares a dataclass that can read GraphQL JSON with camelCase names.

    This decorator uses `pydantic.dataclasses.dataclass`, so the result is a
    real dataclass. `dataclasses.fields()` and `is_dataclass()` work with it,
    and `schema_utils.get_selectors` needs them.

    :meta private:
    """
    optional = _optional_field_names(cls)
    # An error can contain either form of the field name. It contains the form
    # that the JSON data used.
    keys = optional | {to_camel(name) for name in optional}

    def fall_back_on_default(
        _cls: type, data: Any, handler: ValidatorFunctionWrapHandler
    ) -> Any:
        """Uses the default value for each _optional_field that is not valid.

        The Hydrawise API frequently sends null, or an object with missing data, where
        its schema specifies a value. This function removes the keys that are not valid.
        pydantic then uses the default values of those fields, as callers expect.

        This applies only to JSON data from the API. If code creates one of these
        dataclasses directly, the data is an ArgsKwargs object and not a dict. Errors in
        that data are errors in the code, so this function raises them again.
        """
        try:
            return handler(data)
        except ValidationError as err:
            if not isinstance(data, dict):
                raise
            dropped = {
                loc[0]
                for error in err.errors()
                if (loc := error["loc"]) and loc[0] in keys
            }
            if not dropped:
                raise
            return handler({k: v for k, v in data.items() if k not in dropped})

    cls._pydrawise_optional_fields = optional  # type: ignore[attr-defined]
    # The type hints of model_validator are for its use as a decorator in a
    # class body. There, pydantic can find the model type. This direct call is
    # correct when the code runs, but the type hints do not include it.
    validator = model_validator(mode="wrap")(
        classmethod(fall_back_on_default)  # type: ignore[arg-type]
    )
    cls._fall_back_on_default = validator  # type: ignore[attr-defined]
    return cast(type[_T], _pydantic_dataclass(cls, config=_PYDANTIC_CONFIG))


def _now() -> datetime:
    """Returns the current date and time, without microseconds.

    :meta private:
    """
    return datetime.now().replace(microsecond=0)


default_datetime = _now


def _duration(unit: str) -> BeforeValidator:
    """Converts a number of `unit` into a timedelta.

    :meta private:
    """

    def convert(value: Any) -> Any:
        if isinstance(value, int | float):
            return timedelta(**{unit: value})
        return value

    return BeforeValidator(convert)


def _from_timestamp(value: Any) -> Any:
    """Converts a Unix timestamp into a datetime.

    :meta private:
    """
    if isinstance(value, int | float):
        return datetime.fromtimestamp(value)
    return value


def _from_hour_minute(value: Any) -> Any:
    """Converts an "HH:MM" string into a time.

    :meta private:
    """
    if isinstance(value, str):
        return datetime.strptime(value, "%H:%M").time()
    return value


# Types for fields that need a conversion. Each one contains the Python type of
# the field, and the function that converts the API value into that type. If a
# value already has the Python type, the function does not change it. Thus, you
# can also use Python values as constructor arguments. The REST code in
# Zone.from_json and Controller.from_json needs this.
_Minutes = Annotated[timedelta, _duration("minutes")]
_Seconds = Annotated[timedelta, _duration("seconds")]
_Timestamp = Annotated[datetime, BeforeValidator(_from_timestamp)]
_HourMinute = Annotated[time, BeforeValidator(_from_hour_minute)]


class _AutoEnum(Enum):
    @staticmethod
    def _generate_next_value_(
        name: str, start: int, count: int, last_values: list[Any]
    ) -> str:
        """Returns the value for an auto() call."""
        return name


class StatusCodeEnum(_AutoEnum):
    """Response status codes."""

    OK = auto()
    WARNING = auto()
    ERROR = auto()


@_dataclass
class StatusCodeAndSummary:
    """A response status code and a summary that a person can read."""

    status: StatusCodeEnum = StatusCodeEnum.OK
    summary: str = ""


@_dataclass
class LocalizedValueType:
    """A value and its unit of measurement."""

    value: float = _optional_field(default=0.0)
    unit: str = _optional_field(default="")


@_dataclass
class SelectedOption:
    """A generic option."""

    value: int = 0
    label: str = _optional_field(default="")


@_dataclass
class DateTime:
    """A date and time.

    Use this type only to convert data to or from the GraphQL format.
    """

    value: str = ""
    timestamp: int = 0

    @staticmethod
    def from_json(dt: DateTime) -> datetime:
        """Converts a DateTime to a Python datetime."""
        return datetime.fromtimestamp(dt.timestamp)

    @staticmethod
    def to_json(dt: datetime) -> DateTime:
        """Converts a Python datetime to a GraphQL DateTime."""
        local = dt
        if local.tzinfo is None:
            # Make sure that there is a timezone, so that strftime makes a valid string.
            local = local.replace(tzinfo=datetime.now(UTC).astimezone().tzinfo)
        return DateTime(
            value=local.strftime("%a, %d %b %y %H:%M:%S %z"),
            timestamp=int(dt.timestamp()),
        )


def _from_datetime_object(value: Any) -> Any:
    """Converts a GraphQL DateTime object into a datetime.

    :meta private:
    """
    if isinstance(value, DateTime):
        return DateTime.from_json(value)
    if isinstance(value, dict):
        if (timestamp := value.get("timestamp")) is None:
            raise ValueError(f"DateTime has no timestamp: {value!r}")
        return datetime.fromtimestamp(timestamp)
    return value


#: A datetime that the API sends as a GraphQL `DateTime` object.
_GqlDateTime = Annotated[
    datetime, BeforeValidator(_from_datetime_object), _WireType(DateTime)
]


@_type_name("Zone")
@_dataclass
class BaseZone:
    """Basic zone information."""

    id: int = 0
    number: SelectedOption = field(default_factory=SelectedOption)
    name: str = ""


@_dataclass
class CycleAndSoakSettings:
    """Durations of the watering cycle and of the soak time after it."""

    cycle_duration: _Minutes = timedelta()
    soak_duration: _Minutes = timedelta()


@_dataclass
class RunTimeGroup:
    """The run time of a watering program group."""

    id: int = 0
    name: str = _optional_field(default="")
    duration: _Minutes = timedelta()


@_dataclass
class WateringPeriodicity:
    """How often watering occurs (for example, "Every Program Start Time")."""

    value: int = _optional_field(default=0)
    label: str = _optional_field(default="")


@_dataclass
class ProgramWateringFrequency:
    """Watering frequency information."""

    label: str = ""
    period: WateringPeriodicity = field(default_factory=WateringPeriodicity)
    description: str = ""


@_dataclass
@_type_name("StandardProgram")
class StandardProgramRef:
    """A small class that refers to a watering program, without its many other fields."""

    id: int = 0
    name: str = ""


@_dataclass
@_type_name("AdvancedProgram")
class AdvancedProgramRef:
    """A small class that refers to a watering program, without its many other fields."""

    id: int = 0
    name: str = ""


@_dataclass
class Program:
    """Base class for a watering program."""

    id: int = 0
    name: str = ""

    scheduling_method: SelectedOption = field(default_factory=SelectedOption)
    monthly_watering_adjustments: list[int] = field(default_factory=list)
    applies_to_zones: list[BaseZone] = field(default_factory=list)


@_dataclass
class AdvancedProgram(Program):
    """An advanced watering program."""

    zone_specific: bool = False
    advanced_program_id: int = 0
    watering_frequency: ProgramWateringFrequency = _optional_field(
        default_factory=ProgramWateringFrequency
    )
    run_time_group: RunTimeGroup = _optional_field(default_factory=RunTimeGroup)


class AdvancedProgramDayPatternEnum(_AutoEnum):
    """The days on which an advanced watering program runs."""

    EVEN = auto()
    ODD = auto()
    MONDAY = auto()
    TUESDAY = auto()
    WEDNESDAY = auto()
    THURSDAY = auto()
    FRIDAY = auto()
    SATURDAY = auto()
    SUNDAY = auto()
    DAYS = auto()


@_dataclass
class WateringSettings:
    """Generic settings for a watering program."""

    fixed_watering_adjustment: int = 0
    cycle_and_soak_settings: CycleAndSoakSettings | None = None


@_dataclass
class AdvancedWateringSettings(WateringSettings):
    """Advanced watering program settings."""

    advanced_program: AdvancedProgram | None = None


@_dataclass
@_type_name("Unit")
class TimeRange:
    """Time range units."""

    valid_from: _Timestamp | None = None
    valid_to: _Timestamp | None = None


@_dataclass
class ApplicableSchedulingMethod:
    """Scheduling method a watering program adjustment applies to."""

    value: int | None = None
    label: str | None = None


@_dataclass
class WateringProgramAdjustment:
    """A watering adjustment for a program that depends on a condition (a weather rule)."""

    id: int = 0
    label: str = ""
    applicable_scheduling_method: ApplicableSchedulingMethod = _optional_field(
        default_factory=ApplicableSchedulingMethod
    )


@_dataclass
class StandardProgramPeriodicity:
    """How often a standard program runs."""

    period: int = 0
    series_start: _GqlDateTime = field(default_factory=default_datetime)


@_dataclass
class StandardProgram(Program):
    """A standard watering program."""

    start_times: list[_HourMinute] = _optional_field(default_factory=list)
    time_range: TimeRange = field(default_factory=TimeRange)
    ignore_rain_sensor: bool = False
    days_run: list[DaysOfWeekEnum] = field(default_factory=list)
    standard_program_day_pattern: str = ""
    periodicity: StandardProgramPeriodicity = _optional_field(
        default_factory=StandardProgramPeriodicity
    )


@_dataclass
class StandardProgramApplication:
    """The use of a standard watering program for a zone."""

    zone: BaseZone = field(default_factory=BaseZone)
    standard_program: StandardProgram = field(default_factory=StandardProgram)
    run_time_group: RunTimeGroup = field(default_factory=RunTimeGroup)


@_dataclass
@_type_name("StandardProgram")
class _StandardProgramDetails(StandardProgram):
    """A StandardProgram with its conditional adjustments and the zones that use it.

    :meta private:
    """

    conditional_watering_adjustments: list[WateringProgramAdjustment] = _optional_field(
        default_factory=list
    )
    applications: list[StandardProgramApplication] = _optional_field(
        default_factory=list
    )


@_dataclass
class StandardWateringSettings(WateringSettings):
    """Standard watering settings."""

    standard_program_applications: list[StandardProgramApplication] = field(
        default_factory=list
    )


@_dataclass
class RunStatus:
    """Status of a run."""

    value: int = _optional_field(default=0)
    label: str = _optional_field(default="")


@_dataclass
class ScheduledZoneRun:
    """A scheduled zone run."""

    id: str = ""
    start_time: _GqlDateTime = field(default_factory=default_datetime)
    end_time: _GqlDateTime = field(default_factory=default_datetime)
    normal_duration: _Minutes = timedelta()
    duration: _Minutes = timedelta()
    remaining_time: _Seconds = timedelta()
    status: RunStatus = field(default_factory=RunStatus)


@_dataclass
class ScheduledZoneRuns:
    """Scheduled runs for a zone."""

    summary: str = ""
    current_run: ScheduledZoneRun | None = None
    next_run: ScheduledZoneRun | None = None
    status: str | None = None


@_dataclass
class PastZoneRuns:
    """Previous zone runs."""

    last_run: ScheduledZoneRun | None = None
    runs: list[ScheduledZoneRun] = _optional_field(default_factory=list)


@_dataclass
class ZoneStatus:
    """A zone's status."""

    relative_water_balance: int = 0
    suspended_until: _GqlDateTime | None = None


@_dataclass
class ZoneSuspension:
    """A zone suspension."""

    id: int = 0
    start_time: _GqlDateTime = _optional_field(default_factory=default_datetime)
    end_time: _GqlDateTime = _optional_field(default_factory=default_datetime)


@_dataclass
class Zone(BaseZone):
    """A watering zone."""

    watering_settings: AdvancedWateringSettings | StandardWateringSettings = field(
        default_factory=StandardWateringSettings
    )
    scheduled_runs: ScheduledZoneRuns = field(default_factory=ScheduledZoneRuns)
    past_runs: PastZoneRuns = field(default_factory=PastZoneRuns)
    status: ZoneStatus = field(default_factory=ZoneStatus)
    suspensions: list[ZoneSuspension] = field(default_factory=list)

    @classmethod
    def from_json(cls, zone_json: dict) -> Zone:
        """Creates a Zone from a "relay" JSON object of the REST API.

        :param zone_json: One relay object from the statusschedule.php endpoint of the
            REST API.
        :rtype: Zone
        """
        zone = Zone(
            id=zone_json["relay_id"],
            # The REST API sends an integer, but the GraphQL API sends a SelectedOption.
            # Convert the integer to a SelectedOption, so that a Zone has the same
            # structure for the two APIs. HybridClient uses data from both.
            number=SelectedOption(value=zone_json["relay"]),
            name=zone_json["name"],
        )
        zone.update_with_json(zone_json)
        return zone

    def update_with_json(
        self, zone_json: dict, *, trust_suspension_sentinel: bool = True
    ) -> None:
        """Updates the schedule and status of this Zone from a "relay" JSON object of the REST API.

        :param zone_json: One relay object from the statusschedule.php endpoint of the
            REST API.
        :param trust_suspension_sentinel: Whether to believe the special value that the
            REST API sends for a suspended zone. The API also sends this value for zones
            that are not suspended. Set this to False if you have better data about the
            zone. For example, HybridClient sets it to False when it already has the
            suspension status from the GraphQL API. If this is False, the special value
            can only confirm a suspension that is already known. It cannot start a new
            one.
        """
        current_run = None
        next_run = None
        if zone_json["time"] == 1:
            # The zone runs now, so it cannot be suspended.
            current_run = ScheduledZoneRun(
                remaining_time=timedelta(seconds=zone_json["run"]),
            )
            self.status = ZoneStatus(suspended_until=None)
        elif zone_json["time"] == 1576800000 or zone_json.get("type") == 110:
            # The REST API sends this special value for a suspended zone. It also sends
            # the same value for a zone that does not run for a different reason, such
            # as a rain sensor. We cannot know the reason from the REST data.
            #
            # Some callers have better data about the zone. For example, HybridClient
            # usually has data from the GraphQL API, and uses REST only when it reaches
            # the GraphQL limit. These callers set trust_suspension_sentinel=False.
            # Then, the special value can only confirm a suspension that we already know
            # about. Before we added this flag, zones changed to suspended by mistake,
            # and changed back at the next GraphQL poll.
            #
            # Other callers have no better data, such as when they create a new Zone
            # from REST data. They use the default value (True), because the special
            # value is the only data available.
            if trust_suspension_sentinel or self.status.suspended_until is not None:
                self.status = ZoneStatus(suspended_until=datetime.max)
        else:
            start_time = _now() + timedelta(seconds=zone_json["time"])
            duration = timedelta(seconds=zone_json["run"])
            next_run = ScheduledZoneRun(
                start_time=start_time,
                end_time=start_time + duration,
                normal_duration=duration,
                duration=duration,
            )
            # Do NOT change self.status.suspended_until here. The REST API cannot show a
            # suspension that has an end date, such as one from the GraphQL API. If we
            # keep the current value, we do not lose that suspension.
        self.scheduled_runs = ScheduledZoneRuns(
            current_run=current_run,
            next_run=next_run,
        )


@_dataclass
class ProgramStartTimeApplication:
    """The zones that use a program start time."""

    all: bool = False
    zones: list[BaseZone] = _optional_field(default_factory=list)


@_dataclass
class ProgramStartTime:
    """Start time for a watering program."""

    id: int = 0
    time: _HourMinute = field(default_factory=time)
    watering_days: list[AdvancedProgramDayPatternEnum] = _optional_field(
        default_factory=list
    )
    application: ProgramStartTimeApplication = field(
        default_factory=ProgramStartTimeApplication
    )


@_dataclass
class ControllerFirmware:
    """Information about the controller's firmware."""

    type: str = ""
    version: str = _optional_field(default="")


@_dataclass
class ControllerModel:
    """Information about a controller model."""

    name: str = ""
    description: str = ""


@_dataclass
class ControllerHardware:
    """Information about a controller's hardware."""

    serial_number: str = _optional_field(default="", sensitive=True)
    version: str = _optional_field(default="")
    status: str = _optional_field(default="")
    model: ControllerModel = _optional_field(default_factory=ControllerModel)
    firmware: list[ControllerFirmware] = _optional_field(default_factory=list)


class CustomSensorTypeEnum(_AutoEnum):
    """The type of a sensor."""

    LEVEL_OPEN = auto()
    LEVEL_CLOSED = auto()
    FLOW = auto()
    THRESHOLD = auto()


@_dataclass
class SensorModel:
    """Information about a sensor model."""

    id: int = 0
    name: str = _optional_field(default="")
    active: bool = _optional_field(default=False)
    off_level: int = _optional_field(default=0)
    off_timer: int = _optional_field(default=0)
    delay: _Minutes = _optional_field(default=timedelta())
    divisor: float = _optional_field(default=0.0)
    flow_rate: float = _optional_field(default=0.0)
    sensor_type: CustomSensorTypeEnum | None = None


@_dataclass
class SensorStatus:
    """Current status of a sensor."""

    water_flow: LocalizedValueType | None = None
    active: bool = _optional_field(default=False)


@_dataclass
class SensorFlowSummary:
    """Summary of the water flow that a sensor measured."""

    total_water_volume: LocalizedValueType = _optional_field(
        default_factory=LocalizedValueType
    )


@_dataclass
class Sensor:
    """A sensor connected to a controller."""

    id: int = 0
    name: str = ""
    model: SensorModel = field(default_factory=SensorModel)
    status: SensorStatus = field(default_factory=SensorStatus)


@_dataclass
@_type_name("Sensor")
class SensorWithFlowSummary(Sensor):
    """A Sensor with the result of its `flowSummary` query."""

    flow_summary: SensorFlowSummary | None = _optional_field(
        default_factory=SensorFlowSummary
    )


@_dataclass
class _WaterTime:
    """A duration of watering."""

    value: _Minutes = _optional_field(default=timedelta())


@_dataclass
class ActualWaterTime(_WaterTime):
    """The actual duration of watering."""


@_dataclass
class NormalWaterTime(_WaterTime):
    """The normal duration of watering."""


@_dataclass
class ControllerStatus:
    """Current status of a controller."""

    summary: str = ""
    online: bool = False
    actual_water_time: ActualWaterTime = _optional_field(
        default_factory=ActualWaterTime
    )
    normal_water_time: NormalWaterTime = _optional_field(
        default_factory=NormalWaterTime
    )
    last_contact: DateTime | None = None


@_dataclass
class RunStatusType:
    """The status of a reported zone run."""

    value: int = 0
    label: str = ""


@_dataclass
class RunStopReasonType:
    """The reason that a reported zone run stopped."""

    finished_normally: bool = False
    description: list[str] = field(default_factory=list)


@_dataclass
@_type_name("RunEventType")
class RunEvent:
    """A Hydrawise run event."""

    id: str = ""
    zone: BaseZone = field(default_factory=BaseZone)
    standard_program: StandardProgramRef = _optional_field(
        default_factory=StandardProgramRef
    )
    advanced_program: AdvancedProgramRef = _optional_field(
        default_factory=AdvancedProgramRef
    )
    reported_start_time: _GqlDateTime | None = None
    reported_end_time: _GqlDateTime | None = None
    reported_duration: _Seconds = _optional_field(default=timedelta())
    reported_status: RunStatusType = _optional_field(default_factory=RunStatusType)
    reported_water_usage: LocalizedValueType = _optional_field(
        default_factory=LocalizedValueType
    )
    reported_stop_reason: RunStopReasonType = _optional_field(
        default_factory=RunStopReasonType
    )
    reported_current: LocalizedValueType = _optional_field(
        default_factory=LocalizedValueType
    )


@_dataclass
class WateringReportEntry:
    """An entry in a Hydrawise watering report."""

    run_event: RunEvent = _optional_field(default_factory=RunEvent)


@_dataclass
class MasterValve:
    """The master valve settings of a controller."""

    zone_number: SelectedOption | None = None
    delay: int | None = None
    post_timer: int | None = None


@_dataclass
class Controller:
    """A Hydrawise controller."""

    id: int = 0
    name: str = _optional_field(default="", sensitive=True)
    software_version: str = _optional_field(default="")
    hardware: ControllerHardware = field(default_factory=ControllerHardware)
    last_contact_time: _GqlDateTime = _optional_field(default_factory=default_datetime)
    last_action: _GqlDateTime = _optional_field(default_factory=default_datetime)
    online: bool = _optional_field(default=False)
    sensors: list[Sensor] = _optional_field(default_factory=list)
    zones: list[Zone] = _optional_field(default_factory=list)
    master_zone: MasterValve | None = None
    permitted_program_start_times: list[ProgramStartTime] = _optional_field(
        default_factory=list
    )
    status: ControllerStatus | None = None

    @classmethod
    def from_json(cls, controller_json: dict) -> Controller:
        """Creates a Controller from a "controller" JSON object of the REST API.

        :param controller_json: One controller object from the customerdetails.php
            endpoint of the REST API.
        :rtype: Controller
        """
        controller = Controller(
            id=controller_json["controller_id"],
            name=controller_json["name"],
            hardware=ControllerHardware(
                serial_number=controller_json["serial_number"],
            ),
        )
        controller.update_with_json(controller_json)
        return controller

    def update_with_json(self, controller_json: dict) -> None:
        """Updates the last contact time of this Controller from a "controller" JSON object of the REST API.

        :param controller_json: One controller object from the customerdetails.php
            endpoint of the REST API.
        """
        self.last_contact_time = datetime.fromtimestamp(controller_json["last_contact"])
        self.online = True


@_dataclass
class UnitsSummary:
    """The units of measurement that the user prefers."""

    units_name: str = ""


@_dataclass
class User:
    """A Hydrawise user account."""

    id: int = _sensitive_field(default=0)
    customer_id: int = _sensitive_field(default=0)
    name: str = _sensitive_field(default="")
    email: str = _optional_field(default="", sensitive=True)
    controllers: list[Controller] = _optional_field(default_factory=list)
    units: UnitsSummary = field(default_factory=UnitsSummary)


class DaysOfWeekEnum(_AutoEnum):
    """All days of the week."""

    SUNDAY = auto()
    MONDAY = auto()
    TUESDAY = auto()
    WEDNESDAY = auto()
    THURSDAY = auto()
    FRIDAY = auto()
    SATURDAY = auto()


@_dataclass
class ControllerWaterUseSummary:
    """Water use summary for a controller.

    Active use is water that flows during a scheduled or manual zone run.
    Inactive use is water that flows when no zone runs. For example, this occurs
    when a garden hose is connected after the flow meter. The water use is
    available only if the controller has a flow sensor. The active watering time
    is always available.
    """

    _pydrawise_type = True

    total_active_time: _Seconds = timedelta()
    active_time_by_zone_id: dict[int, timedelta] = field(default_factory=dict)
    total_use: float | None = None
    total_active_use: float | None = None
    total_inactive_use: float | None = None
    active_use_by_zone_id: dict[int, float] = field(default_factory=dict)
    unit: str | None = None


def _build_deferred_schemas() -> None:
    """Builds the pydantic schemas that were not complete when Python created the classes.

    Some types refer to a type that is defined later in this module. pydantic
    cannot build the schema of such a type when Python creates the class, so it
    builds the schema at the first use. The schema then contains the
    ``datetime`` class that exists at that time. With ``freeze_time`` from
    freezegun, that class is ``FakeDatetime``, and pydantic cannot build a
    schema for it. To prevent this problem, we build all the schemas when Python
    imports this module.

    :meta private:
    """
    for value in list(globals().values()):
        if (
            isinstance(value, type)
            and is_pydantic_dataclass(value)
            and not value.__pydantic_complete__
        ):
            rebuild_dataclass(value)


_build_deferred_schemas()
