"""Base classes for the Hydrawise clients."""

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from datetime import datetime

import aiohttp

from .schema import (
    Controller,
    ControllerWaterUseSummary,
    DaysOfWeekEnum,
    Sensor,
    SensorFlowSummary,
    StandardProgram,
    User,
    WateringReportEntry,
    Zone,
    ZoneSuspension,
)


class BaseAuth(ABC):
    """Base class for authentication objects."""

    _session: aiohttp.ClientSession | None = None

    @property
    def session(self) -> aiohttp.ClientSession | None:
        """The session from the caller, or None if this object makes its own sessions."""
        return self._session

    @asynccontextmanager
    async def _client_session(self) -> AsyncIterator[aiohttp.ClientSession]:
        """Yields a session to use for one request.

        If the caller supplied a session, this method yields that session and does not
        close it. The caller must close it. If not, this method creates a new session
        and closes it after the request.
        """
        if self._session is not None:
            yield self._session
            return
        async with aiohttp.ClientSession() as session:
            yield session

    @abstractmethod
    async def check(self) -> bool:
        """Checks that the credentials are valid.

        Returns True if they are valid. If they are not valid, this method must raise
        NotAuthorizedError.
        """


class HydrawiseBase(ABC):
    """Base class for all the Hydrawise clients."""

    @abstractmethod
    async def get_user(self, fetch_zones: bool = True) -> User:
        """Gets the authenticated user.

        :param fetch_zones: Whether to include zones in the response.
        :rtype: User
        """

    @abstractmethod
    async def get_controllers(
        self, fetch_zones: bool = True, fetch_sensors: bool = True
    ) -> list[Controller]:
        """Gets all the controllers in the user's account.

        :param fetch_zones: Whether to include zones in the response.
        :param fetch_sensors: Whether to include sensors in the response.
        :rtype: list[Controller]
        """

    @abstractmethod
    async def get_controller(self, controller_id: int) -> Controller:
        """Gets one controller by its ID.

        :param controller_id: ID of the controller.
        :rtype: Controller
        """

    @abstractmethod
    async def get_zones(self, controller: Controller) -> list[Zone]:
        """Gets the zones of a controller.

        :param controller: Controller that has the zones.
        :rtype: list[Zone]
        """

    @abstractmethod
    async def get_zone(self, zone_id: int) -> Zone:
        """Gets one zone by its ID.

        :param zone_id: ID of the zone.
        :rtype: Zone
        """

    @abstractmethod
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

    @abstractmethod
    async def stop_zone(self, zone: Zone) -> None:
        """Stops a zone.

        :param zone: The zone to stop.
        """

    @abstractmethod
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

    @abstractmethod
    async def stop_all_zones(self, controller: Controller) -> None:
        """Stops all the zones of a controller.

        :param controller: The controller that has the zones.
        """

    @abstractmethod
    async def suspend_zone(self, zone: Zone, until: datetime) -> None:
        """Suspends the schedule of a zone.

        :param zone: The zone to suspend.
        :param until: Time when the suspension ends.
        """

    @abstractmethod
    async def resume_zone(self, zone: Zone) -> None:
        """Resumes the schedule of a zone.

        :param zone: The zone to resume.
        """

    @abstractmethod
    async def suspend_all_zones(self, controller: Controller, until: datetime) -> None:
        """Suspends the schedules of all the zones of a controller.

        :param controller: The controller that has the zones.
        :param until: Time when the suspension ends.
        """

    @abstractmethod
    async def resume_all_zones(self, controller: Controller) -> None:
        """Resumes the schedules of all the zones of a controller.

        :param controller: The controller that has the zones.
        """

    @abstractmethod
    async def delete_zone_suspension(self, suspension: ZoneSuspension) -> None:
        """Deletes one suspension of a zone.

        Use this method when a zone has more than one suspension.

        :param suspension: The suspension to delete.
        """

    @abstractmethod
    async def get_sensors(self, controller: Controller) -> list[Sensor]:
        """Gets the sensors of a controller.

        :param controller: Controller that has the sensors.
        :rtype: list[Sensor]
        """

    @abstractmethod
    async def update_master_valve(self, controller: Controller, zone: Zone) -> None:
        """Sets the master valve of a controller.

        :param controller: Controller to change.
        :param zone: Zone to use as the master valve.
        """

    @abstractmethod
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

    @abstractmethod
    async def get_watering_report(
        self, controller: Controller, start: datetime, end: datetime
    ) -> list[WateringReportEntry]:
        """Gets the watering report of a controller for a time period.

        :param controller: The controller to get the report for.
        :param start: Start time.
        :param end: End time."""

    @abstractmethod
    async def get_water_use_summary(
        self, controller: Controller, start: datetime, end: datetime
    ) -> ControllerWaterUseSummary:
        """Calculates the water use of a controller for a time period.

        :param controller: The controller to calculate the water use for.
        :param start: Start time.
        :param end: End time."""

    @abstractmethod
    async def set_standard_program_days(
        self,
        controller: Controller,
        program: StandardProgram,
        days: Iterable[DaysOfWeekEnum],
    ) -> None:
        """Sets the days on which a standard watering program runs.

        The program must use the day-of-week (``"dow"``) day pattern.

        :param controller: The controller that has the program.
        :param program: The standard program to change.
        :param days: Days of the week on which the program runs. If this is
            empty, the program does not run on any day.
        :raises ValueError: If the program does not exist, if it does not use the
            ``"dow"`` day pattern, or if a day is not valid.
        """
