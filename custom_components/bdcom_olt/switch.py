from homeassistant.components.switch import SwitchEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from .const import CONF_HOST, CONF_OLT_TYPE, CONF_ONUS, CONF_RW_COMMUNITY, DOMAIN, OLT_TYPE_EPON
from .snmp_helper import set_onu_lan_state


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = hass.data[DOMAIN][entry.entry_id]
    onus = entry.options.get(CONF_ONUS, [])
    entities = []
    for onu in onus:
        for port_num in onu.get("uni_ports", [1]):
            entities.append(BdcomOnuLanSwitch(coordinator, entry, onu, port_num))
    async_add_entities(entities)


class BdcomOnuLanSwitch(CoordinatorEntity, SwitchEntity):
    _attr_has_entity_name = True
    _attr_icon = "mdi:ethernet"

    def __init__(self, coordinator, entry, onu, port_num: int):
        super().__init__(coordinator)
        self._entry = entry
        self._onu = onu
        self._mac = onu["mac"]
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
    def is_on(self):
        ports = self.coordinator.data.get(self._mac, {}).get("lan_ports", {})
        return ports.get(self._port_num)

    @property
    def available(self) -> bool:
        return super().available and self.is_on is not None

    async def async_turn_on(self, **kwargs):
        rw = self._entry.options.get(CONF_RW_COMMUNITY, self._entry.data[CONF_RW_COMMUNITY])
        olt_type = self._entry.data.get(CONF_OLT_TYPE, OLT_TYPE_EPON)
        ok = await set_onu_lan_state(
            self._entry.data[CONF_HOST],
            rw,
            self._onu["if_index"],
            self._port_num,
            True,
            olt_type,
        )
        if ok:
            await self.coordinator.async_request_refresh()

    async def async_turn_off(self, **kwargs):
        rw = self._entry.options.get(CONF_RW_COMMUNITY, self._entry.data[CONF_RW_COMMUNITY])
        olt_type = self._entry.data.get(CONF_OLT_TYPE, OLT_TYPE_EPON)
        ok = await set_onu_lan_state(
            self._entry.data[CONF_HOST],
            rw,
            self._onu["if_index"],
            self._port_num,
            False,
            olt_type,
        )
        if ok:
            await self.coordinator.async_request_refresh()
