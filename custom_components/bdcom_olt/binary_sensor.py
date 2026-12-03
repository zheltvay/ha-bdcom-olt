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
        return bool(onu_data.get("online", False) and rx is not None and rx  blueprints/automation/bdcom_olt/low_signal_alert.yaml
blueprint:
  name: BDCOM OLT — Сповіщення про слабкий оптичний сигнал ONU
  description: >
    Автоматично надсилає сповіщення на телефон або в месенджер, коли сенсор
    «Слабкий оптичний сигнал» на обраних ONU переходить у стан «Проблема».
  domain: automation
  input:
    low_signal_sensors:
      name: Сенсори слабкого сигналу ONU
      description: Оберіть один або кілька сенсорів «Слабкий оптичний сигнал»
      selector:
        entity:
          multiple: true
          domain: binary_sensor
          device_class: problem
    notify_target:
      name: Отримувач сповіщення (Телефон / Telegram)
      description: Сервіс сповіщення (наприклад, notify.mobile_app_iphone або notify.telegram)
      selector:
        text:

trigger:
  - platform: state
    entity_id: !input low_signal_sensors
    from: "off"
    to: "on"

action:
  - service: !input notify_target
    data:
      title: "⚠️ Слабкий сигнал ONU: {{ device_attr(trigger.entity_id, 'name') }}"
      message: >
        На абонентському терміналі {{ device_attr(trigger.entity_id, 'name') }}
        зафіксовано слабкий оптичний сигнал:
        {{ state_attr(trigger.entity_id, 'rx_power') }} dBm
        (встановлений поріг: {{ state_attr(trigger.entity_id, 'threshold') }} dBm).
