"""Client that uses the Hydrawise GraphQL and REST APIs."""

import logging
from asyncio import Lock
from collections.abc import Awaitable, Callable, Coroutine, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import wraps
from typing import Any, ParamSpec, TypeVar

from .auth import HybridAuth
from .base import HydrawiseBase
from .client import Hydrawise
from .const import DEFAULT_APP_ID
from .exceptions import APIError, Error, NotAuthorizedError, ThrottledError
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

_LOGGER = logging.getLogger("pydrawise")


@dataclass
class Throttler:
    """Limits the number of calls in a time window that repeats.

    Each call uses one token. When a new window starts, all the tokens are
    available again.

    :param epoch_interval: Length of each time window.
    :param last_epoch: Time when the current window started.
    :param tokens_per_epoch: Maximum number of tokens to use in each window.
    :param tokens: Number of tokens used in the current window.
    """

    epoch_interval: timedelta
    last_epoch: datetime = datetime.min
    tokens_per_epoch: int = 1
    tokens: int = 0

    @property
    def next_epoch(self) -> datetime:
        """Time when the current window ends and a new window starts."""
        return self.last_epoch + self.epoch_interval

    def check(self, tokens: int = 1) -> bool:
        """Returns whether the given number of tokens is available now.

        :param tokens: Number of tokens that the caller wants to use.
        """
        if datetime.now() > self.next_epoch:
            return tokens <= self.tokens_per_epoch
        return (self.tokens + tokens) <= self.tokens_per_epoch

    def mark(self) -> None:
        """Records the use of one token, and starts a new window if necessary."""
        if (now := datetime.now()) > self.next_epoch:
            self.last_epoch = now
            self.tokens = 1
            return
        self.tokens += 1

    @property
    def debug_str(self) -> str:
        """Text that shows the current state of the throttler."""
        next_epoch_delta = self.next_epoch - datetime.now()
        return f"{self.tokens}/{self.tokens_per_epoch} tokens used; next epoch in: {next_epoch_delta}"


T = TypeVar("T")
P = ParamSpec("P")


def throttle(fn: Callable[P, Awaitable[T]]) -> Callable[P, Coroutine[None, None, T]]:
    """Decorator that limits how often a HybridClient method calls the GraphQL API.

    The cache key is the first argument of the method. If this argument is a
    Controller, the key is its ID. While GraphQL tokens are available, the
    decorator calls the method and caches the result. When no tokens are left,
    it returns the cached result for that key. If there is no cached result, it
    raises ThrottledError.

    :param fn: The HybridClient method to wrap.
    """

    @wraps(fn)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> T:
        assert len(args) > 1
        assert isinstance(args[0], HybridClient)
        self: HybridClient = args[0]
        # Keep the cache on the instance, not in this closure. Python creates the
        # closure only once for each decorated method, when it defines the class. Thus,
        # all the HybridClient objects in the process would share a cache in the
        # closure.
        cache: dict[str, T] = self._throttle_cache.setdefault(fn.__name__, {})
        k = str(args[1].id if isinstance(args[1], Controller) else args[1])
        async with self._lock:
            if self._gql_throttle.check():
                v = await fn(*args, **kwargs)
                self._gql_throttle.mark()
                cache[k] = v
            elif k not in cache:
                raise ThrottledError
            return cache[k]

    return wrapper


class HybridClient(HydrawiseBase):
    """Client that uses both the GraphQL API and the REST API of Hydrawise.

    This client uses the GraphQL API when it can. When the limit on GraphQL
    requests is reached, it uses the REST API and caches the results. Use this
    client if your application polls frequently and must stay below the
    Hydrawise GraphQL rate limits.

    Create this client with a HybridAuth object. The HybridAuth object
    authenticates and sends requests for both APIs.
    """

    def __init__(
        self,
        auth: HybridAuth,
        app_id: str = DEFAULT_APP_ID,
        gql_client: Hydrawise | None = None,
        gql_throttle: Throttler | None = None,
        rest_throttle: Throttler | None = None,
    ) -> None:
        """Initializes the client.

        :param auth: Object that authenticates and sends requests for both APIs.
        :param app_id: ID of the application that uses the Hydrawise API.
        :param gql_client: GraphQL client to use. If you do not give one, this client creates it.
        :param gql_throttle: Throttler that limits calls to the GraphQL API.
        :param rest_throttle: Throttler that limits calls to the REST API.
        """
        if gql_client is None:
            gql_client = Hydrawise(auth, app_id)
        self._gql_client = gql_client
        self._auth = auth
        self._lock = Lock()
        self._user: User | None = None
        self._controllers: dict[int, Controller] = {}
        self._zones: dict[int, Zone] = {}
        self._rest_ok: set[int] = set()
        # Results that @throttle caches. The keys are the method names.
        self._throttle_cache: dict[str, dict[str, Any]] = {}
        if gql_throttle is None:
            gql_throttle = Throttler(
                epoch_interval=timedelta(minutes=30), tokens_per_epoch=5
            )
        self._gql_throttle: Throttler = gql_throttle
        if rest_throttle is None:
            rest_throttle = Throttler(
                epoch_interval=timedelta(minutes=1), tokens_per_epoch=2
            )
        self._rest_throttle: Throttler = rest_throttle

    async def get_user(self, fetch_zones: bool = True) -> User:
        """Gets the authenticated user.

        This method uses the GraphQL API while tokens are available. When no tokens are
        left, it updates the zones from the REST API.

        :param fetch_zones: Whether to include zones in the controller response.
        :rtype: User
        """
        async with self._lock:
            if self._user is None or self._gql_throttle.check():
                self._user = await self._gql_client.get_user(fetch_zones=fetch_zones)
                self._gql_throttle.mark()
                for controller in self._user.controllers:
                    self._controllers[controller.id] = controller
                    for zone in controller.zones:
                        self._zones[zone.id] = zone
            elif fetch_zones:
                # If the caller did not ask for zones, there is nothing to update. The
                # REST API does not return useful data for a User.
                await self._update_zones()
            else:
                _LOGGER.debug(
                    "GQL get_user throttled: %s", self._gql_throttle.debug_str
                )

            return self._user

    async def get_controllers(
        self, fetch_zones: bool = True, fetch_sensors: bool = True
    ) -> list[Controller]:
        """Gets all the controllers in the user's account.

        This method uses the GraphQL API while tokens are available, and caches the
        results. When no tokens are left, it returns the cached controllers and updates
        their zones from the REST API.

        :param fetch_zones: Whether to include zones in the response.
        :param fetch_sensors: Whether to include sensors in the response.
        :rtype: list[Controller]
        """
        async with self._lock:
            if not self._controllers or self._gql_throttle.check():
                controllers = await self._gql_client.get_controllers(
                    fetch_zones, fetch_sensors
                )
                self._gql_throttle.mark()
                # Make sure that there are enough tokens to refresh the user and all the
                # controllers.
                self._rest_throttle.tokens_per_epoch = len(controllers) + 1
                for controller in controllers:
                    self._controllers[controller.id] = controller
                    for zone in controller.zones:
                        self._zones[zone.id] = zone
            elif fetch_zones:
                # If the caller did not ask for zones, there is nothing to update. The
                # REST API does not return useful data for a User.
                await self._update_zones()
            else:
                _LOGGER.debug(
                    "GQL get_controllers() throttled: %s", self._gql_throttle.debug_str
                )
        return list(self._controllers.values())

    async def get_controller(self, controller_id: int) -> Controller:
        """Gets one controller by its ID.

        This method uses the GraphQL API while tokens are available. When no tokens are
        left, it returns the cached controller.

        :param controller_id: ID of the controller.
        :rtype: Controller
        """
        async with self._lock:
            if not self._controllers.get(controller_id) or self._gql_throttle.check():
                self._controllers[
                    controller_id
                ] = await self._gql_client.get_controller(controller_id)
                self._gql_throttle.mark()
            else:
                _LOGGER.debug(
                    "GQL get_controller() throttled: %s", self._gql_throttle.debug_str
                )
        return self._controllers[controller_id]

    async def get_zones(self, controller: Controller) -> list[Zone]:
        """Gets the zones of a controller.

        This method uses the GraphQL API while tokens are available. When no tokens are
        left, it updates the zones from the REST API.

        :param controller: Controller that has the zones.
        :rtype: list[Zone]
        """
        async with self._lock:
            if not self._controllers.get(controller.id) or self._gql_throttle.check():
                zones = await self._gql_client.get_zones(controller)
                self._gql_throttle.mark()
                if controller.id not in self._controllers:
                    self._controllers[controller.id] = controller
                self._controllers[controller.id].zones = zones
                for zone in zones:
                    self._zones[zone.id] = zone
            else:
                _LOGGER.debug(
                    "GQL get_zones() throttled: %s", self._gql_throttle.debug_str
                )
                await self._update_zones(controller)

        return self._controllers[controller.id].zones

    async def _update_zones(self, controller: Controller | None = None) -> None:
        if controller:
            controller_ids = [controller.id]
        else:
            controller_ids = list(self._controllers.keys())

        if not self._rest_throttle.check(len(controller_ids)):
            # There are not enough tokens to update all the controllers, so do not
            # update any.
            _LOGGER.debug(
                "REST _update_zones() throttled: %s", self._rest_throttle.debug_str
            )
            return

        last_err: Error | None = None
        succeeded = 0
        for controller_id in controller_ids:
            try:
                json = await self._auth.get(
                    "statusschedule.php", controller_id=controller_id
                )
            except (NotAuthorizedError, APIError) as e:
                # The REST API key is valid for only one controller. If the account has
                # more controllers, the API returns an error for each of the others. The
                # error is "API key not valid" (a 404) or a 403 (for example, if a
                # controller has no serial number). We count the successful updates. If
                # one or more controllers are successful, we expect the other failures
                # and ignore them.
                _LOGGER.debug(
                    "REST update skipped for controller %s (likely secondary): %s",
                    controller_id,
                    e,
                )
                last_err = e
                continue
            self._rest_ok.add(controller_id)
            self._rest_throttle.mark()
            self._rest_throttle.epoch_interval = timedelta(seconds=json["nextpoll"])
            zones = []
            for zone_json in json["relays"]:
                if zone := self._zones.get(zone_json["relay_id"]):
                    # The data of this zone came from the GraphQL API, possibly with
                    # later updates from the REST API. It is more reliable than the data
                    # from this one REST poll.
                    zone.update_with_json(zone_json, trust_suspension_sentinel=False)
                else:
                    # This zone came from the REST API and not from the GraphQL API, so
                    # its data is not complete.
                    self._zones[zone_json["relay_id"]] = Zone.from_json(zone_json)
                zones.append(self._zones[zone_json["relay_id"]])
            self._controllers[controller_id].zones = zones
            succeeded += 1
        if succeeded == 0 and last_err is not None:
            # All the updates failed. If a controller that is not in this batch was
            # successful before, the API key is good. In that case, we expect these
            # failures and do not raise an error. If not, raise the error. It is
            # NotAuthorizedError only if the API rejected the key. For all other
            # failures it is APIError, and the caller can try again at the next poll.
            if not (self._rest_ok - set(controller_ids)):
                raise last_err

    @throttle
    async def get_zone(self, zone_id: int) -> Zone:
        """Gets one zone by its ID.

        This method always uses the GraphQL API, because the REST API cannot get one
        zone. When no GraphQL tokens are left, it returns the last result for this zone
        ID. If there is no such result, it raises ThrottledError.

        :param zone_id: ID of the zone.
        :rtype: Zone
        """
        # The REST API cannot get one zone, so we query the GraphQL API.
        #
        # We do not update the _zones cache. To know which controller has the zone, we
        # would have to examine every controller.
        #
        # Home Assistant does not use this method, so this difference is probably not a
        # problem.
        return await self._gql_client.get_zone(zone_id)

    async def start_zone(
        self,
        zone: Zone,
        mark_run_as_scheduled: bool = False,
        custom_run_duration: int = 0,
    ) -> None:
        """Starts a zone. Always uses the GraphQL API.

        :param zone: The zone to start.
        :param mark_run_as_scheduled: Whether to record this run as a scheduled run.
        :param custom_run_duration: Time to run the zone, in seconds. If this is
            zero, the zone runs for its configured time.
        """
        return await self._gql_client.start_zone(
            zone, mark_run_as_scheduled, custom_run_duration
        )

    async def stop_zone(self, zone: Zone) -> None:
        """Stops a zone. Always uses the GraphQL API.

        :param zone: The zone to stop.
        """
        return await self._gql_client.stop_zone(zone)

    async def start_all_zones(
        self,
        controller: Controller,
        mark_run_as_scheduled: bool = False,
        custom_run_duration: int = 0,
    ) -> None:
        """Starts all the zones of a controller. Always uses the GraphQL API.

        :param controller: The controller that has the zones.
        :param mark_run_as_scheduled: Whether to record these runs as scheduled runs.
        :param custom_run_duration: Time to run each zone, in seconds. If this is
            zero, each zone runs for its configured time.
        """
        return await self._gql_client.start_all_zones(
            controller, mark_run_as_scheduled, custom_run_duration
        )

    async def stop_all_zones(self, controller: Controller) -> None:
        """Stops all the zones of a controller. Always uses the GraphQL API.

        :param controller: The controller that has the zones.
        """
        return await self._gql_client.stop_all_zones(controller)

    async def suspend_zone(self, zone: Zone, until: datetime) -> None:
        """Suspends the schedule of a zone. Always uses the GraphQL API.

        :param zone: The zone to suspend.
        :param until: Time when the suspension ends.
        """
        return await self._gql_client.suspend_zone(zone, until)

    async def resume_zone(self, zone: Zone) -> None:
        """Resumes the schedule of a zone. Always uses the GraphQL API.

        :param zone: The zone to resume.
        """
        return await self._gql_client.resume_zone(zone)

    async def suspend_all_zones(self, controller: Controller, until: datetime) -> None:
        """Suspends the schedules of all the zones of a controller.

        Always uses the GraphQL API.

        :param controller: The controller that has the zones.
        :param until: Time when the suspension ends.
        """
        return await self._gql_client.suspend_all_zones(controller, until)

    async def resume_all_zones(self, controller: Controller) -> None:
        """Resumes the schedules of all the zones of a controller.

        Always uses the GraphQL API.

        :param controller: The controller that has the zones.
        """
        return await self._gql_client.resume_all_zones(controller)

    async def delete_zone_suspension(self, suspension: ZoneSuspension) -> None:
        """Deletes one suspension of a zone. Always uses the GraphQL API.

        Use this method when a zone has more than one suspension.

        :param suspension: The suspension to delete.
        """
        return await self._gql_client.delete_zone_suspension(suspension)

    @throttle
    async def get_sensors(self, controller: Controller) -> list[Sensor]:
        """Gets the sensors of a controller.

        This method always uses the GraphQL API. When no GraphQL tokens are left, it
        returns the last result for this controller. If there is no such result, it
        raises ThrottledError.

        :param controller: Controller that has the sensors.
        :rtype: list[Sensor]
        """
        return await self._gql_client.get_sensors(controller)

    async def update_master_valve(self, controller: Controller, zone: Zone) -> None:
        """Sets the master valve of a controller. Always uses the GraphQL API.

        :param controller: Controller to change.
        :param zone: Zone to use as the master valve.
        """
        return await self._gql_client.update_master_valve(controller, zone)

    async def get_water_flow_summary(
        self, controller: Controller, sensor: Sensor, start: datetime, end: datetime
    ) -> SensorFlowSummary:
        """Gets the water flow summary of a sensor. Always uses the GraphQL API.

        :param controller: Controller that has the sensor.
        :param sensor: Flow sensor to get the summary for.
        :param start: Start time.
        :param end: End time.
        :rtype: SensorFlowSummary
        """
        return await self._gql_client.get_water_flow_summary(
            controller, sensor, start, end
        )

    async def get_watering_report(
        self, controller: Controller, start: datetime, end: datetime
    ) -> list[WateringReportEntry]:
        """Gets the watering report of a controller for a time period.

        Always uses the GraphQL API.

        :param controller: The controller to get the report for.
        :param start: Start time.
        :param end: End time.
        """
        return await self._gql_client.get_watering_report(controller, start, end)

    async def get_water_use_summary(
        self, controller: Controller, start: datetime, end: datetime
    ) -> ControllerWaterUseSummary:
        """Calculates the water use of a controller for a time period.

        Always uses the GraphQL API.

        :param controller: The controller to calculate the water use for.
        :param start: Start time.
        :param end: End time.
        """
        return await self._gql_client.get_water_use_summary(controller, start, end)

    async def set_standard_program_days(
        self,
        controller: Controller,
        program: StandardProgram,
        days: Iterable[DaysOfWeekEnum],
    ) -> None:
        """Sets the days on which a standard watering program runs.

        Always uses the GraphQL API.

        :param controller: The controller that has the program.
        :param program: The standard program to change.
        :param days: Days of the week on which the program runs. If this is
            empty, the program does not run on any day.
        """
        return await self._gql_client.set_standard_program_days(
            controller, program, days
        )
