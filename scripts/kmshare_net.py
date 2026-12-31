#!/usr/bin/env python3
"""Networking, LAN discovery, fingerprint-keyed peer tracking, and pairing helpers for KMShare.

Security & reliability invariants:
- Authoritative peer identity is the SHA-256 TLS certificate fingerprint;
  MAC addresses are stored only as discovery metadata / hints.
- Pairing tokens (`kmshare1:...`) include `iat`, `exp`, and a one-time `jti`
  nonce checked against a private consumed-token store.
- Config/state directories are created mode 0700; symlinks are rejected.
- `config.toml` edits are locked with `flock`, validated with `tomllib`,
  backed up to `.bak`, and committed atomically.
"""

from __future__ import annotations

import base64
import concurrent.futures
import contextlib
import datetime
import fcntl
import ipaddress
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from pathlib import Path
from typing import Any

MAC_RE = re.compile(r"^([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$")
FP_RE = re.compile(r"^([0-9a-fA-F]{2}:){15,}[0-9a-fA-F]{2}$")
VIRTUAL_IFACE_PREFIXES = ("lo", "docker", "veth", "br-", "virbr", "tun", "tap", "tailscale", "wg")
PAIRING_PREFIX = "kmshare1:"
DEFAULT_TOKEN_TTL_SEC = 900  # 15 minutes
MAX_PROBE_HOSTS_PER_IFACE = 254


def _run(cmd: list[str], timeout: float = 3.0) -> tuple[int, str, str]:
    """Run a subprocess safely without shell interpolation."""
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
        return 127, "", str(exc)


def normalize_mac(mac: str) -> str:
    """Normalize a MAC address to lowercase colon-separated form, or '' if invalid."""
    text = (mac or "").strip().lower().replace("-", ":")
    if not MAC_RE.match(text) or text == "00:00:00:00:00:00":
        return ""
    return text


def normalize_fingerprint(fp: str) -> str:
    """Normalize a SHA-256 fingerprint to lowercase colon-separated hex, or ''."""
    text = (fp or "").strip().lower()
    return text if FP_RE.match(text) else ""


def kmshare_config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return Path(base) / "kmshare"


def kmshare_state_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return Path(base) / "kmshare"


def lan_mouse_config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return Path(base) / "lan-mouse"


def peers_file_path() -> Path:
    return kmshare_config_dir() / "peers.json"


def consumed_tokens_path() -> Path:
    return kmshare_state_dir() / "consumed-tokens.json"


def _ensure_not_symlink(path: Path) -> None:
    if path.is_symlink():
        raise PermissionError(f"Refusing to operate on symlink: {path}")


def _ensure_private_dir(path: Path) -> None:
    _ensure_not_symlink(path)
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    _ensure_not_symlink(path)
    os.chmod(path, 0o700)


@contextlib.contextmanager
def _file_lock(lock_path: Path):
    _ensure_private_dir(lock_path.parent)
    _ensure_not_symlink(lock_path)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _atomic_write_text(path: Path, text: str, mode: int = 0o600, backup: bool = False) -> None:
    _ensure_private_dir(path.parent)
    _ensure_not_symlink(path)
    if backup and path.exists():
        bak = path.with_suffix(path.suffix + ".bak")
        _ensure_not_symlink(bak)
        fd_bak, tmp_bak = tempfile.mkstemp(prefix=f".{bak.name}.", dir=str(path.parent))
        try:
            os.fchmod(fd_bak, mode)
            with os.fdopen(fd_bak, "w", encoding="utf-8") as h:
                h.write(path.read_text(encoding="utf-8"))
            os.replace(tmp_bak, bak)
        except Exception:
            try:
                os.unlink(tmp_bak)
            except OSError:
                pass
            raise

    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _atomic_write_json(path: Path, payload: dict[str, Any], mode: int = 0o600) -> None:
    text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    _atomic_write_text(path, text, mode=mode, backup=False)


def _is_virtual_iface(name: str) -> bool:
    return name.startswith(VIRTUAL_IFACE_PREFIXES)


def _is_wireless_iface(name: str) -> bool:
    return os.path.isdir(f"/sys/class/net/{name}/wireless")


def discover_interfaces(runner=_run) -> list[dict[str, Any]]:
    """Discover non-loopback network interfaces dynamically using `ip -j addr` or sysfs."""
    interfaces: list[dict[str, Any]] = []
    rc, out, _ = runner(["ip", "-j", "addr", "show"], 3.0)
    if rc == 0 and out.strip():
        try:
            raw_list = json.loads(out)
        except json.JSONDecodeError:
            raw_list = []
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            name = str(item.get("ifname", ""))
            if not name or name == "lo":
                continue
            flags = [str(f) for f in item.get("flags", [])]
            operstate = str(item.get("operstate", "UNKNOWN")).upper()
            mac = normalize_mac(str(item.get("address", "")))
            mtu = int(item.get("mtu", 0) or 0)
            ipv4_addrs: list[dict[str, Any]] = []
            ipv6_addrs: list[str] = []
            for addr_info in item.get("addr_info", []):
                if not isinstance(addr_info, dict):
                    continue
                family = addr_info.get("family")
                local = str(addr_info.get("local", ""))
                prefix = int(addr_info.get("prefixlen", 0) or 0)
                if family == "inet" and local:
                    try:
                        iface_net = ipaddress.IPv4Interface(f"{local}/{prefix}").network
                        net_cidr = str(iface_net)
                    except ValueError:
                        net_cidr = ""
                    ipv4_addrs.append({"ip": local, "prefix": prefix, "subnet": net_cidr})
                elif family == "inet6" and local:
                    ipv6_addrs.append(f"{local}/{prefix}")
            interfaces.append({
                "name": name,
                "type": "wireless" if _is_wireless_iface(name) else "wired",
                "virtual": _is_virtual_iface(name),
                "mac": mac,
                "mtu": mtu,
                "operstate": operstate,
                "up": "UP" in flags,
                "running": "LOWER_UP" in flags or "RUNNING" in flags or operstate == "UP",
                "ipv4": ipv4_addrs,
                "ipv6": ipv6_addrs,
            })
        return interfaces

    sys_net = Path("/sys/class/net")
    if sys_net.is_dir():
        for entry in sorted(sys_net.iterdir()):
            name = entry.name
            if name == "lo":
                continue
            mac = ""
            operstate = "UNKNOWN"
            mtu = 0
            try:
                mac = normalize_mac((entry / "address").read_text(encoding="utf-8").strip())
            except OSError:
                pass
            try:
                operstate = (entry / "operstate").read_text(encoding="utf-8").strip().upper()
            except OSError:
                pass
            try:
                mtu = int((entry / "mtu").read_text(encoding="utf-8").strip())
            except (OSError, ValueError):
                pass
            interfaces.append({
                "name": name,
                "type": "wireless" if _is_wireless_iface(name) else "wired",
                "virtual": _is_virtual_iface(name),
                "mac": mac,
                "mtu": mtu,
                "operstate": operstate,
                "up": operstate == "UP",
                "running": operstate == "UP",
                "ipv4": [],
                "ipv6": [],
            })
    return interfaces


def default_gateway(runner=_run) -> dict[str, str]:
    """Derive the default IPv4 gateway and its interface from the routing table."""
    rc, out, _ = runner(["ip", "-j", "route", "show", "default"], 3.0)
    if rc == 0 and out.strip():
        try:
            routes = json.loads(out)
            for route in routes:
                if isinstance(route, dict) and route.get("gateway"):
                    return {"gateway": str(route["gateway"]), "dev": str(route.get("dev", ""))}
        except json.JSONDecodeError:
            pass

    rc, out, _ = runner(["ip", "route"], 3.0)
    if rc == 0 and out:
        for line in out.splitlines():
            m = re.match(r"^default\s+via\s+(\S+)\s+dev\s+(\S+)", line.strip())
            if m:
                return {"gateway": m.group(1), "dev": m.group(2)}
    return {"gateway": "", "dev": ""}


def _wireless_link_info(iface: str, runner=_run) -> dict[str, Any]:
    if not shutil.which("iw"):
        return {"available": False}
    rc, out, _ = runner(["iw", "dev", iface, "link"], 2.0)
    if rc != 0 or "Not connected." in out:
        return {"available": True, "connected": False}
    ssid = ""
    signal_dbm = None
    tx_bitrate = ""
    for line in out.splitlines():
        s = line.strip()
        if s.startswith("SSID:"):
            ssid = s.split(":", 1)[1].strip()
        elif s.startswith("signal:"):
            m = re.search(r"(-?\d+)\s*dBm", s)
            if m:
                signal_dbm = int(m.group(1))
        elif s.startswith("tx bitrate:"):
            tx_bitrate = s.split(":", 1)[1].strip()
    return {"available": True, "connected": True, "ssid": ssid, "signalDbm": signal_dbm, "txBitrate": tx_bitrate}


def _nmcli_status(runner=_run) -> dict[str, Any]:
    if not shutil.which("nmcli"):
        return {"available": False, "devices": [], "activeConnections": []}
    devices: list[dict[str, str]] = []
    rc, out, _ = runner(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device", "status"], 2.0)
    if rc == 0:
        for line in out.splitlines():
            parts = line.split(":", 3)
            if len(parts) == 4:
                devices.append({"device": parts[0], "type": parts[1], "state": parts[2], "connection": parts[3]})
    active: list[dict[str, str]] = []
    rc2, out2, _ = runner(["nmcli", "-t", "-f", "NAME,TYPE,DEVICE", "connection", "show", "--active"], 2.0)
    if rc2 == 0:
        for line in out2.splitlines():
            parts = line.split(":", 2)
            if len(parts) == 3:
                active.append({"name": parts[0], "type": parts[1], "device": parts[2]})
    return {"available": True, "devices": devices, "activeConnections": active}


def _subnet_contains(cidr_str: str, ip_str: str) -> bool:
    try:
        return ipaddress.IPv4Address(ip_str) in ipaddress.IPv4Network(cidr_str, strict=False)
    except ValueError:
        return False


def diagnose_network(
    configured_subnet: str = "",
    check_connectivity: bool = False,
    runner=_run,
) -> dict[str, Any]:
    """Collect read-only diagnostics across wired and wireless interfaces."""
    ifaces = discover_interfaces(runner=runner)
    gw = default_gateway(runner=runner)
    nm = _nmcli_status(runner=runner)

    active_physical = [i for i in ifaces if not i["virtual"] and i["up"] and i["running"] and i["ipv4"]]
    wireless_links: dict[str, Any] = {}
    for i in ifaces:
        if i["type"] == "wireless" and not i["virtual"]:
            wireless_links[i["name"]] = _wireless_link_info(i["name"], runner=runner)

    local_ips = [addr["ip"] for i in active_physical for addr in i["ipv4"]]
    active_subnets: list[str] = []
    for i in active_physical:
        for addr in i["ipv4"]:
            if addr.get("subnet") and addr["subnet"] not in active_subnets:
                active_subnets.append(addr["subnet"])

    subnet_mismatch = False
    if configured_subnet and local_ips:
        subnet_mismatch = not any(_subnet_contains(configured_subnet, ip) for ip in local_ips)

    gateway_reachable = None
    dns_ok = None
    if check_connectivity:
        if gw["gateway"]:
            rc_gw, _, _ = runner(["ping", "-c", "2", "-W", "1", gw["gateway"]], 4.0)
            gateway_reachable = (rc_gw == 0)
        rc_dns, _, _ = runner(["getent", "hosts", "localhost"], 2.0)
        if rc_dns == 0:
            rc_ext, _, _ = runner(["getent", "hosts", "google.com"], 2.5)
            dns_ok = (rc_ext == 0)
        else:
            dns_ok = False

    primary_mac = ""
    if active_physical:
        primary_mac = active_physical[0].get("mac", "")
    else:
        for i in ifaces:
            if not i["virtual"] and i.get("mac"):
                primary_mac = i["mac"]
                break

    return {
        "interfaces": ifaces,
        "activePhysicalCount": len(active_physical),
        "primaryMac": primary_mac,
        "localIps": local_ips,
        "activeSubnets": active_subnets,
        "defaultGateway": gw,
        "wireless": wireless_links,
        "networkManager": nm,
        "configuredSubnet": configured_subnet,
        "subnetMismatch": subnet_mismatch,
        "gatewayReachable": gateway_reachable,
        "dnsOk": dns_ok,
    }


# ---- Certificate & Pairing Key --------------------------------------------

def find_certificate() -> Path | None:
    cfg_dir = lan_mouse_config_dir()
    data_dir = Path(os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")) / "lan-mouse"
    for candidate in (
        cfg_dir / "lan-mouse.pem",
        data_dir / "lan-mouse.pem",
        cfg_dir / "cert.pem",
        data_dir / "cert.pem",
    ):
        if candidate.is_symlink():
            continue
        if candidate.is_file():
            return candidate
    return None


def cert_fingerprint(cert_path: Path, runner=_run) -> str:
    if cert_path.is_symlink() or not cert_path.is_file():
        return ""
    rc, out, _ = runner(
        ["openssl", "x509", "-in", str(cert_path), "-noout", "-fingerprint", "-sha256"],
        3.0,
    )
    if rc != 0:
        return ""
    m = re.search(r"=([0-9A-Fa-f:]+)", out)
    return m.group(1).lower() if m else ""


def ensure_certificate(runner=_run) -> tuple[str, str]:
    """Ensure a one-time lan-mouse PEM cert/key exists (mode 0600) and return (path, fingerprint)."""
    existing = find_certificate()
    if existing is not None:
        _ensure_not_symlink(existing)
        try:
            os.chmod(existing, 0o600)
        except OSError:
            pass
        fp = cert_fingerprint(existing, runner=runner)
        if fp:
            return str(existing), fp

    cert_dir = lan_mouse_config_dir()
    _ensure_private_dir(cert_dir)
    cert_path = cert_dir / "lan-mouse.pem"
    _ensure_not_symlink(cert_path)

    fd, tmp_name = tempfile.mkstemp(prefix=".lan-mouse.pem.", dir=str(cert_dir))
    os.close(fd)
    try:
        rc, _, err = runner(
            [
                "openssl", "req", "-x509",
                "-newkey", "ec",
                "-pkeyopt", "ec_paramgen_curve:prime256v1",
                "-nodes",
                "-days", "3650",
                "-subj", "/CN=lan-mouse",
                "-keyout", tmp_name,
                "-out", tmp_name,
            ],
            5.0,
        )
        if rc != 0:
            raise RuntimeError(f"openssl failed: {err.strip()}")
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, cert_path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return str(cert_path), cert_fingerprint(cert_path, runner=runner)


def _valid_hostname(host: str) -> str:
    h = (host or "").strip()
    if not h or len(h) > 128:
        raise ValueError("Invalid hostname")
    if any(c.isspace() or c in ('"', "\\", "[", "]", "\x00") for c in h):
        raise ValueError("Hostname contains forbidden characters")
    return h


def build_pairing_key(
    hostname: str,
    port: int,
    fingerprint: str,
    mac: str,
    ips: list[str] | None = None,
    ttl_sec: int = DEFAULT_TOKEN_TTL_SEC,
    now: int | None = None,
) -> str:
    """Encode local identity + expiry + nonce into a `kmshare1:...` pairing key."""
    fp = normalize_fingerprint(fingerprint)
    if not fp:
        raise ValueError("Certificate fingerprint is required to build a pairing key")
    norm_mac = normalize_mac(mac) if mac else ""
    clean_host = _valid_hostname(hostname)
    if not (1 <= int(port) <= 65535):
        raise ValueError("Port must be 1-65535")

    clean_ips: list[str] = []
    for ip in (ips or []):
        try:
            clean_ips.append(str(ipaddress.IPv4Address(str(ip).strip())))
        except ValueError:
            continue

    issued = int(now if now is not None else time.time())
    expires = issued + max(60, int(ttl_sec))
    payload = {
        "v": 1,
        "iat": issued,
        "exp": expires,
        "jti": secrets.token_urlsafe(12),
        "mac": norm_mac,
        "host": clean_host,
        "port": int(port),
        "fp": fp,
        "ips": clean_ips[:8],
    }
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    encoded = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return PAIRING_PREFIX + encoded


def parse_pairing_key(token: str, check_expiry: bool = True, now: int | None = None) -> dict[str, Any]:
    """Decode and strictly validate a `kmshare1:...` pairing key."""
    text = (token or "").strip()
    if not text.startswith(PAIRING_PREFIX):
        raise ValueError("Invalid pairing key (expected kmshare1:...)")
    b64 = text[len(PAIRING_PREFIX):].strip()
    if not b64:
        raise ValueError("Empty pairing key")
    padding = "=" * ((4 - len(b64) % 4) % 4)
    try:
        raw = base64.urlsafe_b64decode(b64 + padding)
        data = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise ValueError(f"Malformed pairing key: {exc}") from exc

    if not isinstance(data, dict) or data.get("v") != 1:
        raise ValueError("Unsupported pairing key version")

    host = _valid_hostname(str(data.get("host", "")))

    try:
        port = int(data.get("port", 4242))
    except (TypeError, ValueError) as exc:
        raise ValueError("Invalid port in pairing key") from exc
    if not (1 <= port <= 65535):
        raise ValueError("Port out of range in pairing key")

    fp = normalize_fingerprint(str(data.get("fp", "")))
    if not fp:
        raise ValueError("Invalid SHA-256 fingerprint in pairing key")

    jti = str(data.get("jti", "")).strip()
    if not jti or len(jti) > 64 or any(c.isspace() for c in jti):
        raise ValueError("Missing or invalid pairing nonce (jti)")

    try:
        iat = int(data.get("iat", 0))
        exp = int(data.get("exp", 0))
    except (TypeError, ValueError) as exc:
        raise ValueError("Invalid pairing timestamps") from exc
    if iat <= 0 or exp <= iat:
        raise ValueError("Invalid pairing token lifetime")

    cur_time = int(now if now is not None else time.time())
    if check_expiry and cur_time > exp:
        raise ValueError("Pairing key has expired; generate a fresh key on the other device")

    mac_raw = str(data.get("mac", "")).strip()
    mac = normalize_mac(mac_raw) if mac_raw else ""

    ips: list[str] = []
    raw_ips = data.get("ips", [])
    if isinstance(raw_ips, list):
        for ip in raw_ips[:8]:
            try:
                ips.append(str(ipaddress.IPv4Address(str(ip).strip())))
            except ValueError:
                continue

    return {
        "v": 1,
        "iat": iat,
        "exp": exp,
        "jti": jti,
        "mac": mac,
        "host": host,
        "port": port,
        "fp": fp,
        "ips": ips,
    }


def consume_pairing_nonce(
    jti: str,
    exp: int,
    state_path: Path | None = None,
    now: int | None = None,
) -> None:
    """Record a pairing nonce as consumed; raises ValueError on replay."""
    target = state_path or consumed_tokens_path()
    cur_time = int(now if now is not None else time.time())
    with _file_lock(target.parent / f".{target.name}.lock"):
        tokens: dict[str, int] = {}
        if target.exists() and not target.is_symlink():
            try:
                raw = json.loads(target.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    tokens = {
                        str(k): int(v)
                        for k, v in raw.get("tokens", {}).items()
                        if isinstance(v, (int, float)) and int(v) >= cur_time
                    }
            except Exception:
                tokens = {}
        if jti in tokens:
            raise ValueError("Pairing key has already been used (replay rejected)")
        tokens[jti] = int(exp)
        _atomic_write_json(target, {"schema": 1, "tokens": tokens}, mode=0o600)


# ---- Fingerprint-Keyed Peer Registry (with v1 MAC -> v2 Migration) ----------

def _migrate_v1_peers(raw_peers: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Migrate v1 MAC-keyed peers to v2 fingerprint-keyed records without discarding legacy entries."""
    migrated: dict[str, dict[str, Any]] = {}
    for key, rec in raw_peers.items():
        if not isinstance(rec, dict):
            continue
        fp = normalize_fingerprint(str(rec.get("fingerprint", "")))
        mac = normalize_mac(str(rec.get("mac", "") or key))
        known_macs: list[str] = []
        for m in list(rec.get("knownMacs", [])) + ([mac] if mac else []):
            nm = normalize_mac(str(m))
            if nm and nm not in known_macs:
                known_macs.append(nm)

        if fp:
            existing = migrated.get(fp)
            if existing:
                for nm in known_macs:
                    if nm not in existing["knownMacs"]:
                        existing["knownMacs"].append(nm)
                continue
            migrated[fp] = {
                "fingerprint": fp,
                "hostname": str(rec.get("hostname", "")),
                "port": int(rec.get("port", 4242) or 4242),
                "position": str(rec.get("position", "left") or "left"),
                "knownMacs": known_macs,
                "ips": list(rec.get("ips", [])),
                "lastSeen": str(rec.get("lastSeen", "")),
            }
        elif mac:
            # Preserve unverified legacy MAC-only entry without auto-authorizing it.
            legacy_key = f"unverified:{mac}"
            migrated[legacy_key] = {
                "fingerprint": "",
                "hostname": str(rec.get("hostname", "")),
                "port": int(rec.get("port", 4242) or 4242),
                "position": str(rec.get("position", "left") or "left"),
                "knownMacs": known_macs,
                "ips": list(rec.get("ips", [])),
                "lastSeen": str(rec.get("lastSeen", "")),
            }
    return migrated


def load_peers(path: Path | None = None) -> dict[str, dict[str, Any]]:
    target = path or peers_file_path()
    if target.is_symlink() or not target.is_file():
        return {}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        schema = int(data.get("schema", 1))
        raw_peers = data.get("peers", {})
        if not isinstance(raw_peers, dict):
            return {}
        if schema < 2:
            migrated = _migrate_v1_peers(raw_peers)
            return migrated
        out: dict[str, dict[str, Any]] = {}
        for k, v in raw_peers.items():
            if not isinstance(v, dict):
                continue
            fp = normalize_fingerprint(str(v.get("fingerprint", "") or k))
            if fp:
                out[fp] = v
            elif k.startswith("unverified:"):
                out[k] = v
        return out
    except Exception:
        return {}


def save_peers(peers: dict[str, dict[str, Any]], path: Path | None = None) -> None:
    target = path or peers_file_path()
    with _file_lock(target.parent / f".{target.name}.lock"):
        _atomic_write_json(target, {"schema": 2, "peers": peers}, mode=0o600)


def upsert_peer(
    fingerprint: str,
    hostname: str,
    port: int,
    position: str,
    mac: str = "",
    ips: list[str] | None = None,
    path: Path | None = None,
) -> dict[str, Any]:
    """Register or update a peer keyed by SHA-256 fingerprint (or unverified MAC fallback)."""
    fp = normalize_fingerprint(fingerprint)
    norm_mac = normalize_mac(mac) if mac else ""
    if not fp and not norm_mac:
        raise ValueError("A valid SHA-256 fingerprint or MAC address is required")

    target = path or peers_file_path()
    with _file_lock(target.parent / f".{target.name}.lock"):
        peers = load_peers(target)
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        clean_ips: list[str] = []
        for ip in (ips or []):
            try:
                s = str(ipaddress.IPv4Address(str(ip).strip()))
                if s not in clean_ips:
                    clean_ips.append(s)
            except ValueError:
                continue

        key = fp if fp else f"unverified:{norm_mac}"
        existing = peers.get(key, {})
        known_macs = list(existing.get("knownMacs", []))
        if norm_mac and norm_mac not in known_macs:
            known_macs.append(norm_mac)

        record = {
            "fingerprint": fp,
            "hostname": hostname.strip()[:128],
            "port": int(port),
            "position": position,
            "knownMacs": known_macs[:16],
            "ips": clean_ips[:16] if clean_ips else list(existing.get("ips", [])),
            "lastSeen": now,
        }
        peers[key] = record
        _atomic_write_json(target, {"schema": 2, "peers": peers}, mode=0o600)
        return record


# ---- Locked, Validated, Atomic lan-mouse config.toml Helpers ---------------

def _toml_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _authorized_fingerprints_in_config(cfg_path: Path) -> set[str]:
    if cfg_path.is_symlink() or not cfg_path.is_file():
        return set()
    try:
        data = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
    except Exception:
        return set()
    raw = data.get("authorized_fingerprints", {})
    if not isinstance(raw, dict):
        return set()
    return {normalize_fingerprint(str(k)) for k in raw.keys() if normalize_fingerprint(str(k))}


def _replace_ips_key_in_block(block: str, new_ip: str) -> str:
    """Replace an `ips = [...]` assignment (single or multi-line) inside a [[clients]] block."""
    new_line = f'ips = ["{new_ip}"]'
    m = re.search(r"(?m)^ips\s*=\s*\[", block)
    if not m:
        return block.rstrip() + f"\n{new_line}\n"
    start = m.start()
    pos = m.end() - 1
    depth = 0
    in_str = False
    escaped = False
    end = len(block)
    while pos < len(block):
        ch = block[pos]
        if escaped:
            escaped = False
        elif ch == "\\" and in_str:
            escaped = True
        elif ch == '"':
            in_str = not in_str
        elif not in_str:
            if ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0:
                    end = pos + 1
                    break
        pos += 1
    return block[:start] + new_line + block[end:]


def _update_config_client_ips(cfg_path: Path, hostname: str, old_ips: list[str], new_ip: str) -> bool:
    """Safely update a client's `ips = [...]` in config.toml using parsed TOML matching + atomic write."""
    if cfg_path.is_symlink() or not cfg_path.is_file():
        return False
    try:
        ipaddress.IPv4Address(new_ip)
    except ValueError:
        return False

    with _file_lock(cfg_path.parent / f".{cfg_path.name}.lock"):
        raw_text = cfg_path.read_text(encoding="utf-8")
        try:
            parsed = tomllib.loads(raw_text)
        except Exception:
            return False

        clients = parsed.get("clients", [])
        if not isinstance(clients, list):
            return False

        old_ip_set = {str(x) for x in old_ips if x}
        target_indices: set[int] = set()
        for idx, c in enumerate(clients):
            if not isinstance(c, dict):
                continue
            c_host = str(c.get("hostname", ""))
            c_ips = {str(x) for x in (c.get("ips") or [])}
            if (hostname and c_host == hostname) or bool(old_ip_set & c_ips):
                target_indices.add(idx)

        if not target_indices:
            return False

        parts = re.split(r"(?m)^(?=\[\[clients\]\])", raw_text)
        out_parts: list[str] = []
        client_idx = -1
        changed = False
        for part in parts:
            if part.startswith("[[clients]]"):
                client_idx += 1
                if client_idx in target_indices:
                    part = _replace_ips_key_in_block(part, new_ip)
                    changed = True
            out_parts.append(part)

        if not changed:
            return False

        new_text = "".join(out_parts)
        tomllib.loads(new_text)  # Validate TOML before replacing
        _atomic_write_text(cfg_path, new_text, mode=0o600, backup=True)
        return True


def upsert_client_config(cfg_path: Path, host: str, port: int, pos: str, ips: list[str]) -> None:
    """Add or update a [[clients]] entry in config.toml atomically, avoiding duplicates."""
    _ensure_private_dir(cfg_path.parent)
    with _file_lock(cfg_path.parent / f".{cfg_path.name}.lock"):
        raw_text = cfg_path.read_text(encoding="utf-8") if cfg_path.is_file() else ""
        if raw_text.strip():
            tomllib.loads(raw_text)

        quoted_ips = ", ".join(f'"{_toml_escape(ip)}"' for ip in ips if ip)
        block_lines = [
            "[[clients]]",
            f'hostname = "{_toml_escape(host)}"',
            f"port = {int(port)}",
            f'position = "{_toml_escape(pos)}"',
            "activate_on_startup = true",
        ]
        if quoted_ips:
            block_lines.append(f"ips = [{quoted_ips}]")
        new_block = "\n".join(block_lines) + "\n"

        parts = re.split(r"(?m)^(?=\[\[clients\]\])", raw_text) if raw_text else []
        out_parts: list[str] = []
        replaced = False
        for part in parts:
            if part.startswith("[[clients]]"):
                try:
                    sub = tomllib.loads(part).get("clients", [{}])[0]
                    if str(sub.get("hostname", "")) == host:
                        if not replaced:
                            out_parts.append(new_block)
                            replaced = True
                        continue
                except Exception:
                    pass
            out_parts.append(part)

        if not replaced:
            if out_parts and not out_parts[-1].endswith("\n\n"):
                out_parts.append("\n")
            out_parts.append(new_block)

        new_text = "".join(out_parts).lstrip("\n")
        tomllib.loads(new_text)
        _atomic_write_text(cfg_path, new_text, mode=0o600, backup=True)


def authorize_key_config(cfg_path: Path, desc: str, fp: str) -> None:
    """Safely add/update [authorized_fingerprints] in config.toml atomically."""
    _ensure_private_dir(cfg_path.parent)
    fp_norm = normalize_fingerprint(fp)
    if not fp_norm:
        raise ValueError("Invalid SHA-256 fingerprint")
    with _file_lock(cfg_path.parent / f".{cfg_path.name}.lock"):
        content = cfg_path.read_text(encoding="utf-8") if cfg_path.is_file() else ""
        if content.strip():
            tomllib.loads(content)

        entry = f'"{fp_norm}" = "{_toml_escape(desc)}"'
        if "[authorized_fingerprints]" in content:
            lines = content.splitlines()
            out: list[str] = []
            inserted = False
            in_sec = False
            for line in lines:
                stripped = line.strip()
                if stripped.startswith("["):
                    if in_sec and not inserted:
                        out.append(entry)
                        inserted = True
                    in_sec = (stripped == "[authorized_fingerprints]")
                elif in_sec and stripped.lower().startswith(f'"{fp_norm}"'):
                    out.append(entry)
                    inserted = True
                    continue
                out.append(line)
            if not inserted:
                out.append(entry)
            new_text = "\n".join(out).lstrip("\n").rstrip() + "\n"
        else:
            new_text = (content.rstrip() + f"\n\n[authorized_fingerprints]\n{entry}\n").lstrip("\n")

        tomllib.loads(new_text)
        _atomic_write_text(cfg_path, new_text, mode=0o600, backup=True)


# ---- LAN Scanning (mDNS + Neighbor Fallback, Bounded & Cancellable) --------

def _probe_udp_host(ip: str, port: int) -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.settimeout(0.05)
        sock.sendto(b"KMSHARE_PROBE", (ip, port))
    except OSError:
        pass
    finally:
        sock.close()


def _discover_mdns(runner=_run) -> dict[str, str]:
    """Query Avahi for `_lan-mouse._tcp` services; returns {ip: hostname}."""
    if not shutil.which("avahi-browse"):
        return {}
    rc, out, _ = runner(["avahi-browse", "-ptr", "_lan-mouse._tcp"], 1.5)
    if rc != 0 or not out:
        return {}
    found: dict[str, str] = {}
    for line in out.splitlines():
        if not line.startswith("="):
            continue
        parts = line.split(";")
        if len(parts) >= 8:
            host = parts[6].strip()
            ip = parts[7].strip()
            try:
                ipaddress.IPv4Address(ip)
                found[ip] = host[:128]
            except ValueError:
                continue
    return found


def _read_neighbors(runner=_run) -> list[dict[str, str]]:
    neighbors: list[dict[str, str]] = []
    rc, out, _ = runner(["ip", "-j", "neigh", "show"], 2.0)
    if rc == 0 and out.strip():
        try:
            raw = json.loads(out)
            for entry in raw:
                if not isinstance(entry, dict):
                    continue
                ip = str(entry.get("dst", ""))
                mac = normalize_mac(str(entry.get("lladdr", "")))
                dev = str(entry.get("dev", ""))
                states = entry.get("state", [])
                state_str = ",".join(str(s) for s in states) if isinstance(states, list) else str(states)
                if not ip or not mac or "FAILED" in state_str or "INCOMPLETE" in state_str:
                    continue
                try:
                    ipaddress.IPv4Address(ip)
                except ValueError:
                    continue
                neighbors.append({"ip": ip, "mac": mac, "interface": dev, "state": state_str or "REACHABLE"})
            return neighbors
        except json.JSONDecodeError:
            pass

    arp_path = Path("/proc/net/arp")
    if arp_path.is_file():
        for line in arp_path.read_text(encoding="utf-8").splitlines()[1:]:
            cols = line.split()
            if len(cols) >= 6:
                ip, _, flags, mac_raw, _, dev = cols[:6]
                mac = normalize_mac(mac_raw)
                if mac and flags != "0x0":
                    neighbors.append({"ip": ip, "mac": mac, "interface": dev, "state": "ARP"})
    return neighbors


def _resolve_hostname(ip: str) -> str:
    try:
        host, _, _ = socket.gethostbyaddr(ip)
        return host[:128]
    except (OSError, socket.herror):
        return ""


def _find_peer_by_mac(peers: dict[str, dict[str, Any]], mac: str) -> tuple[str, dict[str, Any]] | tuple[None, None]:
    for key, rec in peers.items():
        if mac in rec.get("knownMacs", []):
            return key, rec
    return None, None


def scan_lan(
    port: int = 4242,
    peers_path: Path | None = None,
    cfg_path: Path | None = None,
    daemon_running: bool = False,
    probe: bool = True,
    max_hosts: int = 512,
    deadline_sec: float = 4.0,
    cancel_event: threading.Event | None = None,
    runner=_run,
) -> dict[str, Any]:
    """Scan active LAN subnets with bounds/cancellation and fingerprint-verified IP sync."""
    start_time = time.monotonic()
    deadline = start_time + max(0.5, float(deadline_sec))
    cancelled = bool(cancel_event and cancel_event.is_set())
    truncated = False

    ifaces = discover_interfaces(runner=runner)
    active_ifaces = [i for i in ifaces if not i["virtual"] and i["up"] and i["running"] and i["ipv4"]]

    probe_targets: list[str] = []
    own_ips: set[str] = set()
    for iface in active_ifaces:
        for addr in iface["ipv4"]:
            ip_str = addr["ip"]
            own_ips.add(ip_str)
            prefix = int(addr.get("prefix", 24) or 24)
            effective_prefix = max(prefix, 24)
            if prefix < 24:
                truncated = True
            try:
                net = ipaddress.IPv4Network(f"{ip_str}/{effective_prefix}", strict=False)
                count = 0
                for host in net.hosts():
                    if count >= MAX_PROBE_HOSTS_PER_IFACE:
                        truncated = True
                        break
                    h_str = str(host)
                    if h_str != ip_str:
                        probe_targets.append(h_str)
                        count += 1
            except ValueError:
                continue

    if len(probe_targets) > max_hosts:
        probe_targets = probe_targets[:max_hosts]
        truncated = True

    if probe and probe_targets and not (cancel_event and cancel_event.is_set()):
        with concurrent.futures.ThreadPoolExecutor(max_workers=64) as pool:
            futures = [pool.submit(_probe_udp_host, ip, port) for ip in probe_targets]
            rem = max(0.1, deadline - time.monotonic())
            try:
                for _ in concurrent.futures.as_completed(futures, timeout=rem):
                    if cancel_event and cancel_event.is_set():
                        cancelled = True
                        break
            except concurrent.futures.TimeoutError:
                truncated = True

    mdns_hosts = _discover_mdns(runner=runner) if not cancelled else {}
    neighbors = _read_neighbors(runner=runner) if not cancelled else []

    peers = load_peers(peers_path)
    config_file = cfg_path or (lan_mouse_config_dir() / "config.toml")
    authorized_fps = _authorized_fingerprints_in_config(config_file)

    ips_to_resolve = [n["ip"] for n in neighbors if n["ip"] not in own_ips and n["ip"] not in mdns_hosts]
    resolved_names: dict[str, str] = {}
    if ips_to_resolve and not cancelled and time.monotonic() < deadline:
        with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
            future_map = {pool.submit(_resolve_hostname, ip): ip for ip in ips_to_resolve[:64]}
            rem = max(0.1, min(1.5, deadline - time.monotonic()))
            try:
                for fut in concurrent.futures.as_completed(future_map, timeout=rem):
                    if cancel_event and cancel_event.is_set():
                        cancelled = True
                        break
                    ip = future_map[fut]
                    try:
                        resolved_names[ip] = fut.result()
                    except Exception:
                        resolved_names[ip] = ""
            except concurrent.futures.TimeoutError:
                for fut in future_map:
                    fut.cancel()

    synced_peers: list[dict[str, Any]] = []
    discovered: list[dict[str, Any]] = []
    seen_ips: set[str] = set()
    peers_modified = False
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()

    for n in neighbors:
        ip = n["ip"]
        mac = n["mac"]
        if ip in own_ips or ip in seen_ips:
            continue
        seen_ips.add(ip)

        is_mdns_service = ip in mdns_hosts
        peer_key, known = _find_peer_by_mac(peers, mac)
        fp = normalize_fingerprint(known.get("fingerprint", "")) if known else ""
        fp_verified = bool(fp and fp in authorized_fps)

        ip_changed = False
        prev_ips: list[str] = []
        sync_skipped_reason = ""
        if known is not None:
            prev_ips = list(known.get("ips", []))
            if not prev_ips or prev_ips[0] != ip:
                ip_changed = True
                if fp_verified:
                    new_ips = [ip] + [p for p in prev_ips if p != ip]
                    known["ips"] = new_ips[:16]
                    known["lastSeen"] = now
                    peers_modified = True
                    _sync_lan_mouse_ip(config_file, known.get("hostname", ""), prev_ips, ip, daemon_running, runner=runner)
                    synced_peers.append({
                        "fingerprint": fp,
                        "mac": mac,
                        "hostname": known.get("hostname", ""),
                        "oldIps": prev_ips,
                        "newIp": ip,
                    })
                else:
                    sync_skipped_reason = "unverified_fingerprint"
            else:
                known["lastSeen"] = now
                peers_modified = True

        # Only classify as a KMShare/lan-mouse peer when mDNS confirms _lan-mouse._tcp
        # or it matches a fingerprint-verified paired peer.
        is_kmshare_peer = is_mdns_service or fp_verified
        discovered.append({
            "ip": ip,
            "mac": mac,
            "interface": n["interface"],
            "state": n["state"],
            "hostname": (known.get("hostname") if known else "") or mdns_hosts.get(ip, "") or resolved_names.get(ip, ""),
            "discoverySource": "mdns" if is_mdns_service else "neighbor",
            "isKnownPeer": fp_verified,
            "isKmsharePeer": is_kmshare_peer,
            "fingerprint": fp,
            "ipChanged": ip_changed,
            "syncSkippedReason": sync_skipped_reason,
            "previousIps": prev_ips,
        })

    if peers_modified:
        save_peers(peers, peers_path)

    return {
        "scannedAt": now,
        "port": port,
        "activeInterfaces": [i["name"] for i in active_ifaces],
        "truncated": truncated,
        "cancelled": cancelled,
        "discovered": discovered,
        "syncedPeers": synced_peers,
    }


def _sync_lan_mouse_ip(
    cfg_path: Path,
    hostname: str,
    old_ips: list[str],
    new_ip: str,
    daemon_running: bool,
    runner=_run,
) -> None:
    if daemon_running and shutil.which("lan-mouse"):
        rc, out, _ = runner(["lan-mouse", "cli", "list"], 2.0)
        if rc == 0:
            for line in out.splitlines():
                m = re.match(r"^\s*(\d+)\s*:\s*([^:\s]+)", line)
                if m and hostname and m.group(2) == hostname:
                    cid = m.group(1)
                    runner(["lan-mouse", "cli", "set-ips", cid, new_ip], 2.0)
                    runner(["lan-mouse", "cli", "save-config"], 2.0)
                    return
    _update_config_client_ips(cfg_path, hostname, old_ips, new_ip)


# ---- CLI entrypoint --------------------------------------------------------

def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("Usage: kmshare_net.py <diagnose|ensure-key|build-key|parse-key|scan> ...", file=sys.stderr)
        return 2

    cancel_event = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: cancel_event.set())

    cmd = argv[1]
    if cmd == "diagnose":
        subnet = argv[2] if len(argv) > 2 else ""
        check_conn = "--connectivity" in argv[3:]
        print(json.dumps(diagnose_network(configured_subnet=subnet, check_connectivity=check_conn)))
        return 0

    if cmd == "ensure-key":
        cert_path, fp = ensure_certificate()
        print(json.dumps({"certPath": cert_path, "fingerprint": fp}))
        return 0

    if cmd == "build-key":
        if len(argv) < 6:
            return 2
        host, port, fp, mac = argv[2], int(argv[3]), argv[4], argv[5]
        ips = [x for x in argv[6].split(",") if x] if len(argv) > 6 else []
        print(build_pairing_key(host, port, fp, mac, ips))
        return 0

    if cmd == "parse-key":
        if len(argv) < 3:
            return 2
        print(json.dumps(parse_pairing_key(argv[2])))
        return 0

    if cmd == "scan":
        port = int(argv[2]) if len(argv) > 2 else 4242
        daemon_up = "--daemon-up" in argv[3:]
        print(json.dumps(scan_lan(port=port, daemon_running=daemon_up, cancel_event=cancel_event)))
        return 0

    print(f"Unknown command: {cmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
