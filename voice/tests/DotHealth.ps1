# 默认只看启动以来的计数。加 -Seconds 20 观察一段时间内的增量，不发消息或播放声音。
[CmdletBinding()]
param([ValidateRange(0,180)][int]$Seconds = 0)

$ErrorActionPreference = 'Stop'
$path = Join-Path (Split-Path -Parent $PSScriptRoot) 'status.json'
$keys = 'samples','turns','batches','queued','started','finished','voiced','lips'
function Read-DotHealth {
    $s = $null
    for ($i = 0; $i -lt 5; $i++) {
        try { $s = [IO.File]::ReadAllText($path) | ConvertFrom-Json } catch {}
        if ($s) { break }
        Start-Sleep -Milliseconds 60
    }
    if (!$s.pid -or !(Get-Process -Id $s.pid -ErrorAction SilentlyContinue)) { throw '没有正在运行的小雨，请先启动助手。' }
    if (!$s.dotCheck) { throw '当前版本没有 dotCheck，请更新并重启小雨。' }
    if (([DateTime]::UtcNow - [IO.File]::GetLastWriteTimeUtc($path)).TotalSeconds -gt 30) { throw '状态已过期，请检查助手是否仍在刷新。' }
    return $s
}

$base = $s = Read-DotHealth
$peak = $null
$interrupted = $false
if ($Seconds -gt 0) {
    $probe = Join-Path $PSScriptRoot 'CheckAudio.ps1'
    $clock = [Diagnostics.Stopwatch]::StartNew()
    for ($i = 1; $i -le $Seconds; $i++) {
        if ($probe) { try {
            $audio = & $probe -Seconds 1
            if ($audio.Samples -gt 0 -and $null -ne $audio.MaxPeak -and ($null -eq $peak -or $audio.MaxPeak -gt $peak)) {
                $peak = $audio.MaxPeak
            }
        } catch { $probe = $null } }
        $left = 1000 * $i - $clock.ElapsedMilliseconds
        if ($left -gt 0) { Start-Sleep -Milliseconds $left }
        $previous = $s.dotCheck.result
        $s = Read-DotHealth
        if ($s.pid -ne $base.pid) { throw '助手已重启，请重新观测。' }
        if ($previous -ne 'cancelled' -and $s.dotCheck.result -eq 'cancelled') { $interrupted = $true }
        Write-Progress -Activity '观察 Dot 朗读' -Status "$($s.dotCheck.stage)  $($s.dotCheck.result)" -PercentComplete (100*$i/$Seconds)
    }
    Write-Progress -Activity '观察 Dot 朗读' -Completed
}
$d = [ordered]@{}
foreach ($key in $keys + @('dotEvents','dotContinuations')) {
    $a = $base; $b = $s
    if ($key -in $keys) { $a = $base.dotCheck; $b = $s.dotCheck }
    if ($null -eq $b.$key -or $null -eq $a.$key -or $b.$key -lt $a.$key) { throw "计数 $key 缺失或重置，请重新观测。" }
    $d[$key] = [long]$b.$key
    if ($Seconds -gt 0) { $d[$key] -= [long]$a.$key }
}
$summary = if (!$Seconds) { '本次启动累计，不能据此判断某条回复。' }
    elseif ($interrupted) { '期间观察到朗读中断，请对照计数查看已播完的句数。' }
    elseif (!$d.batches -and !$d.queued -and !$d.started -and !$d.finished) { '未观察到新增回复批次或播放计数。' }
    elseif ($s.dotCheck.result -eq 'cancelled') { '最后记录为中断，无法确认是否发生在本时段。' }
    elseif ($d.finished -gt 0) { "期间有 $($d.finished) 句播完，其中 $($d.voiced) 句含有效音频。可能含观测前排队的内容。" }
    elseif ($d.started -gt 0) { '已有句子开始播放，尚未观察到播完。' }
    elseif ($d.queued -gt 0) { '已有句子入队，尚未观察到开播。' }
    else { '收到回复批次，未观察到新增入队。' }
[pscustomobject]@{
    Scope = if ($Seconds) { 'interval' } else { 'since-start' }
    Seconds = $Seconds; PID = $s.pid; Session = $s.session; Enabled = $s.dotEnabled
    Stage = $s.dotCheck.stage; LastResult = $s.dotCheck.result; VoiceState = $s.voiceState
    Counts = [pscustomobject]$d; Summary = $summary; GanyuPeak = $peak
    LastView = $s.dotCheck.lastView
    Note = '峰值仅反映默认输出上的 Ganyu 进程，含其他聊天，空值表示未测得。播放计数和电平都不能确认实际听感。'
}
