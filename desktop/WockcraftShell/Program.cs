// Wockcraft desktop shell — a REAL Windows application, not a browser tab.
//
// What this is: a small native WinForms window (WebView2, the Edge/Chromium
// control built into Windows 10/11) that starts the Wockcraft engine
// (WockcraftEngine.exe, the PyInstaller build of engine/main.py) as a child
// process and shows its UI inside the window. There is no address bar, no
// browser chrome, and no localhost URL anywhere on screen.
//
// What it is NOT: a rewrite of the editor. The engine is still a local web
// server — that is the upstream Wockcraft architecture, and the whole
// editor (PS5/Xbox flows, saves, encryption) talks to it over HTTP. The
// difference is that the server now runs on a RANDOM port with a one-time
// session token, only this window knows the address, and the user never sees
// it. The server binds 127.0.0.1 only, so nothing leaves this computer.
//
// How it maps onto the engine's own desktop hooks (engine/app.py):
//   * WOCKCRAFT_NO_BROWSER=1 / --no-browser : the engine does not open a browser.
//   * WOCKCRAFT_PORT=<random free port>      : never the fixed 7283.
//   * WOCKCRAFT_TOKEN=<random 48 chars>      : every request must carry it, as
//     the X-Wockcraft-Token header or the ?sg_token= cookie the first page
//     load sets. Anything else on this computer gets 403.
//   * WOCKCRAFT_LIFELINE=stdin              : the engine exits when this shell
//     goes away (crash or force-quit included) — the pipe's read end is the
//     engine's stdin, and this shell keeps the write end.
//   * WOCKCRAFT_SHELL=windows/1.0.16        : reported in the UI state.
//   * WOCKCRAFT_DESKTOP=1                   : per-user data folder, Quit button.
//   * /api/quit (the UI's Quit button) makes the engine exit; this shell
//     watches for that and closes the window.
//
// External links (target=_blank in the UI — Discord, savegarage.dev, release
// notes) are handed to the system browser, exactly as upstream's desktop
// apps do (see ui/app.js: "both desktop apps hand those to the system
// browser"). The app itself never leaves its window.
//
// Layout on disk (produced by scripts/package_windows_app.bat):
//   Wockcraft.exe          <- this shell (what the user double-clicks)
//   WockcraftEngine.exe    <- the PyInstaller engine (renamed from Wockcraft.exe)
//   _internal/            <- the engine's bundled Python + libraries
//
// If WebView2 is missing (Windows without Edge / the WebView2 runtime), the
// shell shows a message box pointing at the free WebView2 runtime instead of
// silently falling back to a browser.

using System.Diagnostics;
using System.Net;
using System.Net.Http.Headers;
using System.Net.Sockets;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal static class Program
{
    private const string Version = "1.0.16";
    // Local (per-session) namespace: Global\ would need admin privilege.
    private const string MutexName = "WockcraftApp";

    [STAThread]
    private static void Main()
    {
        ApplicationConfiguration.Initialize();

        // One window only. A second double-click just tells the user. The
        // retry is for update/rollback restarts: the old shell relaunches
        // this one and then closes, so the mutex frees a moment later.
        Mutex? mutex = null;
        for (int i = 0; i < 50 && mutex is null; i++)
        {
            var candidate = new Mutex(initiallyOwned: true, name: MutexName, out bool createdNew);
            if (createdNew) mutex = candidate;
            else { candidate.Dispose(); Thread.Sleep(200); }
        }
        if (mutex is null)
        {
            MessageBox.Show("Wockcraft is already running.", "Wockcraft",
                MessageBoxButtons.OK, MessageBoxIcon.Information);
            return;
        }
        using var heldMutex = mutex;

        string dir = AppContext.BaseDirectory;

        // Self-update / offline rollback, before the engine starts: swap in a
        // staged update or the previous build kept on this computer. Purely
        // local files under %LOCALAPPDATA%\Wockcraft\update — no network.
        var trial = UpdateManager.Prepare(dir);
        string enginePath = Path.Combine(dir, "WockcraftEngine.exe");
        if (!File.Exists(enginePath))
        {
            // Tolerate the pre-shell layout (engine still named Wockcraft.exe)
            // as long as it is not this shell itself.
            string legacy = Path.Combine(dir, "Wockcraft.exe");
            if (File.Exists(legacy) &&
                !string.Equals(legacy, Environment.ProcessPath, StringComparison.OrdinalIgnoreCase))
                enginePath = legacy;
            else
            {
                MessageBox.Show(
                    "WockcraftEngine.exe is missing from this folder.\n\n" +
                    "Keep Wockcraft.exe together with WockcraftEngine.exe and the _internal folder.",
                    "Wockcraft", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return;
            }
        }

        int port = FreePort();
        string token = NewToken(48);
        string url = $"http://127.0.0.1:{port}/?sg_token={token}";

        var engine = StartEngine(enginePath, dir, port, token);
        if (engine is null)
            return; // StartEngine already showed the error.

        if (trial is not null && !UpdateManager.WaitHealthy(engine, port, token, trial.ToVersion, 90))
        {
            // The new (or rolled-back) build did not come up: put the old
            // build back from the local copy and start that instead.
            try { if (!engine.HasExited) engine.Kill(entireProcessTree: true); } catch { }
            try { engine.WaitForExit(10000); } catch { }
            UpdateManager.RollBackTrial(dir, trial);
            port = FreePort();
            token = NewToken(48);
            url = $"http://127.0.0.1:{port}/?sg_token={token}";
            engine = StartEngine(enginePath, dir, port, token);
            if (engine is null)
                return;
        }
        else if (trial is not null)
        {
            UpdateManager.CommitTrial(dir, trial);
        }

        var form = new ShellForm(engine, url, port, token);
        Application.Run(form);
    }

    private static int FreePort()
    {
        var listener = new TcpListener(IPAddress.Loopback, 0);
        listener.Start();
        int port = ((IPEndPoint)listener.LocalEndpoint).Port;
        listener.Stop();
        return port;
    }

    private static string NewToken(int length)
    {
        const string alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
        var bytes = RandomNumberGenerator.GetBytes(length);
        var chars = new char[length];
        for (int i = 0; i < length; i++) chars[i] = alphabet[bytes[i] % alphabet.Length];
        return new string(chars);
    }

    private static Process? StartEngine(string enginePath, string dir, int port, string token)
    {
        var start = new ProcessStartInfo
        {
            FileName = enginePath,
            Arguments = "--no-browser",
            WorkingDirectory = dir,
            UseShellExecute = false,
            CreateNoWindow = true,
            // RedirectStandardInput hands the engine its lifeline pipe:
            // the engine exits when this shell goes away.
            RedirectStandardInput = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
        };
        start.Environment["WOCKCRAFT_PORT"] = port.ToString();
        start.Environment["WOCKCRAFT_HOST"] = "127.0.0.1";
        start.Environment["WOCKCRAFT_TOKEN"] = token;
        start.Environment["WOCKCRAFT_SHELL"] = $"windows/{Version}";
        start.Environment["WOCKCRAFT_LIFELINE"] = "stdin";
        start.Environment["WOCKCRAFT_DESKTOP"] = "1";
        start.Environment["WOCKCRAFT_NO_BROWSER"] = "1";

        try
        {
            var process = new Process { StartInfo = start, EnableRaisingEvents = true };
            // Engine output goes to a small log, best effort, for debugging.
            string logPath = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "Wockcraft", "wockcraft-shell.log");
            try
            {
                Directory.CreateDirectory(Path.GetDirectoryName(logPath)!);
                if (new FileInfo(logPath).Length > 1_000_000) File.WriteAllText(logPath, "");
                var log = new StreamWriter(logPath, append: true, Encoding.UTF8) { AutoFlush = true };
                void SafeLog(string? line)
                {
                    try { if (line is not null) log.WriteLine(line); } catch { /* log closing */ }
                }
                process.OutputDataReceived += (_, e) => SafeLog(e.Data);
                process.ErrorDataReceived += (_, e) => SafeLog(e.Data);
                process.Exited += (_, _) => { try { log.Dispose(); } catch { /* already gone */ } };
            }
            catch { /* logging must never stop the app from starting */ }

            process.Start();
            process.BeginOutputReadLine();
            process.BeginErrorReadLine();
            return process;
        }
        catch (Exception ex)
        {
            MessageBox.Show($"Wockcraft could not start its engine.\n\n{ex.Message}",
                "Wockcraft", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return null;
        }
    }
}

/// <summary>The one window. Black while the engine warms up, then the editor.</summary>
internal sealed class ShellForm : Form
{
    private readonly Process _engine;
    private readonly string _url;
    private readonly int _port;
    private readonly string _token;
    private readonly WebView2 _web;
    private readonly Label _loading;
    private readonly System.Windows.Forms.Timer _watchdog;
    private bool _closing;

    public ShellForm(Process engine, string url, int port, string token)
    {
        _engine = engine;
        _url = url;
        _port = port;
        _token = token;

        Text = "Wockcraft";
        Icon = Icon.ExtractAssociatedIcon(Environment.ProcessPath!) ?? SystemIcons.Application;
        BackColor = Color.Black;
        Size = new Size(1280, 860);
        MinimumSize = new Size(900, 600);
        StartPosition = FormStartPosition.CenterScreen;

        _loading = new Label
        {
            Text = "Starting Wockcraft…",
            ForeColor = Color.White,
            BackColor = Color.Black,
            Font = new Font("Segoe UI", 16),
            Dock = DockStyle.Fill,
            TextAlign = ContentAlignment.MiddleCenter,
        };
        Controls.Add(_loading);

        _web = new WebView2 { Dock = DockStyle.Fill, Visible = false };
        Controls.Add(_web);

        // If the engine quits (its own Quit button calls /api/quit), the
        // window goes with it. Exit code 42 is the update/rollback restart:
        // relaunch the shell, which swaps builds before starting the engine.
        _watchdog = new System.Windows.Forms.Timer { Interval = 2000 };
        _watchdog.Tick += (_, _) =>
        {
            if (_closing) return;
            try
            {
                if (_engine.HasExited)
                {
                    // Exit 42: the engine asked for an update/rollback
                    // restart. Relaunch the shell; it swaps the staged or
                    // previous build in before starting the engine again.
                    if (_engine.ExitCode == 42)
                    {
                        try { Process.Start(new ProcessStartInfo { FileName = Environment.ProcessPath!, UseShellExecute = true }); }
                        catch { /* the user can open Wockcraft again by hand */ }
                    }
                    Close();
                }
            }
            catch { /* process object already gone: closing is fine */ }
        };

        Load += async (_, _) => await StartAsync();
        FormClosing += (_, _) =>
        {
            _closing = true;
            _watchdog.Stop();
            try
            {
                if (!_engine.HasExited) _engine.Kill(entireProcessTree: true);
            }
            catch { /* already gone */ }
            try { _engine.StandardInput.Close(); } catch { /* already gone */ }
        };
    }

    private async Task StartAsync()
    {
        string userData = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "Wockcraft", "webview2");
        try
        {
            var env = await CoreWebView2Environment.CreateAsync(userDataFolder: userData);
            await _web.EnsureCoreWebView2Async(env);
        }
        catch (Exception ex)
        {
            MessageBox.Show(
                "Wockcraft needs the WebView2 runtime (the browser engine built into Windows with Edge).\n\n" +
                "Install it free from Microsoft — search 'WebView2 runtime' — then open Wockcraft again.\n\n" +
                $"Details: {ex.Message}",
                "Wockcraft", MessageBoxButtons.OK, MessageBoxIcon.Error);
            Close();
            return;
        }

        var settings = _web.CoreWebView2.Settings;
        settings.AreDevToolsEnabled = false;            // no F12 devtools: this is an app, not a browser
        settings.AreBrowserAcceleratorKeysEnabled = false;
        settings.AreDefaultContextMenusEnabled = false; // no right-click browser menu
        _web.CoreWebView2.Profile.DefaultDownloadFolderPath = DownloadsFolder();

        // Anything that is not this computer's editor goes to the system
        // browser: external links, release notes, Discord, support.
        _web.CoreWebView2.NewWindowRequested += (_, e) =>
        {
            e.Handled = true;
            OpenExternally(e.Uri);
        };
        _web.CoreWebView2.NavigationStarting += (_, e) =>
        {
            if (!IsLocal(e.Uri))
            {
                e.Cancel = true;
                OpenExternally(e.Uri);
            }
        };
        _web.NavigationCompleted += (_, _) =>
        {
            _loading.Visible = false;
            _web.Visible = true;
        };

        // Wait for the engine to answer before showing anything.
        bool ready = await WaitForEngineAsync(TimeSpan.FromSeconds(60));
        if (_closing) return;
        if (!ready || _engine.HasExited)
        {
            MessageBox.Show(
                "Wockcraft's engine did not start in time.\n\n" +
                "Try opening Wockcraft again. If it keeps happening, the log at " +
                @"%LOCALAPPDATA%\Wockcraft\wockcraft-shell.log may say why.",
                "Wockcraft", MessageBoxButtons.OK, MessageBoxIcon.Error);
            Close();
            return;
        }

        _watchdog.Start();
        _web.Source = new Uri(_url);
    }

    private async Task<bool> WaitForEngineAsync(TimeSpan timeout)
    {
        using var handler = new HttpClientHandler { UseProxy = false };
        using var http = new HttpClient(handler) { Timeout = TimeSpan.FromSeconds(3) };
        var deadline = DateTime.UtcNow + timeout;
        while (DateTime.UtcNow < deadline)
        {
            if (_engine.HasExited) return false;
            try
            {
                using var request = new HttpRequestMessage(HttpMethod.Get, $"http://127.0.0.1:{_port}/api/state");
                request.Headers.Add("X-Wockcraft-Token", _token);
                using var response = await http.SendAsync(request);
                if (response.IsSuccessStatusCode) return true;
            }
            catch { /* not up yet */ }
            await Task.Delay(250);
        }
        return false;
    }

    private static bool IsLocal(string uri)
    {
        if (!Uri.TryCreate(uri, UriKind.Absolute, out var parsed)) return false;
        return parsed.Host is "127.0.0.1" or "localhost" or "::1";
    }

    private static void OpenExternally(string uri)
    {
        try
        {
            Process.Start(new ProcessStartInfo
            {
                FileName = uri,
                UseShellExecute = true, // hands it to the default browser
            });
        }
        catch { /* nothing to do if no browser handles it */ }
    }

    private static string DownloadsFolder()
    {
        // SHGetKnownFolderPath via the user's profile: Downloads next to Desktop.
        string downloads = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), "Downloads");
        return Directory.Exists(downloads)
            ? downloads
            : Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments);
    }
}

/// <summary>
/// Self-update and offline rollback, done by the shell before the engine
/// starts (the running engine cannot replace itself).
///
/// Everything is local files under %LOCALAPPDATA%\Wockcraft\update\:
///   staged\Wockcraft\   a downloaded, signature-checked update (engine/updater.py staged it)
///   staged\staged.json its version/flavour
///   apply.json         the user chose Update and restart (install even if auto-update is off)
///   rollback.json      the user chose Go back to previous version
///   previous\          the whole previous build, kept on this computer
///   current\           a whole copy of the current build, kept on this computer
///   journal.json       written before any swap; a journal found at start
///                      means a crash/power cut mid-swap, so the old build
///                      is put back before anything starts.
///
/// Rollback makes ZERO network calls: no GitHub, no Save Garage, no
/// GarlicSaves. It works even if every external service is gone, as long
/// as previous\ is on the disk. The swap itself never touches the network
/// either; only the engine's update *check/download* does.
/// </summary>
internal sealed class Trial
{
    public string Kind = "";        // "update" or "rollback"
    public string FromVersion = "";
    public string ToVersion = "";
}

internal static class UpdateManager
{
    private static readonly string[] Items = { "Wockcraft.exe", "WockcraftEngine.exe", "_internal", "build.json" };

    private static string DataDir => Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Wockcraft");
    private static string Upd => Path.Combine(DataDir, "update");

    private static void Log(string msg)
    {
        try
        {
            Directory.CreateDirectory(Upd);
            File.AppendAllText(Path.Combine(Upd, "update.log"),
                $"{DateTime.Now:yyyy-MM-dd HH:mm:ss} shell: {msg}\n");
        }
        catch { /* logging must never stop the app */ }
    }

    private static JsonObject? ReadJson(string path)
    {
        try { return JsonNode.Parse(File.ReadAllText(path)) as JsonObject; }
        catch { return null; }
    }

    private static void WriteJson(string path, JsonObject obj)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        string tmp = path + ".tmp";
        File.WriteAllText(tmp, obj.ToJsonString(new JsonSerializerOptions { WriteIndented = true }));
        File.Move(tmp, path, overwrite: true);
    }

    private static string? Str(JsonObject? o, string key) =>
        o is not null && o.TryGetPropertyValue(key, out var v) ? v?.GetValue<string>() : null;

    private static int[]? ParseVersion(string? s)
    {
        if (s is null) return null;
        var parts = s.Split('.');
        if (parts.Length != 3) return null;
        var outv = new int[3];
        for (int i = 0; i < 3; i++) if (!int.TryParse(parts[i], out outv[i])) return null;
        return outv;
    }

    private static bool Newer(string? a, string? b)
    {
        var pa = ParseVersion(a); var pb = ParseVersion(b);
        if (pa is null || pb is null) return false;
        for (int i = 0; i < 3; i++) if (pa[i] != pb[i]) return pa[i] > pb[i];
        return false;
    }

    private static string InstalledVersion(string dir) =>
        Str(ReadJson(Path.Combine(dir, "build.json")), "version") ?? "";

    private static void CopyItem(string src, string dst)
    {
        if (Directory.Exists(src))
        {
            Directory.CreateDirectory(dst);
            foreach (string f in Directory.GetFiles(src))
                File.Copy(f, Path.Combine(dst, Path.GetFileName(f)), overwrite: true);
            foreach (string d in Directory.GetDirectories(src))
                CopyItem(d, Path.Combine(dst, Path.GetFileName(d)));
        }
        else if (File.Exists(src))
        {
            Directory.CreateDirectory(Path.GetDirectoryName(dst)!);
            File.Copy(src, dst, overwrite: true);
        }
    }

    private static void RemoveItem(string path)
    {
        try
        {
            if (Directory.Exists(path)) Directory.Delete(path, recursive: true);
            else if (File.Exists(path)) File.Delete(path);
        }
        catch { /* a locked leftover is tidied next start */ }
    }

    /// <summary>Copy the whole installed build into dest (previous\ or current\), with its version.</summary>
    private static void Snapshot(string dir, string dest, string version, string metaName)
    {
        // Build beside the destination and move it in, so a crash mid-copy
        // never leaves a half-written previous/current build.
        string tmp = dest + ".new";
        RemoveItem(tmp);
        Directory.CreateDirectory(tmp);
        foreach (string item in Items) CopyItem(Path.Combine(dir, item), Path.Combine(tmp, item));
        WriteJson(Path.Combine(tmp, metaName), new JsonObject
        {
            ["version"] = version,
            ["at"] = DateTimeOffset.UtcNow.ToUnixTimeSeconds(),
        });
        RemoveItem(dest);
        Directory.Move(tmp, dest);
    }

    /// <summary>Put the build in srcDir into the install folder. The running
    /// shell exe is renamed out of the way first (Windows allows renaming a
    /// running exe; the .old file is deleted on a later start).</summary>
    private static void SwapIn(string dir, string srcDir)
    {
        foreach (string item in Items)
        {
            string src = Path.Combine(srcDir, item);
            string dst = Path.Combine(dir, item);
            if (!File.Exists(src) && !Directory.Exists(src)) continue;
            if (item == "Wockcraft.exe" && File.Exists(dst))
            {
                string old = dst + ".old-" + Environment.ProcessId;
                try { File.Move(dst, old, overwrite: true); } catch { /* copy over it below may still work */ }
            }
            else if (item == "_internal")
            {
                RemoveItem(dst);
            }
            CopyItem(src, dst);
        }
    }

    private static void WriteJournal(string kind, string from, string to, string phase) =>
        WriteJson(Path.Combine(Upd, "journal.json"), new JsonObject
        {
            ["kind"] = kind, ["from"] = from, ["to"] = to, ["phase"] = phase,
            ["at"] = DateTimeOffset.UtcNow.ToUnixTimeSeconds(),
        });

    private static void ClearMarkers()
    {
        foreach (string n in new[] { "apply.json", "rollback.json" })
            RemoveItem(Path.Combine(Upd, n));
    }

    private static void MarkFailed(string version)
    {
        // Same state.json the engine's updater reads: this version is not tried again.
        string path = Path.Combine(Upd, "state.json");
        var rec = ReadJson(path) ?? new JsonObject();
        rec["failed"] = new JsonObject
        {
            ["version"] = version, ["reason"] = "start_failed",
            ["at"] = DateTimeOffset.UtcNow.ToUnixTimeSeconds(),
        };
        try { WriteJson(path, rec); } catch { }
    }

    private static void SnapshotCurrentIfNeeded(string dir, string version)
    {
        string meta = Path.Combine(Upd, "current", "current.json");
        if (Str(ReadJson(meta), "version") == version && version != "") return;
        try
        {
            Snapshot(dir, Path.Combine(Upd, "current"), version, "current.json");
            Log($"kept a local copy of current build {version} in update/current");
        }
        catch (Exception ex) { Log($"could not snapshot current build: {ex.Message}"); }
    }

    /// <summary>Before the engine starts: recover a crashed swap, or swap in
    /// a staged update / the previous build. Returns the trial to health-check.</summary>
    public static Trial? Prepare(string dir)
    {
        try
        {
            Directory.CreateDirectory(Upd);
            foreach (string old in Directory.GetFiles(dir, "Wockcraft.exe.old-*")) RemoveItem(old);
            string current = InstalledVersion(dir);

            // Crash/power cut during a swap or its first start: put the old
            // build back from the local copy. Offline, always.
            var journal = ReadJson(Path.Combine(Upd, "journal.json"));
            if (journal is not null)
            {
                string kind = Str(journal, "kind") ?? "update";
                string to = Str(journal, "to") ?? "";
                Log($"interrupted {kind} to {to}: putting the previous build back");
                string restoreFrom = kind == "rollback" && Directory.Exists(Path.Combine(Upd, "redo"))
                    ? Path.Combine(Upd, "redo") : Path.Combine(Upd, "previous");
                if (Directory.Exists(restoreFrom)) SwapIn(dir, restoreFrom);
                if (kind == "update" && to != "") MarkFailed(to);
                RemoveItem(Path.Combine(Upd, "journal.json"));
                RemoveItem(Path.Combine(Upd, "staged"));
                ClearMarkers();
                current = InstalledVersion(dir);
                SnapshotCurrentIfNeeded(dir, current);
                return null;
            }

            // Offline rollback: previous\ is already on this computer.
            var rollback = ReadJson(Path.Combine(Upd, "rollback.json"));
            string prevDir = Path.Combine(Upd, "previous");
            string? prevVersion = Str(ReadJson(Path.Combine(prevDir, "previous.json")), "version");
            if (rollback is not null && prevVersion is not null &&
                File.Exists(Path.Combine(prevDir, "WockcraftEngine.exe")))
            {
                Log($"rolling back {current} -> {prevVersion} (offline, from update/previous)");
                WriteJournal("rollback", current, prevVersion, "swapping");
                Snapshot(dir, Path.Combine(Upd, "redo"), current, "previous.json");
                SwapIn(dir, prevDir);
                // The build we just left becomes the new previous, so going
                // back is itself reversible.
                RemoveItem(prevDir);
                Directory.Move(Path.Combine(Upd, "redo"), prevDir);
                WriteJournal("rollback", current, prevVersion, "trial");
                ClearMarkers();
                return new Trial { Kind = "rollback", FromVersion = current, ToVersion = prevVersion };
            }
            if (rollback is not null) { Log("rollback asked but no previous build kept; ignoring"); ClearMarkers(); }

            // Staged update: install it when the user chose it (apply.json),
            // or automatically when auto-update is on and it is not skipped.
            var staged = ReadJson(Path.Combine(Upd, "staged", "staged.json"));
            string? stagedVersion = Str(staged, "version");
            string stagedTree = Path.Combine(Upd, "staged", "Wockcraft");
            if (stagedVersion is not null && Str(staged, "flavour") == "windows-app" &&
                Newer(stagedVersion, current) && Directory.Exists(stagedTree))
            {
                var cfg = ReadJson(Path.Combine(DataDir, "config.json"));
                bool auto = cfg is null || !cfg.TryGetPropertyValue("autoUpdate", out var a) ||
                            a is null || a.GetValue<bool>();
                bool skipped = Str(cfg, "skipVersion") == stagedVersion;
                bool chosen = File.Exists(Path.Combine(Upd, "apply.json"));
                if (chosen || (auto && !skipped))
                {
                    Log($"installing staged update {current} -> {stagedVersion}");
                    WriteJournal("update", current, stagedVersion, "swapping");
                    Snapshot(dir, prevDir, current, "previous.json");
                    SwapIn(dir, stagedTree);
                    WriteJournal("update", current, stagedVersion, "trial");
                    ClearMarkers();
                    return new Trial { Kind = "update", FromVersion = current, ToVersion = stagedVersion };
                }
                Log($"staged {stagedVersion} held: auto={auto} skipped={skipped} chosen={chosen}");
            }

            SnapshotCurrentIfNeeded(dir, current);
            return null;
        }
        catch (Exception ex)
        {
            // Never let update bookkeeping stop the app from starting.
            Log($"update step skipped: {ex.Message}");
            return null;
        }
    }

    /// <summary>Wait for the engine to answer /api/state with the expected version.</summary>
    public static bool WaitHealthy(Process engine, int port, string token, string version, int seconds)
    {
        using var handler = new HttpClientHandler { UseProxy = false };
        using var http = new HttpClient(handler) { Timeout = TimeSpan.FromSeconds(3) };
        var deadline = DateTime.UtcNow + TimeSpan.FromSeconds(seconds);
        while (DateTime.UtcNow < deadline)
        {
            if (engine.HasExited) return false;
            try
            {
                using var request = new HttpRequestMessage(HttpMethod.Get, $"http://127.0.0.1:{port}/api/state");
                request.Headers.Add("X-Wockcraft-Token", token);
                using var response = http.Send(request);
                if (response.IsSuccessStatusCode)
                {
                    string body = response.Content.ReadAsStringAsync().GetAwaiter().GetResult();
                    var state = JsonNode.Parse(body) as JsonObject;
                    if (Str(state, "version") == version) return true;
                }
            }
            catch { /* not up yet */ }
            Thread.Sleep(300);
        }
        return false;
    }

    /// <summary>The trial build is healthy: keep it, drop the journal/staged copy.</summary>
    public static void CommitTrial(string dir, Trial trial)
    {
        try
        {
            Log($"{trial.Kind} to {trial.ToVersion} healthy; kept. Previous build stays in update/previous");
            RemoveItem(Path.Combine(Upd, "journal.json"));
            RemoveItem(Path.Combine(Upd, "staged"));
            SnapshotCurrentIfNeeded(dir, trial.ToVersion);
        }
        catch (Exception ex) { Log($"commit tidy failed: {ex.Message}"); }
    }

    /// <summary>The trial build failed its health check: restore the old
    /// build from the local copy (offline) and do not try that version again.</summary>
    public static void RollBackTrial(string dir, Trial trial)
    {
        try
        {
            Log($"{trial.Kind} to {trial.ToVersion} failed health check; restoring {trial.FromVersion} offline");
            if (trial.Kind == "rollback")
            {
                // previous\ now holds the build we rolled back FROM.
                string prevDir = Path.Combine(Upd, "previous");
                if (Directory.Exists(prevDir))
                {
                    Snapshot(dir, Path.Combine(Upd, "redo"), trial.ToVersion, "previous.json");
                    SwapIn(dir, prevDir);
                    RemoveItem(prevDir);
                    Directory.Move(Path.Combine(Upd, "redo"), prevDir);
                }
            }
            else
            {
                string prevDir = Path.Combine(Upd, "previous");
                if (Directory.Exists(prevDir)) SwapIn(dir, prevDir);
                MarkFailed(trial.ToVersion);
            }
            RemoveItem(Path.Combine(Upd, "journal.json"));
            RemoveItem(Path.Combine(Upd, "staged"));
            ClearMarkers();
        }
        catch (Exception ex) { Log($"rollback of failed trial failed: {ex.Message}"); }
    }
}
