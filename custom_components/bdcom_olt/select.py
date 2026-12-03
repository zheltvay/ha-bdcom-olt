from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.helpers.restore_state import RestoreEntity
from .const import CONF_HOST, CONF_ONUS, DOMAIN, POLL_MODE_AUTO, POLL_MODE_MANUAL


async def async_setup_entry(hass, entry, async_add_entities):
    manager = hass.data[DOMAIN][entry.entry_id]
    entities = [
        BdcomOnuPollModeSelect(manager, entry, onu)
        for onu in entry.options.get(CONF_ONUS, [])
    ]
    async_add_entities(entities)


class BdcomOnuPollModeSelect(RestoreEntity, SelectEntity):
    _attr_has_entity_name = True
    _attr_name = "Опитування ONU"
    _attr_icon = "mdi:sync-circle"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_options = [POLL_MODE_AUTO, POLL_MODE_MANUAL]

    def __init__(self, manager, entry, onu):
        self._manager = manager
        host = entry.data[CONF_HOST]
        self._mac = onu["mac"]
        self._attr_unique_id = f"{self._mac}_poll_mode"
        self._attr_current_option = POLL_MODE_AUTO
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
        if last_state and last_state.state in (POLL_MODE_AUTO, POLL_MODE_MANUAL):
            self._attr_current_option = last_state.state
            self._manager.set_onu_poll_mode(self._mac, last_state.state)

    async def async_select_option(self, option: str) -> None:
        self._attr_current_option = option
        self._manager.set_onu_poll_mode(self._mac, option)
        self.async_write_ha_state()
