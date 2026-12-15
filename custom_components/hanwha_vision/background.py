"""Start long-running work without holding Home Assistant startup."""

from __future__ import annotations

from collections.abc import Callable

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.start import async_at_started


def schedule_background(
    hass: HomeAssistant,
    entry,
    start: Callable[[], None],
) -> Callable[[], None]:
    """Run ``start`` once Home Assistant has started.

    A task created inside ``async_setup_entry`` is still in the set bootstrap
    waits on. ``async_at_started`` runs the callback immediately when Home
    Assistant is already up, and on the started event otherwise. The callback
    is marked so it stays on the event loop. A plain listener can be handed
    to the executor, and then the poll never starts.

    The return value cancels a start that has not run yet.
    """

    @callback
    def _run(_hass: HomeAssistant) -> None:
        start()

    remove = async_at_started(hass, _run)
    entry.async_on_unload(remove)
    return remove
