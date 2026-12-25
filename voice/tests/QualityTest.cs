using System;
using System.Diagnostics;
using System.IO;
using System.Threading;

namespace GanyuChat
{
    // Compile with Speech.cs, run from Ganyu-Chat. Uses no real voice engine.
    public static class QualityTest
    {
        static void Check(bool ok, string label)
        {
            if (!ok) throw new Exception(label);
        }

        static void Wait(Speech s, Func<bool> done)
        {
            var timer = Stopwatch.StartNew();
            while (!done())
            {
                if (timer.ElapsedMilliseconds > 10000)
                    throw new TimeoutException(s.State + " / " + s.Reason);
                Thread.Sleep(15);
                s.Tick();
            }
        }

        public static void Main()
        {
            string hq = Path.GetFullPath(@"tests\MockVoice.ps1");
            string standard = Path.GetFullPath(@"tests\MockStandard.ps1");
            using (var s = new Speech(true, hq, standard))
            {
                Check(s.Selected == "hq" && s.Actual == "none", "default selection");
                s.Prepare();
                Wait(s, () => s.State == "standby");
                int process = s.WorkerId;
                Check(process > 0 && s.Actual == "hq", "warmup");
                s.Start(new[]{"slow","discard"});
                Thread.Sleep(90);
                s.Start(new[]{"discard"});
                s.Stop();
                s.Start(new[]{"first","retry","last"});
                Check(s.State == "draining" && s.Played == 0, "discarding stale responses");
                Wait(s, () => s.Played > 0);
                Check(s.State == "playing" && s.WorkerId == process && s.Actual == "hq", "reuse");
                Wait(s, () => !s.Busy);
                Check(s.Fallback && s.Reason == "hq_synthesis" && s.Selected == "hq" &&
                    s.Actual == "standard" && s.Played == 3, "retry unheard clip only");
                s.Select("hq");
                s.Prepare();
                Wait(s, () => s.State == "standby");
                Check(!s.Fallback && s.Actual == "hq" && s.WorkerId != process, "manual retry");
                s.Start(new[]{"slow"});
                s.Select("standard");
                s.Start(new[]{"retry"});
                Wait(s, () => !s.Busy);
                Check(s.Selected == "standard" && s.Actual == "standard" && !s.Fallback &&
                    s.Played == 4, "explicit standard mode");
                s.Start(new[]{"fail"});
                Wait(s, () => !s.Busy);
                Check(s.State == "error" && s.Played == 4 && s.Actual == "none", "no unconverted audio");
            }
            using (var s = new Speech(true, hq + ".missing", standard))
            {
                s.Start(new[]{"fallback"});
                Wait(s, () => !s.Busy);
                Check(s.Fallback && s.Played == 1 && s.Reason == "hq_start", "missing HQ engine");
            }
            using (var s = new Speech(true, hq, standard, 1800))
            {
                s.Prepare();
                Wait(s, () => s.State == "standby");
                Check(!s.Fallback, "ready signal");
                s.Start(new[]{"timeout"});
                Wait(s, () => !s.Busy);
                Check(s.Fallback && s.Played == 1 && s.Reason == "hq_timeout", "timeout fallback");
            }
            Console.WriteLine("PASS quality, warmup, cancellation, process reuse, fallback, retry, timeout and silent errors");
        }
    }
}
