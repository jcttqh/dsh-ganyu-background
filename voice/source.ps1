# Windows PowerShell 5.1. One ASCII request and one ASCII response per line.
# Input: decimal ID, space, base64 UTF-8 plain text. Output: ID and base64 WAV or ERROR.
# This process never plays audio and never opens a file for the text or the audio.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$WarningPreference = 'SilentlyContinue'
$utf8 = [Text.UTF8Encoding]::new($false, $true)
$synth = $null
$voices = @()
$index = 0

try {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $engine = [Windows.Media.SpeechSynthesis.SpeechSynthesizer,Windows.Media.SpeechSynthesis,ContentType=WindowsRuntime]
    $result = [Windows.Media.SpeechSynthesis.SpeechSynthesisStream,Windows.Media.SpeechSynthesis,ContentType=WindowsRuntime]
    $asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
    } | Select-Object -First 1
    $waitForSpeech = $asTask.MakeGenericMethod($result)
    $synth = [Activator]::CreateInstance($engine)
    $voices = @($engine::AllVoices | Where-Object Language -eq 'zh-CN' | Sort-Object {
        if ($_.Id -like '*Yaoyao*') { 0 }
        elseif ($_.Gender -eq 'Female') { 1 }
        else { 2 }
    })
} catch {
    # Keep responding to the parent even if this installation lacks WinRT.
    $voices = @()
}

function Get-SpeechPayload([string]$phrase) {
    $audio = $null
    $stream = $null
    $memory = $null
    try {
        # Plain text only. Do not interpret user text as SSML or commands.
        $op = $synth.SynthesizeTextToStreamAsync($phrase)
        $task = $waitForSpeech.Invoke($null, @($op))
        if (-not $task.Wait(15000)) {
            $op.Cancel()
            throw 'Synthesis timeout'
        }
        $audio = $task.GetAwaiter().GetResult()
        if ($audio.ContentType -ne 'audio/wav' -or $audio.Size -le 44) { throw 'Unexpected audio' }
        $stream = [IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($audio)
        $memory = [IO.MemoryStream]::new()
        $stream.CopyTo($memory)
        return [Convert]::ToBase64String($memory.GetBuffer(), 0, $memory.Length)
    } finally {
        if ($memory) { $memory.Dispose() }
        if ($stream) { $stream.Dispose() }
        elseif ($audio) { $audio.Dispose() }
    }
}

try {
    while ($null -ne ($line = [Console]::ReadLine())) {
        $id = '0'
        $answer = 'ERROR'
        try {
            $parts = $line -split ' ', 2
            if ($parts[0] -notmatch '^-?[0-9]{1,20}$') { throw 'Bad ID' }
            $id = $parts[0]
            if ($parts.Length -ne 2 -or $parts[1].Length -gt 8192) { throw 'Bad frame' }
            $phrase = $utf8.GetString([Convert]::FromBase64String($parts[1]))
            if ([string]::IsNullOrWhiteSpace($phrase) -or $phrase.Length -gt 2048) { throw 'Bad text' }
            for ($attempt = 0; $attempt -lt $voices.Count; $attempt++) {
                try {
                    if ($synth.Voice.Id -ne $voices[$index].Id) { $synth.Voice = $voices[$index] }
                    # 语速稍缓，音调略高。旧版 Windows 缺少相应选项时沿用默认值。
                    if ($synth.Options.PSObject.Properties['SpeakingRate']) { $synth.Options.SpeakingRate = 0.97 }
                    if ($synth.Options.PSObject.Properties['AudioPitch']) { $synth.Options.AudioPitch = 1.03 }
                    $answer = Get-SpeechPayload $phrase
                    break
                } catch {
                    $index = ($index + 1) % $voices.Count
                }
            }
        } catch {
            $answer = 'ERROR'
        }
        [Console]::Out.WriteLine("$id $answer")
        [Console]::Out.Flush()
    }
} finally {
    if ($synth) { $synth.Dispose() }
}
