"""Asynchronous client for the Hydrawise GraphQL API."""

import logging
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any

import aiohttp
from gql import Client
from gql.dsl import (
    DSLField,
    DSLInlineFragment,
    DSLMutation,
    DSLQuery,
    DSLSelectable,
    dsl_gql,
)
from gql.transport.aiohttp import AIOHTTPTransport
from gql.transport.aiohttp import log as gql_log
from gql.transport.exceptions import (
    TransportAlreadyConnected,
    TransportError,
    TransportServerError,
)

from .auth import Auth
from .base import HydrawiseBase
from .const import DEFAULT_APP_ID, GRAPHQL_TIMEOUT, GRAPHQL_URL
from .exceptions import APIError, MutationError, NotAuthorizedError
from .schema import (
    DSL_SCHEMA,
    Controller,
    ControllerWaterUseSummary,
    CustomSensorTypeEnum,
    DateTime,
    DaysOfWeekEnum,
    LocalizedValueType,
    Sensor,
    SensorFlowSummary,
    SensorWithFlowSummary,
    StandardProgram,
    StandardProgramApplication,
    StatusCodeAndSummary,
    User,
    WateringProgramAdjustment,
    WateringReportEntry,
    Zone,
    ZoneSuspension,
    _StandardProgramDetails,
)
from .schema_utils import deserialize, get_selectors

# By default, gql writes many log messages.
gql_log.setLevel(logging.ERROR)

_LOGGER = logging.getLogger("pydrawise")


@contextmanager
def _translate_errors() -> Iterator[None]:
    """Converts network and GraphQL errors into pydrawise exceptions."""
    try:
        yield
    except TransportServerError as e:
        if e.code in (401, 403):
            raise NotAuthorizedError(f"HTTP {e.code}") from e
        raise APIError(str(e)) from e
    except (TransportError, aiohttp.ClientError, TimeoutError) as e:
        raise APIError(str(e)) from e


class _SharedSessionTransport(AIOHTTPTransport):
    """Transport that uses a ClientSession from the caller.

    The AIOHTTPTransport class in gql creates its own session when it connects,
    and closes that session when it exits. This is not correct for a session
    from the caller, because the caller continues to use the session after the
    query. Thus, this class uses the session without changes, and does not close
    it.
    """

    def __init__(
        self, *args: Any, session: aiohttp.ClientSession, **kwargs: Any
    ) -> None:
        """Initializer.

        :param session: The session to use. This transport does not close it.
        """
        super().__init__(*args, **kwargs)
        self._shared_session = session

    async def connect(self) -> None:
        """Starts to use the session from the caller."""
        if self.session is not None:
            raise TransportAlreadyConnected("Transport is already connected")
        self.session = self._shared_session

    async def close(self) -> None:
        """Stops the use of the caller's session, but does not close it."""
        self.session = None


_DAY_ORDER = (
    DaysOfWeekEnum.SUNDAY,
    DaysOfWeekEnum.MONDAY,
    DaysOfWeekEnum.TUESDAY,
    DaysOfWeekEnum.WEDNESDAY,
    DaysOfWeekEnum.THURSDAY,
    DaysOfWeekEnum.FRIDAY,
    DaysOfWeekEnum.SATURDAY,
)


def _days_to_day_pattern(days: Iterable[DaysOfWeekEnum]) -> str:
    """Converts days of the week into a Hydrawise dayPattern of 7 characters.

    The first character is Sunday and the last character is Saturday. ``"1"``
    means that the program runs on that day, and ``"0"`` means that it does not.
    For example, ``"0010100"`` is Tuesday and Thursday, and ``"0000000"`` is no
    days.
    """
    day_set = set(days)
    invalid = day_set - set(_DAY_ORDER)
    if invalid:
        raise ValueError(f"Invalid days: {invalid!r}")
    return "".join("1" if day in day_set else "0" for day in _DAY_ORDER)


def _prune_watering_report_entries(
    entries: list[WateringReportEntry], start: datetime, end: datetime
) -> list[WateringReportEntry]:
    """Removes the watering report entries that are not in the [start, end] time period.

    The watering() call can return events that are before or after the requested
    time period.
    """
    return list(
        filter(
            lambda entry: (
                entry.run_event is not None
                and entry.run_event.reported_start_time is not None
                and entry.run_event.reported_end_time is not None
                and (
                    (
                        start.timestamp()
                        <= entry.run_event.reported_start_time.timestamp()
                        <= end.timestamp()
                    )
                    or (
                        start.timestamp()
                        <= entry.run_event.reported_end_time.timestamp()
                        <= end.timestamp()
                    )
                )
            ),
            entries,
        )
    )


class Hydrawise(HydrawiseBase):
    """Client for Hydrawise sprinkler controllers.

    Create this client with an Auth object. The Auth object authenticates and
    sends requests.
    """

    def __init__(self, auth: Auth, app_id: str = DEFAULT_APP_ID) -> None:
        """Initializes the client.

        :param auth: Object that authenticates and sends requests.
        :param app_id: ID of the application that uses the Hydrawise API.
        """
        self._auth = auth
        self._app_id = app_id

    def _client(self) -> Client:
        transport: AIOHTTPTransport
        if (session := self._auth.session) is not None:
            transport = _SharedSessionTransport(url=GRAPHQL_URL, session=session)
        else:
            transport = AIOHTTPTransport(url=GRAPHQL_URL)
        return Client(transport=transport, parse_results=True)

    async def _request_args(self) -> dict[str, Any]:
        """Makes the arguments for one request.

        We send the authorization header and the timeout with each request, and do not
        set them on the session. Other code can also use a session from the caller, so
        the session must not contain our credentials. Also, the timeout of the session
        must not change how long we wait. gql adds transport headers only to the
        sessions that it creates.
        """
        return {
            "headers": {"Authorization": await self._auth.token()},
            "timeout": GRAPHQL_TIMEOUT,
        }

    async def _query(self, selector: DSLSelectable) -> dict:
        with _translate_errors():
            extra_args = await self._request_args()
            if self._app_id:
                extra_args["params"] = {"appVersion": self._app_id}
            async with self._client() as session:
                return await session.execute(
                    dsl_gql(DSLQuery(selector)),
                    extra_args=extra_args,
                )

    async def _mutation(self, selector: DSLField) -> None:
        with _translate_errors():
            extra_args = await self._request_args()
            async with self._client() as session:
                result = await session.execute(
                    dsl_gql(DSLMutation(selector)),
                    extra_args=extra_args,
                )
        resp = result[selector.name]
        if isinstance(resp, dict):
            status = resp.get("status")
            if status == "ERROR":
                raise MutationError(resp["summary"])
            elif status == "WARNING":
                # This is not a problem. The API accepted the command, and the summary
                # tells when the controller will do it (for example, "Starting Zone 1 in
                # 14 seconds"). If we log it as a warning, the logs of the caller fill
                # with these messages.
                _LOGGER.debug(resp["summary"])
            return
        elif not resp:
            # Assume that the response is a boolean, or an object that can be null.
            raise MutationError

    async def get_user(self, fetch_zones: bool = True) -> User:
        """Gets the authenticated user.

        :param fetch_zones: Whether to include zones in the controller response.
        :rtype: User
        """
        skip = [] if fetch_zones else ["controllers.zones"]
        if fetch_zones:
            skip.append("controllers.zones.past_runs")
        result = await self._query(
            DSL_SCHEMA.Query.me.select(*get_selectors(User, skip))
        )
        return deserialize(User, result["me"])

    async def get_controllers(
        self, fetch_zones: bool = True, fetch_sensors: bool = True
    ) -> list[Controller]:
        """Gets all the controllers in the user's account.

        :param fetch_zones: Whether to include zones in the response.
        :param fetch_sensors: Whether to include sensors in the response.
        :rtype: list[Controller]
        """
        skip = []
        if not fetch_zones:
            skip.append("zones")
        else:
            skip.append("zones.past_runs")
        if not fetch_sensors:
            skip.append("sensors")

        result = await self._query(
            DSL_SCHEMA.Query.me.select(
                DSL_SCHEMA.User.controllers.select(*get_selectors(Controller, skip)),
            )
        )
        return deserialize(list[Controller], result["me"]["controllers"])

    async def get_controller(self, controller_id: int) -> Controller:
        """Gets one controller by its ID.

        :param controller_id: ID of the controller.
        :rtype: Controller
        """
        result = await self._query(
            DSL_SCHEMA.Query.controller(controllerId=controller_id).select(
                *get_selectors(Controller, ["zones.past_runs"]),
            )
        )
        return deserialize(Controller, result["controller"])

    async def get_zones(self, controller: Controller) -> list[Zone]:
        """Gets the zones of a controller.

        :param controller: Controller that has the zones.
        :rtype: list[Zone]
        """
        result = await self._query(
            DSL_SCHEMA.Query.controller(controllerId=controller.id).select(
                DSL_SCHEMA.Controller.zones.select(*get_selectors(Zone, ["past_runs"])),
            )
        )
        return deserialize(list[Zone], result["controller"]["zones"])

    async def get_zone(self, zone_id: int) -> Zone:
        """Gets one zone by its ID.

        :param zone_id: ID of the zone.
        :rtype: Zone
        """
        result = await self._query(
            DSL_SCHEMA.Query.zone(zoneId=zone_id).select(
                *get_selectors(Zone, ["past_runs"])
            )
        )
        return deserialize(Zone, result["zone"])

    async def start_zone(
        self,
        zone: Zone,
        mark_run_as_scheduled: bool = False,
        custom_run_duration: int = 0,
    ) -> None:
        """Starts a zone.

        :param zone: The zone to start.
        :param mark_run_as_scheduled: Whether to record this run as a scheduled run.
        :param custom_run_duration: Time to run the zone, in seconds. If this is
            zero, the zone runs for its configured time.
        """
        kwargs = {
            "zoneId": zone.id,
            "markRunAsScheduled": mark_run_as_scheduled,
        }
        if custom_run_duration > 0:
            kwargs["customRunDuration"] = custom_run_duration

        await self._mutation(
            DSL_SCHEMA.Mutation.startZone.args(**kwargs).select(
                *get_selectors(StatusCodeAndSummary),
            )
        )

    async def stop_zone(self, zone: Zone) -> None:
        """Stops a zone.

        :param zone: The zone to stop.
        """
        await self._mutation(
            DSL_SCHEMA.Mutation.stopZone.args(zoneId=zone.id).select(
                *get_selectors(StatusCodeAndSummary),
            )
        )

    async def start_all_zones(
        self,
        controller: Controller,
        mark_run_as_scheduled: bool = False,
        custom_run_duration: int = 0,
    ) -> None:
        """Starts all the zones of a controller.

        :param controller: The controller that has the zones.
        :param mark_run_as_scheduled: Whether to record these runs as scheduled runs.
        :param custom_run_duration: Time to run each zone, in seconds. If this is
            zero, each zone runs for its configured time.
        """
        kwargs = {
            "controllerId": controller.id,
            "markRunAsScheduled": mark_run_as_scheduled,
        }
        if custom_run_duration > 0:
            kwargs["customRunDuration"] = custom_run_duration

        await self._mutation(
            DSL_SCHEMA.Mutation.startAllZones.args(**kwargs).select(
                *get_selectors(StatusCodeAndSummary),
            )
        )

    async def stop_all_zones(self, controller: Controller) -> None:
        """Stops all the zones of a controller.

        :param controller: The controller that has the zones.
        """
        await self._mutation(
            DSL_SCHEMA.Mutation.stopAllZones.args(controllerId=controller.id).select(
                *get_selectors(StatusCodeAndSummary),
            )
        )

    async def suspend_zone(self, zone: Zone, until: datetime) -> None:
        """Suspends the schedule of a zone.

        :param zone: The zone to suspend.
        :param until: Time when the suspension ends.
        """
        await self._mutation(
            DSL_SCHEMA.Mutation.suspendZone.args(
                zoneId=zone.id,
                until=DateTime.to_json(until).value,
            ).select(
                *get_selectors(StatusCodeAndSummary),
            )
        )

    async def resume_zone(self, zone: Zone) -> None:
        """Resumes the schedule of a zone.

        :param zone: The zone to resume.
        """
        await self._mutation(
            DSL_SCHEMA.Mutation.resumeZone.args(zoneId=zone.id).select(
                *get_selectors(StatusCodeAndSummary),
            )
        )

    async def suspend_all_zones(self, controller: Controller, until: datetime) -> None:
        """Suspends the schedules of all the zones of a controller.

        :param controller: The controller that has the zones.
        :param until: Time when the suspension ends.
        """
        await self._mutation(
            DSL_SCHEMA.Mutation.suspendAllZones.args(
                controllerId=controller.id,
                until=DateTime.to_json(until).value,
            ).select(
                *get_selectors(StatusCodeAndSummary),
            )
        )

    async def resume_all_zones(self, controller: Controller) -> None:
        """Resumes the schedules of all the zones of a controller.

        :param controller: The controller that has the zones.
        """
        await self._mutation(
            DSL_SCHEMA.Mutation.resumeAllZones.args(controllerId=controller.id).select(
                *get_selectors(StatusCodeAndSummary),
            )
        )

    async def delete_zone_suspension(self, suspension: ZoneSuspension) -> None:
        """Deletes one suspension of a zone.

        Use this method when a zone has more than one suspension.

        :param suspension: The suspension to delete.
        """
        await self._mutation(
            DSL_SCHEMA.Mutation.deleteZoneSuspension.args(id=suspension.id).select()
        )

    async def get_sensors(self, controller: Controller) -> list[Sensor]:
        """Gets the sensors of a controller.

        :param controller: Controller that has the sensors.
        :rtype: list[Sensor]
        """
        result = await self._query(
            DSL_SCHEMA.Query.controller(controllerId=controller.id).select(
                DSL_SCHEMA.Controller.sensors.select(*get_selectors(Sensor)),
            )
        )
        return deserialize(list[Sensor], result["controller"]["sensors"])

    async def update_master_valve(self, controller: Controller, zone: Zone) -> None:
        """Sets the master valve of a controller.

        :param controller: Controller to change.
        :param zone: Zone to use as the master valve.
        """
        await self._mutation(
            DSL_SCHEMA.Mutation.updateControllerMasterValve.args(
                zoneNumber=zone.number.value, controllerId=controller.id
            ).select()
        )

    async def get_water_flow_summary(
        self, controller: Controller, sensor: Sensor, start: datetime, end: datetime
    ) -> SensorFlowSummary:
        """Gets the water flow summary of a sensor.

        :param controller: Controller that has the sensor.
        :param sensor: Flow sensor to get the summary for.
        :param start: Start time.
        :param end: End time.
        :rtype: SensorFlowSummary
        """
        result = await self._query(
            DSL_SCHEMA.Query.controller(controllerId=controller.id).select(
                DSL_SCHEMA.Controller.sensors.select(
                    *get_selectors(Sensor),
                    DSL_SCHEMA.Sensor.flowSummary(
                        start=int(start.timestamp()),
                        end=int(end.timestamp()),
                    ).select(*get_selectors(SensorFlowSummary)),
                ),
            )
        )

        # GraphQL cannot query for one sensor, so we must find the sensor here. This is
        # not slow in practice, because a controller usually has no more than one flow
        # sensor.
        sensors = list(
            filter(lambda s: s["id"] == sensor.id, result["controller"]["sensors"])
        )
        if len(sensors) == 0:
            raise ValueError(f"Sensor with id={sensor.id} not found")
        if "flowSummary" not in sensors[0]:
            raise ValueError(
                f"Sensor with id={sensor.id} does not have any flow information"
            )
        if sensors[0]["flowSummary"] is None:
            return SensorFlowSummary(total_water_volume=LocalizedValueType(0.0, "gal"))
        return deserialize(SensorFlowSummary, sensors[0]["flowSummary"])

    async def get_watering_report(
        self, controller: Controller, start: datetime, end: datetime
    ) -> list[WateringReportEntry]:
        """Gets the watering report of a controller for a time period.

        :param controller: The controller to get the report for.
        :param start: Start time.
        :param end: End time."""
        result = await self._query(
            DSL_SCHEMA.Query.controller(controllerId=controller.id).select(
                DSL_SCHEMA.Controller.reports.select(
                    DSL_SCHEMA.Reports.watering(
                        **{
                            "from": int(start.timestamp()),
                            "until": int(end.timestamp()),
                        }
                    ).select(*get_selectors(WateringReportEntry)),
                ),
            )
        )
        return _prune_watering_report_entries(
            deserialize(
                list[WateringReportEntry], result["controller"]["reports"]["watering"]
            ),
            start,
            end,
        )

    async def get_water_use_summary(
        self, controller: Controller, start: datetime, end: datetime
    ) -> ControllerWaterUseSummary:
        """Calculates the water use of a controller for a time period.

        :param controller: The controller to calculate the water use for.
        :param start: Start time.
        :param end: End time."""
        has_flow_sensors = controller.sensors and any(
            s.model.sensor_type == CustomSensorTypeEnum.FLOW for s in controller.sensors
        )
        selectors = [
            # Get the watering report. It contains the water used and the watering time.
            DSL_SCHEMA.Controller.reports.select(
                DSL_SCHEMA.Reports.watering(
                    **{
                        "from": int(start.timestamp()),
                        "until": int(end.timestamp()),
                    }
                ).select(*get_selectors(WateringReportEntry)),
            )
        ]
        if has_flow_sensors:
            # Get the flow summary only if there are flow sensors.
            selectors.append(
                DSL_SCHEMA.Controller.sensors.select(
                    *get_selectors(Sensor),
                    DSL_SCHEMA.Sensor.flowSummary(
                        start=int(start.timestamp()),
                        end=int(end.timestamp()),
                    ).select(*get_selectors(SensorFlowSummary)),
                )
            )
        result = await self._query(
            DSL_SCHEMA.Query.controller(controllerId=controller.id).select(*selectors)
        )

        # watering report entries
        entries = _prune_watering_report_entries(
            deserialize(
                list[WateringReportEntry], result["controller"]["reports"]["watering"]
            ),
            start,
            end,
        )

        # total active water use and time
        summary = ControllerWaterUseSummary()
        total_active_use = 0.0
        total_use = 0.0
        total_inactive_use = 0.0
        for entry in entries:
            if entry.run_event is None or entry.run_event.zone is None:
                continue

            if entry.run_event.reported_water_usage is not None and has_flow_sensors:
                active_use = entry.run_event.reported_water_usage.value
                if summary.unit is None:
                    summary.unit = entry.run_event.reported_water_usage.unit
                total_active_use += active_use
                summary.active_use_by_zone_id.setdefault(entry.run_event.zone.id, 0)
                summary.active_use_by_zone_id[entry.run_event.zone.id] += active_use

            active_time = entry.run_event.reported_duration
            summary.total_active_time += active_time
            summary.active_time_by_zone_id.setdefault(
                entry.run_event.zone.id, timedelta()
            )
            summary.active_time_by_zone_id[entry.run_event.zone.id] += active_time

        if not has_flow_sensors:
            return summary

        # total inactive water use
        for sensor_json in result["controller"]["sensors"]:
            sensor = deserialize(SensorWithFlowSummary, sensor_json)
            if (
                sensor.flow_summary
                and sensor.model.sensor_type == CustomSensorTypeEnum.FLOW
            ):
                total_use += sensor.flow_summary.total_water_volume.value
                if summary.unit is None:
                    summary.unit = sensor.flow_summary.total_water_volume.unit

        # Correct for small errors. The watering report and the flow summaries are not
        # always updated at the same time.
        if total_use > total_active_use:
            total_inactive_use = total_use - total_active_use
        else:
            total_use = total_active_use

        summary.total_use = total_use
        summary.total_active_use = total_active_use
        summary.total_inactive_use = total_inactive_use
        return summary

    async def set_standard_program_days(
        self,
        controller: Controller,
        program: StandardProgram,
        days: Iterable[DaysOfWeekEnum],
    ) -> None:
        """Sets the days on which a standard watering program runs.

        This method first gets the current settings of the program. These include the
        conditional watering adjustments and the zone run times. It then sends them back
        in the ``updateStandardProgram`` call, so that they do not change. The program
        must use the day-of-week (``"dow"``) day pattern.

        :param controller: The controller that has the program.
        :param program: The standard program to change.
        :param days: Days of the week on which the program runs. If this is empty, the
            program does not run on any day.
        :raises ValueError: If the program does not exist, if it does not use the
            ``"dow"`` day pattern, or if a day is not valid.
        """
        day_pattern = _days_to_day_pattern(days)
        if (
            program.standard_program_day_pattern
            and program.standard_program_day_pattern != "dow"
        ):
            raise ValueError(
                "Only 'dow' day pattern is supported, "
                f"got {program.standard_program_day_pattern!r}"
            )

        result = await self._query(
            DSL_SCHEMA.Query.controller(controllerId=controller.id).select(
                DSL_SCHEMA.Controller.programs.select(
                    DSLInlineFragment()
                    .on(DSL_SCHEMA.StandardProgram)
                    .select(
                        *get_selectors(StandardProgram),
                        DSL_SCHEMA.StandardProgram.conditionalWateringAdjustments(
                            controllerId=controller.id
                        ).select(*get_selectors(WateringProgramAdjustment)),
                        DSL_SCHEMA.StandardProgram.applications.select(
                            *get_selectors(
                                StandardProgramApplication, ["standard_program"]
                            )
                        ),
                    )
                )
            )
        )
        programs = (result.get("controller") or {}).get("programs") or []
        matched = [p for p in programs if p.get("id") == program.id]
        if not matched:
            raise ValueError(f"Standard program with id={program.id} not found")

        current = deserialize(_StandardProgramDetails, matched[0])
        if current.standard_program_day_pattern != "dow":
            raise ValueError(
                "Only 'dow' day pattern is supported, "
                f"got {current.standard_program_day_pattern!r}"
            )

        valid_from = (
            int(current.time_range.valid_from.timestamp())
            if current.time_range.valid_from is not None
            else None
        )
        valid_to = (
            int(current.time_range.valid_to.timestamp())
            if current.time_range.valid_to is not None
            else None
        )
        zone_run_times = [
            {
                "zoneNumber": app.zone.number.value,
                "runTimeGroupId": None,
                "runDuration": int(app.run_time_group.duration.total_seconds() // 60),
            }
            for app in current.applications
        ]

        await self._mutation(
            DSL_SCHEMA.Mutation.updateStandardProgram.args(
                programId=current.id,
                controllerId=controller.id,
                name=current.name,
                programType=current.scheduling_method.value,
                dayPattern=day_pattern,
                standardProgramDayPattern="dow",
                startTimes=[t.strftime("%H:%M") for t in current.start_times],
                zoneRunTimes=zone_run_times,
                scheduleAdjustmentIds=[
                    adj.id for adj in current.conditional_watering_adjustments
                ],
                seasonalAdjustmentFactors=current.monthly_watering_adjustments,
                validFrom=valid_from,
                validTo=valid_to,
                ignoreRainSensor=current.ignore_rain_sensor,
            ).select(DSL_SCHEMA.StandardProgram.id)
        )
