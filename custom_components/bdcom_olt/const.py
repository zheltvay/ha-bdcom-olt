DOMAIN = "bdcom_olt"

CONF_HOST = "host"
CONF_OLT_NAME = "olt_name"
CONF_RO_COMMUNITY = "ro_community"
CONF_RW_COMMUNITY = "rw_community"
CONF_SCAN_INTERVAL = "scan_interval"

CONF_ONUS = "onus"
CONF_MAC = "mac"
CONF_NAME = "name"
CONF_PORT_COUNT = "port_count"

DEFAULT_SCAN_INTERVAL = 30

# BDCOM EPON OIDs
OID_ONU_MAC_TABLE = "1.3.6.1.4.1.3320.101.10.1.1.3"       # onuID (MAC) -> ifIndex
OID_ONU_REBOOT = "1.3.6.1.4.1.3320.101.10.1.1.29"         # onuReboot.<ifIndex> (1 = reboot)
OID_ONU_RX_POWER = "1.3.6.1.4.1.3320.101.10.5.1.5"        # opModuleRxPower.<ifIndex> (0.1 dBm)
OID_ONU_STATUS = "1.3.6.1.4.1.3320.101.11.4.1.5"          # llidOnlineInfoStatus.<port_idx>.<dec_mac>
OID_ONU_DEREG_REASON = "1.3.6.1.4.1.3320.101.11.1.1.11"   # llidOnuBindLastDeregReason.<port_idx>.<dec_mac>
OID_ONU_UNI_ADMIN = "1.3.6.1.4.1.3320.101.12.1.1.7"       # onuUniIfAdminStatus.<ifIndex>.<port>

DEREG_REASONS = {
    2: "Штатно (Normal)",
    3: "Втрата MPCP",
    4: "Втрата OAM",
    5: "Оновлення прошивки",
    6: "Невірний MAC",
    7: "Вимкнено адміном",
    8: "Обрив оптики (Wire-down)",
    9: "Зникло живлення (Power-off)",
    255: "Невідомо",
}
