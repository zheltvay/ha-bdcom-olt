from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, SIGNAL_STRENGTH_DECIBELS_MILLIWATT
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from .const import CONF_HOST, CONF_ONUS, DEREG_REASONS, DOMAIN


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = hass.data[DOMAIN][entry.entry_id]
    onus = entry.options.get(CONF_ONUS, [])
    entities = []
    for onu in onus:
        entities.append(BdcomOnuRxSensor(coordinator, entry, onu))
        entities.append(BdcomOnuDeregSensor(coordinator, entry, onu))
        entities.append(BdcomOnuDeregTimeSensor(coordinator, entry, onu))
    async_add_entities(entities)


class BdcomBaseSensor(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator, entry, onu):
        super().__init__(coordinator)
        host = entry.data[CONF_HOST]
        self._mac = onu["mac"]
        self._attr_device_info = {
            "identifiers": {(DOMAIN, self._mac)},
            "via_device": (DOMAIN, f"olt_{host}"),
            "name": onu["name"],
            "manufacturer": "BDCOM",
            "model": f"EPON ONU ({self._mac})",
        }


class BdcomOnuRxSensor(BdcomBaseSensor):
    _attr_name = "Рівень сигналу (Rx)"
    _attr_device_class = SensorDeviceClass.SIGNAL_STRENGTH
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = SIGNAL_STRENGTH_DECIBELS_MILLIWATT

    def __init__(self, coordinator, entry, onu):
        super().__init__(coordinator, entry, onu)
        self._attr_unique_id = f"{self._mac}_rx_power"

    @property
    def native_value(self):
        return self.coordinator.data.get(self._mac, {}).get("rx_power")


class BdcomOnuDeregSensor(BdcomBaseSensor):
    _attr_name = "Причина відключення"
    _attr_icon = "mdi:power-plug-off"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, entry, onu):
        super().__init__(coordinator, entry, onu)
        self._attr_unique_id = f"{self._mac}_dereg_reason"

    @property
    def native_value(self):
        code = self.coordinator.data.get(self._mac, {}).get("dereg_reason", 255)
        return DEREG_REASONS.get(code, f"Невідомо ({code})")


class BdcomOnuDeregTimeSensor(BdcomBaseSensor):
    _attr_name = "Час останнього відключення"
    _attr_icon = "mdi:clock-alert-outline"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, entry, onu):
        super().__init__(coordinator, entry, onu)
        self._attr_unique_id = f"{self._mac}_dereg_time"

    @property
    def native_value(self):
        return self.coordinator.data.get(self._mac, {}).get("dereg_time", "Немає даних")
