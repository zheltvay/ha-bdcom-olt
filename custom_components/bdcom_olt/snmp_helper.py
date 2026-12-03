import asyncio
import logging
import random
import re
from .const import (
    OID_ONU_DEREG_REASON,
    OID_ONU_DEREG_TIME,
    OID_ONU_IF_STATUS,
    OID_ONU_MAC_TABLE,
    OID_ONU_MAC_TABLE_ALT,
    OID_ONU_REBOOT,
    OID_ONU_RX_POWER,
    OID_ONU_STATUS,
    OID_ONU_UNI_ADMIN,
    OID_ONU_UNI_OPER,
)

_LOGGER = logging.getLogger(__name__)


def _ber_len(length: int) -> bytes:
    if length < 0x80:
        return bytes([length])
    out = length.to_bytes((length.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(out)]) + out


def _ber_tlv(tag: int, val: bytes) -> bytes:
    return bytes([tag]) + _ber_len(len(val)) + val


def _ber_int(val: int) -> bytes:
    if val == 0:
        return _ber_tlv(0x02, b"\x00")
    length = (val.bit_length() + 8) // 8
    return _ber_tlv(0x02, val.to_bytes(length, "big", signed=True))


def _ber_oid(oid_str: str) -> bytes:
    parts = [int(x) for x in oid_str.strip(".").split(".")]
    out = bytearray([40 * parts[0] + parts[1]])
    for p in parts[2:]:
        if p == 0:
            out.append(0)
        else:
            chunks = []
            while p > 0:
                chunks.append(p & 0x7F)
                p >>= 7
            for i in range(len(chunks) - 1, -1, -1):
                out.append(chunks[i] | (0x80 if i > 0 else 0))
    return _ber_tlv(0x06, bytes(out))


def _build_snmp_packet(community: str, pdu_type: int, req_id: int, varbinds: list[tuple[str, bytes]]) -> bytes:
    vb_bytes = b""
    for oid, val_encoded in varbinds:
        vb_bytes += _ber_tlv(0x30, _ber_oid(oid) + val_encoded)
    pdu = _ber_tlv(
        pdu_type,
        _ber_int(req_id) + _ber_int(0) + _ber_int(0) + _ber_tlv(0x30, vb_bytes),
    )
    msg = _ber_int(1) + _ber_tlv(0x04, community.encode("utf-8")) + pdu
    return _ber_tlv(0x30, msg)


def _read_tlv(buf: bytes, pos: int) -> tuple[int, bytes, int]:
    tag = buf[pos]
    pos += 1
    first = buf[pos]
    pos += 1
    if first < 0x80:
        length = first
    else:
        num_bytes = first & 0x7F
        length = int.from_bytes(buf[pos : pos + num_bytes], "big")
        pos += num_bytes
    return tag, buf[pos : pos + length], pos + length


def _decode_oid(data: bytes) -> str:
    parts = [data[0] // 40, data[0] % 40]
    val = 0
    for b in data[1:]:
        val = (val << 7) | (b & 0x7F)
        if not (b & 0x80):
            parts.append(val)
            val = 0
    return ".".join(str(x) for x in parts)


def _parse_snmp_response(packet: bytes) -> tuple[int, int, list[tuple[str, int, bytes]]]:
    _, msg_body, _ = _read_tlv(packet, 0)
    _, _, pos = _read_tlv(msg_body, 0)  # version
    _, _, pos = _read_tlv(msg_body, pos)  # community
    _, pdu_body, _ = _read_tlv(msg_body, pos)  # GetResponse PDU (0xA2)
    _, req_b, pos = _read_tlv(pdu_body, 0)
    _, err_b, pos = _read_tlv(pdu_body, pos)
    _, _, pos = _read_tlv(pdu_body, pos)  # error-index
    _, vbl_body, _ = _read_tlv(pdu_body, pos)

    req_id = int.from_bytes(req_b, "big", signed=True)
    err_status = int.from_bytes(err_b, "big", signed=True)
    results = []
    vpos = 0
    while vpos < len(vbl_body):
        _, seq_body, vpos = _read_tlv(vbl_body, vpos)
        _, oid_b, spos = _read_tlv(seq_body, 0)
        vtag, vdata, _ = _read_tlv(seq_body, spos)
        results.append((_decode_oid(oid_b), vtag, vdata))
    return req_id, err_status, results


class _SnmpUdpProtocol(asyncio.DatagramProtocol):
    def __init__(self, future: asyncio.Future):
        self.future = future

    def datagram_received(self, data: bytes, addr):
        if not self.future.done():
            self.future.set_result(data)

    def error_received(self, exc):
        if not self.future.done():
            self.future.set_exception(exc)


async def _snmp_request(
    host: str,
    community: str,
    pdu_type: int,
    varbinds: list[tuple[str, bytes]],
    timeout: float = 2.5,
    retries: int = 1,
) -> list[tuple[str, int, bytes]] | None:
    loop = asyncio.get_running_loop()
    for _ in range(retries + 1):
        req_id = random.randint(1, 0x7FFFFFFF)
        pkt = _build_snmp_packet(community, pdu_type, req_id, varbinds)
        fut = loop.create_future()
        transport, _ = await loop.create_datagram_endpoint(
            lambda: _SnmpUdpProtocol(fut), remote_addr=(host, 161)
        )
        try:
            transport.sendto(pkt)
            resp = await asyncio.wait_for(fut, timeout=timeout)
            r_id, err_status, results = _parse_snmp_response(resp)
            if r_id == req_id and err_status == 0:
                return results
            if r_id == req_id and err_status != 0:
                return None
        except Exception:
            pass
        finally:
            transport.close()
    return None


async def _snmp_walk(host: str, community: str, base_oid: str) -> list[tuple[str, int, bytes]]:
    results = []
    curr_oid = base_oid
    prefix = f"{base_oid}."
    for _ in range(4096):
        res = await _snmp_request(host, community, 0xA1, [(curr_oid, b"\x05\x00")], timeout=2.5, retries=1)
        if not res:
            break
        oid, tag, val = res[0]
        if tag in (0x80, 0x81, 0x82) or not oid.startswith(prefix) or oid == curr_oid:
            break
        results.append((oid, tag, val))
        curr_oid = oid
    return results


def normalize_mac(mac_str: str) -> str:
    clean = re.sub(r"[^0-9a-fA-F]", "", mac_str).lower()
    if len(clean) != 12:
        raise ValueError("Invalid MAC address format")
    return ":".join(clean[i : i + 2] for i in range(0, 12, 2))


def mac_to_decimal_oid(mac_str: str) -> str:
    clean = re.sub(r"[^0-9a-fA-F]", "", mac_str)
    return ".".join(str(int(clean[i : i + 2], 16)) for i in range(0, 12, 2))


async def test_olt_connection(host: str, ro_community: str) -> bool:
    """Перевіряє доступність OLT по SNMP v2c (sysDescr)."""
    res = await _snmp_request(host, ro_community, 0xA0, [("1.3.6.1.2.1.1.1.0", b"\x05\x00")], timeout=2.5, retries=1)
    if not res:
        _LOGGER.warning("BDCOM OLT %s: no SNMP v2c response (check IP, UDP/161 or RO community)", host)
        return False
    return True


async def find_onu_indices(
    host: str, ro_community: str, target_mac: str, forced_ports: int = 0
) -> dict | None:
    """Шукає ONU по MAC у таблицях P3310B/C/D, знаходить індекси та порти LAN."""
    norm_mac = normalize_mac(target_mac)
    dec_mac_suffix = mac_to_decimal_oid(norm_mac)

    if_index = None
    for table_oid in (OID_ONU_MAC_TABLE_ALT, OID_ONU_MAC_TABLE):
        rows = await _snmp_walk(host, ro_community, table_oid)
        _LOGGER.warning("BDCOM %s walk %s -> %d rows", host, table_oid, len(rows))
        for oid, _, raw_bytes in rows:
            found_mac = None
            if len(raw_bytes) == 6:
                found_mac = ":".join(f"{b:02x}" for b in raw_bytes)
            else:
                try:
                    found_mac = normalize_mac(raw_bytes.decode("ascii", errors="ignore"))
                except ValueError:
                    pass
            if found_mac == norm_mac:
                if_index = oid.split(".")[-1]
                break
        if if_index:
            break

    if not if_index:
        _LOGGER.warning("BDCOM %s: MAC %s not found in ONU tables", host, norm_mac)
        return None

    bind_index = None
    for status_table in (OID_ONU_STATUS, OID_ONU_DEREG_REASON):
        for oid, _, _ in await _snmp_walk(host, ro_community, status_table):
            if oid.endswith(f".{dec_mac_suffix}"):
                bind_index = oid.replace(f"{status_table}.", "")
                break
        if bind_index:
            break

    if forced_ports > 0:
        uni_ports = list(range(1, forced_ports + 1))
    else:
        uni_ports = []
        for oid, _, _ in await _snmp_walk(host, ro_community, f"{OID_ONU_UNI_ADMIN}.{if_index}"):
            uni_ports.append(int(oid.split(".")[-1]))
        if not uni_ports:
            uni_ports = [1]

    return {"mac": norm_mac, "if_index": if_index, "bind_index": bind_index, "uni_ports": sorted(uni_ports)}


def _parse_dereg_time(item) -> str:
    _, tag, data = item
    if tag != 0x04 or not data:
        return "Немає даних"
    if len(data) in (8, 11):
        year = int.from_bytes(data[0:2], "big")
        month, day, hour, minute, sec = data[2], data[3], data[4], data[5], data[6]
        if year == 0:
            return "Немає даних"
        return f"{year:04d}-{month:02d}-{day:02d} {hour:02d}:{minute:02d}:{sec:02d}"
    text = data.decode("ascii", errors="ignore").strip()
    if not text or text.startswith("0000") or text == "N/A":
        return "Немає даних"
    return text


async def poll_onu_data(host: str, ro_community: str, onu_cfg: dict) -> dict:
    """Точковий GET-запит тільки для однієї ONU з конкретного OLT."""
    if_idx = onu_cfg["if_index"]
    bind_idx = onu_cfg["bind_index"]
    uni_ports = onu_cfg.get("uni_ports", [1])

    oids = [
        (f"{OID_ONU_IF_STATUS}.{if_idx}", b"\x05\x00"),
        (f"{OID_ONU_RX_POWER}.{if_idx}", b"\x05\x00"),
    ]
    if bind_idx:
        oids.append((f"{OID_ONU_STATUS}.{bind_idx}", b"\x05\x00"))
        oids.append((f"{OID_ONU_DEREG_REASON}.{bind_idx}", b"\x05\x00"))
        oids.append((f"{OID_ONU_DEREG_TIME}.{bind_idx}", b"\x05\x00"))
    else:
        oids.append((f"{OID_ONU_IF_STATUS}.{if_idx}", b"\x05\x00"))
        oids.append((f"{OID_ONU_IF_STATUS}.{if_idx}", b"\x05\x00"))
        oids.append((f"{OID_ONU_IF_STATUS}.{if_idx}", b"\x05\x00"))

    for port in uni_ports:
        oids.append((f"{OID_ONU_UNI_ADMIN}.{if_idx}.{port}", b"\x05\x00"))
        oids.append((f"{OID_ONU_UNI_OPER}.{if_idx}.{port}", b"\x05\x00"))

    res = await _snmp_request(host, ro_community, 0xA0, oids, timeout=2.0, retries=1)
    if not res or len(res) < 5:
        return {"online": False, "dereg_reason": 255, "dereg_time": "Немає даних", "rx_power": None, "lan_ports": {}, "lan_links": {}}

    def parse_int(item) -> int | None:
        _, tag, data = item
        if tag == 0x02 and data:
            return int.from_bytes(data, "big", signed=True)
        return None

    if_status_val = parse_int(res[0])
    rx_raw = parse_int(res[1])
    llid_status_val = parse_int(res[2]) if bind_idx else None
    reason_val = parse_int(res[3]) if bind_idx else 255
    dereg_time_str = _parse_dereg_time(res[4]) if bind_idx else "Немає даних"

    is_online = (llid_status_val == 1) or (if_status_val == 3)

    lan_states = {}
    lan_links = {}
    for idx, port in enumerate(uni_ports):
        base_pos = 5 + idx * 2
        if base_pos < len(res):
            adm_val = parse_int(res[base_pos])
            lan_states[port] = (adm_val == 1) if adm_val is not None else None
        if base_pos + 1 < len(res):
            oper_val = parse_int(res[base_pos + 1])
            lan_links[port] = (is_online and oper_val == 1) if oper_val is not None else False

    rx_dbm = round(rx_raw / 10.0, 1) if (is_online and rx_raw is not None and rx_raw != 0) else None

    return {
        "online": is_online,
        "dereg_reason": reason_val if reason_val is not None else 255,
        "dereg_time": dereg_time_str,
        "rx_power": rx_dbm,
        "lan_ports": lan_states,
        "lan_links": lan_links,
    }


async def set_onu_lan_state(host: str, rw_community: str, if_index: str, port_num: int, enable: bool) -> bool:
    """Вмикає (1) або вимикає (2) вказаний LAN-порт (UNI) на ONU."""
    val_encoded = _ber_int(1 if enable else 2)
    res = await _snmp_request(
        host, rw_community, 0xA3, [(f"{OID_ONU_UNI_ADMIN}.{if_index}.{port_num}", val_encoded)], timeout=3.0, retries=1
    )
    return res is not None


async def reboot_onu(host: str, rw_community: str, if_index: str) -> bool:
    """Відправляє команду перезавантаження (1) на вказану ONU."""
    res = await _snmp_request(
        host, rw_community, 0xA3, [(f"{OID_ONU_REBOOT}.{if_index}", _ber_int(1))], timeout=3.0, retries=1
    )
    return res is not None
