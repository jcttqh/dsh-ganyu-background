using Microsoft.Win32;
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Threading.Tasks;

namespace GanyuChat
{
    // Sample once before prewarming, then off the UI thread. Only process
    // names and Steam's local running flags are needed, even when minimized.
    internal sealed class GameWatch
    {
        const int IntervalMs = 1200, QuietMs = 8000;
        readonly string file = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "game-processes.txt");
        readonly HashSet<string> extra = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        DateTime updated;
        Task<bool?> sample;
        bool started;
        long next, quietSince = -1;
        internal bool Active { get; private set; }
        internal bool CoolingDown { get { return quietSince >= 0; } }

        internal void Observe(bool running, long now)
        {
            if (running) { Active = true; quietSince = -1; }
            else if (Active)
            {
                if (quietSince < 0) quietSince = now;
                if (now - quietSince >= QuietMs) { Active = false; quietSince = -1; }
            }
        }

        internal void Poll(long now, bool enabled)
        {
            if (!enabled)
            {
                Active = false;
                quietSince = -1;
                started = false;
                return;
            }
            if (sample != null)
            {
                if (!sample.IsCompleted) return;
                if (started && sample.Result.HasValue) Observe(sample.Result.Value, now);
                sample = null;
            }
            if (!started)
            {
                Observe(Detect() == true, now);
                started = true;
                next = now + IntervalMs;
            }
            else if (now >= next)
            {
                next = now + IntervalMs;
                sample = Task.Run((Func<bool?>)Detect);
            }
        }

        // Steam also runs desktop software, redistributables and EA's helper.
        internal static bool SteamGame(string id)
        {
            int n;
            return Int32.TryParse(id, out n) && n > 0 && n != 431960 && n != 1905180 &&
                n != 228980 && n != 1182480 && n != 250820;
        }

        static bool SteamRunning()
        {
            using (var root = Registry.CurrentUser.OpenSubKey(@"Software\Valve\Steam"))
            {
                if (root == null) return false;
                if (SteamGame(Convert.ToString(root.GetValue("RunningAppID")))) return true;
                // RunningAppID can change when another app is launched.
                using (var apps = root.OpenSubKey("Apps"))
                {
                    if (apps == null) return false;
                    foreach (string id in apps.GetSubKeyNames())
                    {
                        if (!SteamGame(id)) continue;
                        using (var app = apps.OpenSubKey(id))
                            if (app != null && Convert.ToString(app.GetValue("Running")) == "1") return true;
                    }
                }
            }
            return false;
        }

        void RefreshNames()
        {
            try
            {
                DateTime stamp = File.GetLastWriteTimeUtc(file);
                if (stamp == updated) return;
                string[] lines = File.Exists(file) ? File.ReadAllLines(file) : new string[0];
                extra.Clear();
                foreach (string raw in lines)
                {
                    string name = raw.Trim();
                    if (name.Length == 0 || name.StartsWith("#")) continue;
                    if (name.EndsWith(".exe", StringComparison.OrdinalIgnoreCase))
                        name = name.Substring(0, name.Length - 4);
                    if (name.Length > 0) extra.Add(name);
                }
                updated = stamp;
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }

        bool? Detect()
        {
            try
            {
                RefreshNames();
                bool steam = false, game = false;
                foreach (Process process in Process.GetProcesses())
                using (process)
                {
                    if (game) continue;
                    string name;
                    try { name = process.ProcessName; }
                    catch (InvalidOperationException) { continue; }
                    if (name.Equals("steam", StringComparison.OrdinalIgnoreCase)) steam = true;
                    else if (name.Equals("FC27", StringComparison.OrdinalIgnoreCase) ||
                        name.Equals("EAAntiCheat.GameServiceLauncher", StringComparison.OrdinalIgnoreCase) ||
                        extra.Contains(name)) game = true;
                }
                return game || (steam && SteamRunning());
            }
            catch (Exception) { return null; } // A missed sample must not unload or reload a worker.
        }
    }
}
