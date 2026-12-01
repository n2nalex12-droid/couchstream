"""Network helpers: LAN IP, Tailscale IP detection, and UDP LAN discovery."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import socket
import subprocess
from dataclasses import dataclass
from typing import Dict, List, Optional

from .config import DISCOVERY_MAGIC, DISCOVERY_UDP_PORT


@dataclass
class NetworkInfo:
    hostname: str
    lan_ip: Optional[str]
    tailscale_ip: Optional[str]
    all_ips: List[str]


def _is_tailscale_ip(ip_str: str) -> bool:
    """Tailscale uses CGNAT range 100.64.0.0/10 (RFC 6598)."""
    try:
        addr = ipaddress.ip_address(ip_str)
        return addr in ipaddress.ip_network("100.64.0.0/10")
    except ValueError:
        return False


def _detect_tailscale_cli_ip() -> Optional[str]:
    """Query `tailscale ip -4` if Tailscale CLI is installed and running."""
    try:
        out = subprocess.check_output(
            ["tailscale", "ip", "-4"],
            stderr=subprocess.DEVNULL,
            timeout=1.5,
            text=True,
        ).strip()
        first_line = out.splitlines()[0].strip() if out else ""
        if first_line and _is_tailscale_ip(first_line):
            return first_line
    except Exception:
        pass
    return None


def _detect_primary_lan_ip() -> Optional[str]:
    """Detect primary outbound LAN IPv4 address without sending packets."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127.") and not _is_tailscale_ip(ip):
                return ip
    except Exception:
        pass
    return None


def detect_network_info() -> NetworkInfo:
    """Gather hostname, local LAN IP, and Tailscale IP (if active)."""
    hostname = socket.gethostname()
    ips: List[str] = []

    try:
        import netifaces  # type: ignore

        for iface in netifaces.interfaces():
            addrs = netifaces.ifaddresses(iface).get(netifaces.AF_INET, [])
            for item in addrs:
                ip = item.get("addr")
                if ip and not ip.startswith("127.") and ip not in ips:
                    ips.append(ip)
    except Exception:
        pass

    lan_ip = _detect_primary_lan_ip()
    if lan_ip and lan_ip not in ips:
        ips.insert(0, lan_ip)

    tailscale_ip = _detect_tailscale_cli_ip()
    if not tailscale_ip:
        for ip in ips:
            if _is_tailscale_ip(ip):
                tailscale_ip = ip
                break

    if not lan_ip:
        for ip in ips:
            if not _is_tailscale_ip(ip) and not ip.startswith("169.254."):
                lan_ip = ip
                break

    if tailscale_ip and tailscale_ip not in ips:
        ips.append(tailscale_ip)

    return NetworkInfo(
        hostname=hostname,
        lan_ip=lan_ip,
        tailscale_ip=tailscale_ip,
        all_ips=ips,
    )


class LanDiscoveryResponder(asyncio.DatagramProtocol):
    """Host-side UDP listener that responds to LAN discovery broadcasts."""

    def __init__(self, host_name: str, https_port: int, lan_ip: Optional[str]):
        self.host_name = host_name
        self.https_port = https_port
        self.lan_ip = lan_ip or "127.0.0.1"
        self.transport: Optional[asyncio.DatagramTransport] = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore

    def datagram_received(self, data: bytes, addr) -> None:
        if data.strip() == DISCOVERY_MAGIC and self.transport:
            payload = json.dumps(
                {
                    "app": "CouchStream",
                    "host_name": self.host_name,
                    "ip": self.lan_ip,
                    "port": self.https_port,
                }
            ).encode("utf-8")
            self.transport.sendto(payload, addr)


async def start_lan_discovery_responder(
    host_name: str,
    https_port: int,
    lan_ip: Optional[str],
    udp_port: int = DISCOVERY_UDP_PORT,
) -> Optional[asyncio.DatagramTransport]:
    """Start UDP discovery responder on the host (non-fatal if port busy)."""
    loop = asyncio.get_running_loop()
    try:
        transport, _ = await loop.create_datagram_endpoint(
            lambda: LanDiscoveryResponder(host_name, https_port, lan_ip),
            local_addr=("0.0.0.0", udp_port),
            allow_broadcast=True,
        )
        return transport
    except OSError:
        return None


def discover_lan_hosts(
    timeout: float = 1.5, udp_port: int = DISCOVERY_UDP_PORT
) -> List[Dict[str, object]]:
    """Client-side synchronous LAN discovery using UDP broadcast."""
    found: Dict[str, Dict[str, object]] = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.settimeout(timeout)
        sock.sendto(DISCOVERY_MAGIC, ("255.255.255.255", udp_port))
        # Also send to localhost for single-machine testing
        try:
            sock.sendto(DISCOVERY_MAGIC, ("127.0.0.1", udp_port))
        except OSError:
            pass

        while True:
            try:
                data, (sender_ip, _) = sock.recvfrom(2048)
                info = json.loads(data.decode("utf-8"))
                if info.get("app") == "CouchStream":
                    ip = info.get("ip") or sender_ip
                    key = f"{ip}:{info.get('port')}"
                    info["ip"] = ip
                    found[key] = info
            except socket.timeout:
                break
            except Exception:
                continue
    finally:
        sock.close()
    return list(found.values())
