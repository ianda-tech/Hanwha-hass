"""Start long-running work without holding Home Assistant startup."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState, HomeAssistant


def schedule_background(
    hass: HomeAssistant,
    entry: Any,
    start: Callable[[], None],
) -> Callable[[], None] | None:
    """Run ``start`` once Home Assistant is up.

    A task created inside ``async_setup_entry`` is still in the set bootstrap
    waits on, including a config-entry background task. Home Assistant 2026.12
    then logs that it is waiting on ``WaveServer._poll_events``. Create the
    task after ``EVENT_HOMEASSISTANT_STARTED`` instead. A reload while
    Home Assistant is already running starts immediately.

    The return value removes a deferred start. It is ``None`` when ``start``
    has already run.
    """
    if hass.state == CoreState.running:
        start()
        return None
    remove = hass.bus.async_listen_once(
        EVENT_HOMEASSISTANT_STARTED, lambda _event: start()
    )
    return entry.async_on_unload(remove)
