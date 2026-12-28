param([string]$OutputName='Ganyu.exe')
$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    $compiler = "$env:windir\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
    $shared = @('/nologo','/codepage:65001','/optimize+','/platform:x64','/reference:System.Drawing.dll','/reference:System.Web.Extensions.dll','/reference:System.Windows.Forms.dll','Actor.cs','Bridge.cs','Reply.cs','Speech.cs','SessionEvents.cs','HarnessLink.cs')
    $shared+=@('CodexRoute.cs','GameWatch.cs')
    $wpf = Join-Path (Split-Path -Parent $compiler) 'WPF'
    $shared+=@("/reference:$wpf\UIAutomationClient.dll","/reference:$wpf\UIAutomationTypes.dll","/reference:$wpf\WindowsBase.dll",'DotAccessibility.cs','DotMonitor.cs')
    & $compiler /target:winexe "/out:$OutputName" @shared Layer.cs VoiceMeter.cs VoicePanel.cs Program.cs
    if ($LASTEXITCODE -ne 0) { throw 'Build failed' }
    if (Test-Path -LiteralPath tests/Integration.cs) {
        & $compiler /target:exe /out:Integration.exe @shared 'tests\Integration.cs'
        if ($LASTEXITCODE -ne 0) { throw 'Test build failed' }
    }
    if (Test-Path -LiteralPath tests/RouteTest.cs) {
        & $compiler /target:exe /out:RouteTest.exe @shared 'tests\RouteTest.cs'
        if ($LASTEXITCODE -ne 0) { throw 'Routing test build failed' }
    }
    if (Test-Path -LiteralPath tests/FollowTest.cs) {
        & $compiler /target:exe /out:FollowTest.exe @shared 'tests\FollowTest.cs'
        if ($LASTEXITCODE -ne 0) { throw 'Follow test build failed' }
    }
    if (Test-Path -LiteralPath tests/GameModeTest.cs) {
        & $compiler /target:exe /out:GameModeTest.exe @shared 'tests\GameModeTest.cs'
        if ($LASTEXITCODE -ne 0) { throw 'Game mode test build failed' }
    }
    if (Test-Path -LiteralPath tests/DotTest.cs) {
        & $compiler /target:exe /out:DotTest.exe @shared 'tests\DotTest.cs'
        if ($LASTEXITCODE -ne 0) { throw 'Dot test build failed' }
    }
} finally { Pop-Location }
