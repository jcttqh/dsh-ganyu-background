using System;
using System.Diagnostics;
using System.IO;
using System.Threading;
using GanyuChat;

// Compile with Speech.cs. Pass the path to source.ps1 as the sole argument
// if this executable is outside the Ganyu-Chat directory. Never plays sound.
internal static class SpeechTest
{
    static void Check(bool condition, string message)
    {
        if (!condition) throw new InvalidOperationException(message);
    }

    static void Rest(Speech s, string status)
    {
        Check(!s.Busy && s.Status == status && s.Mouth == 0 && s.Form == 0, "Expected " + status);
    }

    static void WaitUntil(Speech s, Func<bool> ready)
    {
        var timer = Stopwatch.StartNew();
        while (!ready())
        {
            if (timer.ElapsedMilliseconds > 15000) throw new TimeoutException(s.Status);
            Thread.Sleep(30);
            s.Tick();
            Check(s.Mouth >= 0 && s.Mouth <= 1 && s.Form >= -1 && s.Form <= 1, "Out of range");
            Check(s.Status != "error" || ready(), "TTS failed");
        }
    }

    static int Main(string[] args)
    {
        try
        {
            string path = args.Length > 0 ? Path.GetFullPath(args[0]) :
                Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "source.ps1");
            Check(File.Exists(path), "Missing source.ps1");
            using (var s = new Speech(true, path))
            {
                Rest(s, "idle");
                s.Start(new string[] { null, " " });
                Rest(s, "idle");

                s.Start(new[] { "你好，欢迎回来。", "今天，阳光正好。" });
                Check(s.Status == "loading" && s.Busy, "Start must be nonblocking");
                var elapsed = Stopwatch.StartNew();
                long first = 0;
                int pauses = 0, moving = 0;
                double peak = 0, minForm = 0, maxForm = 0;
                WaitUntil(s, delegate {
                    if (s.Played > 0 && first == 0) first = elapsed.ElapsedMilliseconds;
                    if (s.Played == 1 && s.Status == "loading") pauses++;
                    if (s.Mouth > 0.04) moving++;
                    peak = Math.Max(peak, s.Mouth);
                    minForm = Math.Min(minForm, s.Form);
                    maxForm = Math.Max(maxForm, s.Form);
                    return !s.Busy;
                });
                Rest(s, "idle");
                Check(s.Played == 2 && moving > 8 && peak > 0.20 && maxForm - minForm > 0.08,
                    "Expected speech-driven mouth motion across both sentences");
                Check(pauses == 0, "Second sentence not prefetched");
                Console.WriteLine("2 clips: first {0} ms, total {1} ms, {2} active frames, peak {3:F2}, form [{4:F2}, {5:F2}], no loading gap",
                    first, elapsed.ElapsedMilliseconds, moving, peak, minForm, maxForm);

                s.Start(new[] { "这句被打断。", "这句不应该开始。" });
                WaitUntil(s, () => s.Mouth > 0.08);
                Check(s.Played == 3 && s.Status == "playing", "No playback to interrupt");
                s.Start(new[] { "只读这一句。" });
                Check(s.Mouth == 0 && s.Form == 0 && s.Status == "loading", "Interrupted mouth state");
                WaitUntil(s, () => !s.Busy);
                Check(s.Played == 4, "Stale queued audio survived replacement");
                Rest(s, "idle");

                s.Start(new[] { "立刻停止。" });
                s.Stop();
                Rest(s, "idle");
                s.Start(new[] { "再次启动。" });
                WaitUntil(s, () => s.Played == 5);
                s.Stop();
                Rest(s, "idle");
                s.Start(new[] { new string('好', 2049) });
                WaitUntil(s, () => !s.Busy);
                Rest(s, "error");
                s.Start(new[] { "恢复。" });
                WaitUntil(s, () => s.Played == 6);
                s.Dispose();
                s.Tick();
                Rest(s, "idle");
                Console.WriteLine("PASS: replacement, stop, error recovery, repeated dispose");
            }
            using (var s = new Speech(true, path + ".missing"))
            {
                s.Start(new[] { "找不到语音脚本。" });
                WaitUntil(s, () => !s.Busy);
                Rest(s, "error");
                Check(s.Played == 0, "Unexpected playback");
            }
            using (var s = new Speech(true, path))
            {
                s.Start(new[] { "取消测试。" });
                Thread.Sleep(50);
                s.Stop();
                Thread.Sleep(100);
                s.Tick();
                Check(s.Played == 0, "Cancelled task started playing");
                Rest(s, "idle");
            }
            Console.WriteLine("PASS: missing script and cancellation during startup. No audio output.");
            return 0;
        }
        catch (Exception e)
        {
            Console.Error.WriteLine(e);
            return 1;
        }
    }
}
