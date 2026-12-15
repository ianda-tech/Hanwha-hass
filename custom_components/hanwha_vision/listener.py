"""Long-lived SUNAPI event stream for one config entry."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable
from dataclasses import replace
import logging
import random
from datetime import datetime
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from .background import schedule_background
from .clock import assess_clock
from .const import DEFAULT_AI_AUTO_OFF, DOMAIN, EVENT_HANWHA_VISION, OPT_AI_AUTO_OFF
from .hanwha_sunapi.client import SunapiClient
from .hanwha_sunapi.errors import SunapiAccountLocked, SunapiAuthError, SunapiError
from .hanwha_sunapi.events import TRANSIENT_KINDS
from .hanwha_sunapi.models import HanwhaEvent

_LOGGER = logging.getLogger(__name__)

_CONFIG_KINDS = frozenset({"config_change", "attribute_update"})


def backoff_seconds(attempt: int) -> float:
    """Exponential delay, capped at 60 seconds, with a little jitter."""
    base = min(60.0, 2.0 * (2 ** max(attempt - 1, 0)))
    return base + random.uniform(0, min(0.25, base * 0.1))


class HanwhaEventListener:
    """Keep binary sensors in step with ``monitordiff``.

    A lost stream marks event entities unavailable. HTTP 401 and 490 stop
    the task and start reauthentication; they are not retried.
    """

    def __init__(self, hass: HomeAssistant, entry, client: SunapiClient, coordinator) -> None:
        """Create a listener. Call ``async_start`` to connect."""
        self.hass = hass
        self.entry = entry
        self._client = client
        self._coordinator = coordinator
        self.connected = False
        self.last_error: str | None = None
        self.auth_failure: str | None = None
        self.last_event_at: datetime | None = None
        self.last_event_name: str | None = None
        self.device_event_at: datetime | None = None
        self.clock_drift = None
        self.clock_out_of_sync = False
        self._states: dict[tuple[Any, ...], bool] = {}
        self._events: dict[tuple[Any, ...], HanwhaEvent] = {}
        self._listeners: list[Callable[[], None]] = []
        self._event_callbacks: list[Callable[[HanwhaEvent], None]] = []
        self._discovery: list[Callable[[HanwhaEvent], None]] = []
        self._unknown: deque[str] = deque(maxlen=50)
        self._stop = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._start_unsub = None
        self._refresh_scheduled = False
        self._off_tasks: dict[tuple[Any, ...], asyncio.Task] = {}
        self._off_generation: dict[tuple[Any, ...], int] = {}

    @property
    def unknown_events(self) -> list[str]:
        """Event names that did not map onto a known kind."""
        return list(self._unknown)

    def kind_state(self, kind: str) -> bool | None:
        """Return the OR of a kind, or None when no event of that kind has arrived."""
        seen = [
            state
            for (_channel, seen_kind, _rule), state in self._states.items()
            if seen_kind == kind
        ]
        if not seen:
            return None
        return any(seen)

    def latest(
        self, channel: int | None, kind: str, rule_id: str | None = None
    ) -> HanwhaEvent | None:
        """Return the newest stored event for a sensor, including its rule name."""
        if rule_id is not None:
            return self._events.get((channel, kind, rule_id))
        matches = [
            event
            for (seen_channel, seen_kind, _rule), event in self._events.items()
            if seen_kind == kind and (channel is None or seen_channel in (channel, None))
        ]
        if not matches:
            return None
        return matches[-1]

    def is_on(
        self, channel: int | None, kind: str, rule_id: str | None = None
    ) -> bool:
        """Return the latest state for a sensor."""
        if rule_id is not None:
            return bool(self._states.get((channel, kind, rule_id), False))
        return any(
            state
            for (seen_channel, seen_kind, _rule), state in self._states.items()
            if seen_kind == kind and (channel is None or seen_channel in (channel, None))
        )

    def async_add_listener(self, update: Callable[[], None]) -> Callable[[], None]:
        """Subscribe to state changes. Returns an unsubscribe callback."""
        self._listeners.append(update)

        def _remove() -> None:
            if update in self._listeners:
                self._listeners.remove(update)

        return _remove

    def async_add_event_callback(
        self, update: Callable[[HanwhaEvent], None]
    ) -> Callable[[], None]:
        """Subscribe to individual occurrences (not the initial snapshot)."""
        self._event_callbacks.append(update)

        def _remove() -> None:
            if update in self._event_callbacks:
                self._event_callbacks.remove(update)

        return _remove

    def async_add_discovery(
        self, update: Callable[[HanwhaEvent], None]
    ) -> Callable[[], None]:
        """Subscribe to every event so platforms can add rule entities."""
        self._discovery.append(update)

        def _remove() -> None:
            if update in self._discovery:
                self._discovery.remove(update)

        return _remove

    def async_start(self) -> None:
        """Start the stream after Home Assistant is running.

        A task created while the config entry is still setting up is waited
        on at boot. The loop is unchanged; only when it is created moves.
        """
        if self._task is not None or self._start_unsub is not None:
            return

        def _launch() -> None:
            self._start_unsub = None
            if self._stop.is_set() or self._task is not None:
                return
            _LOGGER.info(
                "Starting Hanwha event stream for %s",
                getattr(self._client, "host", None) or self.entry.title,
            )
            self._task = self.entry.async_create_background_task(
                self.hass,
                self._run(),
                name="hanwha_vision_event_stream",
            )

        self._start_unsub = schedule_background(self.hass, self.entry, _launch)

    @property
    def auto_off_seconds(self) -> float:
        """How long a pulse detection stays on after the last true event."""
        raw = self.entry.options.get(OPT_AI_AUTO_OFF, DEFAULT_AI_AUTO_OFF)
        try:
            return max(0.0, float(raw))
        except (TypeError, ValueError):
            return float(DEFAULT_AI_AUTO_OFF)

    async def async_stop(self) -> None:
        """Stop the stream."""
        self._stop.set()
        unsub = self._start_unsub
        self._start_unsub = None
        if unsub is not None:
            unsub()
        for task in list(self._off_tasks.values()):
            task.cancel()
        self._off_tasks.clear()
        task = self._task
        self._task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        self.connected = False

    def apply(self, events: list[HanwhaEvent], *, trigger: bool) -> None:
        """Store events, optionally fire bus and event-entity callbacks.

        ``trigger`` is false for the connect-time snapshot. Object, face and
        counting states in that snapshot are not restored: the camera keeps
        the last ``true`` forever. A later live ``true`` starts the auto-off.
        """
        if not trigger:
            self._drop_transient()
        for event in events:
            stored = event
            if (
                not trigger
                and (event.kind in TRANSIENT_KINDS or event.pulse)
                and event.state is True
            ):
                stored = replace(event, state=False)
            self._remember(stored, arm=trigger)
            for callback in list(self._discovery):
                callback(event)
            if trigger:
                self._publish(event)
                if event.state is True:
                    for callback in list(self._event_callbacks):
                        callback(event)
                if event.kind in _CONFIG_KINDS and event.state is True:
                    self._schedule_refresh()
        self._notify()

    async def _run(self) -> None:
        attempt = 0
        while not self._stop.is_set():
            try:
                snapshot = await self._client.check_events()
                self.connected = True
                self.last_error = None
                self.auth_failure = None
                self.apply(snapshot, trigger=False)
                attempt = 0
                async for event in self._client.iter_events():
                    if self._stop.is_set():
                        break
                    self.connected = True
                    self.apply([event], trigger=not event.snapshot)
                    attempt = 0
            except asyncio.CancelledError:
                raise
            except (SunapiAuthError, SunapiAccountLocked) as err:
                self._fail_auth(err)
                return
            except Exception as err:  # noqa: BLE001 - stream must keep trying
                attempt += 1
                self.connected = False
                self.last_error = type(err).__name__
                self._notify()
                if not isinstance(err, SunapiError):
                    _LOGGER.debug("Hanwha event stream interrupted: %s", err)
                else:
                    _LOGGER.debug(
                        "Hanwha event stream interrupted for %s: %s",
                        self._client.host,
                        type(err).__name__,
                    )
                await self._pause(backoff_seconds(attempt))
        self.connected = False

    def _fail_auth(self, err: Exception) -> None:
        self.connected = False
        self.auth_failure = (
            "account_locked" if isinstance(err, SunapiAccountLocked) else "invalid_auth"
        )
        self.last_error = self.auth_failure
        self._notify()
        _LOGGER.error(
            "Hanwha Vision at %s stopped the event stream (%s). "
            "Reauthentication is required and credentials will not be retried.",
            self._client.host,
            self.auth_failure,
        )
        self.entry.async_start_reauth(self.hass)

    def _remember(self, event: HanwhaEvent, *, arm: bool) -> None:
        if event.kind == "unknown":
            label = event.sub_type or event.event_name
            if label and label not in self._unknown:
                self._unknown.append(label)
        self.last_event_name = event.event_name
        received = dt_util.now()
        corrected, drift, wrong = assess_clock(event.occurred_at, received)
        self.device_event_at = event.occurred_at
        self.clock_drift = drift
        self.clock_out_of_sync = wrong
        self.last_event_at = corrected
        self._clock_issue(wrong)
        if event.state is None:
            return
        key = (event.channel, event.kind, event.rule_id)
        self._states[key] = event.state
        self._events[key] = event
        if event.kind not in TRANSIENT_KINDS and not event.pulse:
            return
        if event.state and arm:
            self._arm_auto_off(key)
        else:
            self._cancel_auto_off(key)

    def _clock_issue(self, wrong: bool) -> None:
        snapshot = self._coordinator.data
        if snapshot is None:
            return
        name = snapshot.device.device_name or snapshot.device.model or "Camera"
        issue_id = f"clock_{self.entry.entry_id}_{getattr(snapshot, 'registry_id', None) or name}"
        if not wrong:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            return
        shown = self.device_event_at.isoformat() if self.device_event_at else "unset"
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            is_fixable=True,
            data={
                "entry_id": self.entry.entry_id,
                "registry_id": str(getattr(snapshot, "registry_id", None) or name),
            },
            severity=ir.IssueSeverity.WARNING,
            translation_key="clock_out_of_sync",
            translation_placeholders={"name": name, "device_time": shown},
        )

    def _drop_transient(self) -> None:
        """Clear pulse detections left on by a previous session."""
        for key in list(self._states):
            remembered = self._events.get(key)
            pulse = remembered is not None and remembered.pulse
            if (key[1] in TRANSIENT_KINDS or pulse) and self._states[key]:
                self._states[key] = False
                self._cancel_auto_off(key)

    def _arm_auto_off(self, key: tuple[Any, ...]) -> None:
        delay = self.auto_off_seconds
        self._cancel_auto_off(key)
        if delay <= 0:
            return
        generation = self._off_generation.get(key, 0) + 1
        self._off_generation[key] = generation
        self._off_tasks[key] = self.hass.async_create_task(
            self._auto_off(key, generation, delay)
        )

    def _cancel_auto_off(self, key: tuple[Any, ...]) -> None:
        self._off_generation[key] = self._off_generation.get(key, 0) + 1
        task = self._off_tasks.pop(key, None)
        if task is not None and not task.done():
            task.cancel()

    async def _auto_off(
        self, key: tuple[Any, ...], generation: int, delay: float
    ) -> None:
        try:
            await asyncio.sleep(delay)
        except asyncio.CancelledError:
            return
        if self._off_generation.get(key) != generation:
            return
        self._off_tasks.pop(key, None)
        if not self._states.get(key):
            return
        self._states[key] = False
        self._notify()

    def _publish(self, event: HanwhaEvent) -> None:
        self.hass.bus.async_fire(
            EVENT_HANWHA_VISION,
            {
                "entry_id": self.entry.entry_id,
                "channel": event.channel,
                "event_name": event.event_name,
                "kind": event.kind,
                "state": event.state,
                "rule_id": event.rule_id,
                "sub_type": event.sub_type,
                "time": event.occurred_at.isoformat() if event.occurred_at else None,
                "attributes": event.attributes,
            },
        )

    def _schedule_refresh(self) -> None:
        if self._refresh_scheduled:
            return
        self._refresh_scheduled = True

        async def _refresh() -> None:
            try:
                await self._coordinator.async_request_refresh()
            finally:
                self._refresh_scheduled = False

        self.entry.async_create_task(self.hass, _refresh(), "hanwha_vision_refresh")

    def _notify(self) -> None:
        for update in list(self._listeners):
            update()

    async def _pause(self, seconds: float) -> None:
        if self._stop.is_set():
            return
        try:
            await asyncio.wait_for(self._stop.wait(), timeout=max(seconds, 0))
        except TimeoutError:
            return
