# Read-only Core Audio diagnostics. No capture device, PCM, or system mix meter.
# Example: .\tests\CheckAudio.ps1 -Seconds 25 | ConvertTo-Json
[CmdletBinding()]
param(
    [ValidateRange(1, 600)][int]$Seconds = 1,
    [ValidateSet('Ganyu')][string]$ProcessName = 'Ganyu'
)

$ErrorActionPreference = 'Stop'
if (-not ('GanyuDiagnostics.AudioProbe' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Threading;

namespace GanyuDiagnostics
{
    // Unused slots preserve native vtable offsets. No audio setters are invoked.
    [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")]
    class DeviceEnumerator { }

    [ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IDeviceEnumerator {
        void Slot1();
        void GetDefaultAudioEndpoint(int flow, int role, out IDevice endpoint);
    }

    [ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IDevice {
        void Activate(ref Guid iid, uint context, IntPtr parameters,
                      [MarshalAs(UnmanagedType.IUnknown)] out object result);
    }

    [ComImport, Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IEndpointVolume {
        void Slot1(); void Slot2(); void Slot3(); void Slot4(); void Slot5(); void Slot6();
        void GetMasterVolumeLevelScalar(out float volume);
        void Slot8(); void Slot9(); void Slot10(); void Slot11(); void Slot12();
        void GetMute([MarshalAs(UnmanagedType.Bool)] out bool muted);
    }

    [ComImport, Guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface ISessionManager2 {
        void Slot1(); void Slot2();
        void GetSessionEnumerator(out ISessions list);
    }

    [ComImport, Guid("E2F5BB11-0570-40CA-ACDD-3AA01277DEE8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface ISessions {
        void GetCount(out int count);
        void GetSession(int index, [MarshalAs(UnmanagedType.IUnknown)] out object control);
    }

    [ComImport, Guid("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface ISessionControl2 {
        void GetState(out int state);
        void Slot2(); void Slot3(); void Slot4(); void Slot5(); void Slot6(); void Slot7();
        void Slot8(); void Slot9(); void Slot10(); void Slot11();
        [PreserveSig] int GetProcessId(out int pid);
    }

    [ComImport, Guid("87CE5498-68D6-44E5-9215-6DA47EF883D8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface ISessionVolume {
        void Slot1();
        void GetMasterVolume(out float volume);
        void Slot3();
        void GetMute([MarshalAs(UnmanagedType.Bool)] out bool muted);
    }

    [ComImport, Guid("C02216F6-8C67-4B5B-9D00-D008E73E0064"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMeter {
        void GetPeakValue(out float peak);
    }

    public sealed class AudioProbe
    {
        public string ProcessName;
        public bool ProcessSeen, SessionFound, SessionActiveSeen;
        public bool? EndpointMuted, SessionMuted;
        public double? EndpointVolumePercent, SessionVolumePercent, MaxPeak;
        public string EndpointError, SessionError;
        public int Samples, NonzeroSamples, SessionReadErrors;
        public double ElapsedSeconds;

        static void Release(object value) {
            if (value != null) Marshal.ReleaseComObject(value);
        }

        static T Get<T>(IDevice device) where T : class {
            Guid id = typeof(T).GUID;
            object service;
            device.Activate(ref id, 23, IntPtr.Zero, out service);
            return (T)service;
        }

        void Sample(ISessionManager2 manager, HashSet<int> targets) {
            ISessions list = null;
            try {
                manager.GetSessionEnumerator(out list);
                int count;
                list.GetCount(out count);
                for (int i = 0; i < count; i++) {
                    object session = null;
                    bool target = false;
                    try {
                        list.GetSession(i, out session);
                        var control = (ISessionControl2)session;
                        int pid;
                        // Skip shared-process sessions and all other applications.
                        if (control.GetProcessId(out pid) != 0 || !targets.Contains(pid)) continue;
                        target = SessionFound = true;
                        int state;
                        control.GetState(out state);
                        if (state == 1) SessionActiveSeen = true;
                        bool mute;
                        float gain, level;
                        var volume = (ISessionVolume)session;
                        volume.GetMute(out mute);
                        volume.GetMasterVolume(out gain);
                        SessionMuted = mute;
                        SessionVolumePercent = Math.Round(100.0 * gain, 2);
                        ((IMeter)session).GetPeakValue(out level);
                        MaxPeak = Math.Max(MaxPeak ?? 0, level);
                        Samples++;
                        if (level > 0) NonzeroSamples++;
                    } catch (COMException) {
                        // Sessions can expire between enumeration and measurement.
                        if (target) SessionReadErrors++;
                    } finally { Release(session); }
                }
            } finally { Release(list); }
        }

        public static AudioProbe Measure(string name, int seconds) {
            var report = new AudioProbe { ProcessName = name };
            var enumerator = (IDeviceEnumerator)new DeviceEnumerator();
            IDevice endpoint = null;
            IEndpointVolume output = null;
            ISessionManager2 manager = null;
            try {
                enumerator.GetDefaultAudioEndpoint(0, 0, out endpoint); // eRender, eConsole
                try { output = Get<IEndpointVolume>(endpoint); }
                catch (UnauthorizedAccessException) { report.EndpointError = "Access denied (0x80070005)"; }
                try { manager = Get<ISessionManager2>(endpoint); }
                catch (UnauthorizedAccessException) { report.SessionError = "Access denied (0x80070005)"; }
                long refresh = 0;
                var targets = new HashSet<int>();
                var clock = Stopwatch.StartNew();
                while (clock.ElapsedMilliseconds < 1000L * seconds) {
                    if (clock.ElapsedMilliseconds >= refresh) {
                        targets.Clear();
                        foreach (var p in Process.GetProcessesByName(name))
                            using (p) { targets.Add(p.Id); }
                        if (targets.Count != 0) report.ProcessSeen = true;
                        refresh = clock.ElapsedMilliseconds + 250;
                    }
                    if (manager != null && targets.Count > 0) report.Sample(manager, targets);
                    if (manager == null) break;
                    Thread.Sleep(35);
                }
                if (output != null) {
                    float gain;
                    bool muted;
                    output.GetMute(out muted);
                    output.GetMasterVolumeLevelScalar(out gain);
                    report.EndpointMuted = muted;
                    report.EndpointVolumePercent = Math.Round(100.0 * gain, 2);
                }
                report.ElapsedSeconds = Math.Round(clock.Elapsed.TotalSeconds, 3);
                return report;
            } finally {
                Release(manager); Release(output); Release(endpoint); Release(enumerator);
            }
        }
    }
}
'@
}
[GanyuDiagnostics.AudioProbe]::Measure($ProcessName, $Seconds)
