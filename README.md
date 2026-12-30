# KMShare

**KMShare** is an [Omarchy](https://omarchy.org) bar widget and control panel by **Dharaneesh20** for installing, diagnosing, and managing [Lan Mouse](https://github.com/feschber/lan-mouse) — a Wayland-native software KVM switch that lets you share one keyboard and mouse across multiple computers over your local network.

![KMShare Bar Panel](assets/KMshare-taskbar.png)

![KMShare GUI](assets/KMshare-GUI.png)

## Features

- **Bar Status Indicator**: Shows whether the `lan-mouse` daemon is running (`󰍽`) or stopped (`󰍾`), and highlights attention states when the package is missing or configuration/firewall checks need action.
- **Health Diagnostics**:
  - **Package**: Checks whether `lan-mouse` is installed and reports its version and binary path.
  - **Configuration**: Checks `~/.config/lan-mouse/config.toml` and counts authorized device fingerprints.
  - **Firewall**: Verifies the UFW UDP rule for your configured subnet and port (and whether `ufw` is active).
  - **Daemon**: Tracks the plugin-managed `lan-mouse daemon` PID, uptime, and any externally launched `lan-mouse` instances.
- **KMShare GUI**: Built-in boxy neobrutalist window (**KMShare by Dharaneesh20**) to copy your hostname & SHA-256 certificate fingerprint, add/remove/toggle client connections, and authorize or revoke incoming device fingerprints.
- **One-Click Controls & Keyboard Navigation**:
  - Start/stop the daemon (`S` / `X`), open the KMShare GUI (`G`), open `config.toml` (`C`), tail daemon logs (`L`), run Setup / Repair (`U`), or refresh health (`R`).
  - Automatic login restore when `restoreDaemonState` is enabled and the switch was last left on.

## Installation

Install KMShare into `~/.config/omarchy/plugins/io.github.dharaneesh20.kmshare` and enable it on the Omarchy bar:

```bash
./scripts/dev-install --enable
```

To install without restarting the shell immediately:

```bash
./scripts/dev-install --no-restart
```

## Setup & Dependencies

Click **Setup / Repair** in the KMShare panel (or press `U` while the panel is open) to open a floating terminal that authenticates with `sudo` and runs:

1. `pacman -S --needed --noconfirm lan-mouse`
2. `ufw allow from <subnet> to any port <port> proto udp comment 'KMShare'`

After setup completes, click **Launch GUI** (`G`) to pair devices and authorize TLS fingerprints in `~/.config/lan-mouse/config.toml`.

## Configuration

Settings are configured through the Omarchy bar widget settings (`manifest.json` schema):

| Key | Type | Default | Description |
| --- | --- | --- | --- |
| `subnet` | `string` | `192.168.100.0/24` | Allowed IPv4 CIDR subnet for UFW |
| `port` | `integer` | `4242` | UDP port `lan-mouse` listens on (`1`–`65535`) |
| `refreshIntervalSec` | `integer` | `30` | Background health-check interval in seconds (`5`–`3600`) |
| `restoreDaemonState` | `boolean` | `true` | Restore the daemon at login if it was left running |

## Mouse & IPC Controls

- **Left Click**: Toggle the KMShare panel
- **Right Click**: Refresh health status
- **Middle Click**: Launch the Lan Mouse GUI

IPC target: `io.github.dharaneesh20.kmshare`

```bash
omarchy-shell ipc call io.github.dharaneesh20.kmshare toggle
omarchy-shell ipc call io.github.dharaneesh20.kmshare start
omarchy-shell ipc call io.github.dharaneesh20.kmshare stop
omarchy-shell ipc call io.github.dharaneesh20.kmshare refresh
omarchy-shell ipc call io.github.dharaneesh20.kmshare status
```

## Uninstall

To stop the plugin-managed daemon, disable the widget, and remove the installed plugin directory:

```bash
./scripts/dev-uninstall
```

## Author

Created and maintained by **Dharaneesh20**. Licensed under the [MIT License](LICENSE).
