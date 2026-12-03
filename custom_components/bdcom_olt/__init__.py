from datetime import timedelta
import json
import logging
from pathlib import Path
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from .const import (
    CONF_HOST,
    CONF_OLT_MODEL,
    CONF_OLT_NAME,
    CONF_OLT_TYPE,
    CONF_ONUS,
    CONF_RO_COMMUNITY,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    OLT_TYPE_EPON,
)
from .snmp_helper import poll_onu_data

_LOGGER = logging.getLogger(__name__)
PLATFORMS = ["button", "switch", "binary_sensor", "sensor"]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    host = entry.data[CONF_HOST]
    olt_name = entry.data.get(CONF_OLT_NAME, f"OLT {host}")
    olt_type = entry.data.get(CONF_OLT_TYPE, OLT_TYPE_EPON)
    olt_model = entry.data.get(CONF_OLT_MODEL, f"{olt_type.upper()} OLT")
    ro = entry.options.get(CONF_RO_COMMUNITY, entry.data[CONF_RO_COMMUNITY])
    scan_interval = entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
    onus = entry.options.get(CONF_ONUS, [])

    manifest_path = Path(__file__).parent / "manifest.json"
    version = json.loads(manifest_path.read_text(encoding="utf-8")).get("version", "1.5.2")

    dev_reg = dr.async_get(hass)
    dev_reg.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, f"olt_{host}")},
        name=olt_name,
        manufacturer="BDCOM",
        model=f"BDCOM {olt_model} ({olt_type.upper()})",
        sw_version=f"v{version} (встановлено)",
    )

    async def async_update_data():
        results = {}
        for onu in onus:
            results[onu["mac"]] = await poll_onu_data(host, ro, onu, olt_type)
        return results

    coordinator = DataUpdateCoordinator(
        hass,
        _LOGGER,
        name=f"BDCOM {olt_name} ({host})",
        update_method=async_update_data,
        update_interval=timedelta(seconds=scan_interval),
    )

    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(update_listener))
    return True


async def update_listener(hass: HomeAssistant, entry: ConfigEntry):
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id)
    return unload_ok
