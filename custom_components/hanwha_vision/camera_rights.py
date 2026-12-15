"""Repair when a camera account can read but cannot change settings."""

from __future__ import annotations

from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN

_ISSUE = "camera_admin_rights"


def report_camera_admin_issue(hass, entry, camera_name: str, *, failed: bool) -> None:
    """Raise or clear the admin-rights repair. No credentials are included."""
    issue_id = f"{_ISSUE}_{entry.entry_id}"
    if not failed:
        ir.async_delete_issue(hass, DOMAIN, issue_id)
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=False,
        severity=ir.IssueSeverity.ERROR,
        translation_key=_ISSUE,
        translation_placeholders={"name": camera_name or "Camera"},
    )
