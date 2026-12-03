from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from .const import CONF_HOST, CONF_ONUS, DOMAIN


async def async_setup_entry(hass, entry, async_add_entities):
    manager = hass.data[DOMAIN][entry.entry_id]
    onus = entry.options.get(CONF_ONUS, [])
    entities = []
    for onu in onus:
        entities.append(BdcomOnuOnlineSensor(manager, entry, onu))
        entities.append(BdcomOnuLowSignalSensor(manager, entry, onu))
        for port_num in onu.get("uni_ports", [1]):
            entities.append(BdcomOnuLanLinkSensor(manager, entry, onu, port_num))
    async_add_entities(entities)


class BdcomOnuOnlineSensor(CoordinatorEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_has_entity_name = True
    _attr_name = "Статус ONU"

    def __init__(self, manager, entry, onu):
        super().__init__(manager.coordinator)
        host = entry.data[CONF_HOST]
        self._mac = onu["mac"]
        self._attr_unique_id = f"{self._mac}_online"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, self._mac)},
            "via_device": (DOMAIN, f"olt_{host}"),
            "name": onu["name"],
            "manufacturer": "BDCOM",
            "model": f"ONU ({self._mac})",
        }

    @property
    def is_on(self):
        return self.coordinator.data.get(self._mac, {}).get("online", False)


class BdcomOnuLowSignalSensor(CoordinatorEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_has_entity_name = True
    _attr_name = "Слабкий оптичний сигнал"
    _attr_icon = "mdi:signal-cellular-1"

    def __init__(self, manager, entry, onu):
        super().__init__(manager.coordinator)
        self._manager = manager
        host = entry.data[CONF_HOST]
        self._mac = onu["mac"]
        self._attr_unique_id = f"{self._mac}_low_signal"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, self._mac)},
            "via_device": (DOMAIN, f"olt_{host}"),
            "name": onu["name"],
            "manufacturer": "BDCOM",
            "model": f"ONU ({self._mac})",
        }

    @property
    def is_on(self):
        if not self._manager.signal_alert_enabled:
            return False
        onu_data = self.coordinator.data.get(self._mac, {})
        rx = onu_data.get("rx_power")
        return bool(onu_data.get("online", False) and rx is not None and rx < self._manager.signal_threshold)

    @property
    def extra_state_attributes(self):
        return {
            "rx_power": self.coordinator.data.get(self._mac, {}).get("rx_power"),
            "threshold": self._manager.signal_threshold,
            "alert_enabled": self._manager.signal_alert_enabled,
        }


class BdcomOnuLanLinkSensor(CoordinatorEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.PLUG
    _attr_has_entity_name = True
    _attr_icon = "mdi:lan-connect"

    def __init__(self, manager, entry, onu, port_num: int):
        super().__init__(manager.coordinator)
        host = entry.data[CONF_HOST]
        self._mac = onu["mac"]
        self._port_num = port_num
        self._attr_name = f"Лінк LAN {port_num}"
        self._attr_unique_id = f"{self._mac}_lan{port_num}_link"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, self._mac)},
            "via_device": (DOMAIN, f"olt_{host}"),
            "name": onu["name"],
            "manufacturer": "BDCOM",
            "model": f"ONU ({self._mac})",
        }

    @property
    def is_on(self):
        links = self.coordinator.data.get(self._mac, {}).get("lan_links", {})
        return links.get(self._port_num, False)
