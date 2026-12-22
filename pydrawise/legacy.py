"""Client for the Hydrawise REST API.

This module must stay compatible with https://github.com/ptcryan/hydrawiser.
"""

import time
from typing import Any

import aiohttp
import requests

from .auth import RestAuth
from .const import REST_URL
from .exceptions import NotInitializedError, UnknownError
from .rest import RestClient

_TIMEOUT = 10  # seconds


class LegacyHydrawiseAsync(RestClient):
    """Asynchronous client for the Hydrawise v1 API.

    This class exists for compatibility with earlier versions of pydrawise. For
    new code, use rest.RestClient.
    """

    def __init__(
        self, user_token: str, session: aiohttp.ClientSession | None = None
    ) -> None:
        """Initializer.

        :param user_token: The API key for the Hydrawise REST API.
        :param session: Optional aiohttp ClientSession to use for requests. If you do not
            give a session, pydrawise creates a new session for each request.
            If you give a session, you must close it.
        """
        super().__init__(RestAuth(user_token, session=session))


class LegacyHydrawise:
    """Synchronous client for the Hydrawise v1 API.

    This class must stay mostly compatible with
    https://github.com/ptcryan/hydrawiser.
    """

    def __init__(self, user_token: str, load_on_init: bool = True) -> None:
        """Initializer.

        :param user_token: The API key for the Hydrawise REST API.
        :param load_on_init: Whether to get the controller data and status when the
            object is created. This blocks until the data arrives.
        """
        self._api_key = user_token
        self.controller_info: dict[str, Any] = {}
        self.controller_status: dict[str, Any] = {}
        if load_on_init:
            self.update_controller_info()

    @property
    def current_controller(self) -> dict:
        """The raw JSON of the first controller in the account.

        This is empty if the client has not loaded the controller data.
        """
        controllers = self.controller_info.get("controllers", [])
        if not controllers:
            return {}
        return controllers[0]

    @property
    def status(self) -> str | None:
        """Status text of the current controller (for example, "All good!")."""
        return self.current_controller.get("status")

    @property
    def controller_id(self) -> int | None:
        """ID of the current controller."""
        return self.current_controller.get("controller_id")

    @property
    def customer_id(self) -> int | None:
        """ID of the customer account."""
        return self.controller_info.get("customer_id")

    @property
    def num_relays(self) -> int:
        """Number of zones (relays) on the current controller."""
        return len(self.controller_status.get("relays", []))

    @property
    def relays(self) -> list[dict]:
        """Raw JSON of each zone (relay) on the current controller.

        The list is in the sequence of the zone numbers.
        """
        relays = self.controller_status.get("relays", [])
        return sorted(relays, key=lambda r: r["relay"])

    @property
    def relays_by_id(self) -> dict[int, dict]:
        """Raw JSON of each zone. The keys are the relay IDs."""
        return {r["relay_id"]: r for r in self.controller_status.get("relays", [])}

    @property
    def relays_by_zone_number(self) -> dict[int, dict]:
        """Raw JSON of each zone. The keys are the zone (relay) numbers."""
        return {r["relay"]: r for r in self.controller_status.get("relays", [])}

    @property
    def name(self) -> str | None:
        """Name of the current controller."""
        return self.current_controller.get("name")

    @property
    def sensors(self) -> list[dict]:
        """Raw JSON of the sensors on the current controller."""
        return self.controller_status.get("sensors", [])

    @property
    def running(self) -> str | None:
        """Raw JSON of the zone that runs now, if there is one."""
        return self.controller_status.get("running")

    def update_controller_info(self) -> bool:
        """Gets the latest controller data and status from Hydrawise.

        :rtype: bool
        """
        self.controller_info = self._get_controller_info()
        self.controller_status = self._get_controller_status()
        return True

    def _get(self, path: str, **kwargs: Any) -> dict:
        url = f"{REST_URL}/{path}"
        params = {"api_key": self._api_key}
        params.update(kwargs)
        resp = requests.get(url, params=params, timeout=_TIMEOUT)

        if resp.status_code != 200:
            resp.raise_for_status()

        resp_json = resp.json()
        if "error_message" in resp_json:
            raise UnknownError(resp_json["error_message"])

        return resp_json

    def _get_controller_info(self) -> dict:
        return self._get("customerdetails.php", type="controllers")

    def _get_controller_status(self) -> dict:
        return self._get("statusschedule.php")

    def suspend_zone(self, days: int, zone: int | None = None) -> dict:
        """Suspends the schedule of one zone or all zones for a number of days.

        :param days: Number of days to suspend for, from now. If this is zero or less,
            the method removes the current suspension.
        :param zone: Number of the zone (relay) to suspend. If you do not give a number,
            the method suspends all the zones on the current controller.
        :rtype: dict
        """
        params: dict[str, Any] = {}

        if days > 0:
            params["custom"] = int(time.time() + (days * 24 * 60 * 60))
            params["period_id"] = 999
        else:
            params["period_id"] = 0

        if zone is None:
            params["action"] = "suspendall"
            return self._get("setzone.php", **params)

        if not self.relays:
            raise NotInitializedError("No zones loaded")

        params["action"] = "suspend"
        params["relay_id"] = self.relays_by_zone_number[zone]["relay_id"]
        return self._get("setzone.php", **params)

    def run_zone(self, minutes: int, zone: int | None = None) -> dict:
        """Starts or stops one zone or all zones.

        :param minutes: Number of minutes to run for. If this is zero or less, the
            method stops the zones.
        :param zone: Number of the zone (relay) to start or stop. If you do not give a
            number, the method starts or stops all the zones on the current controller.
        :rtype: dict
        """
        params: dict[str, Any] = {}

        if zone is not None:
            if not self.relays:
                raise NotInitializedError("No zones loaded")
            params["relay_id"] = self.relays_by_zone_number[zone]["relay_id"]
            params["action"] = "run" if minutes > 0 else "stop"
        else:
            params["action"] = "runall" if minutes > 0 else "stopall"

        if minutes > 0:
            params["custom"] = minutes * 60
            params["period_id"] = 999
        else:
            params["period_id"] = 0

        return self._get("setzone.php", **params)
