import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector
from .const import (
    CONF_HOST,
    CONF_MAC,
    CONF_NAME,
    CONF_OLT_MODEL,
    CONF_OLT_NAME,
    CONF_OLT_TYPE,
    CONF_ONUS,
    CONF_PORT,
    CONF_PORT_COUNT,
    CONF_RO_COMMUNITY,
    CONF_RW_COMMUNITY,
    CONF_SCAN_INTERVAL,
    DEFAULT_PORT,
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
            port = int(user_input.get(CONF_PORT, DEFAULT_PORT))
            ro = user_input[CONF_RO_COMMUNITY].strip()
            rw = user_input[CONF_RW_COMMUNITY].strip()
            custom_name = user_input.get(CONF_OLT_NAME, "").strip()

            await self.async_set_unique_id(f"bdcom_olt_{host}_{port}")
            self._abort_if_unique_id_configured()

            olt_info = await detect_olt_info(host, ro, port=port)
            if not olt_info:
                errors["base"] = "cannot_connect"
            else:
                model = olt_info["model"]
                olt_type = olt_info["olt_type"]
                olt_name = custom_name if custom_name else f"BDCOM {model} ({host})"

                return self.async_create_entry(
                    title=olt_name,
                    data={
                        CONF_OLT_NAME: olt_name,
                        CONF_HOST: host,
                        CONF_PORT: port,
                        CONF_OLT_MODEL: model,
                        CONF_OLT_TYPE: olt_type,
                        CONF_RO_COMMUNITY: ro,
                        CONF_RW_COMMUNITY: rw,
                    },
                    options={
                        CONF_PORT: port,
                        CONF_SCAN_INTERVAL: user_input.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                        CONF_ONUS: [],
                    },
                )

        schema = vol.Schema(
            {
                vol.Optional(CONF_OLT_NAME, default=""): str,
                vol.Required(CONF_HOST): str,
                vol.Optional(CONF_PORT, default=DEFAULT_PORT): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=65535)
                ),
                vol.Required(CONF_RO_COMMUNITY, default="public"): str,
                vol.Required(CONF_RW_COMMUNITY, default="private"): str,
                vol.Optional(CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL): vol.All(
                    vol.Coerce(int), vol.Range(min=10, max=86400)
                ),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return BdcomOltOptionsFlow(config_entry)


class BdcomOltOptionsFlow(config_entries.OptionsFlow):
    def __init__(self, config_entry):
        self._entry = config_entry

    async def async_step_init(self, user_input=None):
        return self.async_show_menu(
            step_id="init",
            menu_options=["add_onu", "remove_onu", "olt_settings"],
        )

    async def async_step_add_onu(self, user_input=None):
        errors = {}
        host = self._entry.data[CONF_HOST]
        port = self._entry.options.get(CONF_PORT, self._entry.data.get(CONF_PORT, DEFAULT_PORT))
        olt_type = self._entry.data.get(CONF_OLT_TYPE, OLT_TYPE_EPON)
        olt_model = self._entry.data.get(CONF_OLT_MODEL, "")
        ro = self._entry.options.get(CONF_RO_COMMUNITY, self._entry.data[CONF_RO_COMMUNITY])
        current_onus = list(self._entry.options.get(CONF_ONUS, []))

        if user_input is not None:
            raw_id = user_input[CONF_MAC].strip()
            name = user_input[CONF_NAME].strip()
            forced_ports = int(user_input.get(CONF_PORT_COUNT, "0"))

            try:
                norm_id = normalize_onu_id(raw_id, olt_type)
            except ValueError:
                errors["base"] = "invalid_mac"
            else:
                if any(o["mac"] == norm_id for o in current_onus):
                    errors["base"] = "already_configured"
                else:
                    found = await find_onu_indices(
                        host, ro, norm_id, forced_ports, olt_type, olt_model, port=port
                    )
                    if not found:
                        errors["base"] = "onu_not_found"
                    else:
                        found["name"] = name
                        current_onus.append(found)
                        new_opts = dict(self._entry.options)
                        new_opts[CONF_ONUS] = current_onus
                        return self.async_create_entry(title="", data=new_opts)

        port_selector = selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=[
                    {"value": "0", "label": "Auto-detect (рекомендовано)"},
                    {"value": "1", "label": "1 порт (ONU 1GE)"},
                    {"value": "2", "label": "2 порти"},
                    {"value": "4", "label": "4 порти (ONU 4FE / 4GE)"},
                ],
                mode=selector.SelectSelectorMode.DROPDOWN,
            )
        )

        schema = vol.Schema(
            {
                vol.Required(CONF_MAC): str,
                vol.Required(CONF_NAME): str,
                vol.Optional(CONF_PORT_COUNT, default="0"): port_selector,
            }
        )
        return self.async_show_form(
            step_id="add_onu",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "olt": self._entry.data.get(CONF_OLT_NAME, host),
                "count": str(len(current_onus)),
            },
        )

    async def async_step_remove_onu(self, user_input=None):
        current_onus = list(self._entry.options.get(CONF_ONUS, []))
        if not current_onus:
            return self.async_abort(reason="no_onus")

        if user_input is not None:
            to_remove = set(user_input.get("onus_to_remove", []))
            updated_onus = [o for o in current_onus if o["mac"] not in to_remove]
            new_opts = dict(self._entry.options)
            new_opts[CONF_ONUS] = updated_onus
            return self.async_create_entry(title="", data=new_opts)

        options_list = [
            {"value": o["mac"], "label": f"{o['name']} ({o['mac']})"} for o in current_onus
        ]
        schema = vol.Schema(
            {
                vol.Required("onus_to_remove"): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=options_list,
                        multiple=True,
                        mode=selector.SelectSelectorMode.LIST,
                    )
                )
            }
        )
        return self.async_show_form(step_id="remove_onu", data_schema=schema)

    async def async_step_olt_settings(self, user_input=None):
        errors = {}
        host = self._entry.data[CONF_HOST]
        curr_port = self._entry.options.get(CONF_PORT, self._entry.data.get(CONF_PORT, DEFAULT_PORT))
        curr_ro = self._entry.options.get(CONF_RO_COMMUNITY, self._entry.data[CONF_RO_COMMUNITY])
        curr_rw = self._entry.options.get(CONF_RW_COMMUNITY, self._entry.data[CONF_RW_COMMUNITY])
        curr_interval = self._entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)

        if user_input is not None:
            new_port = int(user_input.get(CONF_PORT, curr_port))
            new_ro = user_input[CONF_RO_COMMUNITY].strip()
            new_rw = user_input[CONF_RW_COMMUNITY].strip()
            new_interval = int(user_input[CONF_SCAN_INTERVAL])

            if not await detect_olt_info(host, new_ro, port=new_port):
                errors["base"] = "cannot_connect"
            else:
                new_opts = dict(self._entry.options)
                new_opts[CONF_PORT] = new_port
                new_opts[CONF_RO_COMMUNITY] = new_ro
                new_opts[CONF_RW_COMMUNITY] = new_rw
                new_opts[CONF_SCAN_INTERVAL] = new_interval
                return self.async_create_entry(title="", data=new_opts)

        schema = vol.Schema(
            {
                vol.Required(CONF_PORT, default=curr_port): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=65535)
                ),
                vol.Required(CONF_RO_COMMUNITY, default=curr_ro): str,
                vol.Required(CONF_RW_COMMUNITY, default=curr_rw): str,
                vol.Required(CONF_SCAN_INTERVAL, default=curr_interval): vol.All(
                    vol.Coerce(int), vol.Range(min=10, max=86400)
                ),
            }
        )
        return self.async_show_form(step_id="olt_settings", data_schema=schema, errors=errors)
