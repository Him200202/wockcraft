# Wockcraft desktop shell — a real Windows app, not a browser tab

## The problem

The PyInstaller `Wockcraft.exe` is the Wockcraft engine. It starts a local
web server and opens the editor in the user's browser at
`http://127.0.0.1:7283`. Professor's verdict: "did not want localhost" — he
wanted an application, not a site.

## The answer

`desktop/WockcraftShell/` is a small native Windows program (C# WinForms +
WebView2, the Edge/Chromium control built into Windows 10/11). It is the
thing the user double-clicks. It:

1. picks a **random free port** (never the fixed 7283) and a **random
   48-character session token**,
2. starts the engine (`WockcraftEngine.exe --no-browser`) as its child with
   `WOCKCRAFT_PORT`, `WOCKCRAFT_TOKEN`, `WOCKCRAFT_SHELL=windows/1.56.0`,
   `WOCKCRAFT_LIFELINE=stdin`, `WOCKCRAFT_DESKTOP=1`, `WOCKCRAFT_NO_BROWSER=1`,
3. waits until the engine answers `/api/state`, then shows the editor in a
   plain window titled **Wockcraft** with the red-avatar icon — no address
   bar, no tabs, no browser chrome, no URL on screen,
4. closes the window (and kills the engine) when the engine quits, and kills
   the engine when the window closes.

## Why this route, not pywebview or Electron

- **pywebview was rejected.** Its Windows backend needs pythonnet/CLR
  inside a frozen PyInstaller app — a known-fragile combination that cannot
  be tested on this Linux VM at all, and it would run the whole server
  inside the GUI process, so a webview crash takes the editor down.
- **Electron was rejected.** It would bundle a second ~180 MB Chromium and
  a Node/electron-builder toolchain for what is a ~400-line window, when
  Windows already ships the same Chromium engine as WebView2.
- **C# WebView2** is the same rendering engine pywebview would use, as a
  separate native process, built with the .NET SDK that is already on
  GitHub's `windows-latest` runners. It also matches the shell contract the
  engine was already written for: token, random port, lifeline stdin,
  `WOCKCRAFT_SHELL`, and external links handed to the system browser
  (`ui/app.js`: "both desktop apps hand those to the system browser").

## What still runs locally (be honest about this)

The editor itself is still a local web server — that is the upstream Save
Garage architecture, and rewriting the whole app as a native GUI is not on
the table. What changes is what the user sees and what is reachable:

- the server binds **127.0.0.1 only** (this computer, nothing leaves it),
- it listens on a **random port** with a **one-time token** — only this
  window knows the address, and anything else on the computer gets 403,
- the engine **exits with the window** (lifeline pipe + window-close kill),
  so nothing lingers in the background after quitting,
- the user **never sees a browser or a localhost address**.

## What the user sees

- Double-click `Wockcraft.exe` → a black "Starting Wockcraft…" window for a
  second or two → the editor, in a normal titled window. No browser opens.
- External links (Discord, savegarage.dev, release notes, support) still
  open in the default browser — that is the only time a browser appears,
  and only because the user clicked out.
- The editor's own Quit button closes the whole app.
- File downloads from the editor (exported saves) land in Downloads.
- Double-clicking again while it runs says "Wockcraft is already running."

## Folder layout (after packaging)

```
Wockcraft.exe          <- this shell (what the user double-clicks)
WockcraftEngine.exe    <- the PyInstaller engine, renamed from Wockcraft.exe
_internal/            <- the engine's bundled Python + libraries
```

The reskin itself is untouched: same banner, same "GTAVI Story Modification"
subtitle, same only-Check-for-Updates masthead, same editor functions and
Xbox flow. The engine binary is byte-identical, only its file name changes.

## Building

On Windows with the .NET 8 SDK, after `scripts/build_windows.bat`:

```
scripts\package_windows_app.bat
```

That renames the engine exe and publishes this shell (self-contained,
single-file) into `build_out\dist\Wockcraft\` as `Wockcraft.exe`. GitHub
Actions does the same in `.github/workflows/build-windows-exe.yml`, which
uploads two artifacts:

- `Wockcraft-windows-x64` — the engine-only folder, as before.
- `Wockcraft-windows-x64-app` — the desktop app folder (shell + engine).

## Requirements on the user's PC

- Windows 10/11 with the WebView2 runtime — it comes with Edge, which is
  on every supported Windows install. If it is missing, the shell says so
  in plain words and points at the free runtime instead of opening a browser.
- First run may show Windows SmartScreen → More info → Run anyway (unsigned
  build, same as the engine-only exe).

## Troubleshooting

- Engine output is logged to `%LOCALAPPDATA%\Wockcraft\wockcraft-shell.log`.
- WebView2 cache/cookies live in `%LOCALAPPDATA%\Wockcraft\webview2`.
- The editor's own data stays in `%LOCALAPPDATA%\Wockcraft`, as before.

## Self-update and offline rollback (1.56.0)

Before starting the engine, the shell checks `%LOCALAPPDATA%\Wockcraft\update\`
(all local files, no network in the shell):

- `staged\` — an update the engine downloaded from the Him200202/wockcraft
  fork and verified against Wockcraft's own signing key. The shell snapshots
  the installed build into `previous\`, swaps the staged build in (the
  running shell exe is renamed out of the way first), starts the engine and
  health-checks `/api/state` for the new version. If it does not come up,
  the previous build is put back automatically and that version is not
  tried again.
- `rollback.json` — written by **Go back to previous version** in the app.
  The shell swaps `previous\` back in. **Fully offline**: the previous build
  is kept whole on the PC, so rollback needs no GitHub, no Save Garage and
  no GarlicSaves. Going back is reversible (the build you left becomes the
  new `previous\`).
- `current\` — a whole local copy of the current build, refreshed whenever
  the version changes, so a failed update can always be restored.
- `journal.json` — written before any swap. Finding one at start means a
  crash/power cut mid-swap: the old build is restored before starting.

The engine asks for an update/rollback restart by exiting with code 42; the
shell relaunches itself, does the swap, and starts the engine again.
