"""Functions that identify Hydrawise controllers on a local network.

A Hydrawise controller has no local API. It communicates only with the Hydrawise
cloud service, and all of its TCP ports are closed. Thus, you cannot get data
directly from a controller on the network. But a controller sends a DHCP request
when it joins a network, and this request helps to identify it:

* The controller requests a hostname of the form ``hydrawise-<last two MAC
  bytes>``. For example, if the MAC address ends in ``60:90``, the hostname is
  ``hydrawise-6090``.
* The MAC address starts with the OUI ``60:8A:10``. This OUI belongs to
  Microchip Technology, which makes the WiFi module in the controller. Microchip
  Technology does not make the controller.
* The serial number ends with the last four bytes of the MAC address. The serial
  number is the only hardware identifier that the Hydrawise API gives. We
  examined one controller with the MAC address ``60:8a:10:b3:60:90`` and the
  serial number ``0310b36090``. We think that the ``03`` at the start is a model
  or product code.

A program that monitors DHCP requests, such as Home Assistant, can use this
data. It can detect a controller when the controller joins the network. It can
then find the same controller in the user's Hydrawise account. It does not have
to send data to the controller. The functions in this module compare only the
last bytes, which are the same in the MAC address and the serial number. They do
not calculate one value from the other. Thus, they continue to work if a new
hardware version has a different OUI or does not use the ``03`` prefix.
"""

import logging
import re
from collections.abc import Iterable

from .schema import Controller

_LOGGER = logging.getLogger("pydrawise")

#: Pattern for the DHCP hostname that a controller requests. It uses the glob
#: syntax of the ``dhcp`` key in a Home Assistant manifest.
DHCP_HOSTNAME_PATTERN = "hydrawise-*"

#: Organizationally Unique Identifier (OUI) of a controller's MAC address, in
#: lowercase and without separators. It belongs to Microchip Technology, which
#: makes the WiFi module. Other types of device have the same OUI, so use it
#: only together with
#: [DHCP_HOSTNAME_PATTERN][pydrawise.discovery.DHCP_HOSTNAME_PATTERN].
MAC_OUI = "608a10"

_HOSTNAME_RE = re.compile(r"hydrawise-([0-9a-f]{4})\Z", re.IGNORECASE)
_MAC_RE = re.compile(r"\A[0-9a-f]{12}\Z")

# Number of hex digits that are the same at the end of a controller's MAC
# address and serial number. These are the last four bytes of the MAC address.
_SHARED_DIGITS = 8

# Number of hex digits from the end of the MAC address that are in the DHCP
# hostname. These are the last two bytes.
_HOSTNAME_DIGITS = 4


def normalize_mac(mac: str) -> str:
    """Converts a MAC address to lowercase hex digits without separators.

    :param mac: A MAC address, with or without ``:``, ``-`` or ``.`` separators.
    :raises ValueError: If ``mac`` is not a 48-bit MAC address.
    :return: The twelve hex digits of the MAC address, in lowercase.
    """
    normalized = mac.replace(":", "").replace("-", "").replace(".", "").lower()
    if not _MAC_RE.match(normalized):
        raise ValueError(f"not a MAC address: {mac!r}")
    return normalized


def is_hydrawise_mac(mac: str) -> bool:
    """Whether a MAC address could belong to a Hydrawise controller.

    This function examines only the OUI. All devices that use the same WiFi
    module have this OUI, so a true result is not sufficient to identify a
    controller. Also make sure that the hostname matches
    [DHCP_HOSTNAME_PATTERN][pydrawise.discovery.DHCP_HOSTNAME_PATTERN].

    :param mac: A MAC address, with or without separators.
    :raises ValueError: If ``mac`` is not a 48-bit MAC address.
    """
    return normalize_mac(mac).startswith(MAC_OUI)


def serial_matches_mac(serial_number: str, mac: str) -> bool:
    """Whether a serial number and a MAC address belong to the same controller.

    :param serial_number: Serial number of a controller, from
        [ControllerHardware.serial_number][pydrawise.schema.ControllerHardware].
    :param mac: A MAC address, with or without separators.
    :raises ValueError: If ``mac`` is not a 48-bit MAC address.
    """
    if len(serial_number) < _SHARED_DIGITS:
        return False
    return (
        serial_number.lower()[-_SHARED_DIGITS:] == normalize_mac(mac)[-_SHARED_DIGITS:]
    )


def serial_matches_hostname(serial_number: str, hostname: str) -> bool:
    """Whether a serial number and a DHCP hostname belong to the same controller.

    A hostname contains only the last two bytes of the MAC address, so two
    controllers can match the same hostname. If you know the MAC address, use
    [serial_matches_mac][pydrawise.discovery.serial_matches_mac], which is more
    accurate.

    :param serial_number: Serial number of a controller, from
        [ControllerHardware.serial_number][pydrawise.schema.ControllerHardware].
    :param hostname: A hostname. It can be the hostname of a different type of
        device. If the hostname includes a domain, the function ignores the
        domain.
    """
    if (match := _HOSTNAME_RE.match(hostname.split(".")[0])) is None:
        return False
    if len(serial_number) < _HOSTNAME_DIGITS:
        return False
    return serial_number.lower()[-_HOSTNAME_DIGITS:] == match.group(1).lower()


def find_controller(
    controllers: Iterable[Controller],
    *,
    mac: str | None = None,
    hostname: str | None = None,
) -> Controller | None:
    """Finds the controller that matches a device on the network.

    You must give ``mac``, ``hostname`` or both. If you give both, the
    controller must match both.

    :param controllers: Controllers to search, such as the result of
        [HydrawiseBase.get_controllers][pydrawise.base.HydrawiseBase.get_controllers].
    :param mac: MAC address of the device, with or without separators.
    :param hostname: Hostname that the device requested.
    :raises ValueError: If you give neither ``mac`` nor ``hostname``, or if
        ``mac`` is not a 48-bit MAC address.
    :return: The matching controller. The result is ``None`` if no controller
        matches, or if more than one controller matches.
    """
    if mac is None and hostname is None:
        raise ValueError("one of mac or hostname is required")

    matches = [
        controller
        for controller in controllers
        if (mac is None or serial_matches_mac(controller.hardware.serial_number, mac))
        and (
            hostname is None
            or serial_matches_hostname(controller.hardware.serial_number, hostname)
        )
    ]
    if not matches:
        return None
    if len(matches) > 1:
        _LOGGER.warning(
            "Ignoring ambiguous discovery of mac=%r hostname=%r:"
            " matched %d controllers",
            mac,
            hostname,
            len(matches),
        )
        return None
    return matches[0]
