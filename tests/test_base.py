"""Checks that each client has the same methods as the shared interface."""

import inspect

import pytest

from pydrawise.base import HydrawiseBase
from pydrawise.client import Hydrawise
from pydrawise.hybrid import HybridClient
from pydrawise.rest import RestClient

CLIENTS = (Hydrawise, HybridClient, RestClient)


def _public_methods(cls) -> set[str]:
    """Returns the public methods that cls defines, without inherited methods."""
    return {
        name
        for name, value in vars(cls).items()
        if not name.startswith("_") and callable(value)
    }


def _interface_methods() -> set[str]:
    return {
        name
        for name, _ in inspect.getmembers(HydrawiseBase, inspect.isfunction)
        if not name.startswith("_")
    }


@pytest.mark.parametrize("cls", CLIENTS, ids=lambda c: c.__name__)
def test_client_implements_every_interface_method(cls):
    """Each client defines all the HydrawiseBase methods.

    If a client does not define an abstract method, Python cannot create an
    object of that class. This test shows which method is missing.
    """
    assert not _interface_methods() - _public_methods(cls)


@pytest.mark.parametrize("cls", CLIENTS, ids=lambda c: c.__name__)
def test_client_adds_no_methods_outside_the_interface(cls):
    """A client must not have a public method that is not in the interface.

    Before, only Hydrawise had update_master_valve, so users of the other
    clients could not call it. This test fails if you add a method to one client
    and do not add it to HydrawiseBase.
    """
    assert not _public_methods(cls) - _interface_methods()


@pytest.mark.parametrize("cls", CLIENTS, ids=lambda c: c.__name__)
def test_client_signatures_match_the_interface(cls):
    """The parameter names and their order must match, so that callers can change clients."""
    for name in _interface_methods():
        want = inspect.signature(getattr(HydrawiseBase, name))
        got = inspect.signature(getattr(cls, name))
        assert list(got.parameters) == list(want.parameters), name
