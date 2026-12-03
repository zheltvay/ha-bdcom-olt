from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory, SIGNAL_STRENGTH_DECIBELS_MILLIWATT, UnitOfTime
from homeassistant.helpers.restore_state import RestoreEntity
from .const import (
    CONF_HOST,
    CONF_OLT_NAME,
    CONF_ONUS,
    DEFAULT_ONU_MANUAL_INTERVAL,
    DEFAULT_RX_THRESHOLD,
    DOMAIN,
)


async def async_setup_entry(hass, entry, async_add_entities):
    manager = hass.data[DOMAIN][entry.entry_id]
    entities = [BdcomOltSignalThresholdNumber(manager, entry)]
    for onu in entry.options.get(CONF_ONUS, []):
        entities.append(BdcomOnuPollIntervalNumber(manager, entry, onu))
    async_add_entities(entities)


class BdcomOltSignalThresholdNumber(RestoreEntity, NumberEntity):
    _attr_has_entity_name = True
    _attr_name = "Поріг слабкого сигналу"
    _attr_icon = "mdi:signal-cellular-outline"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = -40.0
    _attr_native_max_value = -10.0
    _attr_native_step = 0.5
    _attr_native_unit_of_measurement = SIGNAL_STRENGTH_DECIBELS_MILLIWATT

    def __init__(self, manager, entry):
        self._manager = manager
        host = entry.data[CONF_HOST]
        olt_name = entry.data.get(CONF_OLT_NAME, f"OLT {host}")
        self._attr_unique_id = f"olt_{host}_rx_threshold"
        self._attr_native_value = DEFAULT_RX_THRESHOLD
        self._attr_device_info = {
            "identifiers": {(DOMAIN, f"olt_{host}")},
            "name": olt_name,
            "manufacturer": "BDCOM",
        }

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state and last_state.state not in ("unknown", "unavailable"):
            try:
                val = float(last_state.state)
                self._attr_native_value = val
                self._manager.set_signal_threshold(val)
            except ValueError:
                pass

    async def async_set_native_value(self, value: float) -> None:
        self._attr_native_value = value
        self._manager.set_signal_threshold(value)
        self.async_write_ha_state()


class BdcomOnuPollIntervalNumber(RestoreEntity, NumberEntity):
    _attr_has_entity_name = True
    _attr_name = "Інтервал опитування ONU (Manual)"
    _attr_icon = "mdi:timer-cog-outline"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 10
    _attr_native_max_value = 86400
    _attr_native_step = 5
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS

    def __init__(self, manager, entry, onu):
        self._manager = manager
        host = entry.data[CONF_HOST]
        self._mac = onu["mac"]
        self._attr_unique_id = f"{self._mac}_manual_interval"
        self._attr_native_value = DEFAULT_ONU_MANUAL_INTERVAL
        self._attr_device_info = {
            "identifiers": {(DOMAIN, self._mac)},
            "via_device": (DOMAIN, f"olt_{host}"),
            "name": onu["name"],
            "manufacturer": "BDCOM",
            "model": f"ONU ({self._mac})",
        }

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state and last_state.state not in ("unknown", "unavailable"):
            try:
                val = int(float(last_state.state))
                self._attr_native_value = val
                self._manager.set_onu_manual_interval(self._mac, val)
            except ValueError:
                pass

    async def async_set_native_value(self, value: float) -> None:
        val = int(value)
        self._attr_native_value = val
        self._manager.set_onu_manual_interval(self._mac, val)
        self.async_write_ha_state()
