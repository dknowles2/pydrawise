"""Authentication for the Hydrawise APIs."""

from asyncio import Lock
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import aiohttp

from .base import BaseAuth
from .const import CLIENT_ID, CLIENT_SECRET, REQUEST_TIMEOUT, REST_URL, TOKEN_URL
from .exceptions import APIError, Error, NotAuthorizedError

DEFAULT_TIMEOUT = aiohttp.ClientTimeout(total=60, sock_connect=30)
_INVALID_API_KEY = "API key not valid"


def _redact_api_key(e: aiohttp.ClientResponseError) -> None:
    """Replaces the api_key value in the URLs of an error with a placeholder.

    This function changes the error object itself. ``aiohttp`` makes the error
    message from ``request_info``. Thus, call this function before you convert
    the error to a string, log it, or attach it to a different exception as
    ``__cause__``.
    """
    if e.request_info and e.request_info.url:
        e.request_info = e.request_info._replace(
            url=e.request_info.url.with_query({"api_key": "***"}),
            real_url=e.request_info.real_url.with_query({"api_key": "***"}),
        )


@dataclass
class Token:
    """Authentication token."""

    token: str
    refresh: str
    type: str
    expires: datetime

    def __str__(self) -> str:
        return f"{self.type} {self.token}"


class Auth(BaseAuth):
    """Authentication for the Hydrawise GraphQL API."""

    def __init__(
        self,
        username: str,
        password: str,
        session: aiohttp.ClientSession | None = None,
    ) -> None:
        """Initializer.

        :param username: The username of the Hydrawise account.
        :param password: The password of the Hydrawise account.
        :param session: Optional aiohttp ClientSession to use for requests. If you do not
            give a session, pydrawise creates a new session for each request.
            If you give a session, you must close it.
        """
        self.__username = username
        self.__password = password
        self._lock = Lock()
        self._token: Token | None = None
        self._session = session

    async def _fetch_token_locked(self, refresh: bool = False) -> None:
        data = {
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
        }
        if refresh:
            assert self._token is not None
            data["grant_type"] = "refresh_token"
            data["refresh_token"] = self._token.refresh
        else:
            data["grant_type"] = "password"
            data["scope"] = "all"
            data["username"] = self.__username
            data["password"] = self.__password
        async with (
            self._client_session() as session,
            session.post(
                TOKEN_URL,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                data=data,
                timeout=DEFAULT_TIMEOUT,
            ) as resp,
        ):
            resp_json = await resp.json()
            if "error" in resp_json:
                self._token = None
                # The response usually has a "message" that a person can read. If it
                # does not, use the "error" code.
                raise NotAuthorizedError(resp_json.get("message", resp_json["error"]))
            self._token = Token(
                token=resp_json["access_token"],
                refresh=resp_json["refresh_token"],
                type=resp_json["token_type"],
                expires=datetime.now() + timedelta(seconds=resp_json["expires_in"]),
            )

    async def check(self) -> bool:
        """Checks that the credentials are valid."""
        await self.check_token()
        return True

    async def check_token(self) -> None:
        """Makes sure that the token is valid, and refreshes it if necessary."""
        async with self._lock:
            if self._token is None:
                await self._fetch_token_locked(refresh=False)
            elif self._token.expires - datetime.now() < timedelta(minutes=5):
                await self._fetch_token_locked(refresh=True)

    async def token(self) -> str:
        """Gets an authentication token for the current user.

        :rtype: string
        """
        await self.check_token()
        async with self._lock:
            return str(self._token)


class RestAuth(BaseAuth):
    """Authentication for the Hydrawise REST API."""

    def __init__(
        self,
        api_key: str,
        session: aiohttp.ClientSession | None = None,
    ) -> None:
        """Initializer.

        :param api_key: The API key for the Hydrawise REST API.
        :param session: Optional aiohttp ClientSession to use for requests. If you do not
            give a session, pydrawise creates a new session for each request.
            If you give a session, you must close it.
        """
        self._api_key = api_key
        self._session = session

    async def get(self, path: str, **kwargs: Any) -> dict:
        """Sends an authenticated GET request and returns the JSON response.

        :raises NotAuthorizedError: if the API key was rejected.
        :raises APIError: if the request failed for any other reason.
        """
        url = f"{REST_URL}/{path}"
        params = {"api_key": self._api_key}
        params.update(kwargs)
        try:
            async with (
                self._client_session() as session,
                session.get(url, params=params, timeout=REQUEST_TIMEOUT) as resp,
            ):
                if resp.status == 404 and await resp.text() == _INVALID_API_KEY:
                    raise NotAuthorizedError(_INVALID_API_KEY)
                resp.raise_for_status()
                return await resp.json()
        except Error:
            # This is already a pydrawise error. Do not wrap it again below.
            raise
        except aiohttp.ClientResponseError as e:
            # Remove the API key, so that this message and `__cause__` do not show it.
            _redact_api_key(e)
            if e.status == 401:
                # Status 401 always means that the API key was rejected. No other status
                # has only this meaning. The API can also report an invalid key as a 404
                # with the _INVALID_API_KEY text. The code above handles that case.
                raise NotAuthorizedError(f"HTTP {e.status}") from e
            # All other errors are request failures, not credential problems. For
            # example, the v1 API returns 403 for temporary failures. It also returns
            # 403 for problems with one controller, such as a controller that has no
            # serial number. In these cases, the API key can still be valid. When we
            # raised NotAuthorizedError for them, callers such as Home Assistant asked
            # the user to log in again, although the next poll was successful.
            raise APIError(f"HTTP {e.status}") from e
        except (aiohttp.ClientError, TimeoutError) as e:
            raise APIError(str(e) or type(e).__name__) from e

    async def check(self) -> bool:
        """Checks that the credentials are valid."""
        await self.get("customerdetails.php")
        return True


class HybridAuth(Auth, RestAuth):
    """Authentication for the Hydrawise GraphQL and REST APIs."""

    def __init__(
        self,
        username: str,
        password: str,
        api_key: str,
        session: aiohttp.ClientSession | None = None,
    ) -> None:
        """Initializer.

        :param username: The username for the Hydrawise GraphQL API.
        :param password: The password for the Hydrawise GraphQL API.
        :param api_key: The API key for the Hydrawise REST API.
        :param session: Optional aiohttp ClientSession to use for requests. If you do not
            give a session, pydrawise creates a new session for each request.
            If you give a session, you must close it.
        """
        Auth.__init__(self, username, password, session=session)
        RestAuth.__init__(self, api_key, session=session)

    async def _check_api_token(self) -> None:
        await self.get("customerdetails.php")

    async def check(self) -> bool:
        """Checks that the GraphQL credentials and the REST API key are valid."""
        await super().check()
        await self._check_api_token()
        return True
