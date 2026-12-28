using System;
using System.Diagnostics;
using System.IO;
using System.Threading;

namespace GanyuChat
{
    // Compile with Speech.cs and run from Ganyu-Chat. No actual playback.
    static class StreamTest
    {
        static void Check(bool ok, string message)
        {
            if (!ok) throw new Exception(message);
        }

        static void Pump(Speech speech, Func<bool> condition)
        {
            var clock = Stopwatch.StartNew();
            while (!condition())
            {
                if (clock.ElapsedMilliseconds > 7000) throw new TimeoutException(speech.State);
                Thread.Sleep(15);
                speech.Tick();
            }
        }

        public static void Main()
        {
            using (var s = new Speech(true, Path.GetFullPath(@"tests\MockStream.ps1"),
                Path.GetFullPath(@"tests\MockStandard.ps1")))
            {
                s.Prepare();
                Pump(s, () => s.State == "standby");
                int worker = s.WorkerId;
                var clock = Stopwatch.StartNew();
                s.Start(new[] { "stream？" });
                Pump(s, () => s.Played == 1);
                Check(s.FirstAudioMs >= 0 && s.FirstAudioMs < 340, "waited for the last block");
                Check(s.Mouth > 0.1 && s.Question, "mouth and question at sentence start");
                int firstAudio = s.FirstAudioMs;
                s.Append(new[] { "single" });
                Check(s.Status == "playing" && s.Played == 1 && s.Question && s.Mouth > 0.1,
                    "append interrupted the streaming sentence");
                Pump(s, () => s.Played == 2);
                Check(clock.ElapsedMilliseconds >= 1190 && !s.Question, "one count per sentence and no early mood switch");
                Pump(s, () => !s.Busy);
                Check(s.Played == 2 && !s.Fallback && s.Status == "idle" && s.Underruns == 0, "continuous queue");
                Check(s.WorkerId == worker && s.FirstAudioMs == firstAudio, "append reset the worker or first audio time");
                Check(s.Finished == 2 && s.Voiced == 2, "count multiblock only once on completion");
                Console.WriteLine("PASS early audio {0} ms, mid-stream append, two sentences, no gaps", s.FirstAudioMs);
                s.Start(new[] { "gap" });
                Pump(s, () => s.Underruns == 1);
                Check(s.Busy && s.Played == 3, "inter-block gap");
                Pump(s, () => !s.Busy);
                Check(s.Underruns == 1, "count exactly one starvation episode");
                s.Start(new[] { "cancel?", "unused" });
                Pump(s, () => s.Question);
                s.Start(new[] { "single" });
                Check(!s.Question && s.Underruns == 0 && s.Mouth == 0, "empty output on cancel");
                Pump(s, () => !s.Busy);
                Check(s.Played == 5 && s.WorkerId == worker && !s.Fallback, "drain old chunks and reuse worker");
                Check(s.Finished == 4 && s.Voiced == 4, "exclude cancelled blocks");
                s.Start(new[] { "partial", "single" });
                Pump(s, () => !s.Busy);
                Check(s.Played == 7 && s.Fallback && s.Reason == "hq_synthesis", "no repeated partial sentence");
                Check(s.Finished == 5 && s.Voiced == 5, "partial failure not counted as complete");
                Console.WriteLine("PASS gap handling, interrupt, drain, legacy reply and partial failure");
            }
            using (var s = new Speech(true, Path.GetFullPath(@"tests\MockStream.ps1"),
                Path.GetFullPath(@"tests\MockStandard.ps1")))
            {
                s.Start(new[] { "silent" });
                Pump(s, () => !s.Busy);
                Check(s.Played == 1 && s.Finished == 1 && s.Voiced == 0, "silent clip");
                Console.WriteLine("PASS silent PCM is not marked as voice");
            }
        }
    }
}
