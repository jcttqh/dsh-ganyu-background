# Silent end-to-end test. Only synthetic text crosses the child process boundary.
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$voice = Join-Path $PSScriptRoot 'source.ps1'
foreach ($path in @($PSCommandPath,$voice)) {
    if ([BitConverter]::ToString([IO.File]::ReadAllBytes($path),0,3) -ne 'EF-BB-BF') { throw 'Expected UTF-8 BOM' }
}

function ConvertTo-VoiceBase64([string]$text) {
    return [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($text))
}

function Test-VoiceWave([byte[]]$bytes) {
    $ascii = [Text.Encoding]::ASCII
    if ($bytes.Length -lt 44 -or $ascii.GetString($bytes,0,4) -cne 'RIFF' -or
        $ascii.GetString($bytes,8,4) -cne 'WAVE' -or
        [BitConverter]::ToUInt32($bytes,4) -ne ($bytes.Length - 8)) { throw 'Bad WAVE envelope' }
    $rate = 0
    $start = 0
    $size = 0
    for ($p = 12; $p + 8 -le $bytes.Length; $p += $n + ($n % 2)) {
        $tag = $ascii.GetString($bytes,$p,4)
        $n = [BitConverter]::ToUInt32($bytes,$p+4)
        $p += 8
        if ($p + $n -gt $bytes.Length) { throw 'Truncated RIFF chunk' }
        if ($tag -ceq 'fmt ') {
            $rate = [BitConverter]::ToUInt32($bytes,$p+4)
            if ($n -lt 16 -or $rate -lt 8000 -or [BitConverter]::ToUInt16($bytes,$p) -ne 1 -or
                [BitConverter]::ToUInt16($bytes,$p+2) -ne 1 -or [BitConverter]::ToUInt16($bytes,$p+14) -ne 16) {
                throw 'Expected 16-bit mono PCM'
            }
        }
        if ($tag -ceq 'data') { $size = $n; $start = $p }
    }
    if ($rate -eq 0 -or $size -lt $rate/5 -or ($size % 2) -ne 0) { throw 'Missing or short PCM' }
    $active = 0
    for ($p = $start; $p -lt $start + $size; $p += 64) {
        if ([Math]::Abs([int][BitConverter]::ToInt16($bytes,$p)) -gt 120) { $active++ }
    }
    if ($active -lt 10) { throw 'Silent PCM' }
    return [Math]::Round($size/2.0/$rate, 3)
}

$cases = @(
    @('37', (ConvertTo-VoiceBase64 '你好。'), $true),
    @('38', '***invalid***', $false),
    @('39', '/w==', $false),
    @('40', '', $false),
    @('41', (ConvertTo-VoiceBase64 "  `r`n "), $false),
    @('42', (ConvertTo-VoiceBase64 ('山' * 2049)), $false),
    @('43', (ConvertTo-VoiceBase64 "今天的天空很蓝。`n我们一起看看远处的群山吧。"), $true),
    @('bad-id', 'QQ==', $false),
    @('-1', (ConvertTo-VoiceBase64 '编号 123，内容是 A 和 B。'), $true),
    @('4294967297', (ConvertTo-VoiceBase64 '明天见。'), $true)
)
$proc = [Diagnostics.Process]::new()
$info = $proc.StartInfo
$info.FileName = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$info.Arguments = '-NoProfile -NonInteractive -File "' + $voice + '"'
$info.UseShellExecute = $false
$info.CreateNoWindow = $true
$info.RedirectStandardInput = $true
$info.RedirectStandardOutput = $true
$info.RedirectStandardError = $true
$started = $false
$durations = @()
try {
    $started = $proc.Start()
    $errors = $proc.StandardError.ReadToEndAsync()
    foreach ($case in $cases) {
        $id,$payload,$good = $case
        $proc.StandardInput.WriteLine("$id $payload")
        $proc.StandardInput.Flush()
        $line = $proc.StandardOutput.ReadLineAsync()
        if (-not $line.Wait(20000)) { throw "Timeout on $id" }
        $response = $line.Result
        if ($id -eq 'bad-id') { $id = '0' }
        if (-not $good) {
            if ($response -cne "$id ERROR") { throw "Invalid case not rejected for $id" }
            continue
        }
        if ($response -cnotmatch "^$id ([A-Za-z0-9+/]+={0,2})$") { throw "Bad response for $id" }
        $bytes = [Convert]::FromBase64String($Matches[1])
        $seconds = Test-VoiceWave $bytes
        $durations += $seconds
        Write-Output "ID $id OK, $($bytes.Length) bytes, $seconds seconds"
    }
    if ($durations[1] -le $durations[0]*2) { throw 'Long text did not produce longer speech' }
    $proc.StandardInput.Close()
    if (-not $proc.WaitForExit(5000)) { throw 'Child failed to exit on EOF' }
    if ($proc.ExitCode -ne 0 -or $errors.Result.Length -gt 0) { throw "Unexpected child error: $($errors.Result)" }
    if ($null -ne $proc.StandardOutput.ReadLine()) { throw 'Unexpected stdout after EOF' }
    Write-Output "PASS $($cases.Count) IPC frames, no stderr, clean EOF, no playback."
} finally {
    if ($started -and -not $proc.HasExited) { $proc.Kill() }
    $proc.Dispose()
}
