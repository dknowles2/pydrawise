# Pydrawise

[![Build and Test](https://github.com/dknowles2/pydrawise/workflows/Build%20and%20Test/badge.svg)](https://github.com/dknowles2/pydrawise/actions/workflows/build-and-test.yml)
[![pypi version](https://img.shields.io/pypi/v/pydrawise.svg)](https://pypi.python.org/pypi/pydrawise)
[![docs](https://readthedocs.org/projects/pydrawise/badge/?version=latest)](https://pydrawise.readthedocs.io/en/latest/?badge=latest)

Pydrawise is an asynchronous Python 3 library that controls Hydrawise sprinkler controllers.

*This project has no official relationship with Hydrawise or Hunter. Use it at your own risk.*

## Usage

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

This example uses `pydrawise.Hydrawise`, which is a client for the Hydrawise GraphQL API. Pydrawise
has two other asynchronous clients:

- `pydrawise.rest.RestClient` uses the REST API.
- `pydrawise.hybrid.HybridClient` uses the GraphQL API until it reaches a limit on the number of
  requests. Then it uses the REST API.

For more examples, see the [usage guide](https://pydrawise.readthedocs.io/en/latest/usage/). For
details, see the [API reference](https://pydrawise.readthedocs.io/en/latest/reference/).

## Installation

### Pip

To install pydrawise, run this command in your terminal:

```sh
$ pip install pydrawise
```

### Source code

The source code is [on GitHub](https://github.com/dknowles2/pydrawise).

You can clone the public repository:

```sh
$ git clone https://github.com/dknowles2/pydrawise
```

Or you can download the latest [tarball](https://github.com/dknowles2/pydrawise/tarball/main):

```sh
$ curl -OL https://github.com/dknowles2/pydrawise/tarball/main
```

When you have a copy of the source code, you can install it with this command:

```sh
$ cd pydrawise
$ python -m pip install .
```
