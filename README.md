# AoA

Keep a Windows or Linux laptop awake for a set time, or until you end it, with
the lid open or closed. Afterwards everything goes back to how it was.

[![Demo: set a time, close the lid, get a reminder, and everything goes back](docs/demo/preview.webp)](https://kanha02052002.github.io/AOA/#demo)

**[Website and download](https://kanha02052002.github.io/AOA/)** · [Watch the demo with sound](https://kanha02052002.github.io/AOA/#demo) (50 seconds)

AoA is a tray app and a command. It brings the behaviour of
[Insomnia](https://github.com/krishhgg/Insomnia), a macOS menu bar app by Krish
Garg, to Windows and Linux. It is a new implementation and shares no code with
it.

> **Use it on a stable, ventilated surface, never in a closed bag.** A laptop
> that cannot sleep gets hot. The battery and heat rules help, but they are not
> a safety guarantee.

## Install

One command installs AoA, whatever it needs, and its window, and then opens it.

**Windows 10 or 11**, in PowerShell:

```powershell
irm https://raw.githubusercontent.com/Kanha02052002/AOA/main/scripts/install.ps1 | iex
```

**Linux** with systemd:

```bash
curl -fsSL https://raw.githubusercontent.com/Kanha02052002/AOA/main/scripts/install.sh | sh
```

From a checkout, run `install.cmd` on Windows (a double-click works too) or
`./scripts/install.sh` on Linux.

It works with or without administrator rights:

| | First, without administrator rights | Only if that fails, as administrator |
|---|---|---|
| Windows: Python 3.10+, if missing | Python 3.13 from python.org, for your account | The same installer, for all users |
| Windows: AoA | `%LOCALAPPDATA%\Programs\AoA` | `C:\Program Files\AoA` |
| Linux: Python, Tk, tray library, if missing | Not possible | Your package manager, through `sudo` |
| Linux: AoA | `~/.local` | `/usr/local` |

Windows shows its own prompt before anything runs as administrator, and on
Linux `sudo` asks for your password. Without the Linux packages there is no
window or tray icon, but the `aoa` command still does everything. GNOME also
needs its AppIndicator extension for the tray icon, which Ubuntu includes.

Then run `aoa doctor` in a new terminal. It lists what works on your computer
and changes nothing.

## The window

Open AoA from the Start menu, your applications menu or the tray icon.

- **Session.** Drag the sun or type a time, then press Start, or start with no
  time limit. While a session runs, the sun crosses the arc. Add time, remove
  the limit, or hold the button to end early.
- **Activity.** Every notification, also the ones you missed or turned off.
- **Settings.** Every setting. A change is saved at once.

## Notifications

AoA tells you before a session ends (5 minutes, or a time you choose), when it
ends by itself, when low power mode turns on or off, when the battery comes
within 5 points of ending the session, and when something goes wrong. Each kind
can be turned off, and they are silent unless you turn the sound on.

## Use

| Command | What it does |
|---|---|
| `aoa start 2h` | Start a session. Also `90m`, `1h30m`, `1d 2h` or seconds. |
| `aoa start forever` | Start a session with no time limit. |
| `aoa extend 30m` | Add time. `aoa extend forever` removes the limit. |
| `aoa status` | Show the session; `--json` for scripts. |
| `aoa end` | End it and undo its changes. |
| `aoa panel` | Open the window. |
| `aoa activity` | Show recent notifications. |
| `aoa config` | Show settings; `aoa config end_floor 15` changes one. |
| `aoa autostart on` | Start AoA when you sign in. |
| `aoa quit` | End the session and stop AoA. |

`aoa start` launches the tray app if it is not running. Click the tray icon for
the window, or right-click it for the menu. A session lasts from 1
minute to 30 days, or has no time limit. Without a limit it runs until you end
it or quit AoA, or until the battery or heat rules end it.

## When the lid closes

During a session the computer stays awake and the timer keeps running. AoA
also does this, and undoes it when the lid opens:

- **Mutes audio** (on by default).
- **Turns on low power mode** (on by default): Energy Saver on Windows, which
  works on battery only, and the power-saver profile on Linux.
- **Freezes chat apps** that would drain the battery: Slack, WhatsApp and
  Discord. Change the list with `aoa config freeze_list "slack, teams"`, or
  empty it to freeze nothing.
- **Locks the screen** (off by default). Opening the lid does not unlock it.

With an external display connected, a closed lid counts as working at a desk
and none of this happens until you unplug the display.

If the timer or a rule below ends the session while the lid is closed, AoA puts
the computer to sleep, if closing the lid normally does that.

## Battery and heat

- Below 40% on battery, low power mode turns on.
- Below 10% on battery, the session ends.
- At 90 °C low power mode turns on until the computer cools down, and at 100 °C
  the session ends. Many computers do not report a temperature, and then these
  two do nothing. `aoa doctor` shows whether yours does.

All of these are settings.

## How it keeps the computer awake

**Windows.** A power request stops idle sleep, and Windows drops it if AoA
dies. It does not cover the lid, so AoA also sets the power plan's lid action
to "Do nothing" for the length of the session. That setting would outlive a
crash, so AoA:

1. writes the old value to a journal on disk before changing it;
2. registers a scheduled task, `AoA Backstop`, before the session starts. It
   checks every minute, and if AoA is gone it puts everything back and removes
   itself.

No session starts if that task cannot be registered. If you change the lid
action yourself during a session, your choice is what you get back at the end.

**Linux.** AoA holds a `systemd-logind` lock on sleep and on the lid switch.
The lock belongs to a process tied to AoA by a pipe, so it goes when AoA goes,
even after `kill -9`. Muted audio and frozen apps are journaled as above, with
a systemd user timer as the backstop.

A session does not resume after a crash. If something cannot be undone, AoA
says so, keeps the record and tries again. `aoa recover` retries at once.

## Known limits

- **Modern Standby laptops (Windows, sleep type S0):** on battery, Windows can
  end the hold a few minutes after the screen turns off. Plug in for long
  sessions. `aoa doctor` shows your sleep type.
- **KDE Plasma** handles the lid itself. Set its lid action to "Do nothing" for
  lid-closed sessions.
- **Linux without systemd-logind** is not supported.
- A company policy that fixes the lid action wins over AoA.
- A frozen app looks hung until it is thawed. Some chat services sign you out if
  that lasts long.

## What has been tested

On a Windows 11 laptop with S3 sleep: the power request, changing and restoring
the lid action, and recovery by the scheduled task after AoA was killed. On
Ubuntu 24.04 under WSL: freezing and thawing, the recovery timer after
`kill -9`, and a clean refusal when logind denies the lock.

The installers were tested with stand-ins for the Python installer, `sudo` and
the package manager. The dnf, pacman and zypper package names are untested.

Not yet tested on hardware: physically closing the lid on either system,
sleeping at the end of a session, and holding the logind lock on a Linux
laptop. Try a short session you can watch before you rely on it.

## Compared with Insomnia

| Insomnia on macOS | AoA |
|---|---|
| Timed sessions, extend, end early | Same |
| Battery and heat rules | Same rules; heat uses temperatures |
| Mute, freeze, lock, low power mode on lid close | Same |
| Recovery after a crash | Same idea; the job exists only during a session |
| `--session` commands | `aoa start`, `extend`, `end`, `status` |
| Countdown in the menu bar | Tray tooltip and window on Windows; tray label on Linux |
| Display and keyboard light off | Left to the system, which turns the panel off itself |
| Freeze every other app, Docker rule | Not included |
| Hotspot handoff, tmux nudge, browser relaunch | Not included |

## Files

| | Windows | Linux |
|---|---|---|
| Settings | `%LOCALAPPDATA%\AoA\config.json` | `~/.config/aoa/config.json` |
| Journal and log | `%LOCALAPPDATA%\AoA` | `~/.local/state/aoa` |

The notification history is `notifications.json`, next to the log. AoA itself
makes no network requests; only the installer downloads anything.

## Uninstall

On Windows, open **Uninstall AoA** from the Start menu. On Linux, run
`~/.local/lib/aoa/uninstall.sh`. Both end any session first, and stop if
something is not undone. To remove settings, history and logs too, run
`uninstall.ps1 -Purge` from the install folder, or add `--purge` on Linux. Python and
the system packages stay.

## Development

```bash
python -m unittest discover -s tests -t .
```

The tests never change your power settings. To try the lid actions without
closing the lid, run `aoa run --headless --simulate-lid` and, in another
terminal, `aoa start 10m` and `aoa lid closed`.

## License

[MIT](LICENSE)
