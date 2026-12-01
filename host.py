#!/usr/bin/env python3
"""CouchStream Host — Run on your Windows or Bazzite Linux gaming PC."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

import uvicorn

from couchstream import __app_name__, __version__
from couchstream.abr import AdaptiveBitrateController
from couchstream.config import (
    DEFAULT_HTTPS_PORT,
    DEFAULT_PROFILE_INDEX,
    PIN_LENGTH,
    PROFILE_BY_NAME,
    QUALITY_PROFILES,
)
from couchstream.input_driver import TwoPlayerInputRouter, create_input_backend
from couchstream.network import detect_network_info
from couchstream.security import PairingManager, ensure_tls_certificate
from couchstream.signaling import HostServerState, create_host_app


def _print_banner(
    host_name: str,
    port: int,
    lan_ip: str | None,
    tailscale_ip: str | None,
    pin: str,
    fingerprint: str,
    video_backend: str,
    audio_backend: str,
    input_backend: str,
) -> None:
    try:
        from rich.console import Console
        from rich.panel import Panel

        console = Console()
        lines = [
            f"[bold cyan]{__app_name__} Host v{__version__}[/bold cyan]  ({host_name})",
            "",
            f"[bold green]PAIRING PIN:[/bold green]  [bold white on blue]  {pin[:3]} {pin[3:]}  [/bold white on blue]",
            "",
            f"[bold]Same Wi-Fi / LAN URL:[/bold]   https://{lan_ip or '127.0.0.1'}:{port}",
            f"[bold]Tailscale (CGNAT) URL:[/bold]  "
            + (
                f"https://{tailscale_ip}:{port}"
                if tailscale_ip
                else "[yellow]Not detected — start Tailscale for internet play[/yellow]"
            ),
            "",
            f"[dim]Video: {video_backend} | Audio: {audio_backend} | Input: {input_backend}[/dim]",
            f"[dim]TLS SHA-256: {fingerprint[:47]}...[/dim]",
        ]
        console.print(Panel("\n".join(lines), title="Ready to Stream (Up to 2 Players)", expand=False))
    except Exception:
        print("=" * 64)
        print(f"{__app_name__} Host v{__version__} ({host_name})")
        print(f"PAIRING PIN : {pin[:3]} {pin[3:]}")
        print(f"LAN URL     : https://{lan_ip or '127.0.0.1'}:{port}")
        print(f"Tailscale   : https://{tailscale_ip}:{port}" if tailscale_ip else "Tailscale   : Not detected")
        print(f"Backends    : Video={video_backend} | Audio={audio_backend} | Input={input_backend}")
        print("=" * 64)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="CouchStream Host Server")
    parser.add_argument("--port", type=int, default=DEFAULT_HTTPS_PORT, help="HTTPS port (default: 8443)")
    parser.add_argument("--pin", type=str, default=None, help="Optional fixed 6-digit PIN (auto-generated if omitted)")
    parser.add_argument(
        "--profile",
        type=str,
        default=QUALITY_PROFILES[DEFAULT_PROFILE_INDEX].name,
        choices=list(PROFILE_BY_NAME.keys()),
        help="Initial quality profile (default: low = 720p30 2.5 Mbps)",
    )
    parser.add_argument("--test-source", action="store_true", help="Use synthetic animated video & tone audio")
    parser.add_argument("--mock-input", action="store_true", help="Log inputs without injecting OS events")
    parser.add_argument("--cert-dir", type=str, default=None, help="Directory for auto-generated TLS certs")
    parser.add_argument("--log-level", type=str, default="warning", choices=["debug", "info", "warning", "error"])
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    if args.pin and not (args.pin.isdigit() and len(args.pin) == PIN_LENGTH):
        raise SystemExit(f"Error: --pin must be exactly {PIN_LENGTH} digits (got: {args.pin!r})")
    logging.basicConfig(level=getattr(logging, args.log_level.upper()))

    net = detect_network_info()
    cert_dir = Path(args.cert_dir) if args.cert_dir else (Path.home() / ".couchstream" / "certs")
    cert_path, key_path, fingerprint = ensure_tls_certificate(
        cert_dir=cert_dir,
        extra_ips=net.all_ips,
        hostname=net.hostname,
    )

    initial_idx = next(i for i, p in enumerate(QUALITY_PROFILES) if p.name == args.profile)
    abr = AdaptiveBitrateController(initial_index=initial_idx)
    pairing = PairingManager(pin=args.pin)
    backend = create_input_backend(force_mock=args.mock_input)
    router = TwoPlayerInputRouter(backend)

    state = HostServerState(
        host_name=net.hostname,
        pairing=pairing,
        abr=abr,
        input_router=router,
        test_source=args.test_source,
        https_port=args.port,
        lan_ip=net.lan_ip,
    )
    app = create_host_app(state)

    _print_banner(
        host_name=net.hostname,
        port=args.port,
        lan_ip=net.lan_ip,
        tailscale_ip=net.tailscale_ip,
        pin=pairing.pin,
        fingerprint=fingerprint,
        video_backend=state.video_source.backend_name,
        audio_backend=state.audio_source.backend_name,
        input_backend=backend.name,
    )

    uvicorn.run(
        app,
        host="0.0.0.0",
        port=args.port,
        ssl_certfile=str(cert_path),
        ssl_keyfile=str(key_path),
        log_level=args.log_level,
    )


if __name__ == "__main__":
    main()
