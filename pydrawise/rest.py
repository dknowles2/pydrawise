"""Asynchronous client for the Hydrawise REST API."""

from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

from .auth import RestAuth
from .base import HydrawiseBase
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


class RestClient(HydrawiseBase):
    """Asynchronous client for the Hydrawise v1 REST API.

    This client must stay compatible with client.Hydrawise.
    """

    def __init__(self, auth: RestAuth) -> None:
        """Initializer.

        :param auth: Object that authenticates and sends requests.
        """
        self._auth = auth
        self.next_poll = timedelta(0)

    async def _get(self, path: str, **kwargs: Any) -> dict:
        json = await self._auth.get(path, **kwargs)
        if "nextpoll" in json:
            self.next_poll = timedelta(seconds=json["nextpoll"])
        return json

    async def get_user(self, fetch_zones: bool = True) -> User:
        """Gets the authenticated user.

        :param fetch_zones: Whether to include zones in the response.
        :rtype: User
        """
        resp_json = await self._get("customerdetails.php")
        user = User(
            id=0,
            customer_id=resp_json["customer_id"],
            name="",
            email="",
            controllers=[Controller.from_json(c) for c in resp_json["controllers"]],
        )
        if fetch_zones:
            for controller in user.controllers:
                controller.zones = await self.get_zones(controller)
        return user

    async def get_controllers(
        self, fetch_zones: bool = True, fetch_sensors: bool = True
    ) -> list[Controller]:
        """Gets all the controllers in the user's account.

        :param fetch_zones: Whether to include zones in the response.
        :param fetch_sensors: Not used. The v1 REST API does not report sensors.
        :rtype: list[Controller]
        """
        _ = fetch_sensors  # unused
        resp_json = await self._get("customerdetails.php", type="controllers")
        controllers = [Controller.from_json(c) for c in resp_json["controllers"]]
        if fetch_zones:
            for controller in controllers:
                controller.zones = await self.get_zones(controller)
        return controllers

    async def get_controller(self, controller_id: int) -> Controller:
        """Not available in the Hydrawise v1 REST API.

        :param controller_id: ID of the controller.
        :raises NotImplementedError: always.
        """
        _ = controller_id  # unused
        raise NotImplementedError

    async def get_zones(self, controller: Controller) -> list[Zone]:
        """Gets the zones of a controller.

        :param controller: Controller that has the zones.
        :rtype: list[Zone]
        """
        resp_json = await self._get("statusschedule.php", controller_id=controller.id)
        return [Zone.from_json(z) for z in resp_json["relays"]]

    async def get_zone(self, zone_id: int) -> Zone:
        """Not available in the Hydrawise v1 REST API.

        :param zone_id: ID of the zone.
        :raises NotImplementedError: always.
        """
        _ = zone_id  # unused
        raise NotImplementedError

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
        _ = mark_run_as_scheduled  # unused.
        params = {
            "action": "run",
            "relay_id": zone.id,
            "period_id": 999,
        }
        if custom_run_duration > 0:
            params["custom"] = custom_run_duration
        await self._get("setzone.php", **params)

    async def stop_zone(self, zone: Zone) -> None:
        """Stops a zone.

        :param zone: The zone to stop.
        """
        await self._get("setzone.php", action="stop", relay_id=zone.id)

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
        _ = mark_run_as_scheduled  # unused
        params = {
            "action": "runall",
            "controller_id": controller.id,
            "period_id": 999,
        }
        if custom_run_duration > 0:
            params["custom"] = custom_run_duration
        await self._get("setzone.php", **params)

    async def stop_all_zones(self, controller: Controller) -> None:
        """Stops all the zones of a controller.

        :param controller: The controller that has the zones.
        """
        await self._get("setzone.php", action="stopall", controller_id=controller.id)

    async def suspend_zone(self, zone: Zone, until: datetime) -> None:
        """Suspends the schedule of a zone.

        :param zone: The zone to suspend.
        :param until: Time when the suspension ends.
        """
        await self._get(
            "setzone.php",
            action="suspend",
            relay_id=zone.id,
            period_id=999,
            custom=int(until.timestamp()),
        )

    async def resume_zone(self, zone: Zone) -> None:
        """Resumes the schedule of a zone.

        :param zone: The zone to resume.
        """
        await self._get("setzone.php", action="suspend", relay_id=zone.id, period_id=0)

    async def suspend_all_zones(self, controller: Controller, until: datetime) -> None:
        """Suspends the schedules of all the zones of a controller.

        :param controller: The controller that has the zones.
        :param until: Time when the suspension ends.
        """
        await self._get(
            "setzone.php",
            action="suspendall",
            controller_id=controller.id,
            period_id=999,
            custom=int(until.timestamp()),
        )

    async def resume_all_zones(self, controller: Controller) -> None:
        """Resumes the schedules of all the zones of a controller.

        :param controller: The controller that has the zones.
        """
        await self._get(
            "setzone.php", action="suspendall", period_id=0, controller_id=controller.id
        )

    async def delete_zone_suspension(self, suspension: ZoneSuspension) -> None:
        """Not available in the Hydrawise v1 REST API.

        :param suspension: The suspension to delete.
        :raises NotImplementedError: always.
        """
        _ = suspension  # unused
        raise NotImplementedError

    async def get_sensors(self, controller: Controller) -> list[Sensor]:
        """Not available in the Hydrawise v1 REST API.

        :raises NotImplementedError: always.
        """
        raise NotImplementedError

    async def update_master_valve(self, controller: Controller, zone: Zone) -> None:
        """Not available in the Hydrawise v1 REST API.

        :raises NotImplementedError: always.
        """
        raise NotImplementedError

    async def get_water_flow_summary(
        self, controller: Controller, sensor: Sensor, start: datetime, end: datetime
    ) -> SensorFlowSummary:
        """Not available in the Hydrawise v1 REST API.

        :raises NotImplementedError: always.
        """
        raise NotImplementedError

    async def get_watering_report(
        self, controller: Controller, start: datetime, end: datetime
    ) -> list[WateringReportEntry]:
        """Not available in the Hydrawise v1 REST API.

        :raises NotImplementedError: always.
        """
        raise NotImplementedError

    async def get_water_use_summary(
        self, controller: Controller, start: datetime, end: datetime
    ) -> ControllerWaterUseSummary:
        """Not available in the Hydrawise v1 REST API.

        :raises NotImplementedError: always.
        """
        raise NotImplementedError

    async def set_standard_program_days(
        self,
        controller: Controller,
        program: StandardProgram,
        days: Iterable[DaysOfWeekEnum],
    ) -> None:
        """Not available in the Hydrawise v1 REST API.

        :raises NotImplementedError: always.
        """
        raise NotImplementedError
