from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from .const import CONF_HOST, CONF_PORT, CONF_OLT_TYPE, CONF_ONUS, CONF_RW_COMMUNITY, DOMAIN, OLT_TYPE_EPON
from .snmp_helper import reboot_onu


async def async_setup_entry(hass, entry, async_add_entities):
    manager = hass.data[DOMAIN][entry.entry_id]
    coordinator = manager.coordinator
    onus = entry.options.get(CONF_ONUS, [])
    entities = []
    for onu in onus:
        entities.append(BdcomOnuRefreshButton(manager, entry, onu))
        entities.append(BdcomOnuRebootButton(manager, entry, onu))
    async_add_entities(entities)


class BdcomBaseButton(CoordinatorEntity, ButtonEntity):
    _attr_has_entity_name = True

    def __init__(self, manager, entry, onu):
        coordinator = manager.coordinator
        super().__init__(coordinator)
        self._entry = entry
        self._onu = onu
        self._mac = onu["mac"]
        host = entry.data[CONF_HOST]
        self._attr_device_info = {
            "identifiers": {(DOMAIN, self._mac)},
            "via_device": (DOMAIN, f"olt_{host}"),
            "name": onu["name"],
            "manufacturer": "BDCOM",
            "model": f"ONU ({self._mac})",
        }


class BdcomOnuRefreshButton(BdcomBaseButton):
    _attr_name = "Оновити дані з ONU"
    _attr_icon = "mdi:refresh"

    def __init__(self, manager, entry, onu):
        coordinator = manager.coordinator
        super().__init__(manager, entry, onu)
        self._attr_unique_id = f"{self._mac}_refresh"

    async def async_press(self) -> None:
        await self.coordinator.async_request_refresh()


class BdcomOnuRebootButton(BdcomBaseButton):
    _attr_name = "Перезавантажити ONU"
    _attr_device_class = ButtonDeviceClass.RESTART
    _attr_icon = "mdi:restart"

    def __init__(self, manager, entry, onu):
        coordinator = manager.coordinator
        super().__init__(manager, entry, onu)
        self._attr_unique_id = f"{self._mac}_reboot"

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data.get(self._mac, {}).get("online", False)

    async def async_press(self) -> None:
        rw = self._entry.options.get(CONF_RW_COMMUNITY, self._entry.data[CONF_RW_COMMUNITY])
        olt_type = self._entry.data.get(CONF_OLT_TYPE, OLT_TYPE_EPON)
        ok = await reboot_onu(
            self._entry.data[CONF_HOST],
            rw,
            self._onu["if_index"],
            olt_type,
        )
        if ok:
            await self.coordinator.async_request_refresh()
