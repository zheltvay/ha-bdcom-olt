import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import config_validation as cv, device_registry as dr
from .const import (
    CONF_HOST,
    CONF_MAC,
    CONF_NAME,
    CONF_OLT_MODEL,
    CONF_OLT_NAME,
    CONF_OLT_TYPE,
    CONF_ONUS,
    CONF_PORT_COUNT,
    CONF_RO_COMMUNITY,
    CONF_RW_COMMUNITY,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    OLT_TYPE_EPON,
)
from .snmp_helper import detect_olt_info, find_onu_indices, normalize_onu_id


class BdcomOltConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            ro = user_input[CONF_RO_COMMUNITY].strip()

            await self.async_set_unique_id(host)
            self._abort_if_unique_id_configured()

            info = await detect_olt_info(host, ro)
            if not info:
                errors["base"] = "cannot_connect"
            else:
                model = info["model"]
                olt_type = info["olt_type"]
                olt_name = user_input.get(CONF_OLT_NAME, "").strip() or f"BDCOM {model} ({host})"

                data = {
                    CONF_OLT_NAME: olt_name,
                    CONF_OLT_MODEL: model,
                    CONF_OLT_TYPE: olt_type,
                    CONF_HOST: host,
                    CONF_RO_COMMUNITY: ro,
                    CONF_RW_COMMUNITY: user_input[CONF_RW_COMMUNITY].strip(),
                }
                options = {
                    CONF_SCAN_INTERVAL: user_input[CONF_SCAN_INTERVAL],
                    CONF_ONUS: [],
                }
                return self.async_create_entry(title=olt_name, data=data, options=options)

        schema = vol.Schema(
            {
                vol.Optional(CONF_OLT_NAME): str,
                vol.Required(CONF_HOST): str,
                vol.Required(CONF_RO_COMMUNITY, default="public"): str,
                vol.Required(CONF_RW_COMMUNITY, default="private"): str,
                vol.Required(CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL): vol.All(
                    vol.Coerce(int), vol.Range(min=10, max=3600)
                ),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return BdcomOltOptionsFlow()


class BdcomOltOptionsFlow(config_entries.OptionsFlow):
    def _get_effective_settings(self) -> dict:
        return {
            CONF_OLT_NAME: self.config_entry.options.get(
                CONF_OLT_NAME, self.config_entry.data.get(CONF_OLT_NAME, self.config_entry.title)
            ),
            CONF_OLT_MODEL: self.config_entry.data.get(CONF_OLT_MODEL, "OLT"),
            CONF_OLT_TYPE: self.config_entry.data.get(CONF_OLT_TYPE, OLT_TYPE_EPON),
            CONF_HOST: self.config_entry.data[CONF_HOST],
            CONF_RO_COMMUNITY: self.config_entry.options.get(
                CONF_RO_COMMUNITY, self.config_entry.data[CONF_RO_COMMUNITY]
            ),
            CONF_RW_COMMUNITY: self.config_entry.options.get(
                CONF_RW_COMMUNITY, self.config_entry.data[CONF_RW_COMMUNITY]
            ),
            CONF_SCAN_INTERVAL: self.config_entry.options.get(
                CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL
            ),
            CONF_ONUS: list(self.config_entry.options.get(CONF_ONUS, [])),
        }

    async def async_step_init(self, user_input=None):
        return self.async_show_menu(
            step_id="init",
            menu_options=["add_onu", "remove_onu", "olt_settings"],
        )

    async def async_step_add_onu(self, user_input=None):
        errors = {}
        cfg = self._get_effective_settings()
        current_onus = cfg[CONF_ONUS]
        olt_type = cfg[CONF_OLT_TYPE]

        if user_input is not None:
            raw_id = user_input[CONF_MAC]
            custom_name = user_input.get(CONF_NAME, "").strip()
            forced_ports = int(user_input.get(CONF_PORT_COUNT, 0))

            try:
                norm_id = normalize_onu_id(raw_id, olt_type)
                if any(o["mac"] == norm_id for o in current_onus):
                    errors["base"] = "already_configured"
                else:
                    found = await find_onu_indices(
                        cfg[CONF_HOST],
                        cfg[CONF_RO_COMMUNITY],
                        norm_id,
                        forced_ports,
                        olt_type,
                        cfg[CONF_OLT_MODEL],
                    )
                    if not found:
                        errors["base"] = "onu_not_found"
                    else:
                        found[CONF_NAME] = custom_name or f"ONU {norm_id[-8:]}"
                        current_onus.append(found)
                        new_options = dict(self.config_entry.options)
                        new_options[CONF_ONUS] = current_onus
                        return self.async_create_entry(title="", data=new_options)
            except ValueError:
                errors["base"] = "invalid_mac"

        port_choices = {
            "0": "Auto-detect (if ONU is online)",
            "1": "1 port (1x LAN)",
            "2": "2 ports (2x LAN)",
            "4": "4 ports (4x LAN)",
        }
        schema = vol.Schema(
            {
                vol.Required(CONF_MAC): str,
                vol.Optional(CONF_NAME): str,
                vol.Required(CONF_PORT_COUNT, default="0"): vol.In(port_choices),
            }
        )
        return self.async_show_form(
            step_id="add_onu",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "olt": f"{cfg[CONF_OLT_NAME]} [{cfg[CONF_OLT_MODEL]}]",
                "count": str(len(current_onus)),
            },
        )

    async def async_step_remove_onu(self, user_input=None):
        cfg = self._get_effective_settings()
        current_onus = cfg[CONF_ONUS]

        if not current_onus:
            return self.async_abort(reason="no_onus")

        if user_input is not None:
            macs_to_remove = set(user_input["onus_to_remove"])
            dev_reg = dr.async_get(self.hass)
            for mac in macs_to_remove:
                device = dev_reg.async_get_device(identifiers={(DOMAIN, mac)})
                if device:
                    dev_reg.async_remove_device(device.id)

            new_options = dict(self.config_entry.options)
            new_options[CONF_ONUS] = [o for o in current_onus if o["mac"] not in macs_to_remove]
            return self.async_create_entry(title="", data=new_options)

        onu_map = {o["mac"]: f"{o['name']} ({o['mac']})" for o in current_onus}
        schema = vol.Schema(
            {
                vol.Required("onus_to_remove"): cv.multi_select(onu_map),
            }
        )
        return self.async_show_form(step_id="remove_onu", data_schema=schema)

    async def async_step_olt_settings(self, user_input=None):
        errors = {}
        cfg = self._get_effective_settings()

        if user_input is not None:
            ro = user_input[CONF_RO_COMMUNITY].strip()
            if not await detect_olt_info(cfg[CONF_HOST], ro):
                errors["base"] = "cannot_connect"
            else:
                new_options = dict(self.config_entry.options)
                new_options[CONF_RO_COMMUNITY] = ro
                new_options[CONF_RW_COMMUNITY] = user_input[CONF_RW_COMMUNITY].strip()
                new_options[CONF_SCAN_INTERVAL] = user_input[CONF_SCAN_INTERVAL]
                return self.async_create_entry(title="", data=new_options)

        schema = vol.Schema(
            {
                vol.Required(CONF_RO_COMMUNITY, default=cfg[CONF_RO_COMMUNITY]): str,
                vol.Required(CONF_RW_COMMUNITY, default=cfg[CONF_RW_COMMUNITY]): str,
                vol.Required(CONF_SCAN_INTERVAL, default=cfg[CONF_SCAN_INTERVAL]): vol.All(
                    vol.Coerce(int), vol.Range(min=10, max=3600)
                ),
            }
        )
        return self.async_show_form(step_id="olt_settings", data_schema=schema, errors=errors)
