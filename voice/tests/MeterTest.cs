using System;
using System.Diagnostics;
using System.Threading;

namespace GanyuChat
{
    // Compile with VoiceMeter.cs as x64. Optional argument: current voice PID.
    static class MeterTest
    {
        static void Check(bool result, string name)
        {
            if (!result) throw new InvalidOperationException(name);
        }

        static VoiceMeter.Snapshot Wait(VoiceMeter meter, int pid, bool expectGpu)
        {
            var timer = Stopwatch.StartNew();
            var last = meter.Latest;
            while (timer.ElapsedMilliseconds < 8000)
            {
                meter.Track(pid);
                var s = meter.Latest;
                Check(s.Pid == pid, "stale PID");
                if (!Object.ReferenceEquals(s, last))
                {
                    Console.WriteLine("pid={0} vram={1} ram={2} cpu={3:F3} gpu={4:F3}",
                        s.Pid, s.Vram, s.Ram, s.Cpu, s.Gpu);
                    last = s;
                }
                if (s.Ram > 0 && s.Cpu >= 0 && s.Cpu <= 100 &&
                    (!expectGpu || (s.Vram > 0 && s.Gpu >= 0 && s.Gpu <= 100))) return s;
                Thread.Sleep(25);
            }
            throw new TimeoutException("no complete sample");
        }

        static void Empty(VoiceMeter.Snapshot s, int pid)
        {
            Check(s.Pid == pid && !s.Vram.HasValue && !s.Ram.HasValue &&
                !s.Cpu.HasValue && !s.Gpu.HasValue, "missing counters must be null");
        }

        static void Main(string[] args)
        {
            int self = Process.GetCurrentProcess().Id;
            using (var meter = new VoiceMeter())
            {
                Empty(meter.Latest, 0);
                if (args.Length > 0)
                {
                    int pid = Int32.Parse(args[0]);
                    var s = Wait(meter, pid, true);
                    Console.WriteLine("dedicated GPU memory {0:F3} GiB", s.Vram / 1073741824.0);
                }
                Wait(meter, self, false);
                meter.Track(Int32.MaxValue);
                Thread.Sleep(200);
                Empty(meter.Latest, Int32.MaxValue);
                for (int i = 0; i < 100; i++) { meter.Track(self); meter.Track(-1); }
                Thread.Sleep(100);
                Empty(meter.Latest, 0);
                Wait(meter, self, false);
                meter.Track(0);
                Empty(meter.Latest, 0);
                meter.Dispose();
                meter.Track(self);
                Empty(meter.Latest, 0);
            }
            Console.WriteLine("PASS meter sampling, missing PID, pause, resume, PID switch, dispose");
        }
    }
}
