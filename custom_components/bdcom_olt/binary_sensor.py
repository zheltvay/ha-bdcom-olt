from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from .const import CONF_HOST, CONF_ONUS, DOMAIN


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = hass.data[DOMAIN][entry.entry_id]
    onus = entry.options.get(CONF_ONUS, [])
    async_add_entities([BdcomOnuOnlineSensor(coordinator, entry, onu) for onu in onus])


class BdcomOnuOnlineSensor(CoordinatorEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_has_entity_name = True
    _attr_name = "Статус ONU"

    def __init__(self, coordinator, entry, onu):
        super().__init__(coordinator)
        host = entry.data[CONF_HOST]
        self._mac = onu["mac"]
        self._attr_unique_id = f"{self._mac}_online"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, self._mac)},
            "via_device": (DOMAIN, f"olt_{host}"),
            "name": onu["name"],
            "manufacturer": "BDCOM",
            "model": f"EPON ONU ({self._mac})",
        }

    @property
    def is_on(self):
        return self.coordinator.data.get(self._mac, {}).get("online", False)
