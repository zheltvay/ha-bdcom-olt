from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from .const import (
    CONF_HOST,
    CONF_OLT_NAME,
    CONF_OLT_TYPE,
    CONF_ONUS,
    CONF_PORT,
    CONF_RW_COMMUNITY,
    DEFAULT_PORT,
    DOMAIN,
    OLT_TYPE_EPON,
)
from .snmp_helper import set_onu_lan_state


async def async_setup_entry(hass, entry, async_add_entities):
    manager = hass.data[DOMAIN][entry.entry_id]
    entities = [BdcomOltSignalAlertSwitch(manager, entry), BdcomOltUiNotifySwitch(manager, entry)]
    for onu in entry.options.get(CONF_ONUS, []):
        for port_num in onu.get("uni_ports", [1]):
            entities.append(BdcomOnuLanSwitch(manager, entry, onu, port_num))
    async_add_entities(entities)


class BdcomOltSignalAlertSwitch(RestoreEntity, SwitchEntity):
    _attr_has_entity_name = True
    _attr_name = "Контроль порогу оптичного сигналу"
    _attr_icon = "mdi:bell-alert-outline"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, manager, entry):
        self._manager = manager
        host = entry.data[CONF_HOST]
        olt_name = entry.data.get(CONF_OLT_NAME, f"OLT {host}")
        self._attr_unique_id = f"olt_{host}_rx_alert_enabled"
        self._attr_is_on = False
        self._attr_device_info = {
            "identifiers": {(DOMAIN, f"olt_{host}")},
            "name": olt_name,
            "manufacturer": "BDCOM",
        }

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state and last_state.state in ("on", "off"):
            enabled = last_state.state == "on"
            self._attr_is_on = enabled
            self._manager.set_signal_alert_enabled(enabled)

    async def async_turn_on(self, **kwargs):
        self._attr_is_on = True
        self._manager.set_signal_alert_enabled(True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs):
        self._attr_is_on = False
        self._manager.set_signal_alert_enabled(False)
        self.async_write_ha_state()


class BdcomOnuLanSwitch(CoordinatorEntity, SwitchEntity):
    _attr_has_entity_name = True
    _attr_icon = "mdi:ethernet"

    def __init__(self, manager, entry, onu, port_num: int):
        super().__init__(manager.coordinator)
        self._manager = manager
        self._entry = entry
        self._mac = onu["mac"]
        self._if_index = onu["if_index"]
        self._olt_type = onu.get("olt_type", entry.data.get(CONF_OLT_TYPE, OLT_TYPE_EPON))
        self._port_num = port_num
        host = entry.data[CONF_HOST]

        self._attr_name = f"Порт LAN {port_num}"
        self._attr_unique_id = f"{self._mac}_lan{port_num}"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, self._mac)},
            "via_device": (DOMAIN, f"olt_{host}"),
            "name": onu["name"],
            "manufacturer": "BDCOM",
            "model": f"ONU ({self._mac})",
        }

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data.get(self._mac, {}).get("online", False)

    @property
    def is_on(self):
        ports = self.coordinator.data.get(self._mac, {}).get("lan_ports", {})
        return ports.get(self._port_num)

    async def _set_port(self, enable: bool):
        host = self._entry.data[CONF_HOST]
        port = self._entry.options.get(CONF_PORT, self._entry.data.get(CONF_PORT, DEFAULT_PORT))
        rw = self._entry.options.get(CONF_RW_COMMUNITY, self._entry.data[CONF_RW_COMMUNITY])
        ok = await set_onu_lan_state(host, rw, self._if_index, self._port_num, enable, self._olt_type, port=port)
        if ok:
            data = dict(self.coordinator.data)
            if self._mac in data:
                data[self._mac]["lan_ports"][self._port_num] = enable
                if not enable:
                    data[self._mac]["lan_links"][self._port_num] = False
                self.coordinator.async_set_updated_data(data)
            await self._manager.async_poll_single_onu(self._mac)

    async def async_turn_on(self, **kwargs):
        await self._set_port(True)

    async def async_turn_off(self, **kwargs):
        await self._set_port(False)


class BdcomOltUiNotifySwitch(RestoreEntity, SwitchEntity):
    _attr_has_entity_name = True
    _attr_name = "Сповіщення у панелі HA"
    _attr_icon = "mdi:bell-ring-outline"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, manager, entry):
        self._manager = manager
        host = entry.data[CONF_HOST]
        self._attr_unique_id = f"olt_{host}_ui_notifications"
        self._attr_is_on = False
        self._attr_device_info = {
            "identifiers": {(DOMAIN, f"olt_{host}")},
            "name": entry.data.get(CONF_OLT_NAME, f"OLT {host}"),
            "manufacturer": "BDCOM",
        }

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state and last_state.state == "on":
            self._attr_is_on = True
            self._manager.set_ui_notifications_enabled(True)

    async def async_turn_on(self, **kwargs):
        self._attr_is_on = True
        self._manager.set_ui_notifications_enabled(True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs):
        self._attr_is_on = False
        self._manager.set_ui_notifications_enabled(False)
        self.async_write_ha_state()
