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

# BDCOM EPON OIDs (P3310B / P3310C / P3310D / P3600)
OID_ONU_MAC_TABLE = "1.3.6.1.4.1.3320.101.10.1.1.3"       # onuID (MAC) -> ifIndex (P3310B/C)
OID_ONU_MAC_TABLE_ALT = "1.3.6.1.4.1.3320.101.10.1.1.76"  # onuMacAddr -> ifIndex (P3310D / новіші прошивки)
OID_ONU_IF_STATUS = "1.3.6.1.4.1.3320.101.10.1.1.26"      # onuStatus.<ifIndex> (3 = authenticated/online)
OID_ONU_REBOOT = "1.3.6.1.4.1.3320.101.10.1.1.29"         # onuReboot.<ifIndex> (1 = reboot)
OID_ONU_RX_POWER = "1.3.6.1.4.1.3320.101.10.5.1.5"        # opModuleRxPower.<ifIndex> (0.1 dBm)
OID_ONU_STATUS = "1.3.6.1.4.1.3320.101.11.4.1.5"          # llidOnlineInfoStatus.<port_idx>.<dec_mac>
OID_ONU_DEREG_TIME = "1.3.6.1.4.1.3320.101.11.1.1.10"     # llidOnuBindLastDeregTime.<port_idx>.<dec_mac>
OID_ONU_DEREG_REASON = "1.3.6.1.4.1.3320.101.11.1.1.11"   # llidOnuBindLastDeregReason.<port_idx>.<dec_mac>
OID_ONU_UNI_ADMIN = "1.3.6.1.4.1.3320.101.12.1.1.7"       # onuUniIfAdminStatus.<ifIndex>.<port>
OID_ONU_UNI_OPER = "1.3.6.1.4.1.3320.101.12.1.1.8"        # onuUniIfOperStatus.<ifIndex>.<port> (1=up, 2=down)       # onuUniIfAdminStatus.<ifIndex>.<port>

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
