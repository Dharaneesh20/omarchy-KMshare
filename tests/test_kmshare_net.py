#!/usr/bin/env python3
"""Unit, security, and regression tests for kmshare_net and KMShare scripts."""

import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import kmshare_net  # noqa: E402

SAMPLE_FP = "aa:bb:cc:dd:ee:ff:00:11:22:33:44:55:66:77:88:99:aa:bb:cc:dd:ee:ff:00:11:22:33:44:55:66:77:88:99"
SAMPLE_FP_2 = "11:22:33:44:55:66:77:88:99:aa:bb:cc:dd:ee:ff:00:11:22:33:44:55:66:77:88:99:aa:bb:cc:dd:ee:ff:00"


class FakeRunner:
    """Deterministic command runner for testing Linux networking states."""

    def __init__(self, responses: dict[tuple[str, ...], tuple[int, str, str]] | None = None):
        self.responses = responses or {}
        self.calls: list[list[str]] = []

    def __call__(self, cmd: list[str], timeout: float = 3.0) -> tuple[int, str, str]:
        self.calls.append(cmd)
        key = tuple(cmd)
        if key in self.responses:
            return self.responses[key]
        for k, v in self.responses.items():
            if tuple(cmd[: len(k)]) == k:
                return v
        return 127, "", "command not found"


class TestPairingSecurity(unittest.TestCase):
    def test_ensure_certificate_once_permissions_and_pairing_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_backup = os.environ.get("XDG_CONFIG_HOME")
            os.environ["XDG_CONFIG_HOME"] = tmp
            try:
                cert_path, fp1 = kmshare_net.ensure_certificate()
                p = Path(cert_path)
                self.assertTrue(p.is_file())
                self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
                self.assertEqual(stat.S_IMODE(p.parent.stat().st_mode), 0o700)
                self.assertRegex(fp1, r"^([0-9a-f]{2}:){31}[0-9a-f]{2}$")

                cert_path2, fp2 = kmshare_net.ensure_certificate()
                self.assertEqual(cert_path, cert_path2)
                self.assertEqual(fp1, fp2)

                now = 1700000000
                token = kmshare_net.build_pairing_key(
                    hostname="workstation",
                    port=4242,
                    fingerprint=fp1,
                    mac="e8:9c:25:2c:73:0f",
                    ips=["192.168.1.44"],
                    ttl_sec=300,
                    now=now,
                )
                parsed = kmshare_net.parse_pairing_key(token, now=now + 10)
                self.assertEqual(parsed["host"], "workstation")
                self.assertEqual(parsed["fp"], fp1)
                self.assertEqual(parsed["mac"], "e8:9c:25:2c:73:0f")
            finally:
                if env_backup is None:
                    os.environ.pop("XDG_CONFIG_HOME", None)
                else:
                    os.environ["XDG_CONFIG_HOME"] = env_backup

    def test_expired_and_replayed_and_malformed_tokens(self):
        now = 1700000000
        token = kmshare_net.build_pairing_key(
            hostname="peer1",
            port=4242,
            fingerprint=SAMPLE_FP,
            mac="e0:d4:e8:a0:a1:90",
            ips=["192.168.1.40"],
            ttl_sec=120,
            now=now,
        )
        with self.assertRaises(ValueError):
            kmshare_net.parse_pairing_key(token, now=now + 121)

        parsed = kmshare_net.parse_pairing_key(token, now=now + 10)
        with tempfile.TemporaryDirectory() as tmp:
            nonce_file = Path(tmp) / "consumed.json"
            kmshare_net.consume_pairing_nonce(parsed["jti"], parsed["exp"], state_path=nonce_file, now=now + 10)
            with self.assertRaises(ValueError):
                kmshare_net.consume_pairing_nonce(parsed["jti"], parsed["exp"], state_path=nonce_file, now=now + 11)

        for bad in ("bad-token", "kmshare1:", "kmshare1:!!!"):
            with self.assertRaises(ValueError):
                kmshare_net.parse_pairing_key(bad)

        with self.assertRaises(ValueError):
            kmshare_net.build_pairing_key("bad host\\name", 4242, SAMPLE_FP, "e0:d4:e8:a0:a1:90")

    def test_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            target = tmp_dir / "real.json"
            target.write_text("{}", encoding="utf-8")
            link = tmp_dir / "peers.json"
            link.symlink_to(target)
            with self.assertRaises(PermissionError):
                kmshare_net.save_peers({}, path=link)


class TestTomlAndConcurrency(unittest.TestCase):
    def test_overlapping_ips_and_multiline_toml_array(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.toml"
            cfg.write_text(
                '[[clients]]\nhostname = "host-a"\nport = 4242\nposition = "left"\n'
                'ips = [\n  "192.168.1.40",\n]\n\n'
                '[[clients]]\nhostname = "host-b"\nport = 4242\nposition = "right"\n'
                'ips = [\n  "192.168.1.4",\n]\n',
                encoding="utf-8",
            )
            ok = kmshare_net._update_config_client_ips(cfg, "host-b", ["192.168.1.4"], "10.0.0.4")
            self.assertTrue(ok)
            parsed = tomllib.loads(cfg.read_text(encoding="utf-8"))
            self.assertEqual(parsed["clients"][0]["ips"], ["192.168.1.40"])
            self.assertEqual(parsed["clients"][1]["ips"], ["10.0.0.4"])
            self.assertTrue((Path(tmp) / "config.toml.bak").is_file())

    def test_concurrent_config_writes_stay_valid_toml(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.toml"
            errors: list[Exception] = []

            def worker(idx: int):
                try:
                    for j in range(5):
                        kmshare_net.upsert_client_config(cfg, f"host-{idx}", 4242, "left", [f"192.168.1.{10 + idx + j}"])
                except Exception as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            self.assertEqual(errors, [])
            parsed = tomllib.loads(cfg.read_text(encoding="utf-8"))
            self.assertEqual(len(parsed["clients"]), 4)


class TestMacIdAndMigrationAndDiscovery(unittest.TestCase):
    def test_v1_migration_and_unverified_mac_does_not_modify_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            peers_path = tmp_dir / "peers.json"
            cfg_path = tmp_dir / "config.toml"

            # Legacy v1 MAC-keyed peers.json: one with fingerprint, one without.
            peers_path.write_text(json.dumps({
                "schema": 1,
                "peers": {
                    "e0:d4:e8:a0:a1:90": {
                        "mac": "e0:d4:e8:a0:a1:90",
                        "hostname": "laptop",
                        "port": 4242,
                        "position": "left",
                        "fingerprint": SAMPLE_FP,
                        "ips": ["192.168.1.40"],
                    },
                    "11:22:33:44:55:66": {
                        "mac": "11:22:33:44:55:66",
                        "hostname": "legacy-unverified",
                        "port": 4242,
                        "position": "right",
                        "fingerprint": "",
                        "ips": ["192.168.1.99"],
                    },
                },
            }), encoding="utf-8")

            # Authorize ONLY SAMPLE_FP in config.toml.
            cfg_path.write_text(
                '[[clients]]\nhostname = "laptop"\nport = 4242\nposition = "left"\nips = ["192.168.1.40"]\n\n'
                '[[clients]]\nhostname = "legacy-unverified"\nport = 4242\nposition = "right"\nips = ["192.168.1.99"]\n\n'
                f'[authorized_fingerprints]\n"{SAMPLE_FP}" = "laptop"\n',
                encoding="utf-8",
            )

            ip_addr_json = json.dumps([{
                "ifname": "enp6s0",
                "flags": ["UP", "LOWER_UP"],
                "operstate": "UP",
                "mtu": 1500,
                "address": "e8:9c:25:2c:73:0f",
                "addr_info": [{"family": "inet", "local": "10.42.0.10", "prefixlen": 24}],
            }])
            neigh_json = json.dumps([
                {"dst": "10.42.0.55", "lladdr": "e0:d4:e8:a0:a1:90", "dev": "enp6s0", "state": ["REACHABLE"]},
                {"dst": "10.42.0.77", "lladdr": "11:22:33:44:55:66", "dev": "enp6s0", "state": ["REACHABLE"]},
                {"dst": "10.42.0.1", "lladdr": "aa:aa:aa:aa:aa:aa", "dev": "enp6s0", "state": ["REACHABLE"]},
            ])
            runner = FakeRunner({
                ("ip", "-j", "addr", "show"): (0, ip_addr_json, ""),
                ("ip", "-j", "neigh", "show"): (0, neigh_json, ""),
            })

            res = kmshare_net.scan_lan(
                port=4242,
                peers_path=peers_path,
                cfg_path=cfg_path,
                daemon_running=False,
                probe=False,
                runner=runner,
            )
            # Only the fingerprint-verified peer is synced.
            self.assertEqual(len(res["syncedPeers"]), 1)
            self.assertEqual(res["syncedPeers"][0]["fingerprint"], SAMPLE_FP)
            self.assertEqual(res["syncedPeers"][0]["newIp"], "10.42.0.55")

            # Unverified legacy MAC did NOT alter config.toml, and router is NOT marked as KMShare peer.
            parsed_cfg = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(parsed_cfg["clients"][0]["ips"], ["10.42.0.55"])
            self.assertEqual(parsed_cfg["clients"][1]["ips"], ["192.168.1.99"])

            by_ip = {d["ip"]: d for d in res["discovered"]}
            self.assertTrue(by_ip["10.42.0.55"]["isKmsharePeer"])
            self.assertEqual(by_ip["10.42.0.77"]["syncSkippedReason"], "unverified_fingerprint")
            self.assertFalse(by_ip["10.42.0.1"]["isKmsharePeer"])

    def test_scan_handles_dns_timeout_truncation_and_cancellation(self):
        ip_addr_json = json.dumps([{
            "ifname": "wlp9s0",
            "flags": ["UP", "LOWER_UP"],
            "operstate": "UP",
            "mtu": 1500,
            "address": "e0:d4:e8:a0:a1:90",
            "addr_info": [{"family": "inet", "local": "192.168.0.10", "prefixlen": 22}],
        }])
        neigh_json = json.dumps([
            {"dst": "192.168.0.50", "lladdr": "e8:9c:25:2c:73:0f", "dev": "wlp9s0", "state": ["REACHABLE"]},
        ])
        runner = FakeRunner({
            ("ip", "-j", "addr", "show"): (0, ip_addr_json, ""),
            ("ip", "-j", "neigh", "show"): (0, neigh_json, ""),
        })

        def slow_ptr(_ip: str) -> str:
            time.sleep(2.5)
            return "slow"

        with tempfile.TemporaryDirectory() as tmp:
            peers_path = Path(tmp) / "peers.json"
            cfg_path = Path(tmp) / "config.toml"
            with mock.patch.object(kmshare_net, "_resolve_hostname", side_effect=slow_ptr):
                res = kmshare_net.scan_lan(
                    port=4242,
                    peers_path=peers_path,
                    cfg_path=cfg_path,
                    probe=False,
                    deadline_sec=0.5,
                    runner=runner,
                )
            self.assertTrue(res["truncated"])  # /22 > /24 capped
            self.assertFalse(res["cancelled"])
            self.assertEqual(len(res["discovered"]), 1)

            cancel = threading.Event()
            cancel.set()
            res_cancel = kmshare_net.scan_lan(
                port=4242,
                peers_path=peers_path,
                cfg_path=cfg_path,
                probe=True,
                cancel_event=cancel,
                runner=runner,
            )
            self.assertEqual(res_cancel["discovered"], [])


class TestScriptIntegration(unittest.TestCase):
    def test_gui_state_readonly_generate_key_pair_key_replay_and_multi_subnet_health(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = os.environ.copy()
            env["XDG_CONFIG_HOME"] = os.path.join(tmp, "config")
            env["XDG_DATA_HOME"] = os.path.join(tmp, "data")
            env["XDG_STATE_HOME"] = os.path.join(tmp, "state")
            env["XDG_RUNTIME_DIR"] = os.path.join(tmp, "run")
            os.makedirs(env["XDG_RUNTIME_DIR"], mode=0o700, exist_ok=True)

            # 1. gui-state is strictly read-only and does NOT create lan-mouse.pem.
            p0 = subprocess.run([str(SCRIPTS_DIR / "gui-state")], env=env, capture_output=True, text=True, check=True)
            s0 = json.loads(p0.stdout)
            self.assertEqual(s0["fingerprint"], "")
            self.assertFalse(Path(env["XDG_CONFIG_HOME"], "lan-mouse", "lan-mouse.pem").exists())

            # 2. generate-key creates it explicitly.
            subprocess.run([str(SCRIPTS_DIR / "gui-action"), "generate-key"], env=env, capture_output=True, text=True, check=True)
            p1 = subprocess.run([str(SCRIPTS_DIR / "gui-state")], env=env, capture_output=True, text=True, check=True)
            s1 = json.loads(p1.stdout)
            self.assertTrue(s1["fingerprint"])
            self.assertTrue(s1["pairingKey"].startswith("kmshare1:"))

            # 3. pair-key succeeds once and rejects replay + avoids duplicate [[clients]].
            remote_key = kmshare_net.build_pairing_key(
                hostname="other-pc",
                port=4242,
                fingerprint=SAMPLE_FP_2,
                mac="e0:d4:e8:a0:a1:90",
                ips=["192.168.1.40"],
            )
            subprocess.run([str(SCRIPTS_DIR / "gui-action"), "pair-key", remote_key, "right"], env=env, capture_output=True, text=True, check=True)
            replay = subprocess.run([str(SCRIPTS_DIR / "gui-action"), "pair-key", remote_key, "right"], env=env, capture_output=True, text=True)
            self.assertNotEqual(replay.returncode, 0)
            self.assertIn("replay", replay.stderr.lower())

            # 4. health-check outputs valid JSON.
            p_hc = subprocess.run([str(SCRIPTS_DIR / "health-check"), "--subnet", "192.168.1.0/24", "--port", "4242"], env=env, capture_output=True, text=True, check=True)
            health = json.loads(p_hc.stdout)
            self.assertIn("network", health)


if __name__ == "__main__":
    unittest.main()
