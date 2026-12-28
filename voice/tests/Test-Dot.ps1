# Silent, synthetic regression run. Does not use the live application's pipe.
[CmdletBinding()]
param()
$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $root
$tag=[guid]::NewGuid().ToString('N')
$testHost="Ganyu-Test-$tag.exe"
$stream=Join-Path $root "StreamTest-$tag.exe"
try {
    & .\build.ps1 -OutputName $testHost
    if($LASTEXITCODE){throw 'Build failed'}
    & "$env:windir\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /codepage:65001 /platform:x64 "/out:$stream" Speech.cs tests\StreamTest.cs
    if($LASTEXITCODE){throw 'Stream test build failed'}
    & .\DotTest.exe
    if($LASTEXITCODE){throw 'Dot test failed'}
    & $stream
    if($LASTEXITCODE){throw 'Stream test failed'}
    & node .\tests\follow-test.cjs
    if($LASTEXITCODE){throw 'Desktop route test failed'}
    & .\GameModeTest.exe
    if($LASTEXITCODE){throw 'Game mode test failed'}
    & .\Integration.exe
    if($LASTEXITCODE){throw 'Assistant integration test failed'}
    Write-Output 'PASS Dot regression suite (synthetic inputs, no device playback)'
} finally {
    foreach($item in @((Join-Path $root $testHost),$stream)){
        if(Test-Path -LiteralPath $item -PathType Leaf){Remove-Item -LiteralPath $item}
    }
    Pop-Location
}
