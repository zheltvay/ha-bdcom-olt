import asyncio
import logging
import re
import sys
import types

if "pyasn1.compat.octets" not in sys.modules:
    try:
        import pyasn1.compat.octets  # noqa: F401
    except ImportError:
        import pyasn1.compat as _pyasn1_compat
        _octets = types.ModuleType("pyasn1.compat.octets")
        _octets.ints2octs = bytes
        _octets.octs2ints = list
        _octets.str2octs = lambda s: s.encode("iso-8859-1")
        _octets.octs2str = lambda s: s.decode("iso-8859-1")
        _octets.isOctetsType = lambda s: isinstance(s, bytes)
        _octets.isStringType = lambda s: isinstance(s, str)
        _octets.null = b""
        _pyasn1_compat.octets = _octets
        sys.modules["pyasn1.compat.octets"] = _octets

from .const import (
    OID_ONU_DEREG_REASON,
    OID_ONU_MAC_TABLE,
    OID_ONU_REBOOT,
    OID_ONU_RX_POWER,
    OID_ONU_STATUS,
    OID_ONU_UNI_ADMIN,
)

_LOGGER = logging.getLogger(__name__)


def _get_snmp_api():
    try:
        from pysnmp.hlapi.v3arch.asyncio import (
            CommunityData,
            ContextData,
            Integer,
            ObjectIdentity,
            ObjectType,
            SnmpEngine,
            UdpTransportTarget,
            get_cmd,
            next_cmd,
            set_cmd,
        )
        return True, (
            CommunityData, ContextData, Integer, ObjectIdentity, ObjectType,
            SnmpEngine, UdpTransportTarget, get_cmd, next_cmd, set_cmd,
        )
    except ImportError:
        from pysnmp.hlapi.asyncio import (
            CommunityData,
            ContextData,
            Integer,
            ObjectIdentity,
            ObjectType,
            SnmpEngine,
            UdpTransportTarget,
            getCmd,
            nextCmd,
            setCmd,
        )
        return False, (
            CommunityData, ContextData, Integer, ObjectIdentity, ObjectType,
            SnmpEngine, UdpTransportTarget, getCmd, nextCmd, setCmd,
        )


async def _create_engine_and_target(SnmpEngine, UdpTransportTarget, is_v7: bool, host: str, timeout: float, retries: int):
    loop = asyncio.get_running_loop()
    engine = await loop.run_in_executor(None, SnmpEngine)
    if is_v7:
        target = await UdpTransportTarget.create((host, 161), timeout=timeout, retries=retries)
    else:
        target = UdpTransportTarget((host, 161), timeout=timeout, retries=retries)
    return engine, target


def normalize_mac(mac_str: str) -> str:
    clean = re.sub(r"[^0-9a-fA-F]", "", mac_str).lower()
    if len(clean) != 12:
        raise ValueError("Invalid MAC address format")
    return ":".join(clean[i : i + 2] for i in range(0, 12, 2))


def mac_to_decimal_oid(mac_str: str) -> str:
    clean = re.sub(r"[^0-9a-fA-F]", "", mac_str)
    return ".".join(str(int(clean[i : i + 2], 16)) for i in range(0, 12, 2))


async def test_olt_connection(host: str, ro_community: str) -> bool:
    try:
        is_v7, api = _get_snmp_api()
        CommunityData, ContextData, _, ObjectIdentity, ObjectType, SnmpEngine, UdpTransportTarget, get_cmd, _, _ = api
        engine, target = await _create_engine_and_target(SnmpEngine, UdpTransportTarget, is_v7, host, 3.0, 1)
        auth = CommunityData(ro_community, mpModel=1)
        err_ind, err_stat, _, _ = await get_cmd(
            engine, auth, target, ContextData(), ObjectType(ObjectIdentity("1.3.6.1.2.1.1.1.0"))
        )
        if err_ind or err_stat:
            _LOGGER.warning("BDCOM OLT %s SNMP test failed: err_ind=%s, err_stat=%s", host, err_ind, err_stat)
            return False
        return True
    except Exception as err:
        _LOGGER.exception("BDCOM OLT %s SNMP connection exception: %s", host, err)
        return False


async def find_onu_indices(
    host: str, ro_community: str, target_mac: str, forced_ports: int = 0
) -> dict | None:
    is_v7, api = _get_snmp_api()
    CommunityData, ContextData, _, ObjectIdentity, ObjectType, SnmpEngine, UdpTransportTarget, _, next_cmd, _ = api

    norm_mac = normalize_mac(target_mac)
    dec_mac_suffix = mac_to_decimal_oid(norm_mac)
    engine, target = await _create_engine_and_target(SnmpEngine, UdpTransportTarget, is_v7, host, 3.0, 2)
    auth = CommunityData(ro_community, mpModel=1)

    if_index = None
    async for errorIndication, errorStatus, _, varBinds in next_cmd(
        engine, auth, target, ContextData(), ObjectType(ObjectIdentity(OID_ONU_MAC_TABLE)), lexicographicMode=False
    ):
        if errorIndication or errorStatus:
            break
        for oid, val in varBinds:
            raw_bytes = val.asOctets()
            if len(raw_bytes) == 6:
                found_mac = ":".join(f"{b:02x}" for b in raw_bytes)
                if found_mac == norm_mac:
                    if_index = str(oid).split(".")[-1]
                    break
        if if_index:
            break

    if not if_index:
        return None

    bind_index = None
    async for errorIndication, errorStatus, _, varBinds in next_cmd(
        engine, auth, target, ContextData(), ObjectType(ObjectIdentity(OID_ONU_STATUS)), lexicographicMode=False
    ):
        if errorIndication or errorStatus:
            break
        for oid, _ in varBinds:
            oid_str = str(oid)
            if oid_str.endswith(f".{dec_mac_suffix}"):
                bind_index = oid_str.replace(f"{OID_ONU_STATUS}.", "")
                break
        if bind_index:
            break

    if not bind_index:
        return None

    if forced_ports > 0:
        uni_ports = list(range(1, forced_ports + 1))
    else:
        uni_ports = []
        uni_prefix = f"{OID_ONU_UNI_ADMIN}.{if_index}"
        async for errorIndication, errorStatus, _, varBinds in next_cmd(
            engine, auth, target, ContextData(), ObjectType(ObjectIdentity(uni_prefix)), lexicographicMode=False
        ):
            if errorIndication or errorStatus:
                break
            for oid, _ in varBinds:
                port_num = int(str(oid).split(".")[-1])
                uni_ports.append(port_num)
        if not uni_ports:
            uni_ports = [1]

    return {"mac": norm_mac, "if_index": if_index, "bind_index": bind_index, "uni_ports": sorted(uni_ports)}


async def poll_onu_data(host: str, ro_community: str, onu_cfg: dict) -> dict:
    is_v7, api = _get_snmp_api()
    CommunityData, ContextData, _, ObjectIdentity, ObjectType, SnmpEngine, UdpTransportTarget, get_cmd, _, _ = api

    engine, target = await _create_engine_and_target(SnmpEngine, UdpTransportTarget, is_v7, host, 2.0, 1)
    auth = CommunityData(ro_community, mpModel=1)

    if_idx = onu_cfg["if_index"]
    bind_idx = onu_cfg["bind_index"]
    uni_ports = onu_cfg.get("uni_ports", [1])

    oids = [
        ObjectType(ObjectIdentity(f"{OID_ONU_STATUS}.{bind_idx}")),
        ObjectType(ObjectIdentity(f"{OID_ONU_DEREG_REASON}.{bind_idx}")),
        ObjectType(ObjectIdentity(f"{OID_ONU_RX_POWER}.{if_idx}")),
    ]
    for port in uni_ports:
        oids.append(ObjectType(ObjectIdentity(f"{OID_ONU_UNI_ADMIN}.{if_idx}.{port}")))

    errorIndication, errorStatus, _, varBinds = await get_cmd(engine, auth, target, ContextData(), *oids)

    if errorIndication or errorStatus:
        return {"online": False, "dereg_reason": 255, "rx_power": None, "lan_ports": {}}

    def safe_int(val):
        try:
            return int(val)
        except Exception:
            return None

    status_val = safe_int(varBinds[0][1])
    reason_val = safe_int(varBinds[1][1])
    rx_raw = safe_int(varBinds[2][1])

    lan_states = {}
    for idx, port in enumerate(uni_ports):
        val = safe_int(varBinds[3 + idx][1])
        lan_states[port] = (val == 1) if val is not None else None

    is_online = status_val == 1
    rx_dbm = round(rx_raw / 10.0, 1) if (is_online and rx_raw is not None and rx_raw != 0) else None

    return {
        "online": is_online,
        "dereg_reason": reason_val if reason_val is not None else 255,
        "rx_power": rx_dbm,
        "lan_ports": lan_states,
    }


async def set_onu_lan_state(host: str, rw_community: str, if_index: str, port_num: int, enable: bool) -> bool:
    is_v7, api = _get_snmp_api()
    CommunityData, ContextData, Integer, ObjectIdentity, ObjectType, SnmpEngine, UdpTransportTarget, _, _, set_cmd = api

    engine, target = await _create_engine_and_target(SnmpEngine, UdpTransportTarget, is_v7, host, 3.0, 1)
    auth = CommunityData(rw_community, mpModel=1)

    val = Integer(1 if enable else 2)
    oid = ObjectType(ObjectIdentity(f"{OID_ONU_UNI_ADMIN}.{if_index}.{port_num}"), val)
    errorIndication, errorStatus, _, _ = await set_cmd(engine, auth, target, ContextData(), oid)
    return not (errorIndication or errorStatus)


async def reboot_onu(host: str, rw_community: str, if_index: str) -> bool:
    is_v7, api = _get_snmp_api()
    CommunityData, ContextData, Integer, ObjectIdentity, ObjectType, SnmpEngine, UdpTransportTarget, _, _, set_cmd = api

    engine, target = await _create_engine_and_target(SnmpEngine, UdpTransportTarget, is_v7, host, 3.0, 1)
    auth = CommunityData(rw_community, mpModel=1)

    oid = ObjectType(ObjectIdentity(f"{OID_ONU_REBOOT}.{if_index}"), Integer(1))
    errorIndication, errorStatus, _, _ = await set_cmd(engine, auth, target, ContextData(), oid)
    return not (errorIndication or errorStatus)
