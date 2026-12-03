DOMAIN = "bdcom_olt"

CONF_HOST = "host"
CONF_PORT = "port"
CONF_OLT_NAME = "olt_name"
CONF_OLT_TYPE = "olt_type"
CONF_OLT_MODEL = "olt_model"
CONF_RO_COMMUNITY = "ro_community"
CONF_RW_COMMUNITY = "rw_community"
CONF_SCAN_INTERVAL = "scan_interval"

OLT_TYPE_EPON = "epon"
OLT_TYPE_GPON = "gpon"

CONF_ONUS = "onus"
CONF_MAC = "mac"
CONF_NAME = "name"
CONF_PORT_COUNT = "port_count"

DEFAULT_PORT = 161
DEFAULT_SCAN_INTERVAL = 1800
DEFAULT_RX_THRESHOLD = -27.0
DEFAULT_ONU_MANUAL_INTERVAL = 60

POLL_MODE_AUTO = "Auto"
POLL_MODE_MANUAL = "Manual"

EPON_BASE = "1.3.6.1.4.1.3320.101"
GPON_BASE = "1.3.6.1.4.1.3320.10"

DEREG_REASONS = {
    2: "Штатно (Normal)",
    3: "Втрата MPCP / PLOAM",
    4: "Втрата OAM / OMCI",
    5: "Оновлення прошивки",
    6: "Невірний MAC / SN",
    7: "Вимкнено адміном",
    8: "Обрив оптики (Wire-down / LOS)",
    9: "Зникло живлення (Power-off / Dying Gasp)",
    255: "Невідомо",
}
