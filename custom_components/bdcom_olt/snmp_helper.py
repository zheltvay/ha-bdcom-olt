import asyncio
import logging
import re
import socket
import struct
from .const import DEREG_REASONS, EPON_BASE, GPON_BASE, OLT_TYPE_EPON, OLT_TYPE_GPON

_LOGGER = logging.getLogger(__name__)


def _encode_length(length: int) -> bytes:
    if length < 0x80:
        return bytes([length])
    elif length <= 0xFF:
        return bytes([0x81, length])
    else:
        return bytes([0x82, (length >> 8) & 0xFF, length & 0xFF])


def _encode_tlv(tag: int, value: bytes) -> bytes:
    return bytes([tag]) + _encode_length(len(value)) + value


def _encode_oid(oid_str: str) -> bytes:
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
            chunks.reverse()
            for i in range(len(chunks) - 1):
                out.append(chunks[i] | 0x80)
            out.append(chunks[-1])
    return _encode_tlv(0x06, bytes(out))


def _ber_int(val: int) -> bytes:
    if val == 0:
        b = b"\x00"
    else:
        length = (val.bit_length() + 8) // 8
        b = val.to_bytes(length, "big", signed=True)
    return _encode_tlv(0x02, b)


def _build_snmp_packet(community: str, pdu_type: int, req_id: int, varbinds: list) -> bytes:
    vb_bytes = b""
    for oid_str, val_bytes in varbinds:
        vb_bytes += _encode_tlv(0x30, _encode_oid(oid_str) + val_bytes)
    pdu = _encode_tlv(
        pdu_type,
        _ber_int(req_id) + _ber_int(0) + _ber_int(0) + _encode_tlv(0x30, vb_bytes),
    )
    msg = _ber_int(1) + _encode_tlv(0x04, community.encode("utf-8")) + pdu
    return _encode_tlv(0x30, msg)


def _read_length(buf: bytes, idx: int) -> tuple[int, int]:
    first = buf[idx]
    if first < 0x80:
        return first, idx + 1
    num_bytes = first & 0x7F
    val = int.from_bytes(buf[idx + 1 : idx + 1 + num_bytes], "big")
    return val, idx + 1 + num_bytes


def _decode_oid(raw: bytes) -> str:
    if not raw:
        return ""
    parts = [raw[0] // 40, raw[0] % 40]
    val = 0
    for b in raw[1:]:
        val = (val << 7) | (b & 0x7F)
        if not (b & 0x80):
            parts.append(val)
            val = 0
    return ".".join(str(p) for p in parts)


def _parse_snmp_response(buf: bytes) -> tuple[int, dict]:
    if buf[0] != 0x30:
        return 0, {}
    _, idx = _read_length(buf, 1)
    _, idx = _read_length(buf, idx + 1)
    idx += 1
    comm_len, idx = _read_length(buf, idx + 1)
    idx += comm_len
    _, idx = _read_length(buf, idx + 1)
    idx += 1
    err_len, idx = _read_length(buf, idx + 1)
    err_status = int.from_bytes(buf[idx : idx + err_len], "big")
    idx += err_len
    ei_len, idx = _read_length(buf, idx + 1)
    idx += ei_len
    vbl_len, idx = _read_length(buf, idx + 1)
    end_vbl = idx + vbl_len
    res = {}
    while idx < end_vbl:
        if buf[idx] != 0x30:
            break
        vb_len, vb_start = _read_length(buf, idx + 1)
        idx = vb_start + vb_len
        oid_len, o_idx = _read_length(buf, vb_start + 1)
        oid_str = _decode_oid(buf[o_idx : o_idx + oid_len])
        v_pos = o_idx + oid_len
        v_tag = buf[v_pos]
        v_len, v_idx = _read_length(buf, v_pos + 1)
        v_raw = buf[v_idx : v_idx + v_len]
        if v_tag == 0x02:
            res[oid_str] = int.from_bytes(v_raw, "big", signed=True)
        elif v_tag in (0x41, 0x42, 0x43, 0x46):
            res[oid_str] = int.from_bytes(v_raw, "big", signed=False)
        elif v_tag == 0x04:
            res[oid_str] = v_raw
        elif v_tag == 0x05:
            res[oid_str] = None
        elif v_tag in (0x80, 0x81, 0x82):
            res[oid_str] = ("exception", v_tag)
    return err_status, res


class _SnmpUdpProtocol(asyncio.DatagramProtocol):
    def __init__(self, packet: bytes, future: asyncio.Future):
        self.packet = packet
        self.future = future
        self.transport = None

    def connection_made(self, transport):
        self.transport = transport
        self.transport.sendto(self.packet)

    def datagram_received(self, data, addr):
        if not self.future.done():
            self.future.set_result(data)

    def error_received(self, exc):
        if not self.future.done():
            self.future.set_exception(exc)


async def _snmp_request(
    host: str,
    community: str,
    pdu_type: int,
    varbinds: list,
    timeout: float = 2.5,
    retries: int = 1,
    port: int = 161,
) -> tuple[int, dict]:
    loop = asyncio.get_running_loop()
    req_id = int(loop.time() * 1000) & 0x7FFFFFFF
    packet = _build_snmp_packet(community, pdu_type, req_id, varbinds)
    for _ in range(retries + 1):
        fut = loop.create_future()
        transport = None
        try:
            transport, _ = await loop.create_datagram_endpoint(
                lambda: _SnmpUdpProtocol(packet, fut),
                remote_addr=(host, port),
                family=socket.AF_INET,
            )
            data = await asyncio.wait_for(fut, timeout=timeout)
            return _parse_snmp_response(data)
        except Exception:
            continue
        finally:
            if transport:
                transport.close()
    if len(varbinds) > 1 and pdu_type == 0xA0:
        merged = {}
        for vb in varbinds:
            err, single = await _snmp_request(
                host, community, 0xA0, [vb], timeout=timeout, retries=0, port=port
            )
            if err == 0:
                merged.update(single)
        return 0, merged
    return -1, {}


async def _snmp_walk(host: str, community: str, base_oid: str, port: int = 161) -> dict:
    results = {}
    curr_oid = base_oid
    prefix = base_oid + "."
    for _ in range(2500):
        err, resp = await _snmp_request(
            host, community, 0xA1, [(curr_oid, b"\x05\x00")], timeout=2.5, retries=1, port=port
        )
        if err != 0 or not resp:
            break
        next_oid, val = next(iter(resp.items()))
        if isinstance(val, tuple) and val[0] == "exception":
            break
        if not next_oid.startswith(prefix) or next_oid == curr_oid:
            break
        results[next_oid] = val
        curr_oid = next_oid
    return results


async def detect_olt_info(host: str, ro_community: str, port: int = 161) -> dict | None:
    err, resp = await _snmp_request(
        host, ro_community, 0xA0, [("1.3.6.1.2.1.1.1.0", b"\x05\x00")], timeout=2.5, retries=1, port=port
    )
    if err != 0 or not resp:
        return None
    raw = next(iter(resp.values()), b"")
    descr = raw.decode("utf-8", errors="ignore") if isinstance(raw, bytes) else str(raw)
    m = re.search(r"\b(GP\d+[A-Z0-9-]*|P\d+[A-Z0-9-]*)\b", descr, re.IGNORECASE)
    model = m.group(1).upper() if m else "BDCOM OLT"
    olt_type = OLT_TYPE_GPON if model.startswith("GP") or "GPON" in descr.upper() else OLT_TYPE_EPON
    return {"model": model, "olt_type": olt_type, "descr": descr}


def normalize_onu_id(raw_id: str, olt_type: str = OLT_TYPE_EPON) -> str:
    clean = raw_id.strip()
    if olt_type == OLT_TYPE_GPON:
        alnum = re.sub(r"[^0-9a-fA-F]", "", clean).upper()
        if len(alnum) == 12:
            vendor = bytes.fromhex(alnum[:8]).decode("ascii", errors="ignore")
            if vendor.isalpha():
                return f"{vendor}:{alnum[8:]}"
        m = re.match(r"^([A-Za-z]{4})[:\-]?([0-9A-Fa-f]{8})$", clean)
        if m:
            return f"{m.group(1).upper()}:{m.group(2).upper()}"
        raise ValueError("Invalid GPON SN")
    hex_only = re.sub(r"[^0-9a-fA-F]", "", clean).lower()
    if len(hex_only) != 12:
        raise ValueError("Invalid MAC length")
    return ":".join(hex_only[i : i + 2] for i in range(0, 12, 2))


def _format_mac(val) -> str:
    if isinstance(val, bytes) and len(val) == 6:
        return ":".join(f"{b:02x}" for b in val)
    if isinstance(val, bytes):
        txt = val.decode("utf-8", errors="ignore")
        cleaned = re.sub(r"[^0-9a-fA-F]", "", txt).lower()
        if len(cleaned) == 12:
            return ":".join(cleaned[i : i + 2] for i in range(0, 12, 2))
    return ""


def _format_gpon_sn(val) -> str:
    if isinstance(val, bytes):
        if len(val) == 8:
            vendor = val[:4].decode("ascii", errors="ignore").upper()
            serial = val[4:].hex().upper()
            if vendor.isalpha():
                return f"{vendor}:{serial}"
        txt = val.decode("utf-8", errors="ignore").strip()
        try:
            return normalize_onu_id(txt, OLT_TYPE_GPON)
        except ValueError:
            return ""
    return ""


def _parse_dereg_time(val) -> str | None:
    if not isinstance(val, bytes):
        return None
    if len(val) in (8, 11):
        try:
            year, month, day, hour, minute, second = struct.unpack(">HBBBBB", val[:7])
            if 2000 <= year <= 2100 and 1 <= month <= 12 and 1 <= day <= 31:
                return f"{year:04d}-{month:02d}-{day:02d} {hour:02d}:{minute:02d}:{second:02d}"
        except Exception:
            pass
    txt = val.decode("utf-8", errors="ignore").strip()
    return txt if txt else None


async def find_onu_indices(
    host: str,
    ro_community: str,
    target_id: str,
    forced_ports: int = 0,
    olt_type: str = OLT_TYPE_EPON,
    olt_model: str = "",
    port: int = 161,
) -> dict | None:
    if olt_type == OLT_TYPE_GPON:
        sn_table = await _snmp_walk(host, ro_community, f"{GPON_BASE}.3.1.1.4", port=port)
        found_if = None
        for oid, val in sn_table.items():
            if _format_gpon_sn(val) == target_id:
                found_if = oid.split(".")[-1]
                break
        if not found_if:
            return None
        rx_col = 4
        rx_table = await _snmp_walk(host, ro_community, f"{GPON_BASE}.2.6.1.3", port=port)
        rx_suffix = ""
        for oid in rx_table:
            parts = oid.split(".")
            if len(parts) >= 2 and parts[-2] == found_if:
                rx_suffix = f"{parts[-2]}.{parts[-1]}"
                break
        if not rx_suffix:
            rx_suffix = f"{found_if}.1"
        if forced_ports > 0:
            uni_ports = list(range(1, forced_ports + 1))
        else:
            uni_table = await _snmp_walk(host, ro_community, f"{GPON_BASE}.4.1.1.7.{found_if}", port=port)
            uni_ports = sorted(int(oid.split(".")[-1]) for oid in uni_table) or [1]
        return {
            "mac": target_id,
            "olt_type": OLT_TYPE_GPON,
            "if_index": found_if,
            "rx_suffix": rx_suffix,
            "rx_col": rx_col,
            "uni_ports": uni_ports,
        }

    found_if = None
    mac_col = 3
    for col in (3, 76):
        mac_table = await _snmp_walk(host, ro_community, f"{EPON_BASE}.10.1.1.{col}", port=port)
        for oid, val in mac_table.items():
            if _format_mac(val) == target_id:
                found_if = oid.split(".")[-1]
                mac_col = col
                break
        if found_if:
            break
    if not found_if:
        return None
    status_col = 26 if mac_col == 76 else 22
    rx_col = 5 if mac_col == 76 else 4
    status_table = await _snmp_walk(host, ro_community, f"{EPON_BASE}.11.{status_col}", port=port)
    rx_suffix = ""
    for oid in status_table:
        parts = oid.split(".")
        if len(parts) >= 2 and parts[-2] == found_if:
            rx_suffix = f"{parts[-2]}.{parts[-1]}"
            break
    if not rx_suffix:
        rx_suffix = f"{found_if}.1"
    if forced_ports > 0:
        uni_ports = list(range(1, forced_ports + 1))
    else:
        uni_table = await _snmp_walk(host, ro_community, f"{EPON_BASE}.12.1.1.7.{found_if}", port=port)
        uni_ports = sorted(int(oid.split(".")[-1]) for oid in uni_table) or [1]
    return {
        "mac": target_id,
        "olt_type": OLT_TYPE_EPON,
        "if_index": found_if,
        "rx_suffix": rx_suffix,
        "status_col": status_col,
        "rx_col": rx_col,
        "uni_ports": uni_ports,
    }


async def poll_onu_data(
    host: str, ro_community: str, onu_cfg: dict, default_olt_type: str = OLT_TYPE_EPON, port: int = 161
) -> dict:
    if_index = onu_cfg["if_index"]
    rx_suffix = onu_cfg.get("rx_suffix") or onu_cfg.get("status_suffix") or f"{if_index}.1"
    uni_ports = onu_cfg.get("uni_ports", [1])
    olt_type = onu_cfg.get("olt_type", default_olt_type)

    if olt_type == OLT_TYPE_GPON:
        rx_col = onu_cfg.get("rx_col", 4)
        status_oid = f"{GPON_BASE}.3.1.1.8.{if_index}"
        rx_oid = f"{GPON_BASE}.2.6.1.{rx_col}.{rx_suffix}"
        oids = [(status_oid, b"\x05\x00"), (rx_oid, b"\x05\x00")]
        for p in uni_ports:
            oids.append((f"{GPON_BASE}.4.1.1.5.{if_index}.{p}", b"\x05\x00"))
            oids.append((f"{GPON_BASE}.4.1.1.7.{if_index}.{p}", b"\x05\x00"))
        err, resp = await _snmp_request(host, ro_community, 0xA0, oids, timeout=2.0, retries=1, port=port)
        if err != 0 or not resp:
            return {"online": False, "rx_power": None, "dereg_reason": "OLT недоступний", "dereg_time": None, "lan_ports": {}, "lan_links": {}}
        raw_status = resp.get(status_oid)
        online = raw_status in (1, 3, 5) if isinstance(raw_status, int) else False
        raw_rx = resp.get(rx_oid)
        rx_power = round(raw_rx / 10.0, 2) if (online and isinstance(raw_rx, int) and -450 <= raw_rx <= 50) else None
        lan_ports = {}
        lan_links = {}
        for p in uni_ports:
            a_val = resp.get(f"{GPON_BASE}.4.1.1.5.{if_index}.{p}")
            l_val = resp.get(f"{GPON_BASE}.4.1.1.7.{if_index}.{p}")
            lan_ports[p] = (a_val == 1) if isinstance(a_val, int) else None
            lan_links[p] = (l_val == 1) if (online and isinstance(l_val, int)) else False
        return {"online": online, "rx_power": rx_power, "dereg_reason": "В мережі" if online else "Офлайн", "dereg_time": None, "lan_ports": lan_ports, "lan_links": lan_links}

    status_col = onu_cfg.get("status_col", 22)
    rx_col = onu_cfg.get("rx_col", 4)
    status_oid = f"{EPON_BASE}.11.{status_col}.{rx_suffix}"
    rx_oid = f"{EPON_BASE}.10.1.1.{rx_col}.{if_index}"
    dereg_oid = f"{EPON_BASE}.11.1.1.11.{if_index}"
    time_oid = f"{EPON_BASE}.11.1.1.10.{if_index}"
    oids = [(status_oid, b"\x05\x00"), (rx_oid, b"\x05\x00"), (dereg_oid, b"\x05\x00"), (time_oid, b"\x05\x00")]
    for p in uni_ports:
        oids.append((f"{EPON_BASE}.12.1.1.5.{if_index}.{p}", b"\x05\x00"))
        oids.append((f"{EPON_BASE}.12.1.1.7.{if_index}.{p}", b"\x05\x00"))
    err, resp = await _snmp_request(host, ro_community, 0xA0, oids, timeout=2.0, retries=1, port=port)
    if err != 0 or not resp:
        return {"online": False, "rx_power": None, "dereg_reason": "OLT недоступний", "dereg_time": None, "lan_ports": {}, "lan_links": {}}
    raw_status = resp.get(status_oid)
    online = (raw_status == 3) if isinstance(raw_status, int) else False
    raw_rx = resp.get(rx_oid)
    rx_power = round(raw_rx / 10.0, 2) if (online and isinstance(raw_rx, int) and -450 <= raw_rx <= 50) else None
    raw_dereg = resp.get(dereg_oid)
    dereg_reason = DEREG_REASONS.get(raw_dereg, f"Код {raw_dereg}") if isinstance(raw_dereg, int) else ("В мережі" if online else "Невідомо")
    dereg_time = _parse_dereg_time(resp.get(time_oid))
    lan_ports = {}
    lan_links = {}
    for p in uni_ports:
        a_val = resp.get(f"{EPON_BASE}.12.1.1.5.{if_index}.{p}")
        l_val = resp.get(f"{EPON_BASE}.12.1.1.7.{if_index}.{p}")
        lan_ports[p] = (a_val == 1) if isinstance(a_val, int) else None
        lan_links[p] = (l_val == 1) if (online and isinstance(l_val, int)) else False
    return {"online": online, "rx_power": rx_power, "dereg_reason": dereg_reason, "dereg_time": dereg_time, "lan_ports": lan_ports, "lan_links": lan_links}


async def set_onu_lan_state(
    host: str, rw_community: str, if_index: str, port_num: int, enable: bool, olt_type: str = OLT_TYPE_EPON, port: int = 161
) -> bool:
    base = GPON_BASE if olt_type == OLT_TYPE_GPON else EPON_BASE
    branch = "4.1.1.5" if olt_type == OLT_TYPE_GPON else "12.1.1.5"
    oid = f"{base}.{branch}.{if_index}.{port_num}"
    err, _ = await _snmp_request(host, rw_community, 0xA3, [(oid, _ber_int(1 if enable else 2))], timeout=3.0, retries=1, port=port)
    return err == 0


async def reboot_onu(host: str, rw_community: str, if_index: str, olt_type: str = OLT_TYPE_EPON, port: int = 161) -> bool:
    oid = f"{GPON_BASE}.3.1.1.18.{if_index}" if olt_type == OLT_TYPE_GPON else f"{EPON_BASE}.10.1.1.29.{if_index}"
    err, _ = await _snmp_request(host, rw_community, 0xA3, [(oid, _ber_int(1))], timeout=3.0, retries=1, port=port)
    return err == 0
