using System;
using System.Diagnostics;
using System.IO;
using System.Threading;

namespace GanyuChat
{
    // Synthetic observations and silent mock workers only.
    static class GameModeTest
    {
        static void Check(bool ok, string label)
        {
            if (!ok) throw new Exception(label);
        }

        static void Wait(Speech s, Func<bool> done)
        {
            var clock = Stopwatch.StartNew();
            while (!done())
            {
                if (clock.ElapsedMilliseconds > 10000)
                    throw new TimeoutException(s.State + " / " + s.Reason);
                Thread.Sleep(15);
                s.Tick();
            }
        }

        static void Paused(Speech s)
        {
            Check(s.GameMode && s.State == "paused" && s.Actual == "none" &&
                s.WorkerId == 0 && !s.Busy && !s.Fallback, "game pauses all synthesis");
        }

        public static void Main()
        {
            Directory.SetCurrentDirectory(AppDomain.CurrentDomain.BaseDirectory);
            Check(GameWatch.SteamGame("4080220"), "FC 27");
            foreach (string id in new[] { "", "0", "1905180", "431960", "228980", "1182480" })
                Check(!GameWatch.SteamGame(id), "ignore utility or inactive ID " + id);

            var watch = new GameWatch();
            watch.Observe(false, 0);
            Check(!watch.Active, "idle startup");
            watch.Observe(true, 100);
            Check(watch.Active, "immediate entry");
            watch.Observe(false, 200);
            watch.Observe(true, 8000);
            watch.Observe(false, 8500);
            watch.Observe(false, 16499);
            Check(watch.Active, "launcher handoff resets grace period");
            watch.Observe(false, 16500);
            Check(!watch.Active, "eight seconds after last game exits");

            string hq = Path.GetFullPath(@"tests\MockVoice.ps1");
            using (var s = new Speech(true))
            {
                s.Select("standard");
                Check(s.Selected == "hq" && s.WorkerId == 0, "HQ only by default");
            }
            using (var s = new Speech(true, hq, null))
            {
                s.Prepare();
                Wait(s, () => s.State == "standby");
                Check(s.Actual == "hq", "HQ ready");
                using (var old = Process.GetProcessById(s.WorkerId))
                {
                    s.Start(new[] { "slow", "retry" });
                    s.SetGameMode(true, true);
                    Check(old.WaitForExit(3000), "HQ worker exited");
                }
                Paused(s);
                s.Select("standard");
                s.Prepare();
                s.Start(new[] { "ignored" });
                s.Tick();
                Paused(s);
                s.SetGameMode(false, true);
                Wait(s, () => s.State == "standby");
                Check(!s.GameMode && s.Selected == "hq" && s.Actual == "hq" &&
                    s.Played == 0 && !s.Busy, "HQ restored without replay");
                s.Start(new[] { "retry" });
                Wait(s, () => !s.Busy);
                Check(s.State == "error" && !s.Fallback && s.Actual == "none" &&
                    s.Played == 0, "synthesis failure stays silent");
            }
            using (var s = new Speech(true, hq + ".missing", null))
            {
                s.Prepare();
                Check(s.State == "error" && !s.Fallback && s.WorkerId == 0 &&
                    s.Actual == "none", "missing HQ worker stays silent");
            }
            using (var s = new Speech(true, Path.GetFullPath(@"tests\MockStream.ps1"), null))
            {
                s.Start(new[] { "gap", "next" });
                Wait(s, () => s.Played == 1);
                s.SetGameMode(true, false);
                Paused(s);
                s.SetGameMode(false, false);
                Check(s.WorkerId == 0 && !s.GameMode && s.Selected == "hq", "muted restore is lazy");
                s.Prepare();
                Wait(s, () => s.State == "standby");
                Check(s.Actual == "hq" && s.Played == 1 && !s.Busy, "no replay of interrupted stream");
            }
            using (var a = new Actor(true, null, new Speech(true, hq, null)))
            {
                a.SetGameMode(true);
                a.Input.Events.Enqueue(new MessageEvent { type="Stop", source="session", turn="during", text="游戏中。" });
                a.Step(false);
                Paused(a.Voice);
                Check(!a.Waiting && a.Owner == "none", "drop in-game reply");
                a.SetGameMode(false);
                a.Step(false);
                Check(!a.Voice.Busy && a.Voice.Played == 0, "no backlog on exit");
                a.Input.Events.Enqueue(new MessageEvent { type="Stop", source="session", turn="after", text="你好，今天辛苦啦。" });
                a.Step(false);
                Wait(a.Voice, () => a.Voice.Played == 1);
                Check(a.Voice.Actual == "hq", "fresh reply after game");
            }
            using(var a=new Actor(true,null,new Speech(true,hq,null),greetOnReady:true)){
                a.SetGameMode(true);
                a.Step(false);
                Paused(a.Voice);
                a.SetGameMode(false);
                Wait(a.Voice,()=>a.Voice.State=="standby");
                a.Muted=true;
                a.Step(false);
                Check(!a.Voice.Busy,"no greeting while muted");
                a.Muted=false;a.Disabled=true;
                a.Step(false);
                Check(!a.Voice.Busy,"no greeting while hidden");
                a.Disabled=false;
                a.Step(false);
                Check(a.Origin=="startup" && a.Voice.Busy,"startup greeting");
                Wait(a.Voice,()=>!a.Voice.Busy);
                a.SetGameMode(true);
                a.SetGameMode(false);
                Wait(a.Voice,()=>a.Voice.State=="standby");
                a.Step(false);
                Check(!a.Voice.Busy && a.Voice.Played==1,"no repeat after rewarm");
            }
            Console.WriteLine("PASS game pause, HQ restore, silent failure and one startup greeting");
        }
    }
}
