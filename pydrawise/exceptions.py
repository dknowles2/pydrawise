"""Exceptions used in pydrawise."""


class Error(Exception):
    """Base error class."""


class NotAuthenticatedError(Error):
    """Raised when an object makes a request before it is authenticated."""


class NotAuthorizedError(Error):
    """Raised when the credentials are not valid.

    pydrawise raises this error only when the API rejects the credentials.
    Callers usually ask the user for new credentials when they get this error.
    The REST v1 API also returns HTTP 403 for temporary failures, and for
    problems with one controller. These failures are not related to the API key,
    so they raise `APIError`.
    """


class NotInitializedError(Error):
    """Raised when the legacy client is not initialized."""


class APIError(Error):
    """Raised when a request to the Hydrawise API fails.

    Examples are network errors, timeouts, server errors and GraphQL error
    responses. HTTP errors from the REST v1 API are also included, unless they
    show that the API key was rejected. These failures are usually temporary.
    Try the request again, and do not ask the user for new credentials. The
    original exception is in ``__cause__``.
    """


class MutationError(Error):
    """Raised when a mutation fails."""


class UnknownError(Error):
    """Raised when an unknown error occurs."""


class ThrottledError(Error):
    """Raised when a request is blocked by a rate limit."""
