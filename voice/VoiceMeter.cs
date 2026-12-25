using System;
using System.Diagnostics;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Threading;

namespace GanyuChat
{
    // UI reads only complete snapshots. Each PID change gets a fresh target,
    // so a slow PDH call cannot overwrite a later subscription, even A -> B -> A.
    internal sealed class VoiceMeter : IDisposable
    {
        public sealed class Snapshot
        {
            public int Pid;
            public long? Vram, Ram;
            public double? Cpu, Gpu;
        }

        sealed class Target
        {
            public readonly int Pid;
            public volatile Snapshot Reading;
            public Target(int pid) { Pid = pid; Reading = new Snapshot { Pid = pid }; }
        }

        readonly AutoResetEvent changed = new AutoResetEvent(false);
        readonly object gate = new object();
        volatile Target target = new Target(0);
        volatile bool closed;
        public Snapshot Latest { get { return target.Reading; } }

        public VoiceMeter()
        {
            new Thread(Run) { Name = "Ganyu voice meter", IsBackground = true }.Start();
        }

        public void Track(int pid)
        {
            pid = Math.Max(0, pid);
            if (target.Pid == pid || closed) return;
            lock (gate)
            {
                if (closed || target.Pid == pid) return;
                target = new Target(pid);
                changed.Set();
            }
        }

        public void Dispose()
        {
            lock (gate)
            {
                if (closed) return;
                closed = true;
                target = new Target(0);
                changed.Set();
            }
        }

        void Run()
        {
            try
            {
                while (!closed)
                {
                    Target t;
                    lock (gate)
                    {
                        if (closed) break;
                        t = target;
                        changed.Reset();
                    }
                    if (t.Pid == 0) { changed.WaitOne(); continue; }
                    try
                    {
                        using (var process = Process.GetProcessById(t.Pid))
                        using (var gpu = new GpuQuery(t.Pid))
                        {
                            long last = 0;
                            double cpuSeconds = 0;
                            while (!closed && t == target)
                            {
                                var sample = new Snapshot { Pid = t.Pid };
                                process.Refresh();
                                if (process.HasExited) break;
                                try { sample.Ram = process.WorkingSet64; } catch { }
                                try
                                {
                                    double seconds = process.TotalProcessorTime.TotalSeconds;
                                    long now = Stopwatch.GetTimestamp();
                                    if (last != 0 && now > last && seconds >= cpuSeconds)
                                        sample.Cpu = Math.Min(100, 100.0 * (seconds - cpuSeconds) *
                                            Stopwatch.Frequency / (now - last) / Environment.ProcessorCount);
                                    cpuSeconds = seconds;
                                    last = now;
                                }
                                catch { last = 0; }
                                gpu.Sample(sample);
                                t.Reading = sample;
                                if (changed.WaitOne(1000)) break;
                            }
                        }
                    }
                    catch { } // Child may have exited between Track and OpenProcess.
                    if (t == target && !closed)
                    {
                        t.Reading = new Snapshot { Pid = t.Pid };
                        changed.WaitOne(1000);
                    }
                }
            }
            finally
            {
                lock (gate) { closed = true; changed.Dispose(); }
            }
        }

        sealed class GpuQuery : IDisposable
        {
            [DllImport("pdh.dll", ExactSpelling = true)]
            static extern uint PdhOpenQueryW(IntPtr source, IntPtr user, out IntPtr query);
            [DllImport("pdh.dll", ExactSpelling = true, CharSet = CharSet.Unicode)]
            static extern uint PdhAddEnglishCounterW(IntPtr query, string path, IntPtr user, out IntPtr counter);
            [DllImport("pdh.dll", ExactSpelling = true)]
            static extern uint PdhCollectQueryData(IntPtr query);
            [DllImport("pdh.dll", ExactSpelling = true)]
            static extern uint PdhGetFormattedCounterArrayW(IntPtr counter, uint format,
                ref uint bytes, out uint count, IntPtr buffer);
            [DllImport("pdh.dll", ExactSpelling = true)]
            static extern uint PdhCloseQuery(IntPtr query);

            // PDH_FMT_COUNTERVALUE_ITEM_W holds a name pointer and an aligned
            // value (CStatus plus a union of 64-bit integer and double).
            [StructLayout(LayoutKind.Sequential)]
            struct Item { public IntPtr name; public uint status; public long raw; }
            static readonly int stride = Marshal.SizeOf(typeof(Item));
            static readonly int statusOffset = (int)Marshal.OffsetOf(typeof(Item), "status");
            static readonly int rawOffset = (int)Marshal.OffsetOf(typeof(Item), "raw");
            const uint MoreData = 0x800007D2, Large = 0x400, Double = 0x200;
            IntPtr query, memory, engine, buffer;
            uint capacity;

            public GpuQuery(int pid)
            {
                try
                {
                    IntPtr q;
                    if (PdhOpenQueryW(IntPtr.Zero, IntPtr.Zero, out q) != 0) return;
                    query = q;
                    string instance = "(pid_" + pid.ToString(CultureInfo.InvariantCulture) + "_*)";
                    memory = Add(@"\GPU Process Memory" + instance + @"\Dedicated Usage");
                    engine = Add(@"\GPU Engine" + instance + @"\Utilization Percentage");
                }
                catch { Dispose(); } // PDH is optional on machines without GPU counters.
            }

            IntPtr Add(string path)
            {
                IntPtr counter;
                return PdhAddEnglishCounterW(query, path, IntPtr.Zero, out counter) == 0
                    ? counter : IntPtr.Zero;
            }

            public void Sample(Snapshot s)
            {
                if (query == IntPtr.Zero) return;
                try
                {
                    if (PdhCollectQueryData(query) != 0) return;
                    Read(memory, Large, s);
                    Read(engine, Double, s);
                }
                catch { Dispose(); }
            }

            void Read(IntPtr counter, uint format, Snapshot sample)
            {
                if (counter == IntPtr.Zero) return;
                uint bytes = capacity, count;
                uint result = PdhGetFormattedCounterArrayW(counter, format, ref bytes, out count, buffer);
                if (result == MoreData && bytes > capacity && bytes <= 4 * 1024 * 1024)
                {
                    // Keep a shared native buffer across samples. It grows only
                    // when the worker starts using additional engines or GPUs.
                    uint size = Math.Max(4096u, bytes);
                    IntPtr next = Marshal.AllocHGlobal((int)size);
                    if (buffer != IntPtr.Zero) Marshal.FreeHGlobal(buffer);
                    buffer = next;
                    bytes = capacity = size;
                    result = PdhGetFormattedCounterArrayW(counter, format, ref bytes, out count, buffer);
                }
                if (result != 0 || count > capacity / stride) return;
                for (int i = 0; i < count; ++i)
                {
                    int offset = i * stride;
                    uint status = unchecked((uint)Marshal.ReadInt32(buffer, offset + statusOffset));
                    if (status > 1) continue; // Only VALID_DATA and NEW_DATA.
                    long raw = Marshal.ReadInt64(buffer, offset + rawOffset);
                    if (format == Large)
                    {
                        if (raw >= 0) sample.Vram = (sample.Vram ?? 0) + raw;
                    }
                    else
                    {
                        double value = BitConverter.Int64BitsToDouble(raw);
                        if (value >= 0 && !double.IsInfinity(value))
                            sample.Gpu = Math.Max(sample.Gpu ?? 0, Math.Min(100, value));
                    }
                }
            }

            public void Dispose()
            {
                if (query != IntPtr.Zero) PdhCloseQuery(query);
                if (buffer != IntPtr.Zero) Marshal.FreeHGlobal(buffer);
                query = buffer = IntPtr.Zero;
            }
        }
    }
}
