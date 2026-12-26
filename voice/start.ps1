param([string]$Python=$env:GANYU_PYTHON,[string]$Session=$env:GANYU_CODEX_SESSION)
$ErrorActionPreference='Stop'
if (!$Python) {
    $Python = (& py -3.13 -c 'import sys;print(sys.executable)')
    if($LASTEXITCODE){throw 'Pass -Python with the full path of CPython 3.13 x64.'}
}
$env:GANYU_PYTHON=(Get-Item -LiteralPath $Python).FullName
if (!$env:GANYU_NODE) { $env:GANYU_NODE=(Get-Command node.exe -CommandType Application | Select-Object -First 1).Source }
$follow = Test-Path -LiteralPath (Join-Path $PSScriptRoot 'codex-follow.local.flag') -PathType Leaf
if ($follow -and $PSBoundParameters.ContainsKey('Session')) {
    Write-Warning 'Auto-follow is enabled. Rename codex-follow.local.flag before using -Session to pin one conversation.'
}
if ($Session -and !$follow) { $env:GANYU_CODEX_SESSION=(Get-Item -LiteralPath $Session).FullName }
$app=Join-Path $PSScriptRoot 'Ganyu.exe'
if(!(Test-Path -LiteralPath $app)){throw 'Run build.ps1 first.'}
Start-Process -FilePath $app -WorkingDirectory $PSScriptRoot -WindowStyle Hidden
