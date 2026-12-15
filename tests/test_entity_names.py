"""New entity ids drop the camera number and a Wave zone prefix.

Unique ids are not part of this. An entity already in the registry keeps
the id someone set.
"""

from __future__ import annotations

from custom_components.hanwha_vision.names import camera_object_slug, entity_object_id
from custom_components.hanwha_vision.wave_names import camera_name


def test_device_name_keeps_the_leading_number() -> None:
    """The device is still ``5. Garage Entry``. Only the entity id drops the 5."""
    assert camera_name("5. Garage Entry", "Camera") == "5. Garage Entry"
    assert camera_name("6. Alfresco", "IPCAM") == "6. Alfresco"


def test_object_ids_drop_the_number_and_zone_prefix() -> None:
    """Examples from the Darso registry, for entities created after this change."""
    assert camera_object_slug("5. Garage Entry") == "garage_entry"
    assert camera_object_slug("7. Pool Side") == "pool_side"
    assert camera_object_slug("6. Alfresco") == "alfresco"
    assert camera_object_slug("4. Garage") == "garage"
    assert camera_object_slug("Front Yard 2. Driveway") == "driveway"
    assert entity_object_id("5. Garage Entry", "secondary_resolution") == (
        "garage_entry_secondary_resolution"
    )
    assert entity_object_id("7. Pool Side", "sync_time") == "pool_side_sync_time"
    assert entity_object_id("4. Garage", "intrusion_zone") == "garage_intrusion_zone"
    assert entity_object_id("Front Yard 2. Driveway", "clock_drift") == (
        "driveway_clock_drift"
    )
    assert entity_object_id("6. Alfresco", "sub") == "alfresco_sub"
    assert entity_object_id("7. Pool Side", "main") == "pool_side_main"
    assert entity_object_id("5. Garage Entry", "motion") == "garage_entry_motion"
