# Local fixture returns the existing fixed-speaker demonstration WAV for a silent sync check.
$ErrorActionPreference='Stop'
$dir=Join-Path (Split-Path $PSScriptRoot) ([string][char]0x8bd5+[char]0x542c)
$sample=Get-ChildItem -LiteralPath $dir -Filter '04-*.wav' -File|Select-Object -First 1
$wav=[Convert]::ToBase64String([IO.File]::ReadAllBytes($sample.FullName))
[Console]::Error.WriteLine('GANYU_READY')
while ($null -ne ($line=[Console]::ReadLine())) {
    $id=$line.Split(' ')[0]
    [Console]::Out.WriteLine("$id $wav")
}
