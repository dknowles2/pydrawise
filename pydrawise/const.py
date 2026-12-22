"""Constants."""

from aiohttp import ClientTimeout

GRAPHQL_URL = "https://app.hydrawise.com/api/v2/graph"
TOKEN_URL = "https://app.hydrawise.com/api/v2/oauth/access-token"
REST_URL = "https://api.hydrawise.com/api/v1"

CLIENT_ID = "hydrawise_app"
CLIENT_SECRET = "zn3CrjglwNV1"

DEFAULT_APP_ID = "pydrawise"

# Timeouts for each request. We set these on every request. Thus, if the caller
# supplies a session, its settings do not change how long pydrawise waits. We
# must also set sock_connect. A ClientTimeout replaces all of the aiohttp
# default values, and one of these is the 30 second limit on connection time.
# Without that limit, a server that does not respond can use all of the total
# time.
REQUEST_TIMEOUT = ClientTimeout(total=30, sock_connect=30)

# GraphQL has a longer timeout than REST. The slowest calls in the library are
# the watering report queries, because the caller sets the date range.
GRAPHQL_TIMEOUT = ClientTimeout(total=60, sock_connect=30)
