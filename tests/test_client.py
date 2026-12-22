import logging
from copy import deepcopy
from datetime import datetime, timedelta
from unittest.mock import create_autospec, patch

import aiohttp
import pytest
from gql import Client
from gql.client import AsyncClientSession
from gql.transport.aiohttp import AIOHTTPTransport
from gql.transport.exceptions import (
    TransportAlreadyConnected,
    TransportConnectionFailed,
    TransportQueryError,
    TransportServerError,
)
from graphql import print_ast
from pytest import fixture

from pydrawise import client as client_module
from pydrawise.auth import Auth
from pydrawise.client import Hydrawise, _SharedSessionTransport
from pydrawise.const import DEFAULT_APP_ID, GRAPHQL_TIMEOUT, GRAPHQL_URL
from pydrawise.exceptions import APIError, MutationError, NotAuthorizedError
from pydrawise.schema import (
    DSL_SCHEMA,
    Controller,
    DaysOfWeekEnum,
    Sensor,
    StandardProgram,
    Zone,
    ZoneSuspension,
)
from pydrawise.schema_utils import deserialize


@fixture
def mock_auth():
    mock_auth = create_autospec(Auth, spec_set=True, instance=True)
    mock_auth.token.return_value = "__token__"
    mock_auth.session = None
    yield mock_auth


@fixture
def mock_session():
    yield create_autospec(AsyncClientSession, spec_set=True, instance=True)


@fixture
def mock_client(mock_session):
    client = create_autospec(Client, spec_set=True, instance=True)
    client.__aenter__.return_value = mock_session
    yield client


@fixture
def api(mock_auth, mock_client):
    api = Hydrawise(mock_auth)
    with patch.object(api, "_client", return_value=mock_client):
        yield api


async def test_get_user(api: Hydrawise, mock_session, user_json, zone_json):
    user_json["controllers"][0]["zones"] = [zone_json]
    mock_session.execute.return_value = {"me": user_json}
    user = await api.get_user()
    mock_session.execute.assert_awaited_once()
    [selector] = mock_session.execute.await_args.args
    query = print_ast(selector.document)
    assert "controllers {" in query
    assert query.count("zones {") == 2
    assert user.id == 1234
    assert user.customer_id == 2222
    assert user.name == "My Name"
    assert user.email == "me@asdf.com"
    assert len(user.controllers) == 1
    assert len(user.controllers[0].zones) == 1


async def test_get_user_no_zones(api: Hydrawise, mock_session, user_json):
    mock_session.execute.return_value = {"me": user_json}
    user = await api.get_user(fetch_zones=False)
    mock_session.execute.assert_awaited_once()
    [selector] = mock_session.execute.await_args.args
    query = print_ast(selector.document)
    assert "controllers {" in query
    assert query.count("zones {") == 1
    assert user.id == 1234
    assert user.customer_id == 2222
    assert user.name == "My Name"
    assert user.email == "me@asdf.com"
    assert len(user.controllers) == 1
    assert len(user.controllers[0].zones) == 0


async def test_get_controllers(api: Hydrawise, mock_session, controller_json):
    mock_session.execute.return_value = {"me": {"controllers": [controller_json]}}
    [controller] = await api.get_controllers()
    mock_session.execute.assert_awaited_once()
    [selector] = mock_session.execute.await_args.args
    query = print_ast(selector.document)
    assert query.count("zones {") == 2
    assert controller.last_contact_time == datetime(2023, 1, 1, 0, 0, 0)
    assert controller.last_action == datetime(2023, 1, 1, 0, 0, 0)
    assert controller.status is not None
    assert controller.status.actual_water_time.value == timedelta(minutes=10)


async def test_get_controllers_no_zones(api: Hydrawise, mock_session, controller_json):
    mock_session.execute.return_value = {"me": {"controllers": [controller_json]}}
    [controller] = await api.get_controllers(fetch_zones=False)
    mock_session.execute.assert_awaited_once()
    [selector] = mock_session.execute.await_args.args
    query = print_ast(selector.document)
    assert query.count("zones {") == 1
    assert controller.last_contact_time == datetime(2023, 1, 1, 0, 0, 0)
    assert controller.last_action == datetime(2023, 1, 1, 0, 0, 0)
    assert controller.status is not None
    assert controller.status.actual_water_time.value == timedelta(minutes=10)
    assert len(controller.zones) == 0


async def test_get_controllers_no_sensors(
    api: Hydrawise, mock_session, controller_json
):
    del controller_json["sensors"]
    mock_session.execute.return_value = {"me": {"controllers": [controller_json]}}
    [controller] = await api.get_controllers(fetch_sensors=False)
    mock_session.execute.assert_awaited_once()
    [selector] = mock_session.execute.await_args.args
    query = print_ast(selector.document)
    assert query.count("sensors {") == 0
    assert controller.last_contact_time == datetime(2023, 1, 1, 0, 0, 0)
    assert controller.last_action == datetime(2023, 1, 1, 0, 0, 0)
    assert controller.status is not None
    assert controller.status.actual_water_time.value == timedelta(minutes=10)
    assert len(controller.sensors) == 0


async def test_get_controller(api: Hydrawise, mock_session, controller_json):
    mock_session.execute.return_value = {"controller": controller_json}
    controller = await api.get_controller(9876)
    mock_session.execute.assert_awaited_once()
    [selector] = mock_session.execute.await_args.args
    query = print_ast(selector.document)
    assert "controller(" in query
    assert "controllerId: 9876" in query
    assert query.count("zones {") == 2

    assert controller.last_contact_time == datetime(2023, 1, 1, 0, 0, 0)
    assert controller.last_action == datetime(2023, 1, 1, 0, 0, 0)
    assert controller.status is not None
    assert controller.status.actual_water_time.value == timedelta(minutes=10)


async def test_get_zones(api: Hydrawise, mock_session, controller_json, zone_json):
    mock_session.execute.return_value = {"controller": {"zones": [zone_json]}}
    ctrl = deserialize(Controller, controller_json)
    [_zone] = await api.get_zones(ctrl)
    mock_session.execute.assert_awaited_once()
    [selector] = mock_session.execute.await_args.args
    query = print_ast(selector.document)
    assert "controller(" in query
    assert "controllerId: 9876" in query


async def test_get_zone(api: Hydrawise, mock_session, zone_json):
    mock_session.execute.return_value = {"zone": zone_json}
    await api.get_zone(1)
    mock_session.execute.assert_awaited_once()
    [selector] = mock_session.execute.await_args.args
    query = print_ast(selector.document)
    assert "zone(" in query
    assert "zoneId: 1" in query


async def test_start_zone(api: Hydrawise, mock_session, zone_json):
    mock_session.execute.return_value = {"startZone": {"status": "OK"}}
    zone = deserialize(Zone, zone_json)
    await api.start_zone(zone, custom_run_duration=10)
    mock_session.execute.assert_awaited_once()
    [selector] = mock_session.execute.await_args.args
    query = print_ast(selector.document)
    assert "startZone(" in query
    assert "zoneId: 266" in query
    assert "markRunAsScheduled: false" in query
    assert "customRunDuration: 10" in query


async def test_start_zone_warning(
    api: Hydrawise, mock_session, zone_json, caplog: pytest.LogCaptureFixture
):
    zone = deserialize(Zone, zone_json)
    mock_session.execute.return_value = {
        "startZone": {
            "status": "WARNING",
            "summary": f"Starting {zone.name} in 5 seconds",
        }
    }
    with caplog.at_level(logging.DEBUG, logger="pydrawise"):
        await api.start_zone(zone, custom_run_duration=10)
    assert [(r.levelno, r.getMessage()) for r in caplog.records] == [
        (logging.DEBUG, f"Starting {zone.name} in 5 seconds")
    ]
    mock_session.execute.assert_awaited_once()
    [selector] = mock_session.execute.await_args.args
    query = print_ast(selector.document)
    assert "startZone(" in query
    assert "zoneId: 266" in query
    assert "markRunAsScheduled: false" in query
    assert "customRunDuration: 10" in query


async def test_start_zone_error(api: Hydrawise, mock_session, zone_json):
    mock_session.execute.return_value = {
        "startZone": {"status": "ERROR", "summary": "LOL ERROR"}
    }
    zone = deserialize(Zone, zone_json)
    with pytest.raises(MutationError, match="LOL ERROR"):
        await api.start_zone(zone, custom_run_duration=10)

    mock_session.execute.assert_awaited_once()
    [selector] = mock_session.execute.await_args.args
    query = print_ast(selector.document)
    assert "startZone(" in query
    assert "zoneId: 266" in query
    assert "markRunAsScheduled: false" in query
    assert "customRunDuration: 10" in query


async def test_stop_zone(api: Hydrawise, mock_session, zone_json):
    mock_session.execute.return_value = {"stopZone": {"status": "OK"}}
    zone = deserialize(Zone, zone_json)
    await api.stop_zone(zone)
    mock_session.execute.assert_awaited_once()
    [selector] = mock_session.execute.await_args.args
    query = print_ast(selector.document)
    assert "stopZone(" in query
    assert "zoneId: 266" in query


async def test_start_all_zones(api: Hydrawise, mock_session, controller_json):
    mock_session.execute.return_value = {"startAllZones": {"status": "OK"}}
    ctrl = deserialize(Controller, controller_json)
    await api.start_all_zones(ctrl, custom_run_duration=10)
    mock_session.execute.assert_awaited_once()
    [selector] = mock_session.execute.await_args.args
    query = print_ast(selector.document)
    assert "startAllZones(" in query
    assert "controllerId: 9876" in query
    assert "markRunAsScheduled: false" in query
    assert "customRunDuration: 10" in query


async def test_stop_all_zones(api: Hydrawise, mock_session, controller_json):
    mock_session.execute.return_value = {"stopAllZones": {"status": "OK"}}
    ctrl = deserialize(Controller, controller_json)
    await api.stop_all_zones(ctrl)
    mock_session.execute.assert_awaited_once()
    [selector] = mock_session.execute.await_args.args
    query = print_ast(selector.document)
    assert "stopAllZones(" in query
    assert "controllerId: 9876" in query


async def test_suspend_zone(api: Hydrawise, mock_session, zone_json):
    mock_session.execute.return_value = {"suspendZone": {"status": "OK"}}
    zone = deserialize(Zone, zone_json)
    await api.suspend_zone(zone, until=datetime(2023, 1, 1, 0, 0, 0))
    mock_session.execute.assert_awaited_once()
    [selector] = mock_session.execute.await_args.args
    query = print_ast(selector.document)
    assert "suspendZone(" in query
    assert "zoneId: 266" in query
    assert 'until: "Sun, 01 Jan 23 00:00:00 +0000"' in query


async def test_resume_zone(api: Hydrawise, mock_session, zone_json):
    mock_session.execute.return_value = {"resumeZone": {"status": "OK"}}
    zone = deserialize(Zone, zone_json)
    await api.resume_zone(zone)
    mock_session.execute.assert_awaited_once()
    [selector] = mock_session.execute.await_args.args
    query = print_ast(selector.document)
    assert "resumeZone(" in query
    assert "zoneId: 266" in query


async def test_suspend_all_zones(api: Hydrawise, mock_session, controller_json):
    mock_session.execute.return_value = {"suspendAllZones": {"status": "OK"}}
    ctrl = deserialize(Controller, controller_json)
    await api.suspend_all_zones(ctrl, until=datetime(2023, 1, 1, 0, 0, 0))
    mock_session.execute.assert_awaited_once()
    [selector] = mock_session.execute.await_args.args
    query = print_ast(selector.document)
    assert "suspendAllZones(" in query
    assert "controllerId: 9876" in query
    assert 'until: "Sun, 01 Jan 23 00:00:00 +0000"' in query


async def test_resume_all_zones(api: Hydrawise, mock_session, controller_json):
    mock_session.execute.return_value = {"resumeAllZones": {"status": "OK"}}
    ctrl = deserialize(Controller, controller_json)
    await api.resume_all_zones(ctrl)
    mock_session.execute.assert_awaited_once()
    [selector] = mock_session.execute.await_args.args
    query = print_ast(selector.document)
    assert "resumeAllZones(" in query
    assert "controllerId: 9876" in query


async def test_delete_zone_suspension(api: Hydrawise, mock_session):
    mock_session.execute.return_value = {"deleteZoneSuspension": True}
    suspension = ZoneSuspension(
        id=2222,
        start_time=datetime(2023, 1, 1, 0, 0, 0),
        end_time=datetime(2023, 1, 2, 0, 0, 0),
    )
    await api.delete_zone_suspension(suspension)
    mock_session.execute.assert_awaited_once()
    [selector] = mock_session.execute.await_args.args
    query = print_ast(selector.document)
    assert "deleteZoneSuspension(" in query
    assert "id: 2222" in query


async def test_get_sensors(
    api: Hydrawise,
    mock_session,
    rain_sensor_json,
    flow_sensor_json,
    controller_json,
):
    mock_session.execute.return_value = {
        "controller": {"sensors": [rain_sensor_json, flow_sensor_json]}
    }
    ctrl = deserialize(Controller, controller_json)
    await api.get_sensors(ctrl)
    mock_session.execute.assert_awaited_once()
    [selector] = mock_session.execute.await_args.args
    query = print_ast(selector.document)
    assert "sensors {" in query


@pytest.mark.parametrize("flow_summary_json", (True, False), indirect=True)
async def test_get_water_flow_summary(
    api: Hydrawise,
    mock_session,
    controller_json,
    flow_sensor_json,
    flow_summary_json,
):
    mock_session.execute.return_value = {
        "controller": {
            "sensors": [flow_sensor_json | {"flowSummary": flow_summary_json}]
        }
    }

    ctrl = deserialize(Controller, controller_json)
    sensor = deserialize(Sensor, flow_sensor_json)
    await api.get_water_flow_summary(
        ctrl,
        sensor,
        datetime(2023, 11, 1, 0, 0, 0),
        datetime(2023, 11, 30, 0, 0, 0),
    )
    mock_session.execute.assert_awaited_once()
    [selector] = mock_session.execute.await_args.args
    query = print_ast(selector.document)
    assert "flowSummary(" in query


async def test_get_watering_report(
    api: Hydrawise, mock_session, controller_json, watering_report_json
):
    mock_session.execute.return_value = {
        "controller": {"reports": watering_report_json}
    }
    ctrl = deserialize(Controller, controller_json)
    report = await api.get_watering_report(
        ctrl, datetime(2023, 12, 1, 0, 0, 0), datetime(2023, 12, 4, 0, 0, 0)
    )
    mock_session.execute.assert_awaited_once()
    [selector] = mock_session.execute.await_args.args
    query = print_ast(selector.document)
    assert "reports" in query
    assert "watering" in query
    assert len(report) == 1


@pytest.mark.parametrize("flow_summary_json", (True, False), indirect=True)
async def test_get_water_use_summary(
    api: Hydrawise,
    mock_session,
    controller_json,
    watering_report_json,
    flow_sensor_json,
    flow_summary_json,
):
    mock_session.execute.return_value = {
        "controller": {
            "reports": watering_report_json,
            "sensors": [flow_sensor_json | {"flowSummary": flow_summary_json}],
        }
    }
    ctrl = deserialize(Controller, controller_json)
    summary = await api.get_water_use_summary(
        ctrl, datetime(2023, 12, 1, 0, 0, 0), datetime(2023, 12, 4, 0, 0, 0)
    )
    mock_session.execute.assert_awaited_once()
    [selector] = mock_session.execute.await_args.args
    query = print_ast(selector.document)
    assert "reports" in query
    assert "watering" in query
    assert "flowSummary(" in query
    assert summary.active_use_by_zone_id[5955343] == 34.000263855044786
    assert summary.active_time_by_zone_id[5955343] == timedelta(seconds=1200)
    assert summary.total_active_use == 34.000263855044786
    assert summary.total_inactive_use == (
        23100.679266065246 if flow_summary_json else 0.0
    )
    assert summary.total_active_time == timedelta(seconds=1200)
    assert summary.unit == "gal"


async def test_get_water_use_summary_without_sensor(
    api: Hydrawise,
    mock_session,
    controller_json,
    watering_report_without_sensor_json,
):
    mock_session.execute.return_value = {
        "controller": {
            "reports": watering_report_without_sensor_json,
        }
    }
    ctrl = deserialize(Controller, controller_json)
    ctrl.sensors = None
    summary = await api.get_water_use_summary(
        ctrl, datetime(2023, 12, 1, 0, 0, 0), datetime(2023, 12, 4, 0, 0, 0)
    )
    mock_session.execute.assert_awaited_once()
    [selector] = mock_session.execute.await_args.args
    query = print_ast(selector.document)
    assert "reports" in query
    assert "watering" in query
    assert 5955343 not in summary.active_use_by_zone_id
    assert summary.active_time_by_zone_id[5955343] == timedelta(seconds=1200)
    assert summary.total_active_use is None
    assert summary.total_inactive_use is None
    assert summary.total_active_time == timedelta(seconds=1200)


async def test_mutation_falsy_response_raises(api: Hydrawise, mock_session, zone_json):
    """If a mutation returns a false value that is not a dict, the mutation failed."""
    mock_session.execute.return_value = {"stopZone": False}
    zone = deserialize(Zone, zone_json)
    with pytest.raises(MutationError):
        await api.stop_zone(zone)


async def test_mutation_truthy_bool_response_succeeds(
    api: Hydrawise, mock_session, zone_json
):
    """If a mutation returns a true value that is not a dict, the mutation was successful."""
    mock_session.execute.return_value = {"stopZone": True}
    zone = deserialize(Zone, zone_json)
    await api.stop_zone(zone)
    mock_session.execute.assert_awaited_once()


async def test_update_master_valve(
    api: Hydrawise, mock_session, controller_json, zone_json
):
    mock_session.execute.return_value = {
        "updateControllerMasterValve": {"status": "OK"}
    }
    ctrl = deserialize(Controller, controller_json)
    zone = deserialize(Zone, zone_json)
    await api.update_master_valve(ctrl, zone)
    mock_session.execute.assert_awaited_once()
    [selector] = mock_session.execute.await_args.args
    query = print_ast(selector.document)
    assert "updateControllerMasterValve(" in query
    assert f"controllerId: {ctrl.id}" in query
    assert f"zoneNumber: {zone.number.value}" in query


async def test_get_water_flow_summary_unknown_sensor(
    api: Hydrawise, mock_session, controller_json, flow_sensor_json
):
    """If the controller does not have the sensor, the result is an error and is not empty."""
    mock_session.execute.return_value = {"controller": {"sensors": []}}
    ctrl = deserialize(Controller, controller_json)
    sensor = deserialize(Sensor, flow_sensor_json)
    with pytest.raises(ValueError, match=f"id={sensor.id} not found"):
        await api.get_water_flow_summary(
            ctrl, sensor, datetime(2023, 11, 1), datetime(2023, 11, 30)
        )


async def test_get_water_flow_summary_sensor_without_flow(
    api: Hydrawise, mock_session, controller_json, flow_sensor_json
):
    """If a sensor has no flow information, the result is an error."""
    mock_session.execute.return_value = {"controller": {"sensors": [flow_sensor_json]}}
    ctrl = deserialize(Controller, controller_json)
    sensor = deserialize(Sensor, flow_sensor_json)
    with pytest.raises(ValueError, match="does not have any flow information"):
        await api.get_water_flow_summary(
            ctrl, sensor, datetime(2023, 11, 1), datetime(2023, 11, 30)
        )


@pytest.mark.parametrize("flow_summary_json", (True,), indirect=True)
async def test_get_water_use_summary_ignores_malformed_report_entries(
    api: Hydrawise,
    mock_session,
    controller_json,
    watering_report_json,
    flow_sensor_json,
    flow_summary_json,
):
    """Entries without a run event or a zone must not change the totals of the zones.

    _prune_watering_report_entries removes these entries. The `zone is None`
    check in the loop does not remove them. If runEvent is null or not valid,
    _optional_field replaces it with a default object, and not with None. Thus,
    the entry has no reported start or end time, and the function removes it.
    """
    report = deepcopy(watering_report_json)
    [real_entry] = report["watering"]
    report["watering"] = [
        {"runEvent": None},
        deepcopy(real_entry) | {"runEvent": deepcopy(real_entry["runEvent"])},
        real_entry,
    ]
    report["watering"][1]["runEvent"]["zone"] = None

    mock_session.execute.return_value = {
        "controller": {
            "reports": report,
            "sensors": [flow_sensor_json | {"flowSummary": flow_summary_json}],
        }
    }
    ctrl = deserialize(Controller, controller_json)
    summary = await api.get_water_use_summary(
        ctrl, datetime(2023, 12, 1, 0, 0, 0), datetime(2023, 12, 4, 0, 0, 0)
    )
    # Only the one valid entry is counted.
    assert summary.active_time_by_zone_id == {5955343: timedelta(seconds=1200)}
    assert summary.total_active_time == timedelta(seconds=1200)
    assert summary.total_active_use == 34.000263855044786


@pytest.mark.parametrize("flow_summary_json", (True,), indirect=True)
async def test_get_water_use_summary_takes_unit_from_flow_sensor(
    api: Hydrawise,
    mock_session,
    controller_json,
    flow_sensor_json,
    flow_summary_json,
):
    """The unit comes from a flow sensor if there was no watering in the time period.

    In this case, all the measured use is inactive. Water went through the
    meter, but no zone ran.
    """
    mock_session.execute.return_value = {
        "controller": {
            "reports": {"watering": []},
            "sensors": [flow_sensor_json | {"flowSummary": flow_summary_json}],
        }
    }
    ctrl = deserialize(Controller, controller_json)
    summary = await api.get_water_use_summary(
        ctrl, datetime(2023, 12, 1, 0, 0, 0), datetime(2023, 12, 4, 0, 0, 0)
    )
    assert summary.unit == "gal"
    assert summary.total_active_use == 0.0
    assert summary.total_active_time == timedelta()
    assert summary.total_inactive_use == summary.total_use == 23134.67952992029


async def test_client_targets_the_graphql_url(mock_auth):
    """If the caller gives no session, gql creates its own session."""
    api = Hydrawise(mock_auth)
    transport = api._client().transport
    assert isinstance(transport, AIOHTTPTransport)
    assert not isinstance(transport, _SharedSessionTransport)
    assert transport.url == GRAPHQL_URL


async def test_client_sends_bearer_token_per_request(api: Hydrawise, mock_session):
    """The authentication token is sent with each request. It is not set on the session."""
    mock_session.execute.return_value = {"me": {}}
    await api._query(DSL_SCHEMA.Query.me.select(DSL_SCHEMA.User.id))
    extra_args = mock_session.execute.await_args.kwargs["extra_args"]
    assert extra_args["headers"] == {"Authorization": "__token__"}


async def test_mutation_sends_bearer_token_per_request(api: Hydrawise, mock_session):
    """Mutations send the same Authorization header as queries."""
    mock_session.execute.return_value = {
        "stopZone": {"status": "OK", "summary": "stopped"}
    }
    await api._mutation(DSL_SCHEMA.Mutation.stopZone.args(zoneId=1))
    extra_args = mock_session.execute.await_args.kwargs["extra_args"]
    assert extra_args == {
        "headers": {"Authorization": "__token__"},
        "timeout": GRAPHQL_TIMEOUT,
    }


async def test_client_sends_an_explicit_timeout(api: Hydrawise, mock_session):
    """Requests set their own timeout and do not use the timeout of the session."""
    mock_session.execute.return_value = {"me": {}}
    await api._query(DSL_SCHEMA.Query.me.select(DSL_SCHEMA.User.id))
    extra_args = mock_session.execute.await_args.kwargs["extra_args"]
    assert extra_args["timeout"] == GRAPHQL_TIMEOUT
    # This is also set, so that a server that does not respond cannot use all
    # the time.
    assert GRAPHQL_TIMEOUT.sock_connect is not None


async def test_query_timeout_raises_api_error(
    monkeypatch,
    mock_server,
    mock_auth,
    client_session: aiohttp.ClientSession,
):
    """Our timeout stops a slow request, not the timeout of the session."""
    monkeypatch.setattr(client_module, "GRAPHQL_URL", mock_server.url("/graph"))
    monkeypatch.setattr(
        client_module, "GRAPHQL_TIMEOUT", aiohttp.ClientTimeout(total=0.1)
    )
    mock_server.add(
        "POST", "/graph", status=200, payload={"data": {"me": {"id": 1}}}, delay=5
    )
    mock_auth.session = client_session
    # The timeout of the session is much longer than the timeout of the request.
    assert client_session.timeout.total is not None
    assert client_session.timeout.total > 1

    api = Hydrawise(mock_auth)
    with pytest.raises(APIError):
        await api._query(DSL_SCHEMA.Query.me.select(DSL_SCHEMA.User.id))
    assert not client_session.closed


async def test_client_app_id_is_sent_as_a_query_param(api: Hydrawise, mock_session):
    """Queries send app_id as the appVersion parameter."""
    mock_session.execute.return_value = {"me": {}}
    await api._query(DSL_SCHEMA.Query.me.select(DSL_SCHEMA.User.id))
    assert mock_session.execute.await_args.kwargs["extra_args"]["params"] == {
        "appVersion": DEFAULT_APP_ID
    }


async def test_client_without_app_id_sends_no_extra_params(mock_auth, mock_client):
    """If app_id is empty, the parameter is not sent."""
    api = Hydrawise(mock_auth, app_id="")
    with patch.object(api, "_client", return_value=mock_client):
        session = mock_client.__aenter__.return_value
        session.execute.return_value = {"me": {}}
        await api._query(DSL_SCHEMA.Query.me.select(DSL_SCHEMA.User.id))
        assert "params" not in session.execute.await_args.kwargs["extra_args"]


async def test_client_borrows_an_injected_session(
    mock_auth, client_session: aiohttp.ClientSession
):
    """We use the session from the auth object without changes, and never close it."""
    mock_auth.session = client_session
    api = Hydrawise(mock_auth)
    transport = api._client().transport
    assert isinstance(transport, _SharedSessionTransport)

    await transport.connect()
    assert transport.session is client_session
    with pytest.raises(TransportAlreadyConnected):
        await transport.connect()

    await transport.close()
    assert transport.session is None
    assert not client_session.closed


async def test_query_over_injected_session_carries_auth_header(
    monkeypatch,
    mock_server,
    mock_auth,
    client_session: aiohttp.ClientSession,
    session_spy,
):
    """Full test: a request through the caller's session contains our credentials."""
    monkeypatch.setattr(client_module, "GRAPHQL_URL", mock_server.url("/graph"))
    mock_server.add("POST", "/graph", status=200, payload={"data": {"me": {"id": 1}}})
    calls = session_spy(client_session)
    mock_auth.session = client_session

    api = Hydrawise(mock_auth)
    result = await api._query(DSL_SCHEMA.Query.me.select(DSL_SCHEMA.User.id))

    assert result == {"me": {"id": 1}}
    [call] = calls
    assert call.kwargs["headers"] == {"Authorization": "__token__"}
    assert not client_session.closed


@pytest.mark.parametrize(
    "err",
    [
        TransportQueryError("{'message': 'unavailable'}"),
        TransportServerError("Internal Server Error", code=500),
        TransportConnectionFailed("connection lost"),
        aiohttp.ClientConnectionError("boom"),
        TimeoutError(),
    ],
)
async def test_query_transport_errors_raise_api_error(
    api: Hydrawise, mock_session, err
):
    """Network failures raise APIError, and __cause__ contains the original error."""
    mock_session.execute.side_effect = err
    with pytest.raises(APIError) as exc_info:
        await api.get_user()
    assert exc_info.value.__cause__ is err


@pytest.mark.parametrize("code", [401, 403])
async def test_query_auth_errors_raise_not_authorized(
    api: Hydrawise, mock_session, code
):
    err = TransportServerError("denied", code=code)
    mock_session.execute.side_effect = err
    with pytest.raises(NotAuthorizedError, match=f"HTTP {code}") as exc_info:
        await api.get_user()
    assert exc_info.value.__cause__ is err


async def test_mutation_transport_errors_raise_api_error(
    api: Hydrawise, mock_session, zone_json
):
    err = TransportQueryError("{'message': 'unavailable'}")
    mock_session.execute.side_effect = err
    zone = deserialize(Zone, zone_json)
    with pytest.raises(APIError) as exc_info:
        await api.start_zone(zone)
    assert exc_info.value.__cause__ is err


@pytest.mark.parametrize("code", [401, 403])
async def test_mutation_auth_errors_raise_not_authorized(
    api: Hydrawise, mock_session, zone_json, code
):
    mock_session.execute.side_effect = TransportServerError("denied", code=code)
    zone = deserialize(Zone, zone_json)
    with pytest.raises(NotAuthorizedError, match=f"HTTP {code}"):
        await api.start_zone(zone)


async def test_token_fetch_network_error_raises_api_error(mock_auth):
    """A network failure during the token request also raises APIError."""
    err = aiohttp.ClientConnectionError("boom")
    mock_auth.token.side_effect = err
    api = Hydrawise(mock_auth)
    with pytest.raises(APIError) as exc_info:
        await api.get_user()
    assert exc_info.value.__cause__ is err


async def test_token_fetch_auth_error_is_not_wrapped(mock_auth):
    """The client does not change the pydrawise errors from the auth object."""
    err = NotAuthorizedError("bad credentials")
    mock_auth.token.side_effect = err
    api = Hydrawise(mock_auth)
    with pytest.raises(NotAuthorizedError) as exc_info:
        await api.get_user()
    assert exc_info.value is err


async def test_non_transport_errors_are_not_wrapped(api: Hydrawise, mock_session):
    """Only network failures become APIError. Other errors do not change."""
    mock_session.execute.side_effect = ValueError("not a transport error")
    with pytest.raises(ValueError, match="not a transport error"):
        await api.get_user()


def _standard_program_json(
    *,
    program_id: int = 42,
    day_pattern: str = "dow",
    valid_from: int | None = None,
    valid_to: int | None = None,
    adjustments: list[dict] | None = None,
) -> dict:
    return {
        "id": program_id,
        "name": "Summer",
        "schedulingMethod": {"value": 0, "label": "Time Based"},
        "monthlyWateringAdjustments": [100] * 12,
        "appliesToZones": [
            {"id": 101, "number": {"value": 1, "label": "Zone 1"}, "name": "Front"},
            {"id": 102, "number": {"value": 2, "label": "Zone 2"}, "name": "Back"},
        ],
        "startTimes": ["06:00", "18:30"],
        "timeRange": {"validFrom": valid_from, "validTo": valid_to},
        "ignoreRainSensor": False,
        "daysRun": ["MONDAY", "WEDNESDAY", "FRIDAY"],
        "standardProgramDayPattern": day_pattern,
        "periodicity": None,
        "conditionalWateringAdjustments": (
            adjustments
            if adjustments is not None
            else [
                {
                    "id": 7,
                    "label": "Rain forecast",
                    "applicableSchedulingMethod": {"value": 0, "label": "Time Based"},
                },
                {
                    "id": 11,
                    "label": "High temp",
                    "applicableSchedulingMethod": {"value": 0, "label": "Time Based"},
                },
            ]
        ),
        "applications": [
            {
                "zone": {
                    "id": 101,
                    "number": {"value": 1, "label": "Zone 1"},
                    "name": "Front",
                },
                "runTimeGroup": {"id": 501, "name": "Lawn", "duration": 15},
            },
            {
                "zone": {
                    "id": 102,
                    "number": {"value": 2, "label": "Zone 2"},
                    "name": "Back",
                },
                "runTimeGroup": {"id": 502, "name": "Garden", "duration": 20},
            },
        ],
    }


async def test_set_standard_program_days(api: Hydrawise, mock_session, controller):
    """Gets the current program, and keeps its adjustments, run times and null dates."""
    mock_session.execute.side_effect = [
        {"controller": {"programs": [{}, _standard_program_json()]}},
        {"updateStandardProgram": {"id": 42}},
    ]
    program = StandardProgram(id=42, standard_program_day_pattern="dow")
    await api.set_standard_program_days(
        controller, program, [DaysOfWeekEnum.TUESDAY, DaysOfWeekEnum.THURSDAY]
    )

    assert mock_session.execute.await_count == 2
    [query_selector] = mock_session.execute.await_args_list[0].args
    query = print_ast(query_selector.document)
    assert f"controller(controllerId: {controller.id})" in query
    assert "... on StandardProgram {" in query
    assert f"conditionalWateringAdjustments(controllerId: {controller.id})" in query
    assert "applications {" in query

    [mutation_selector] = mock_session.execute.await_args_list[1].args
    mutation = print_ast(mutation_selector.document)
    assert "updateStandardProgram(" in mutation
    assert "programId: 42" in mutation
    assert f"controllerId: {controller.id}" in mutation
    assert 'name: "Summer"' in mutation
    assert "programType: 0" in mutation
    assert 'dayPattern: "0010100"' in mutation
    assert "standardProgramDayPattern: dow" in mutation
    assert 'startTimes: ["06:00", "18:30"]' in mutation
    assert "zoneRunTimes: [" in mutation
    assert "{ zoneNumber: 1, runTimeGroupId: null, runDuration: 15 }" in mutation
    assert "{ zoneNumber: 2, runTimeGroupId: null, runDuration: 20 }" in mutation
    assert "scheduleAdjustmentIds: [7, 11]" in mutation
    assert (
        "seasonalAdjustmentFactors: "
        "[100, 100, 100, 100, 100, 100, 100, 100, 100, 100, 100, 100]"
    ) in mutation
    assert "validFrom: null" in mutation
    assert "validTo: null" in mutation
    assert "ignoreRainSensor: false" in mutation


async def test_set_standard_program_days_empty_and_time_range(
    api: Hydrawise, mock_session, controller
):
    """If days is empty, the pattern is '0000000'. The timeRange dates stay as timestamps."""
    mock_session.execute.side_effect = [
        {
            "controller": {
                "programs": [
                    _standard_program_json(
                        valid_from=1704067200,
                        valid_to=1711929600,
                        adjustments=[],
                    )
                ]
            }
        },
        {"updateStandardProgram": {"id": 42}},
    ]
    await api.set_standard_program_days(controller, StandardProgram(id=42), [])

    [mutation_selector] = mock_session.execute.await_args_list[1].args
    mutation = print_ast(mutation_selector.document)
    assert 'dayPattern: "0000000"' in mutation
    assert "scheduleAdjustmentIds: []" in mutation
    assert "validFrom: 1704067200" in mutation
    assert "validTo: 1711929600" in mutation


async def test_set_standard_program_days_rejects_invalid_day(
    api: Hydrawise, mock_session, controller
):
    with pytest.raises(ValueError, match="Invalid days"):
        await api.set_standard_program_days(
            controller,
            StandardProgram(id=42, standard_program_day_pattern="dow"),
            ["MONDAY"],  # type: ignore[list-item]
        )
    mock_session.execute.assert_not_awaited()


async def test_set_standard_program_days_rejects_non_dow_input(
    api: Hydrawise, mock_session, controller
):
    with pytest.raises(ValueError, match="Only 'dow' day pattern is supported"):
        await api.set_standard_program_days(
            controller,
            StandardProgram(id=42, standard_program_day_pattern="odd"),
            [DaysOfWeekEnum.MONDAY],
        )
    mock_session.execute.assert_not_awaited()


async def test_set_standard_program_days_rejects_non_dow_from_api(
    api: Hydrawise, mock_session, controller
):
    mock_session.execute.return_value = {
        "controller": {"programs": [_standard_program_json(day_pattern="interval")]}
    }
    with pytest.raises(ValueError, match="Only 'dow' day pattern is supported"):
        await api.set_standard_program_days(
            controller, StandardProgram(id=42), [DaysOfWeekEnum.MONDAY]
        )
    assert mock_session.execute.await_count == 1


async def test_set_standard_program_days_program_not_found(
    api: Hydrawise, mock_session, controller
):
    mock_session.execute.return_value = {"controller": {"programs": []}}
    with pytest.raises(ValueError, match="Standard program with id=99 not found"):
        await api.set_standard_program_days(
            controller, StandardProgram(id=99), [DaysOfWeekEnum.MONDAY]
        )


async def test_set_standard_program_days_mutation_returns_null(
    api: Hydrawise, mock_session, controller
):
    mock_session.execute.side_effect = [
        {"controller": {"programs": [_standard_program_json()]}},
        {"updateStandardProgram": None},
    ]
    with pytest.raises(MutationError):
        await api.set_standard_program_days(
            controller, StandardProgram(id=42), [DaysOfWeekEnum.SUNDAY]
        )
