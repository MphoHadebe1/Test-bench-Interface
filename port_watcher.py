"""
port_watcher.py - Watches the COM port list for the protocol converter.

Purpose:
    Detects the CH344 converter using USB hardware IDs.
    Automatically discovers its current COM port.

    The CH344 has four channels (A to D). Each shows up as its own COM port
    with the same USB IDs. config.CONVERTER_CHANNEL says which one to read.
    The channel is found by its USB position, not its COM number, so it still
    works when Windows hands out different COM numbers. If you set
    CONVERTER_COM_NAME in config.py, that one port is used instead.

    It does not open the port or read bytes.
    That is serial_link.py's responsibility.

Events:
    DETECTED ("detected")
    LOST ("lost")
"""

import re
import threading
import time
from dataclasses import dataclass

from serial.tools import list_ports

import config


POLL_INTERVAL_S = 0.5

DETECTED = "detected"
LOST = "lost"


@dataclass(frozen=True)
class ConverterPort:
    """The converter as the PC sees it."""

    port_name: str
    device_name: str


def _match_device_name(info):
    """
    Identify the converter using its USB hardware IDs.

    The COM port is discovered automatically.
    """

    # A COM name set in config.py wins: that one port, whatever its IDs.
    forced = getattr(config, "CONVERTER_COM_NAME", None)
    if forced:
        if info.device.upper() == forced.upper():
            return config.CONVERTER_CHIP
        return None

    vid = getattr(info, "vid", None)
    pid = getattr(info, "pid", None)

    description = getattr(info, "description", None) or ""
    product = getattr(info, "product", None) or ""

    # Primary identification: USB Vendor ID and Product ID.
    if vid is not None and pid is not None:

        if (
            vid == config.CONVERTER_VID
            and pid == config.CONVERTER_PID
        ):
            return config.CONVERTER_CHIP

        # USB IDs are available but do not match our converter.
        return None

    # Fallback: use the chip name only if USB IDs are unavailable.
    chip = config.CONVERTER_CHIP.lower()

    if (
        chip in description.lower()
        or chip in product.lower()
    ):
        return config.CONVERTER_CHIP

    return None


CHANNELS = "ABCD"


def _channel_index():
    """Return which channel config asks for, as 0 for A up to 3 for D.

    Raises:
        ValueError: CONVERTER_CHANNEL is not A, B, C or D.
    """
    letter = str(getattr(config, "CONVERTER_CHANNEL", "A")).strip().upper()
    if len(letter) != 1 or letter not in CHANNELS:
        raise ValueError(
            "CONVERTER_CHANNEL in config.py must be A, B, C or D, "
            f"not {config.CONVERTER_CHANNEL!r}.")
    return CHANNELS.index(letter)


def _channel_order(info):
    """Sort key that puts the channels in order A, B, C, D.

    The four channels differ in their USB position (location ends in .0, .2,
    .4, .6 for A to D). Ports are then ordered by COM number as a number, so
    COM9 comes before COM10.
    """
    digits = re.search(r"(\d+)$", info.device)
    number = int(digits.group(1)) if digits else 0
    return (getattr(info, "location", None) or "", number, info.device)


def find_converter(ports):
    """
    Pick the CH344 converter out of a list of serial ports.

    Returns:
        ConverterPort for the channel in config.CONVERTER_CHANNEL, or for
        the port named in CONVERTER_COM_NAME. None if it is not there (yet).
        While Windows is still setting up the converter, only some of its
        four ports may be listed; a channel that is not listed yet counts as
        not found.
    """

    matches = []

    for info in ports:

        device_name = _match_device_name(info)

        if device_name is not None:

            matches.append((
                _channel_order(info),
                ConverterPort(
                    port_name=info.device,
                    device_name=device_name
                ),
            ))

    matches.sort(key=lambda m: m[0])

    # A named COM port is the only match, so it is used as it is.
    if getattr(config, "CONVERTER_COM_NAME", None):
        return matches[0][1] if matches else None

    index = _channel_index()
    if index >= len(matches):
        return None

    return matches[index][1]


class PortWatcher:
    """Remembers whether the converter is present and reports changes."""

    def __init__(self, list_func=None):
        """
        Args:
            list_func: Function returning the current port list.
                       Defaults to pyserial's real port list.
                       Tests can supply a fake function.
        """

        _channel_index()    # fail at start-up if CONVERTER_CHANNEL is wrong

        self._list_func = list_func or list_ports.comports

        self._lock = threading.Lock()
        self._current = None

        self._stop = threading.Event()
        self._thread = None

        self.last_error = None

    @property
    def current(self):
        """Return the currently detected converter, or None."""

        with self._lock:
            return self._current

    def poll(self):
        """Check the port list once and return any changes."""

        try:
            found = find_converter(self._list_func())

        except Exception as error:
            self.last_error = error
            return []

        self.last_error = None

        events = []

        with self._lock:

            previous = self._current

            same_port = (
                found is not None
                and previous is not None
                and found.port_name == previous.port_name
            )

            if same_port:
                self._current = found

            elif found != previous:

                if previous is not None:
                    events.append((LOST, previous))

                if found is not None:
                    events.append((DETECTED, found))

                self._current = found

        return events

    def start(self, callback):
        """
        Start checking in the background.

        callback receives:
            callback(event, ConverterPort)
        """

        if self._thread is not None and self._thread.is_alive():
            return

        self._stop.clear()

        def loop():

            # Initial check also detects an already-connected converter.
            for event, port in self.poll():
                callback(event, port)

            while not self._stop.wait(POLL_INTERVAL_S):

                for event, port in self.poll():
                    callback(event, port)

        self._thread = threading.Thread(
            target=loop,
            daemon=True
        )

        self._thread.start()

    def stop(self):
        """Stop background monitoring."""

        self._stop.set()

        if self._thread is not None:
            self._thread.join(timeout=2)


def _describe(event, port):

    if event == DETECTED:
        return f"Detected: {port.port_name} ({port.device_name})"

    return f"Port lost: {port.port_name} ({port.device_name})"


def main():
    """Print converter changes until Ctrl+C."""

    watcher = PortWatcher()

    events = watcher.poll()

    if events:

        for event, port in events:
            print(_describe(event, port))

    else:
        print("Disconnected: no converter found. Waiting for it...")

    last_error_text = None

    try:

        while True:

            time.sleep(POLL_INTERVAL_S)

            for event, port in watcher.poll():
                print(_describe(event, port))

            error_text = (
                str(watcher.last_error)
                if watcher.last_error else None
            )

            if error_text and error_text != last_error_text:
                print(f"Cannot read the port list: {error_text}")

            last_error_text = error_text

    except KeyboardInterrupt:
        print("Stopped.")


if __name__ == "__main__":
    main()