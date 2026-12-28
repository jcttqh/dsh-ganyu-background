using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

namespace GanyuChat
{
    // UI-thread owner. Only synthesis and decoding run off the UI thread.
    internal sealed class Speech : IDisposable
    {
        readonly bool silent;
        readonly string hqPath, standardPath;
        readonly int hqTimeoutMs;
        readonly Queue<string> queue = new Queue<string>();
        readonly Stopwatch position = new Stopwatch();
        readonly Stopwatch loading = new Stopwatch();
        Voice voice;
        readonly Stopwatch firstAudio = new Stopwatch();
        readonly Queue<Clip> output = new Queue<Clip>();
        readonly WaveOut device = new WaveOut();
        long submitted;
        int rate, ahead;
        Request pending;
        bool disposed, discard, waitingMore;
        public int FirstAudioMs { get; private set; }
        public int Underruns { get; private set; }
        public bool Question { get; private set; }

        public bool Busy { get { return output.Count != 0 || queue.Count != 0 || pending != null && !discard; } }
        public string Selected { get; private set; }
        public bool Fallback { get; private set; }
        public string Reason { get; private set; }
        public bool GameMode { get; private set; }
        string Engine { get { return Fallback ? "standard" : Selected; } }
        public string Actual { get { return voice == null || !voice.Running ? "none" : Engine; } }
        public string State {
            get {
                if (GameMode) return "paused";
                if (Status == "error" || Status == "playing") return Status;
                if (voice != null && !voice.Running) return "error";
                if (voice != null && !voice.Ready && Engine == "hq") return "starting";
                if (discard) return "draining";
                return Status == "loading" ? "loading" : voice == null ? "idle" : "standby";
            }
        }
        internal int WorkerId { get { return voice == null ? 0 : voice.Id; } }
        public double Mouth { get; private set; }
        public double Form { get; private set; }
        public string Status { get; private set; }
        public int Played { get; private set; }
        public int Finished { get; private set; }
        public int Voiced { get; private set; }
        bool sentenceSignal;

        // Desktop playback is HQ only. No alternate worker is configured,
        // even when startup or synthesis fails.
        public Speech(bool silent)
            : this(silent, Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "hq", "main.py"), null) { }

        // Test-only single-engine constructor for the original silent protocol checks.
        internal Speech(bool silent, string scriptPath)
            : this(silent, null, scriptPath) { }

        internal Speech(bool silent, string hqPath, string standardPath, int timeoutMs = 150000)
        {
            this.silent = silent;
            this.hqPath = hqPath;
            this.standardPath = standardPath;
            hqTimeoutMs = timeoutMs;
            Selected = hqPath == null ? "standard" : "hq";
            Reason = "none";
            Status = "idle";
        }

        public void Select(string quality)
        {
            if (disposed || (quality != "hq" && quality != "standard")) return;
            if (quality == "standard" && standardPath == null) return;
            if (Selected == quality && !Fallback && State != "error") return;
            Stop();
            CloseVoice();
            Selected = quality;
            Reason = "none";
            Fallback = false;
        }

        // Game pause owns the whole lifetime of the voice worker. Cancel
        // queued and in-flight speech so nothing will play retroactively.
        public void SetGameMode(bool enabled, bool prepare)
        {
            if (disposed || GameMode == enabled) return;
            GameMode = enabled;
            Stop();
            CloseVoice();
            Reason = "none";
            Fallback = false;
            if (!enabled && prepare) Prepare();
        }

        public void Prepare()
        {
            if (disposed || GameMode || voice != null) return;
            voice = new Voice(Engine == "hq" ? hqPath : standardPath);
            try { if (voice.Open()) return; }
            catch { }
            EngineFailure("start");
        }

        public void Start(string[] sentences)
        {
            if (disposed || GameMode) return;
            Stop();
            FirstAudioMs = -1;
            Underruns = 0;
            firstAudio.Restart();
            Append(sentences);
        }

        // Same turn, same stream. Keep the device buffers, mouth clock and
        // in-flight worker request intact while adding later Dot bubbles.
        internal void Append(string[] sentences)
        {
            if (disposed || GameMode || sentences == null) return;
            foreach (string s in sentences)
                if (!String.IsNullOrWhiteSpace(s)) queue.Enqueue(s);
            Prefetch();
        }

        void Prefetch()
        {
            if (queue.Count == 0 || ahead != 0) return;
            if (output.Count == 0) Status = "loading";
            if (pending != null) return; // A stopped turn still owns the next pipe response.
            if (voice == null) Prepare();
            if (voice == null || pending != null) return;
            Voice worker = voice;
            string text = queue.Peek();
            worker.BeginSentence();
            loading.Restart();
            var request = new Request();
            pending = request;
            request.Completion = Task.Run(() => worker.Synthesize(text, request.Parts.Enqueue));
        }

        // The single reader owns this worker's stdout until the final part,
        // even if the UI has cancelled and discarded all queued audio.
        sealed class Request
        {
            public readonly ConcurrentQueue<Clip> Parts = new ConcurrentQueue<Clip>();
            public Task<bool> Completion;
        }

        void StartHead()
        {
            var head = output.Peek();
            if (head.First)
            {
                ahead--;
                Played++;
                Question = head.Question;
                if (FirstAudioMs < 0) FirstAudioMs = (int)firstAudio.ElapsedMilliseconds;
            }
            Status = "playing";
        }

        // Submit available blocks without waiting for the preceding block
        // to finish. Keep at most one future sentence in the device queue.
        bool Submit(Clip clip)
        {
            bool empty = output.Count == 0;
            if (empty)
            {
                rate = clip.Rate;
                submitted = 0;
            }
            if (!silent && !device.Write(clip)) return false;
            clip.Start = submitted;
            submitted += clip.Samples;
            output.Enqueue(clip);
            if (clip.First)
            {
                // Commit the sentence once. An engine failure after a partial
                // response must never repeat already spoken words.
                clip.Question = queue.Dequeue().IndexOfAny(new[] { '？', '?' }) >= 0;
                ahead++;
            }
            if (empty)
            {
                if (waitingMore && !clip.First) Underruns++;
                waitingMore = false;
                position.Restart();
                StartHead();
            }
            return true;
        }

        void ResetOutput()
        {
            device.Close();
            output.Clear();
            position.Reset();
            ahead = 0;
            waitingMore = false;
            Mouth = Form = 0;
        }

        void Retire()
        {
            while (output.Count != 0)
            {
                var head = output.Peek();
                if (silent)
                {
                    if (position.Elapsed.TotalSeconds * rate < head.Start + head.Samples) break;
                }
                else if (!device.PopDone()) break;
                // Count only normally retired audio, never buffers released
                // through reset/cancel. A sentence may span several clips.
                if(head.First)sentenceSignal=false;
                if(!sentenceSignal)sentenceSignal=head.HasSignal();
                if(!head.More){
                    Finished++;
                    if(sentenceSignal)Voiced++;
                }
                output.Dequeue();
                if (output.Count != 0) StartHead();
                else
                {
                    ResetOutput();
                    waitingMore = head.More;
                }
            }
        }

        public void Tick()
        {
            bool timedOut = pending != null && !pending.Completion.IsCompleted &&
                loading.ElapsedMilliseconds > (Engine == "hq" ? hqTimeoutMs : 30000);
            if (discard)
            {
                if (!pending.Completion.IsCompleted && !timedOut) return;
                if (timedOut) CloseVoice();
                pending = null;
                discard = false;
                Prefetch();
                return;
            }
            if (voice != null && pending == null && output.Count == 0 && (!voice.Running ||
                (Engine == "hq" && !voice.Ready && voice.Age > hqTimeoutMs)))
            {
                EngineFailure(voice.Running ? "timeout" : "exit");
                return;
            }
            if (!Busy) return;
            Retire();
            if (pending != null)
            {
                Clip part;
                while (pending.Parts.TryPeek(out part))
                {
                    // A fallback engine may have a different sample rate.
                    if (output.Count != 0 && rate != part.Rate) break;
                    pending.Parts.TryDequeue(out part);
                    if (!Submit(part))
                    {
                        Stop();
                        Reason = "playback";
                        Status = "error";
                        return;
                    }
                }
                // Test completion before emptiness to avoid racing the last publish.
                if (pending.Completion.IsCompleted && pending.Parts.IsEmpty)
                {
                    bool success = pending.Completion.Status == TaskStatus.RanToCompletion && pending.Completion.Result;
                    pending = null;
                    if (!success) EngineFailure("synthesis");
                }
                else if (timedOut) EngineFailure("timeout");
            }
            if (Status == "error") return;
            Prefetch();
            if (output.Count == 0) { Status = Busy ? "loading" : "idle"; return; }

            var current = output.Peek();
            double played = position.Elapsed.TotalSeconds;
            if (!silent) played = device.Time(rate, played);
            double open, shape;
            current.Measure(Math.Max(0, played - (double)current.Start / rate), out open, out shape);
            Mouth += (open - Mouth) * (open > Mouth ? 0.72 : 0.48);
            Form += (shape - Form) * 0.38;
        }

        void EngineFailure(string cause)
        {
            Reason = Engine + "_" + cause;
            CloseVoice();
            if (Engine == "hq" && standardPath != null)
            {
                Fallback = true;
                Prepare();
                if (voice != null && queue.Count > 0 && pending == null) Prefetch();
                return;
            }
            Stop();
            Status = "error";
        }

        void CloseVoice()
        {
            if (voice != null) voice.Close(true);
            voice = null;
            pending = null;
            discard = false;
            loading.Reset();
        }

        public void Stop()
        {
            ResetOutput();
            Question = false;
            // Drain in-flight responses instead of restarting a warm GPU worker.
            // The replacement request cannot touch this pipe until the read ends.
            discard = pending != null;
            if (discard && voice != null) voice.Interrupt();
            queue.Clear();
            Status = "idle";
        }

        public void Dispose()
        {
            disposed = true;
            Stop();
            CloseVoice();
        }

        // One serial pipe per worker. The UI may retire it while it is starting
        // or waiting for output. Do not hold the gate during any blocking I/O.
        sealed class Voice
        {
            readonly string path;
            readonly object gate = new object();
            Process child;
            bool closed;
            int request;
            EventWaitHandle interrupt;

            // UI-thread only. Reset exclusively after the old pipe reader has
            // drained the terminal record, never on a worker starting late.
            public void BeginSentence() { if (interrupt != null) interrupt.Reset(); }
            public void Interrupt() { if (interrupt != null) interrupt.Set(); }

            public Voice(string path) { this.path = path; }

            readonly Stopwatch life = Stopwatch.StartNew();
            public long Age { get { return life.ElapsedMilliseconds; } }
            public volatile bool Ready;
            public int Id { get { lock (gate) return child == null ? 0 : child.Id; } }
            public bool Running { get { lock (gate) return child != null && !child.HasExited; } }
            public bool Open() { return Connect() != null; }

            Process Connect()
            {
                lock (gate)
                {
                    if (closed) return null;
                    if (child != null && !child.HasExited) return child;
                    if (child != null) child.Dispose();
                    child = null;
                }
                if (!File.Exists(path)) return null;
                bool rvc = String.Equals(Path.GetExtension(path),".py",StringComparison.OrdinalIgnoreCase);
                var info = new ProcessStartInfo {
                    FileName = rvc ? (Environment.GetEnvironmentVariable("GANYU_PYTHON") ?? "python.exe")
                        : Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe"),
                    Arguments = (rvc ? "-I -B -u \"" : "-NoProfile -NonInteractive -File \"") + path + "\"",
                    UseShellExecute = false, CreateNoWindow = true,
                    WindowStyle = ProcessWindowStyle.Hidden,
                    RedirectStandardInput = true, RedirectStandardOutput = true,
                    RedirectStandardError = true, StandardOutputEncoding = Encoding.ASCII
                };
                if (rvc && Path.GetFileName(Path.GetDirectoryName(path)) == "hq")
                {
                    string name = @"Local\Ganyu-Skip-" + Guid.NewGuid().ToString("N");
                    interrupt = new EventWaitHandle(false, EventResetMode.ManualReset, name);
                    info.EnvironmentVariables["GANYU_CANCEL_EVENT"] = name;
                }
                Process p = Process.Start(info);
                lock (gate)
                {
                    if (!closed)
                    {
                        child = p;
                        p.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs e) {
                            if (e.Data == "GANYU_READY") Ready = true;
                        };
                        p.BeginErrorReadLine();
                        return p;
                    }
                }
                Release(p, true);
                return null;
            }

            public bool Synthesize(string text, Action<Clip> publish)
            {
                try
                {
                    if (text.Length > 2048) return false;
                    Process p;
                    lock (gate) p = child;
                    if (p == null) return false;
                    string prefix = (++request).ToString(CultureInfo.InvariantCulture) + " ";
                    string line = prefix + Convert.ToBase64String(Encoding.UTF8.GetBytes(text));
                    byte[] frame = Encoding.ASCII.GetBytes(line + "\n");
                    Stream pipe = p.StandardInput.BaseStream;
                    pipe.Write(frame, 0, frame.Length);
                    pipe.Flush();
                    bool first = true;
                    for (;;)
                    {
                        string reply = p.StandardOutput.ReadLine();
                        if (reply == null || !reply.StartsWith(prefix, StringComparison.Ordinal)) return false;
                        string body = reply.Substring(prefix.Length);
                        if (body == "ERROR") return false;
                        bool more = body.StartsWith("+", StringComparison.Ordinal);
                        var clip = new Clip(Convert.FromBase64String(more ? body.Substring(1) : body));
                        clip.First = first;
                        clip.More = more;
                        Ready = true;
                        publish(clip);
                        if (!more) return true;
                        first = false;
                    }
                }
                catch (Exception) { return false; } // A closed pipe is normal on interruption.
            }

            static void Release(Process p, bool interrupt)
            {
                try
                {
                    if (interrupt && !p.HasExited) p.Kill();
                    else p.StandardInput.Close(); // EOF runs the synthesizer's finally block.
                }
                catch (InvalidOperationException) { }
                catch (IOException) { }
                catch (System.ComponentModel.Win32Exception) { }
                finally { p.Dispose(); }
            }

            public void Close(bool interrupt)
            {
                Process p;
                lock (gate)
                {
                    closed = true;
                    p = child;
                    child = null;
                }
                if (p != null) Release(p, interrupt);
                if (this.interrupt != null) { this.interrupt.Dispose(); this.interrupt = null; }
            }
        }

        // waveOut owns each prepared WAVEHDR and its PCM memory until DONE.
        // Both live in a single, stable native allocation. No callbacks touch
        // managed state or run after the form has been disposed.
        sealed class WaveOut
        {
            [StructLayout(LayoutKind.Sequential, Pack = 2)]
            struct Format
            {
                public ushort tag, channels;
                public uint rate, byteRate;
                public ushort align, bits, extra;
            }
            [StructLayout(LayoutKind.Sequential)]
            struct Header
            {
                public IntPtr data;
                public uint length, recorded;
                public IntPtr user;
                public uint flags, loops;
                public IntPtr next, reserved;
            }
            [StructLayout(LayoutKind.Sequential)]
            struct Clock { public uint type, value, extra; }

            [DllImport("winmm.dll")] static extern uint waveOutOpen(out IntPtr handle, uint id, ref Format format, IntPtr callback, IntPtr instance, uint flags);
            [DllImport("winmm.dll")] static extern uint waveOutPrepareHeader(IntPtr handle, IntPtr header, int size);
            [DllImport("winmm.dll")] static extern uint waveOutWrite(IntPtr handle, IntPtr header, int size);
            [DllImport("winmm.dll")] static extern uint waveOutUnprepareHeader(IntPtr handle, IntPtr header, int size);
            [DllImport("winmm.dll")] static extern uint waveOutGetPosition(IntPtr handle, ref Clock time, int size);
            [DllImport("winmm.dll")] static extern uint waveOutReset(IntPtr handle);
            [DllImport("winmm.dll")] static extern uint waveOutClose(IntPtr handle);

            static readonly int Size = Marshal.SizeOf(typeof(Header));
            static readonly int Flags = (int)Marshal.OffsetOf(typeof(Header), "flags");
            readonly Queue<IntPtr> blocks = new Queue<IntPtr>();
            IntPtr handle;

            public bool Write(Clip clip)
            {
                if (handle == IntPtr.Zero)
                {
                    var fmt = new Format { tag = 1, channels = 1, rate = (uint)clip.Rate,
                        byteRate = (uint)(clip.Rate * 2), align = 2, bits = 16 };
                    IntPtr opened;
                    if (waveOutOpen(out opened, UInt32.MaxValue, ref fmt, IntPtr.Zero, IntPtr.Zero, 0) != 0)
                        return false;
                    handle = opened;
                }
                int bytes = clip.Samples * 2;
                IntPtr mem = Marshal.AllocHGlobal(Size + bytes);
                var h = new Header { data = IntPtr.Add(mem, Size), length = (uint)bytes };
                Marshal.StructureToPtr(h, mem, false);
                Marshal.Copy(clip.Wav, clip.Offset, h.data, bytes);
                if (waveOutPrepareHeader(handle, mem, Size) != 0)
                {
                    Marshal.FreeHGlobal(mem);
                    return false;
                }
                blocks.Enqueue(mem);
                return waveOutWrite(handle, mem, Size) == 0;
            }

            public double Time(int rate, double fallback)
            {
                var time = new Clock { type = 2 }; // TIME_SAMPLES
                if (waveOutGetPosition(handle, ref time, 12) != 0) return fallback;
                if (time.type == 2) return (double)time.value / rate;
                if (time.type == 4) return (double)time.value / (rate * 2);
                if (time.type == 1) return time.value / 1000.0;
                return fallback;
            }

            public bool PopDone()
            {
                if ((Marshal.ReadInt32(blocks.Peek(), Flags) & 1) == 0) return false;
                if (waveOutUnprepareHeader(handle, blocks.Peek(), Size) != 0) return false;
                Marshal.FreeHGlobal(blocks.Dequeue());
                return true;
            }

            public void Close()
            {
                if (handle == IntPtr.Zero) return;
                if (blocks.Count != 0) waveOutReset(handle);
                while (blocks.Count > 0)
                {
                    IntPtr block = blocks.Dequeue();
                    if (waveOutUnprepareHeader(handle, block, Size) == 0)
                        Marshal.FreeHGlobal(block);
                }
                waveOutClose(handle);
                handle = IntPtr.Zero;
            }
        }

        sealed class Clip
        {
            public readonly byte[] Wav;
            public bool First, More, Question;
            public long Start;
            public int Samples { get { return samples; } }
            public int Rate { get { return rate; } }
            public int Offset { get { return offset; } }
            readonly int rate, offset, samples;

            // WinRT emits a variable-sized fmt chunk (18 bytes on this PC).
            // Walk RIFF chunks instead of assuming a fixed 44-byte header.
            public Clip(byte[] data)
            {
                Wav = data;
                if (data.Length < 44 || Tag(0) != "RIFF" || Tag(8) != "WAVE")
                    throw new InvalidDataException();
                for (int i = 12; i <= data.Length - 8; )
                {
                    int size = BitConverter.ToInt32(data, i + 4);
                    int start = i + 8;
                    if (size < 0 || size > data.Length - start) throw new InvalidDataException();
                    string tag = Tag(i);
                    if (tag == "fmt ")
                    {
                        if (size < 16 || BitConverter.ToInt16(data, start) != 1 ||
                            BitConverter.ToInt16(data, start + 2) != 1 ||
                            BitConverter.ToInt16(data, start + 14) != 16) throw new InvalidDataException();
                        rate = BitConverter.ToInt32(data, start + 4);
                    }
                    if (tag == "data") { offset = start; samples = size / 2; }
                    i = start + size + (size & 1);
                }
                if (rate < 8000 || rate > 192000 || samples <= 0) throw new InvalidDataException();
            }

            string Tag(int i) { return Encoding.ASCII.GetString(Wav, i, 4); }

            public bool HasSignal()
            {
                // A few isolated spikes are insufficient. Inspect only the
                // existing synthesis buffer, with no microphone or recording.
                int count = 0;
                for (int i = offset; i < offset + samples * 2; i += 2)
                    if (Math.Abs((int)BitConverter.ToInt16(Wav, i)) >= 128 && ++count >= 32) return true;
                return false;
            }

            public void Measure(double seconds, out double open, out double shape)
            {
                // A short look-ahead compensates for the animation's attack.
                // Use RMS for jaw opening and brightness for lip rounding.
                int first = Math.Max(0, (int)(seconds * rate) - rate / 200);
                int last = Math.Min(samples, first + rate / 25);
                double power = 0, difference = 0, prev = 0;
                for (int i = first; i < last; i++)
                {
                    double x = BitConverter.ToInt16(Wav, offset + i * 2);
                    power += x * x;
                    if (i > first) difference += (x - prev) * (x - prev);
                    prev = x;
                }
                double rms = Math.Sqrt(power / Math.Max(1, last - first));
                open = Math.Min(1, Math.Sqrt(Math.Max(0, rms - 105) / 4800));
                double brightness = Math.Sqrt(difference / Math.Max(1, power)) * rate / 16000;
                shape = Math.Max(-1, Math.Min(1, (brightness - 0.39) * 2.2)) * Math.Min(1, open * 2);
            }
        }
    }
}
