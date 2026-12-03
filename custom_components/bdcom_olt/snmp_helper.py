import asyncio
import logging
import random
import re
from .const import EPON_BASE, GPON_BASE, OLT_TYPE_EPON, OLT_TYPE_GPON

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
    _, _, pos = _read_tlv(msg_body, 0)
    _, _, pos = _read_tlv(msg_body, pos)
    _, pdu_body, _ = _read_tlv(msg_body, pos)
    _, req_b, pos = _read_tlv(pdu_body, 0)
    _, err_b, pos = _read_tlv(pdu_body, pos)
    _, _, pos = _read_tlv(pdu_body, pos)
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
    retries: int = 1, port: int = 161,
) -> list[tuple[str, int, bytes]] | None:
    loop = asyncio.get_running_loop()
    for _ in range(retries + 1):
        req_id = random.randint(1, 0x7FFFFFFF)
        pkt = _build_snmp_packet(community, pdu_type, req_id, varbinds)
        fut = loop.create_future()
        transport, _ = await loop.create_datagram_endpoint(
            lambda: _SnmpUdpProtocol(fut), remote_addr=(host, port)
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


async def _snmp_walk(host: str, community: str, base_oid: str, port: int = 161) -> list[tuple[str, int, bytes]]:
    results = []
    curr_oid = base_oid
    prefix = f"{base_oid}."
    for _ in range(4096):
        res = await _snmp_request(host, community, 0xA1, [(curr_oid, b"\x05\x00")], timeout=2.5, retries=1, port=port)
        if not res:
            break
        oid, tag, val = res[0]
        if tag in (0x80, 0x81, 0x82) or not oid.startswith(prefix) or oid == curr_oid:
            break
        results.append((oid, tag, val))
        curr_oid = oid
    return results


def normalize_onu_id(id_str: str, olt_type: str = OLT_TYPE_EPON) -> str:
    if olt_type == OLT_TYPE_GPON:
        clean = re.sub(r"[^0-9a-zA-Z]", "", id_str).upper()
        if len(clean) < 8:
            raise ValueError("Invalid GPON SN format")
        return clean
    clean = re.sub(r"[^0-9a-fA-F]", "", id_str).lower()
    if len(clean) != 12:
        raise ValueError("Invalid MAC address format")
    return ":".join(clean[i : i + 2] for i in range(0, 12, 2))


def mac_to_decimal_oid(mac_str: str) -> str:
    clean = re.sub(r"[^0-9a-fA-F]", "", mac_str)
    return ".".join(str(int(clean[i : i + 2], 16)) for i in range(0, 12, 2))


def _decode_gpon_sn(raw_bytes: bytes) -> str:
    if len(raw_bytes) == 8:
        vendor = raw_bytes[:4].decode("ascii", errors="ignore")
        serial_hex = raw_bytes[4:].hex().upper()
        if vendor.isalpha():
            return f"{vendor.upper()}{serial_hex}"
        return raw_bytes.hex().upper()
    return re.sub(r"[^0-9a-zA-Z]", "", raw_bytes.decode("ascii", errors="ignore")).upper()


async def detect_olt_info(host: str, ro_community: str, port: int = 161) -> dict | None:
    res = await _snmp_request(host, ro_community, 0xA0, [("1.3.6.1.2.1.1.1.0", b"\x05\x00")], timeout=2.5, retries=1, port=port)
    if not res:
        _LOGGER.warning("BDCOM OLT %s: no SNMP v2c response", host)
        return None
    _, tag, data = res[0]
    sys_descr = data.decode("ascii", errors="ignore") if tag == 0x04 else ""
    model_match = re.search(r"BDCOM(?:\(tm\))?\s+([A-Z0-9\-]+)", sys_descr, re.IGNORECASE)
    model = model_match.group(1).upper() if model_match else "OLT"
    olt_type = OLT_TYPE_GPON if model.startswith("GP") else OLT_TYPE_EPON
    return {"model": model, "olt_type": olt_type, "sys_descr": sys_descr}


async def find_onu_indices(
    host: str,
    ro_community: str,
    target_id: str,
    forced_ports: int = 0,
    olt_type: str = OLT_TYPE_EPON,
    olt_model: str = "", port: int = 161,
) -> dict | None:
    norm_id = normalize_onu_id(target_id, olt_type)
    if_index = None
    bind_index = None

    if olt_type == OLT_TYPE_GPON:
        for oid, _, raw_bytes in await _snmp_walk(host, ro_community, f"{GPON_BASE}.3.1.1.4", port=port):
            sn_clean = _decode_gpon_sn(raw_bytes)
            sn_hex = raw_bytes.hex().upper()
            if norm_id in (sn_clean, sn_hex):
                if_index = oid.split(".")[-1]
                break

        if not if_index:
            for oid, _, raw_bytes in await _snmp_walk(host, ro_community, f"{GPON_BASE}.2.6.1.3", port=port):
                if norm_id == _decode_gpon_sn(raw_bytes):
                    suffix = oid.replace(f"{GPON_BASE}.2.6.1.3.", "")
                    idx_res = await _snmp_request(
                        host, ro_community, 0xA0, [(f"{GPON_BASE}.2.6.1.6.{suffix}", b"\x05\x00")]
                    )
                    if idx_res and idx_res[0][1] == 0x02:
                        if_index = str(int.from_bytes(idx_res[0][2], "big", signed=True))
                    break

        if not if_index:
            return None

        if forced_ports > 0:
            uni_ports = list(range(1, forced_ports + 1))
        else:
            uni_ports = []
            for oid, _, _ in await _snmp_walk(host, ro_community, f"{GPON_BASE}.4.1.1.7.{if_index}", port=port):
                uni_ports.append(int(oid.split(".")[-1]))
            if not uni_ports:
                uni_ports = [1]
    else:
        cols = ("3", "76") if "P3310B" in olt_model.upper() else ("76", "3")
        for col in cols:
            for oid, _, raw_bytes in await _snmp_walk(host, ro_community, f"{EPON_BASE}.10.1.1.{col}", port=port):
                found_mac = None
                if len(raw_bytes) == 6:
                    found_mac = ":".join(f"{b:02x}" for b in raw_bytes)
                else:
                    try:
                        found_mac = normalize_onu_id(raw_bytes.decode("ascii", errors="ignore"), OLT_TYPE_EPON)
                    except ValueError:
                        pass
                if found_mac == norm_id:
                    if_index = oid.split(".")[-1]
                    break
            if if_index:
                break

        if not if_index:
            return None

        dec_mac_suffix = mac_to_decimal_oid(norm_id)
        for status_col in ("4.1.5", "1.1.11"):
            for oid, _, _ in await _snmp_walk(host, ro_community, f"{EPON_BASE}.11.{status_col}", port=port):
                if oid.endswith(f".{dec_mac_suffix}"):
                    bind_index = oid.replace(f"{EPON_BASE}.11.{status_col}.", "")
                    break
            if bind_index:
                break

        if forced_ports > 0:
            uni_ports = list(range(1, forced_ports + 1))
        else:
            uni_ports = []
            for oid, _, _ in await _snmp_walk(host, ro_community, f"{EPON_BASE}.12.1.1.7.{if_index}", port=port):
                uni_ports.append(int(oid.split(".")[-1]))
            if not uni_ports:
                uni_ports = [1]

    return {
        "mac": norm_id,
        "olt_type": olt_type,
        "if_index": if_index,
        "bind_index": bind_index,
        "uni_ports": sorted(uni_ports),
    }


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


async def poll_onu_data(host: str, ro_community: str, onu_cfg: dict, default_olt_type: str = OLT_TYPE_EPON, port: int = 161) -> dict:
    olt_type = onu_cfg.get("olt_type", default_olt_type)
    if_idx = onu_cfg["if_index"]
    bind_idx = onu_cfg.get("bind_index")
    uni_ports = onu_cfg.get("uni_ports", [1])

    def parse_int(item) -> int | None:
        _, tag, data = item
        if tag == 0x02 and data:
            return int.from_bytes(data, "big", signed=True)
        return None

    if olt_type == OLT_TYPE_GPON:
        oids = [
            (f"{GPON_BASE}.3.1.1.21.{if_idx}", b"\x05\x00"),
            (f"{GPON_BASE}.3.4.1.2.{if_idx}", b"\x05\x00"),
            (f"{GPON_BASE}.3.1.1.25.{if_idx}", b"\x05\x00"),
            (f"{GPON_BASE}.3.1.1.47.{if_idx}", b"\x05\x00"),
        ]
        for u_port in uni_ports:
            oids.append((f"{GPON_BASE}.4.1.1.7.{if_idx}.{u_port}", b"\x05\x00"))
            oids.append((f"{GPON_BASE}.4.5.1.13.{if_idx}.{u_port}", b"\x05\x00"))

        res = await _snmp_request(host, ro_community, 0xA0, oids, timeout=2.0, retries=1, port=port)
        if not res or len(res) < 4:
            return {"online": False, "dereg_reason": 255, "dereg_time": "Немає даних", "rx_power": None, "lan_ports": {}, "lan_links": {}}

        is_online = parse_int(res[0]) == 1
        rx_raw = parse_int(res[1])
        reason_val = parse_int(res[2])
        dereg_time_str = _parse_dereg_time(res[3])

        lan_states = {}
        lan_links = {}
        for idx, u_port in enumerate(uni_ports):
            base_pos = 4 + idx * 2
            if base_pos < len(res):
                adm_val = parse_int(res[base_pos])
                lan_states[u_port] = (adm_val == 1) if adm_val is not None else None
            if base_pos + 1 < len(res):
                oper_val = parse_int(res[base_pos + 1])
                lan_links[u_port] = (is_online and oper_val is not None and 0 < oper_val < 255)

        rx_dbm = round(rx_raw / 10.0, 1) if (is_online and rx_raw is not None and rx_raw != 0) else None
        return {
            "online": is_online,
            "dereg_reason": reason_val if reason_val is not None else 255,
            "dereg_time": dereg_time_str,
            "rx_power": rx_dbm,
            "lan_ports": lan_states,
            "lan_links": lan_links,
        }

    oids = [
        (f"{EPON_BASE}.10.1.1.26.{if_idx}", b"\x05\x00"),
        (f"{EPON_BASE}.10.5.1.5.{if_idx}", b"\x05\x00"),
    ]
    if bind_idx:
        oids.append((f"{EPON_BASE}.11.4.1.5.{bind_idx}", b"\x05\x00"))
        oids.append((f"{EPON_BASE}.11.1.1.11.{bind_idx}", b"\x05\x00"))
        oids.append((f"{EPON_BASE}.11.1.1.10.{bind_idx}", b"\x05\x00"))
    else:
        oids.append((f"{EPON_BASE}.10.1.1.26.{if_idx}", b"\x05\x00"))
        oids.append((f"{EPON_BASE}.11.1.1.11.{if_idx}", b"\x05\x00"))
        oids.append((f"{EPON_BASE}.11.1.1.10.{if_idx}", b"\x05\x00"))

    for u_port in uni_ports:
        oids.append((f"{EPON_BASE}.12.1.1.7.{if_idx}.{u_port}", b"\x05\x00"))
        oids.append((f"{EPON_BASE}.12.1.1.8.{if_idx}.{u_port}", b"\x05\x00"))

    res = await _snmp_request(host, ro_community, 0xA0, oids, timeout=2.0, retries=1, port=port)
    if not res or len(res) < 5:
        return {"online": False, "dereg_reason": 255, "dereg_time": "Немає даних", "rx_power": None, "lan_ports": {}, "lan_links": {}}

    if_status_val = parse_int(res[0])
    rx_raw = parse_int(res[1])
    llid_status_val = parse_int(res[2]) if bind_idx else None
    reason_val = parse_int(res[3])
    dereg_time_str = _parse_dereg_time(res[4])

    is_online = (llid_status_val == 1) or (if_status_val == 3)

    lan_states = {}
    lan_links = {}
    for idx, u_port in enumerate(uni_ports):
        base_pos = 5 + idx * 2
        if base_pos < len(res):
            adm_val = parse_int(res[base_pos])
            lan_states[u_port] = (adm_val == 1) if adm_val is not None else None
        if base_pos + 1 < len(res):
            oper_val = parse_int(res[base_pos + 1])
            lan_links[u_port] = (is_online and oper_val == 1) if oper_val is not None else False

    rx_dbm = round(rx_raw / 10.0, 1) if (is_online and rx_raw is not None and rx_raw != 0) else None

    return {
        "online": is_online,
        "dereg_reason": reason_val if reason_val is not None else 255,
        "dereg_time": dereg_time_str,
        "rx_power": rx_dbm,
        "lan_ports": lan_states,
        "lan_links": lan_links,
    }


async def set_onu_lan_state(
    host: str, rw_community: str, if_index: str, port_num: int, enable: bool, olt_type: str = OLT_TYPE_EPON, port: int = 161
) -> bool:
    oid = (
        f"{GPON_BASE}.4.1.1.7.{if_index}.{port_num}"
        if olt_type == OLT_TYPE_GPON
        else f"{EPON_BASE}.12.1.1.7.{if_index}.{port_num}"
    )
    res = await _snmp_request(host, rw_community, 0xA3, [(oid, _ber_int(1 if enable else 2))], timeout=3.0, retries=1, port=port)
    return res is not None


async def reboot_onu(host: str, rw_community: str, if_index: str, olt_type: str = OLT_TYPE_EPON, port: int = 161) -> bool:
    oid = (
        f"{GPON_BASE}.3.1.1.29.{if_index}"
        if olt_type == OLT_TYPE_GPON
        else f"{EPON_BASE}.10.1.1.29.{if_index}"
    )
    res = await _snmp_request(host, rw_community, 0xA3, [(oid, _ber_int(1))], timeout=3.0, retries=1, port=port)
    return res is not None
