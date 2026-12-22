from copy import deepcopy
from datetime import datetime, timedelta
from unittest.mock import call, create_autospec

import pytest
from freezegun import freeze_time
from pytest import fixture

from pydrawise.auth import HybridAuth
from pydrawise.client import Hydrawise
from pydrawise.exceptions import APIError, NotAuthorizedError, ThrottledError
from pydrawise.hybrid import HybridClient, Throttler
from pydrawise.schema import Controller, Zone, ZoneStatus, ZoneSuspension
from pydrawise.schema_utils import deserialize

FROZEN_TIME = "2023-01-01 01:00:00"


@fixture
def hybrid_auth():
    mock_auth = create_autospec(HybridAuth, instance=True, api_key="__api_key__")
    mock_auth.token.return_value = "__token__"
    yield mock_auth


@fixture
def mock_gql_client():
    yield create_autospec(Hydrawise, instance=True, spec_set=True)


@fixture
def api(hybrid_auth, mock_gql_client):
    yield HybridClient(
        hybrid_auth,
        gql_client=mock_gql_client,
        gql_throttle=Throttler(
            epoch_interval=timedelta(minutes=30), tokens_per_epoch=2
        ),
        rest_throttle=Throttler(
            epoch_interval=timedelta(minutes=1), tokens_per_epoch=2
        ),
    )


def test_throttler():
    with freeze_time(FROZEN_TIME) as frozen_time:
        throttle = Throttler(epoch_interval=timedelta(seconds=60))
        assert throttle.check()
        throttle.mark()
        assert not throttle.check()

        # Increasing tokens_per_epoch allows another token to be consumed
        throttle.tokens_per_epoch = 2
        assert throttle.check()

        # When the time moves forward, the throttler resets and permits 2 tokens again.
        frozen_time.tick(timedelta(seconds=61))
        assert throttle.check(2)


async def test_get_user(api, hybrid_auth, mock_gql_client, user, zone, status_schedule):
    with freeze_time(FROZEN_TIME):
        user.controllers[0].zones = [zone]
        assert user.controllers[0].zones[0].status.suspended_until != datetime.max

        # First fetch should query the GraphQL API
        mock_gql_client.get_user.return_value = deepcopy(user)
        assert await api.get_user() == user
        mock_gql_client.get_user.assert_awaited_once_with(fetch_zones=True)

        # Second fetch should also query the GraphQL API
        mock_gql_client.get_user.reset_mock()
        assert await api.get_user() == user
        mock_gql_client.get_user.assert_awaited_once_with(fetch_zones=True)

        # Third fetch should query the REST API because we're out of tokens
        mock_gql_client.get_user.reset_mock()
        status_schedule["relays"] = [status_schedule["relays"][0]]
        status_schedule["relays"][0]["time"] = 1576800000
        status_schedule["relays"][0]["name"] = "Zone A from REST API"
        hybrid_auth.get.return_value = status_schedule
        user2 = await api.get_user()
        mock_gql_client.get_user.assert_not_awaited()
        hybrid_auth.get.assert_awaited_once_with(
            "statusschedule.php", controller_id=user.controllers[0].id
        )
        assert user2.controllers[0].zones[0].status.suspended_until == datetime.max
        assert user2.controllers[0].zones[0].name == "Zone A"

        # Fourth fetch should query the REST API again
        hybrid_auth.get.reset_mock()
        assert await api.get_user() == user2
        mock_gql_client.get_user.assert_not_awaited()
        hybrid_auth.get.assert_awaited_once_with(
            "statusschedule.php", controller_id=user.controllers[0].id
        )

        # Fifth fetch should not make any calls and instead return cached data
        hybrid_auth.get.reset_mock()
        assert await api.get_user() == user2
        mock_gql_client.get_user.assert_not_awaited()
        hybrid_auth.get.assert_not_awaited()


async def test_get_controllers(
    api, hybrid_auth, mock_gql_client, controller, zone, status_schedule
):
    with freeze_time(FROZEN_TIME) as frozen_time:
        controller.zones = [deepcopy(zone)]
        assert controller.zones[0].status.suspended_until != datetime.max

        # First fetch should query the GraphQL API
        mock_gql_client.get_controllers.return_value = [deepcopy(controller)]
        assert await api.get_controllers() == [controller]
        mock_gql_client.get_controllers.assert_awaited_once_with(True, True)

        # Second fetch should also query the GraphQL API
        mock_gql_client.get_controllers.reset_mock()
        assert await api.get_controllers() == [controller]
        mock_gql_client.get_controllers.assert_awaited_once_with(True, True)

        # Third fetch should query the REST API because we're out of tokens
        mock_gql_client.get_controllers.reset_mock()
        status_schedule["relays"] = [status_schedule["relays"][0]]
        status_schedule["relays"][0]["time"] = 1576800000
        status_schedule["relays"][0]["name"] = "Zone A from REST API"
        hybrid_auth.get.return_value = status_schedule
        [controller2] = await api.get_controllers()
        mock_gql_client.get_controllers.assert_not_awaited()
        hybrid_auth.get.assert_awaited_once_with(
            "statusschedule.php", controller_id=controller.id
        )
        assert controller2.zones[0].status.suspended_until == datetime.max
        assert controller2.zones[0].name == "Zone A"

        # Fourth fetch should query the REST API again
        hybrid_auth.get.reset_mock()
        assert await api.get_controllers() == [controller2]
        mock_gql_client.get_controllers.assert_not_awaited()
        hybrid_auth.get.assert_awaited_once_with(
            "statusschedule.php", controller_id=controller.id
        )

        # Fifth fetch should not make any calls and instead return cached data
        hybrid_auth.get.reset_mock()
        assert await api.get_controllers() == [controller2]
        mock_gql_client.get_controllers.assert_not_awaited()
        hybrid_auth.get.assert_not_awaited()

        # After 1 minute, we can query the REST API again. But the API tells us to poll
        # less frequently. Make sure that we obey.
        frozen_time.tick(timedelta(seconds=61))
        hybrid_auth.get.reset_mock()
        status_schedule["nextpoll"] = 120
        assert await api.get_controllers() == [controller2]
        mock_gql_client.get_controllers.assert_not_awaited()
        hybrid_auth.get.assert_awaited_once_with(
            "statusschedule.php", controller_id=controller.id
        )
        # We can still make one more call
        hybrid_auth.get.reset_mock()
        assert await api.get_controllers() == [controller2]
        mock_gql_client.get_controllers.assert_not_awaited()
        hybrid_auth.get.assert_awaited_once_with(
            "statusschedule.php", controller_id=controller.id
        )
        # Now we must return cached data until the throttler resets.
        hybrid_auth.get.reset_mock()
        assert await api.get_controllers() == [controller2]
        mock_gql_client.get_controllers.assert_not_awaited()
        hybrid_auth.get.assert_not_awaited()

        # Let the throttler reset. Now we can make more calls.
        frozen_time.tick(timedelta(seconds=121))
        hybrid_auth.get.reset_mock()
        assert await api.get_controllers() == [controller2]
        mock_gql_client.get_controllers.assert_not_awaited()
        hybrid_auth.get.assert_awaited_once_with(
            "statusschedule.php", controller_id=controller.id
        )


async def test_get_controller(api, hybrid_auth, mock_gql_client, controller, zone):
    with freeze_time(FROZEN_TIME):
        controller.zones = [deepcopy(zone)]
        assert controller.zones[0].status.suspended_until != datetime.max

        # First fetch should query the GraphQL API
        mock_gql_client.get_controller.return_value = deepcopy(controller)
        assert await api.get_controller(controller.id) == controller
        mock_gql_client.get_controller.assert_awaited_once_with(controller.id)

        # Second fetch should also query the GraphQL API
        mock_gql_client.get_controller.reset_mock()
        assert await api.get_controller(controller.id) == controller
        mock_gql_client.get_controller.assert_awaited_once_with(controller.id)

        # Third fetch should not make any calls and instead return cached data
        mock_gql_client.get_controller.reset_mock()
        assert await api.get_controller(controller.id) == controller
        mock_gql_client.get_controller.assert_not_awaited()
        hybrid_auth.get.assert_not_awaited()


async def test_get_zones(
    api, hybrid_auth, mock_gql_client, controller, zone, status_schedule
):
    with freeze_time(FROZEN_TIME):
        assert zone.status.suspended_until != datetime.max

        # First fetch should query the GraphQL API
        mock_gql_client.get_zones.return_value = [deepcopy(zone)]
        assert await api.get_zones(controller) == [zone]
        mock_gql_client.get_zones.assert_awaited_once_with(controller)

        # Second fetch should also query the GraphQL API
        mock_gql_client.get_zones.reset_mock()
        assert await api.get_zones(controller) == [zone]
        mock_gql_client.get_zones.assert_awaited_once_with(controller)

        # Third fetch should query the REST API because we're out of tokens
        mock_gql_client.get_zones.reset_mock()
        status_schedule["relays"] = [status_schedule["relays"][0]]
        status_schedule["relays"][0]["time"] = 1576800000
        status_schedule["relays"][0]["name"] = "Zone A from REST API"
        hybrid_auth.get.return_value = status_schedule
        [zone2] = await api.get_zones(controller)
        mock_gql_client.get_zones.assert_not_awaited()
        hybrid_auth.get.assert_awaited_once_with(
            "statusschedule.php", controller_id=controller.id
        )
        assert zone2.status.suspended_until == datetime.max
        assert zone2.name == "Zone A"

        # Fourth fetch should query the REST API again
        hybrid_auth.get.reset_mock()
        assert await api.get_zones(controller) == [zone2]
        mock_gql_client.get_zones.assert_not_awaited()
        hybrid_auth.get.assert_awaited_once_with(
            "statusschedule.php", controller_id=controller.id
        )

        # Fifth fetch should not make any calls and instead return cached data
        hybrid_auth.get.reset_mock()
        assert await api.get_zones(controller) == [zone2]
        mock_gql_client.get_zones.assert_not_awaited()
        hybrid_auth.get.assert_not_awaited()


async def test_get_zones_preserves_gql_suspension_across_rest_fallback(
    api, hybrid_auth, mock_gql_client, controller, zone, status_schedule
):
    """Regression test for #493.

    If the GraphQL API reports a suspension with an end date, the zone must stay
    suspended after a REST poll. In this case, the REST API reports a normal
    next run, because it cannot show a suspension with an end date. Thus, REST
    data cannot show that a zone is not suspended.
    """
    with freeze_time(FROZEN_TIME):
        suspended_until = zone.status.suspended_until
        assert suspended_until is not None
        assert suspended_until != datetime.max

        # The first and second fetches query the GraphQL API. They report that the zone
        # is suspended until a specified date.
        mock_gql_client.get_zones.return_value = [deepcopy(zone)]
        assert await api.get_zones(controller) == [zone]
        mock_gql_client.get_zones.reset_mock()
        assert await api.get_zones(controller) == [zone]

        # Third fetch: no GraphQL tokens are left, so we use REST. The REST data for
        # Zone A (relay_id 0x10A, the same as `zone`) shows a normal next run. It does
        # not show the suspension from the GraphQL API.
        mock_gql_client.get_zones.reset_mock()
        status_schedule["relays"] = [status_schedule["relays"][0]]
        hybrid_auth.get.return_value = status_schedule
        [zone2] = await api.get_zones(controller)
        mock_gql_client.get_zones.assert_not_awaited()

        # The REST poll must not remove the suspension.
        assert zone2.status.suspended_until == suspended_until


async def test_get_zones_rain_sensor_hold_does_not_falsely_suspend(
    api, hybrid_auth, mock_gql_client, controller, zone, status_schedule
):
    """Regression test for #176404.

    If GraphQL reports that a zone is active, the zone must stay active after a
    REST poll. This is also true when the REST API sends the special value that
    it uses for suspended zones. The API sends the same value when a rain sensor
    stops the zone. Before, we always believed this value. Thus, the automatic
    watering switch in Home Assistant changed between on and off while the rain
    sensor was wet.
    """
    zone.status = ZoneStatus(suspended_until=None)
    with freeze_time(FROZEN_TIME):
        # The first and second fetches query the GraphQL API. They show that the zone is
        # active.
        mock_gql_client.get_zones.return_value = [deepcopy(zone)]
        assert await api.get_zones(controller) == [zone]
        mock_gql_client.get_zones.reset_mock()
        assert await api.get_zones(controller) == [zone]

        # Third fetch: no GraphQL tokens are left, so we use REST. A rain sensor stops
        # the zone, and the REST API reports this with the same special value as a real
        # suspension.
        mock_gql_client.get_zones.reset_mock()
        status_schedule["relays"] = [status_schedule["relays"][0]]
        status_schedule["relays"][0]["time"] = 1576800000
        hybrid_auth.get.return_value = status_schedule
        [zone2] = await api.get_zones(controller)
        mock_gql_client.get_zones.assert_not_awaited()

        # The zone must not show as suspended.
        assert zone2.status.suspended_until is None


async def test_get_user_get_zones(
    api, hybrid_auth, mock_gql_client, user, status_schedule
):
    with freeze_time(FROZEN_TIME):
        [controller] = user.controllers
        controller.zones = []

        # Fetch the user twice without zones, to use all the tokens.
        mock_gql_client.get_user.return_value = deepcopy(user)
        assert await api.get_user(fetch_zones=False) == user
        assert await api.get_user(fetch_zones=False) == user
        mock_gql_client.get_user.assert_has_awaits(
            [call(fetch_zones=False), call(fetch_zones=False)]
        )

        # A fetch with zones should use REST and still return zones.
        mock_gql_client.get_user.reset_mock()
        status_schedule["relays"] = [status_schedule["relays"][0]]
        status_schedule["relays"][0]["time"] = 1576800000
        status_schedule["relays"][0]["name"] = "Zone A from REST API"
        zone = Zone.from_json(status_schedule["relays"][0])
        hybrid_auth.get.return_value = status_schedule
        assert await api.get_zones(controller) == [zone]
        mock_gql_client.get_zones.assert_not_awaited()
        hybrid_auth.get.assert_awaited_once_with(
            "statusschedule.php", controller_id=controller.id
        )


async def test_get_zone(api, hybrid_auth, mock_gql_client, zone):
    with freeze_time(FROZEN_TIME):
        assert zone.status.suspended_until != datetime.max

        # First fetch should query the GraphQL API
        mock_gql_client.get_zone.return_value = deepcopy(zone)
        assert await api.get_zone(zone.id) == zone
        mock_gql_client.get_zone.assert_awaited_once_with(zone.id)

        # Second fetch should also query the GraphQL API
        mock_gql_client.get_zone.reset_mock()
        assert await api.get_zone(zone.id) == zone
        mock_gql_client.get_zone.assert_awaited_once_with(zone.id)

        # Third fetch should not make any calls and instead return cached data
        mock_gql_client.get_zone.reset_mock()
        assert await api.get_zone(zone.id) == zone
        mock_gql_client.get_zone.assert_not_awaited()
        hybrid_auth.get.assert_not_awaited()


async def test_get_sensors(api, hybrid_auth, mock_gql_client, controller, rain_sensor):
    sensor = rain_sensor
    with freeze_time(FROZEN_TIME):
        # First fetch should query the GraphQL API
        mock_gql_client.get_sensors.return_value = [deepcopy(sensor)]
        assert await api.get_sensors(controller) == [sensor]
        mock_gql_client.get_sensors.assert_awaited_once_with(controller)

        # Second fetch should also query the GraphQL API
        mock_gql_client.get_sensors.reset_mock()
        assert await api.get_sensors(controller) == [sensor]
        mock_gql_client.get_sensors.assert_awaited_once_with(controller)

        # Third fetch should not make any calls and instead return cached data
        mock_gql_client.get_sensors.reset_mock()
        assert await api.get_sensors(controller) == [sensor]
        mock_gql_client.get_sensors.assert_not_awaited()
        hybrid_auth.get.assert_not_awaited()


async def test_get_zones_secondary_controller_rest_error(
    api, hybrid_auth, mock_gql_client, controller_json, zone, status_schedule
):
    """If the primary controller is successful, we ignore the error of a secondary controller."""
    secondary_json = {
        **controller_json,
        "id": controller_json["id"] + 1,
        "name": "Secondary",
    }
    primary = deserialize(Controller, controller_json)
    secondary = deserialize(Controller, secondary_json)

    with freeze_time(FROZEN_TIME):
        # Use all the GraphQL tokens with two fetches, so that the third fetch uses
        # REST.
        mock_gql_client.get_controllers.return_value = [
            deepcopy(primary),
            deepcopy(secondary),
        ]
        await api.get_controllers()
        await api.get_controllers()

        # Third fetch: REST works for the primary controller. The secondary controller
        # raises NotAuthorizedError.
        hybrid_auth.get.side_effect = lambda path, **kw: (
            status_schedule
            if kw.get("controller_id") == primary.id
            else (_ for _ in ()).throw(NotAuthorizedError("API key not valid"))
        )
        controllers = await api.get_controllers()
        assert len(controllers) == 2


async def test_get_zones_all_controllers_rest_error(
    api, hybrid_auth, mock_gql_client, controller, zone, status_schedule
):
    """If the REST call fails for all controllers, the client raises NotAuthorizedError."""
    with freeze_time(FROZEN_TIME):
        mock_gql_client.get_controllers.return_value = [deepcopy(controller)]
        await api.get_controllers()
        await api.get_controllers()

        hybrid_auth.get.side_effect = NotAuthorizedError("API key not valid")
        with pytest.raises(NotAuthorizedError):
            await api.get_controllers()


async def test_get_zones_single_controller_403_is_api_error(
    api, hybrid_auth, mock_gql_client, controller, zone, status_schedule
):
    """A 403 for the only controller must raise APIError, not a credential error.

    Regression test for home-assistant/core#192025. If there is only one
    controller, `_rest_ok` cannot contain a different controller. Thus, the
    client always raises this error. When it was a NotAuthorizedError, Home
    Assistant asked the user to log in again, but the credentials were still
    valid.
    """
    with freeze_time(FROZEN_TIME):
        mock_gql_client.get_controllers.return_value = [deepcopy(controller)]
        await api.get_controllers()
        await api.get_controllers()

        hybrid_auth.get.side_effect = APIError("HTTP 403")
        with pytest.raises(APIError):
            await api.get_controllers()

        # The next poll is successful with the same credentials.
        hybrid_auth.get.side_effect = None
        hybrid_auth.get.return_value = status_schedule
        [polled] = await api.get_controllers()
        assert polled.id == controller.id


async def test_start_zone(api, mock_gql_client, zone):
    await api.start_zone(zone, mark_run_as_scheduled=True, custom_run_duration=60)
    mock_gql_client.start_zone.assert_awaited_once_with(zone, True, 60)


async def test_stop_zone(api, mock_gql_client, zone):
    await api.stop_zone(zone)
    mock_gql_client.stop_zone.assert_awaited_once_with(zone)


async def test_start_all_zones(api, mock_gql_client, controller):
    await api.start_all_zones(
        controller, mark_run_as_scheduled=True, custom_run_duration=60
    )
    mock_gql_client.start_all_zones.assert_awaited_once_with(controller, True, 60)


async def test_stop_all_zones(api, mock_gql_client, controller):
    await api.stop_all_zones(controller)
    mock_gql_client.stop_all_zones.assert_awaited_once_with(controller)


async def test_suspend_zone(api, mock_gql_client, zone):
    until = datetime(2023, 1, 1)
    await api.suspend_zone(zone, until)
    mock_gql_client.suspend_zone.assert_awaited_once_with(zone, until)


async def test_resume_zone(api, mock_gql_client, zone):
    await api.resume_zone(zone)
    mock_gql_client.resume_zone.assert_awaited_once_with(zone)


async def test_suspend_all_zones(api, mock_gql_client, controller):
    until = datetime(2023, 1, 1)
    await api.suspend_all_zones(controller, until)
    mock_gql_client.suspend_all_zones.assert_awaited_once_with(controller, until)


async def test_resume_all_zones(api, mock_gql_client, controller):
    await api.resume_all_zones(controller)
    mock_gql_client.resume_all_zones.assert_awaited_once_with(controller)


async def test_delete_zone_suspension(api, mock_gql_client):
    suspension = ZoneSuspension(id=42)
    await api.delete_zone_suspension(suspension)
    mock_gql_client.delete_zone_suspension.assert_awaited_once_with(suspension)


async def test_get_water_flow_summary(api, mock_gql_client, controller, rain_sensor):
    start = datetime(2023, 1, 1)
    end = datetime(2023, 1, 2)
    mock_gql_client.get_water_flow_summary.return_value = "summary"
    result = await api.get_water_flow_summary(controller, rain_sensor, start, end)
    assert result == "summary"
    mock_gql_client.get_water_flow_summary.assert_awaited_once_with(
        controller, rain_sensor, start, end
    )


async def test_get_watering_report(api, mock_gql_client, controller):
    start = datetime(2023, 1, 1)
    end = datetime(2023, 1, 2)
    mock_gql_client.get_watering_report.return_value = ["entry"]
    result = await api.get_watering_report(controller, start, end)
    assert result == ["entry"]
    mock_gql_client.get_watering_report.assert_awaited_once_with(controller, start, end)


async def test_get_water_use_summary(api, mock_gql_client, controller):
    start = datetime(2023, 1, 1)
    end = datetime(2023, 1, 2)
    mock_gql_client.get_water_use_summary.return_value = "summary"
    result = await api.get_water_use_summary(controller, start, end)
    assert result == "summary"
    mock_gql_client.get_water_use_summary.assert_awaited_once_with(
        controller, start, end
    )


async def test_throttle_cache_is_per_instance(
    hybrid_auth, mock_gql_client, zone
) -> None:
    """Two HybridClients must not share the results that @throttle caches.

    Python applies the decorator once for each method, when it defines the
    class. If the cache were in the closure, all the clients in the process
    would share it. A client with no tokens would then return the data of a
    different client, and would not raise ThrottledError.
    """

    def make_client() -> HybridClient:
        return HybridClient(
            hybrid_auth,
            gql_client=mock_gql_client,
            # There is one token, so the second call on a client never has a token.
            gql_throttle=Throttler(
                epoch_interval=timedelta(minutes=30), tokens_per_epoch=1
            ),
            rest_throttle=Throttler(
                epoch_interval=timedelta(minutes=1), tokens_per_epoch=2
            ),
        )

    with freeze_time(FROZEN_TIME):
        first = make_client()
        mock_gql_client.get_zone.return_value = deepcopy(zone)
        assert await first.get_zone(zone.id) == zone

        # The first client has no tokens left, and returns its own cached result.
        mock_gql_client.get_zone.reset_mock()
        assert await first.get_zone(zone.id) == zone
        mock_gql_client.get_zone.assert_not_awaited()

        # A second client has its own tokens and its own empty cache.
        second = make_client()
        mock_gql_client.get_zone.reset_mock()
        assert await second.get_zone(zone.id) == zone
        mock_gql_client.get_zone.assert_awaited_once_with(zone.id)

        # When a third client has no tokens and no cached results, it must raise an
        # error. It must not use the results of the other clients.
        third = make_client()
        third._gql_throttle.mark()
        mock_gql_client.get_zone.reset_mock()
        with pytest.raises(ThrottledError):
            await third.get_zone(zone.id)
        mock_gql_client.get_zone.assert_not_awaited()


def test_default_throttles_and_gql_client(hybrid_auth):
    """The client uses the documented defaults if the caller gives no throttlers and no client.

    All the other tests supply these objects. Only this test examines the
    defaults that most callers use.
    """
    client = HybridClient(hybrid_auth)

    assert client._gql_throttle.epoch_interval == timedelta(minutes=30)
    assert client._gql_throttle.tokens_per_epoch == 5
    assert client._rest_throttle.epoch_interval == timedelta(minutes=1)
    assert client._rest_throttle.tokens_per_epoch == 2

    # The client creates a GraphQL client from the same auth object.
    assert isinstance(client._gql_client, Hydrawise)
    assert client._gql_client._auth is hybrid_auth


async def test_get_user_throttled_without_zones_does_not_poll_rest(
    api, hybrid_auth, mock_gql_client, user
):
    """With fetch_zones=False, REST has nothing to update, so the call must not use a token."""
    with freeze_time(FROZEN_TIME):
        mock_gql_client.get_user.return_value = deepcopy(user)
        # Use all the GraphQL tokens (the fixture permits 2).
        await api.get_user(fetch_zones=False)
        await api.get_user(fetch_zones=False)
        mock_gql_client.get_user.reset_mock()
        hybrid_auth.get.reset_mock()

        assert await api.get_user(fetch_zones=False) == user
        mock_gql_client.get_user.assert_not_awaited()
        hybrid_auth.get.assert_not_awaited()


async def test_get_controllers_throttled_without_zones_does_not_poll_rest(
    api, hybrid_auth, mock_gql_client, controller
):
    """As with get_user, if the caller asks for no zones, there is no REST update."""
    with freeze_time(FROZEN_TIME):
        mock_gql_client.get_controllers.return_value = [deepcopy(controller)]
        await api.get_controllers(fetch_zones=False)
        await api.get_controllers(fetch_zones=False)
        mock_gql_client.get_controllers.reset_mock()
        hybrid_auth.get.reset_mock()

        assert await api.get_controllers(fetch_zones=False) == [controller]
        mock_gql_client.get_controllers.assert_not_awaited()
        hybrid_auth.get.assert_not_awaited()


async def test_update_master_valve(api, mock_gql_client, controller, zone):
    """Always uses the GraphQL API, because the REST API cannot set a master valve."""
    await api.update_master_valve(controller, zone)
    mock_gql_client.update_master_valve.assert_awaited_once_with(controller, zone)


async def test_set_standard_program_days(api, mock_gql_client, controller):
    """Always uses the GraphQL API, because the REST API cannot change programs."""
    from pydrawise.schema import DaysOfWeekEnum, StandardProgram

    program = StandardProgram(id=42, standard_program_day_pattern="dow")
    days = [DaysOfWeekEnum.TUESDAY, DaysOfWeekEnum.THURSDAY]
    await api.set_standard_program_days(controller, program, days)
    mock_gql_client.set_standard_program_days.assert_awaited_once_with(
        controller, program, days
    )


async def test_update_zones_suppresses_rest_error_if_rest_ok(api, mock_gql_client):
    from unittest.mock import MagicMock

    from pydrawise.schema import Controller

    # GraphQL gives us 2 controllers, A and B
    c1 = MagicMock(spec=Controller)
    c1.id = 11

    c2 = MagicMock(spec=Controller)
    c2.id = 12

    api._controllers = {
        11: c1,
        12: c2,
    }

    async def mock_get(path, controller_id, **kwargs):
        if controller_id == 11:
            return {"nextpoll": 60, "relays": []}
        else:
            raise APIError("HTTP 403")

    api._auth.get.side_effect = mock_get

    # 1. Update the zones on C1. This is successful and adds C1 to `_rest_ok`.
    await api._update_zones(api._controllers[11])
    assert 11 in api._rest_ok

    # 2. Update only the zones on C2. This gets a 403, but the client ignores
    # it.
    await api._update_zones(api._controllers[12])


async def test_get_user_api_error_keeps_cache_and_budget(
    api, hybrid_auth, mock_gql_client, user
):
    """If a GraphQL fetch fails, the client raises the error, keeps the cached user and uses no token."""
    with freeze_time(FROZEN_TIME):
        mock_gql_client.get_user.return_value = deepcopy(user)
        assert await api.get_user(fetch_zones=False) == user

        mock_gql_client.get_user.side_effect = APIError("unavailable")
        with pytest.raises(APIError):
            await api.get_user(fetch_zones=False)
        assert api._user == user

        # The failed call did not use the second (and last) GraphQL token.
        mock_gql_client.get_user.side_effect = None
        mock_gql_client.get_user.reset_mock()
        assert await api.get_user(fetch_zones=False) == user
        mock_gql_client.get_user.assert_awaited_once()


async def test_throttled_method_api_error_keeps_cache_and_budget(
    api, mock_gql_client, controller
):
    """The same is true for methods that use the @throttle decorator."""
    with freeze_time(FROZEN_TIME):
        mock_gql_client.get_sensors.return_value = []
        assert await api.get_sensors(controller) == []

        mock_gql_client.get_sensors.side_effect = APIError("unavailable")
        with pytest.raises(APIError):
            await api.get_sensors(controller)

        mock_gql_client.get_sensors.side_effect = None
        mock_gql_client.get_sensors.reset_mock()
        assert await api.get_sensors(controller) == []
        mock_gql_client.get_sensors.assert_awaited_once()
