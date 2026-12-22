# Usage Guide

## Quick start

```python
import asyncio

from pydrawise import Auth, Hydrawise


async def main():
    # Create a Hydrawise object with your username and password.
    h = Hydrawise(Auth("username", "password"))

    # Get the controllers in your account.
    controllers = await h.get_controllers()

    # Get the zones of the first controller.
    zones = await h.get_zones(controllers[0])

    # Start the first zone.
    await h.start_zone(zones[0])


if __name__ == "__main__":
    asyncio.run(main())
```

## Choosing a client

Pydrawise has four clients. The three asynchronous clients have the same methods, which
[`HydrawiseBase`][pydrawise.HydrawiseBase] defines:

| Client | Authentication | API | When to use |
| --- | --- | --- | --- |
| [`Hydrawise`][pydrawise.Hydrawise] | [`Auth`][pydrawise.Auth] (username/password) | GraphQL | Use this client in most cases. It is asynchronous and has all the features. |
| [`HybridClient`][pydrawise.hybrid.HybridClient] | [`HybridAuth`][pydrawise.auth.HybridAuth] (username/password + API key) | GraphQL, then REST when the GraphQL limit is reached | Your application polls frequently (for example, Home Assistant) and must stay below the Hydrawise GraphQL rate limits. |
| [`RestClient`][pydrawise.rest.RestClient] | [`RestAuth`][pydrawise.auth.RestAuth] (API key only) | REST v1 | You have only an API key, or you do not need the features that use GraphQL (such as sensors, water reports, and the deletion of one suspension). |
| [`LegacyHydrawise`][pydrawise.legacy.LegacyHydrawise] | API key only | REST v1 | You need a synchronous client that can replace [hydrawiser](https://github.com/ptcryan/hydrawiser). |

## Zone control

```python
# Run a zone for its configured time.
await h.start_zone(zone)

# Run a zone for a different time (in seconds).
await h.start_zone(zone, custom_run_duration=600)

# Stop a zone.
await h.stop_zone(zone)

# Start or stop all the zones of a controller.
await h.start_all_zones(controller, custom_run_duration=600)
await h.stop_all_zones(controller)

# Set the master valve of a controller.
await h.update_master_valve(controller, zone)
```

## Suspending and resuming zones

```python
from datetime import datetime, timedelta

# Suspend one zone for 24 hours (for example, because rain is expected).
until = datetime.now() + timedelta(days=1)
await h.suspend_zone(zone, until)
await h.resume_zone(zone)

# Suspend or resume all the zones of a controller.
await h.suspend_all_zones(controller, until)
await h.resume_all_zones(controller)

# A zone can have more than one suspension. You can delete them one at a time.
zones = await h.get_zones(controller)
for suspension in zones[0].suspensions:
    await h.delete_zone_suspension(suspension)
```

## Sensors and water usage

```python
from datetime import datetime, timedelta

controllers = await h.get_controllers(fetch_sensors=True)
controller = controllers[0]
sensors = await h.get_sensors(controller)

start = datetime.now() - timedelta(days=7)
end = datetime.now()

# Get the water flow that one flow sensor measured.
flow_summary = await h.get_water_flow_summary(controller, sensors[0], start, end)
print(f"{flow_summary.total_water_volume.value} {flow_summary.total_water_volume.unit}")

# Get each watering event (start and end time, duration, water used, and why it stopped).
for entry in await h.get_watering_report(controller, start, end):
    run = entry.run_event
    print(
        f"{run.zone.name}: {run.reported_duration} starting {run.reported_start_time}"
    )

# Get the total water use, and the water use of each zone.
summary = await h.get_water_use_summary(controller, start, end)
print(f"Active watering time: {summary.total_active_time}")
for zone_id, use in summary.active_use_by_zone_id.items():
    print(f"  zone {zone_id}: {use} {summary.unit}")
```

## Using your own HTTP session

By default, an auth object creates a new
[`aiohttp.ClientSession`](https://docs.aiohttp.org/en/stable/client_reference.html#client-session)
for each request. If your application already has a session, you can give it to
the auth object. For example, Home Assistant gives a shared session to each
integration. Pydrawise then uses your session for all GraphQL and REST requests:

```python
from aiohttp import ClientSession

from pydrawise import Auth, Hydrawise

async with ClientSession() as session:
    h = Hydrawise(Auth("username", "password", session=session))
    controllers = await h.get_controllers()
```

[`RestAuth`][pydrawise.auth.RestAuth] and
[`HybridAuth`][pydrawise.auth.HybridAuth] have the same `session` argument.
Pydrawise never closes your session, so you must close it. Pydrawise sets a
timeout on each request. Thus, the timeout of your session does not change how
long pydrawise waits.

## Using the hybrid client

[`HybridClient`][pydrawise.hybrid.HybridClient] uses the GraphQL API until it
reaches its limit on GraphQL calls. Then it uses the REST API and caches the
results. It has the same methods as [`Hydrawise`][pydrawise.Hydrawise], so you
can use it as a replacement in applications that poll at regular intervals:

```python
from pydrawise import Auth
from pydrawise.auth import HybridAuth
from pydrawise.hybrid import HybridClient

auth = HybridAuth("username", "password", "api_key")
h = HybridClient(auth)
controllers = await h.get_controllers()
```

At first, the limits are 5 GraphQL calls every 30 minutes and 2 REST calls every
minute. The client changes the REST limit to agree with the number of
controllers and the poll interval that the API requests. To set different
limits, use your own [`Throttler`][pydrawise.hybrid.Throttler] objects. This
example permits more GraphQL calls:

```python
from datetime import timedelta

from pydrawise.hybrid import HybridClient, Throttler

h = HybridClient(
    auth,
    gql_throttle=Throttler(epoch_interval=timedelta(minutes=15), tokens_per_epoch=10),
)
```

When the client reaches the GraphQL limit, the methods that get data do one of
these things:

- `get_user`, `get_controllers` and `get_zones` update the zones from the REST
  API.
- `get_controller`, `get_zone` and `get_sensors` return the last cached result.
  If there is no cached result, `get_zone` and `get_sensors` raise
  [`ThrottledError`][pydrawise.ThrottledError], and `get_controller` calls the
  GraphQL API.

All other methods always call the GraphQL API. The limit does not apply to
them.

## Using the REST-only client

If you have a Hydrawise API key but no username and password, use
[`RestClient`][pydrawise.rest.RestClient]. The v1 REST API does not have all the
features. Thus, these methods always raise `NotImplementedError`:

- `get_controller`
- `get_zone`
- `delete_zone_suspension`
- `get_sensors`
- `update_master_valve`
- `get_water_flow_summary`
- `get_watering_report`
- `get_water_use_summary`
- `set_standard_program_days`

```python
from pydrawise.auth import RestAuth
from pydrawise.rest import RestClient

h = RestClient(RestAuth("api_key"))
controllers = await h.get_controllers()
```

## Handling errors

All pydrawise exceptions are subclasses of [`Error`][pydrawise.Error]:

```python
from pydrawise import (
    APIError,
    Auth,
    Hydrawise,
    MutationError,
    NotAuthorizedError,
    ThrottledError,
)

h = Hydrawise(Auth("username", "password"))

try:
    await h.start_zone(zone)
except NotAuthorizedError:
    # The API rejected the credentials. Ask the user for new ones. An HTTP 403
    # from the REST v1 API raises APIError and not this error, because the API
    # also returns 403 for temporary problems and problems with one controller.
    print("Invalid credentials.")
except ThrottledError:
    # HybridClient raises this error when it reaches the GraphQL limit and has
    # no cached result.
    print("Too many requests. Try again later.")
except MutationError as e:
    print(f"Hydrawise rejected the request: {e}")
except APIError as e:
    # The request failed. Examples are a network error, a timeout, a server
    # error, or a GraphQL error response. An HTTP error from the REST v1 API is
    # also an APIError, unless the API rejected the key. These failures are
    # usually temporary. Try again, and do not ask for new credentials. The
    # original exception is in e.__cause__.
    print(f"Request failed. Try again later: {e}")
```

## Making a data dump for a bug report

[`redacted_dump`][pydrawise.diagnostics.redacted_dump] converts pydrawise objects
into data that you can save as JSON and attach to a bug report. It replaces each
sensitive value with [`REDACTED`][pydrawise.diagnostics.REDACTED]. It does not
send API requests.

```python
import json

from pydrawise import Auth, Hydrawise, redacted_dump

h = Hydrawise(Auth("username", "password"))
user = await h.get_user()
print(json.dumps(redacted_dump(user), indent=2))
```

The dump does not show these values:

- Account: user ID, customer ID, name and email.
- Controller: name and hardware serial number.

The dump shows the names of zones and sensors, because they help to find the
cause of a schedule problem. To hide more fields, use `extra_redact`:

```python
redacted_dump(user, extra_redact=["name"])
```
