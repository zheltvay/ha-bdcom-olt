import asyncio
from datetime import timedelta
import json
import logging
from pathlib import Path
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from .const import (
    CONF_HOST,
    CONF_OLT_MODEL,
    CONF_OLT_NAME,
    CONF_OLT_TYPE,
    CONF_ONUS,
    CONF_PORT,
    CONF_RO_COMMUNITY,
    CONF_SCAN_INTERVAL,
    DEFAULT_ONU_MANUAL_INTERVAL,
    DEFAULT_PORT,
    DEFAULT_RX_THRESHOLD,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    OLT_TYPE_EPON,
    POLL_MODE_AUTO,
    POLL_MODE_MANUAL,
)
from .snmp_helper import poll_onu_data

_LOGGER = logging.getLogger(__name__)
PLATFORMS = ["button", "switch", "binary_sensor", "sensor", "number", "select"]


class BdcomOltManager:
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry):
        self.hass = hass
        self.entry = entry
        self.host = entry.data[CONF_HOST]
        self.port = entry.options.get(CONF_PORT, entry.data.get(CONF_PORT, DEFAULT_PORT))
        self.olt_name = entry.data.get(CONF_OLT_NAME, f"OLT {self.host}")
        self.olt_type = entry.data.get(CONF_OLT_TYPE, OLT_TYPE_EPON)
        self.olt_model = entry.data.get(CONF_OLT_MODEL, f"{self.olt_type.upper()} OLT")
        self.ro = entry.options.get(CONF_RO_COMMUNITY, entry.data[CONF_RO_COMMUNITY])
        self.scan_interval = entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        self.onus = entry.options.get(CONF_ONUS, [])

        # Налаштування контролю оптичного сигналу на рівні OLT
        self.signal_alert_enabled: bool = False
        self.ui_notifications_enabled: bool = False
        self.signal_threshold: float = DEFAULT_RX_THRESHOLD
        self._alerted_onus: set[str] = set()

        # Індивідуальні режими опитування ONU: {mac: {"mode": "Auto"|"Manual", "interval": int, "unsub": callable}}
        self.onu_poll_cfg: dict[str, dict] = {}
        for onu in self.onus:
            self.onu_poll_cfg[onu["mac"]] = {
                "mode": POLL_MODE_AUTO,
                "interval": DEFAULT_ONU_MANUAL_INTERVAL,
                "unsub": None,
            }

        self.coordinator = DataUpdateCoordinator(
            hass,
            _LOGGER,
            name=f"BDCOM {self.olt_name} ({self.host})",
            update_method=self.async_update_all_auto,
            update_interval=timedelta(seconds=self.scan_interval),
        )

    async def async_update_all_auto(self) -> dict:
        data = dict(self.coordinator.data) if self.coordinator.data else {}
        for onu in self.onus:
            mac = onu["mac"]
            # При першому старті опитуємо всі ONU, далі в циклі OLT — тільки ті, що в режимі Auto
            if mac not in data or self.onu_poll_cfg.get(mac, {}).get("mode", POLL_MODE_AUTO) == POLL_MODE_AUTO:
                data[mac] = await poll_onu_data(self.host, self.ro, onu, self.olt_type, port=self.port)
                self._evaluate_signal_alert(onu, data[mac])
        return data

    async def async_poll_single_onu(self, mac: str) -> None:
        onu = next((o for o in self.onus if o["mac"] == mac), None)
        if not onu:
            return
        res = await poll_onu_data(self.host, self.ro, onu, self.olt_type, port=self.port)
        data = dict(self.coordinator.data) if self.coordinator.data else {}
        data[mac] = res
        self._evaluate_signal_alert(onu, res)
        self.coordinator.async_set_updated_data(data)

    def _evaluate_signal_alert(self, onu: dict, onu_data: dict) -> None:
        mac = onu["mac"]
        rx = onu_data.get("rx_power")
        is_low = (
            self.signal_alert_enabled
            and onu_data.get("online", False)
            and rx is not None
            and rx < self.signal_threshold
        )
        notif_id = f"bdcom_low_rx_{mac.replace(':', '').lower()}"
        if is_low and self.ui_notifications_enabled and mac not in self._alerted_onus:
            self._alerted_onus.add(mac)
            self.hass.async_create_task(
                self.hass.services.async_call(
                    "persistent_notification",
                    "create",
                    {
                        "notification_id": notif_id,
                        "title": f"⚠️ Слабкий сигнал ONU: {onu['name']}",
                        "message": (
                            f"OLT: **{self.olt_name}** ({self.host})\n"
                            f"ONU: **{onu['name']}** (`{mac}`)\n"
                            f"Поточний рівень Rx: **{rx} dBm** (поріг: **{self.signal_threshold} dBm**)"
                        ),
                    },
                )
            )
        elif (not is_low or not self.ui_notifications_enabled) and mac in self._alerted_onus:
            self._alerted_onus.discard(mac)
            self.hass.async_create_task(
                self.hass.services.async_call(
                    "persistent_notification",
                    "dismiss",
                    {"notification_id": notif_id},
                )
            )

    def set_ui_notifications_enabled(self, enabled: bool) -> None:
        self.ui_notifications_enabled = enabled
        if self.coordinator.data:
            for onu in self.onus:
                if onu["mac"] in self.coordinator.data:
                    self._evaluate_signal_alert(onu, self.coordinator.data[onu["mac"]])
            self.coordinator.async_set_updated_data(dict(self.coordinator.data))

    def set_signal_alert_enabled(self, enabled: bool) -> None:
        self.signal_alert_enabled = enabled
        if self.coordinator.data:
            for onu in self.onus:
                if onu["mac"] in self.coordinator.data:
                    self._evaluate_signal_alert(onu, self.coordinator.data[onu["mac"]])
            self.coordinator.async_set_updated_data(dict(self.coordinator.data))

    def set_signal_threshold(self, threshold: float) -> None:
        self.signal_threshold = threshold
        if self.coordinator.data:
            for onu in self.onus:
                if onu["mac"] in self.coordinator.data:
                    self._evaluate_signal_alert(onu, self.coordinator.data[onu["mac"]])
            self.coordinator.async_set_updated_data(dict(self.coordinator.data))

    def set_onu_poll_mode(self, mac: str, mode: str) -> None:
        cfg = self.onu_poll_cfg.setdefault(
            mac, {"mode": POLL_MODE_AUTO, "interval": DEFAULT_ONU_MANUAL_INTERVAL, "unsub": None}
        )
        cfg["mode"] = mode
        self._reschedule_onu_timer(mac)

    def set_onu_manual_interval(self, mac: str, interval: int) -> None:
        cfg = self.onu_poll_cfg.setdefault(
            mac, {"mode": POLL_MODE_AUTO, "interval": DEFAULT_ONU_MANUAL_INTERVAL, "unsub": None}
        )
        cfg["interval"] = max(10, int(interval))
        self._reschedule_onu_timer(mac)

    def _reschedule_onu_timer(self, mac: str) -> None:
        cfg = self.onu_poll_cfg.get(mac)
        if not cfg:
            return
        if cfg["unsub"]:
            cfg["unsub"]()
            cfg["unsub"] = None
        if cfg["mode"] == POLL_MODE_MANUAL:
            @callback
            def _on_tick(_now):
                self.hass.async_create_task(self.async_poll_single_onu(mac))

            cfg["unsub"] = async_track_time_interval(
                self.hass, _on_tick, timedelta(seconds=cfg["interval"])
            )

    def unload_timers(self) -> None:
        for cfg in self.onu_poll_cfg.values():
            if cfg.get("unsub"):
                cfg["unsub"]()
                cfg["unsub"] = None


import shutil

def _install_blueprint(config_dir: str) -> None:
    src = Path(__file__).parent / "blueprints" / "low_signal_alert.yaml"
    dst_dir = Path(config_dir) / "blueprints" / "automation" / "bdcom_olt"
    dst = dst_dir / "low_signal_alert.yaml"
    if src.exists():
        dst_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    await hass.async_add_executor_job(_install_blueprint, hass.config.config_dir)
    manager = BdcomOltManager(hass, entry)

    manifest_path = Path(__file__).parent / "manifest.json"
    version = json.loads(manifest_path.read_text(encoding="utf-8")).get("version", "1.7.0")

    dev_reg = dr.async_get(hass)
    dev_reg.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, f"olt_{manager.host}")},
        name=manager.olt_name,
        manufacturer="BDCOM",
        model=f"BDCOM {manager.olt_model} ({manager.olt_type.upper()})",
        sw_version=f"v{version} (встановлено)",
    )

    await manager.coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = manager
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(update_listener))
    return True


async def update_listener(hass: HomeAssistant, entry: ConfigEntry):
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    manager: BdcomOltManager = hass.data[DOMAIN][entry.entry_id]
    manager.unload_timers()
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id)
    return unload_ok
