"""Compatibility across Home Assistant versions."""
from __future__ import annotations

from homeassistant.const import MAJOR_VERSION, MINOR_VERSION
from homeassistant.helpers import device_registry as dr

# HA 2026.8 deprecates `via_device` (identifier tuple) in favour of `via_device_id`
# (device id in the registry); earlier versions do not accept the new field.
USE_VIA_DEVICE_ID = (MAJOR_VERSION, MINOR_VERSION) >= (2026, 8)


def via_device_kwargs(parent: dr.DeviceEntry, identifier: tuple[str, str]) -> dict:
    """`via_device_id` field (HA >= 2026.8) or `via_device`, pointing to the parent device."""
    if USE_VIA_DEVICE_ID:
        return {"via_device_id": parent.id}
    return {"via_device": identifier}


def get_device(
    dev_reg: dr.DeviceRegistry, identifier: tuple[str, str], config_entry_id: str
) -> dr.DeviceEntry | None:
    """Get a device by identifier: HA 2026.10 deprecates `async_get_device`."""
    if hasattr(dev_reg, "async_get_device_by_identifier"):
        return dev_reg.async_get_device_by_identifier(identifier, config_entry_id)
    return dev_reg.async_get_device(identifiers={identifier})


def link_via_device(entities: list, via_device_id: str) -> None:
    """Replace `via_device` with `via_device_id` in the device_info of the entities."""
    if not USE_VIA_DEVICE_ID:
        return
    for ent in entities:
        info = getattr(ent, "_attr_device_info", None)
        if info and info.pop("via_device", None) is not None:
            info["via_device_id"] = via_device_id
