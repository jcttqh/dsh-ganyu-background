# Silent protocol fixture. Return one second of varying, synthetic PCM.
param([switch]$Standard)
$ErrorActionPreference = 'Stop'
$mem = [System.IO.MemoryStream]::new()
$writer = [System.IO.BinaryWriter]::new($mem)
$writer.Write([Text.Encoding]::ASCII.GetBytes('RIFF'))
$writer.Write([int]80036)
$writer.Write([Text.Encoding]::ASCII.GetBytes('WAVEfmt '))
$writer.Write([int]16)
$writer.Write([int16]1)
$writer.Write([int16]1)
$writer.Write([int]40000)
$writer.Write([int]80000)
$writer.Write([int16]2)
$writer.Write([int16]16)
$writer.Write([Text.Encoding]::ASCII.GetBytes('data'))
$writer.Write([int]80000)
foreach ($frequency in 200,4100) {
    $segment = [byte[]]::new(800)
    for ($i=0; $i -lt 400; $i++) {
        $x = [int16](5600 * [Math]::Sin(2*[Math]::PI*$frequency*$i/40000))
        [BitConverter]::GetBytes($x).CopyTo($segment, 2*$i)
    }
    for ($i=0; $i -lt 50; $i++) { $writer.Write($segment) }
}
$wav = [Convert]::ToBase64String($mem.ToArray())
$writer.Dispose()
[Console]::Error.WriteLine('GANYU_READY')
while ($null -ne ($line=[Console]::ReadLine())) {
    $parts = $line.Split(' ')
    $id = $parts[0]
    $phrase = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($parts[1]))
    if ($phrase -eq 'slow') { Start-Sleep -Milliseconds 420 }
    if (!$Standard -and $phrase -eq 'timeout') { Start-Sleep -Seconds 5 }
    if ((!$Standard -and $phrase -eq 'retry') -or $phrase -eq 'fail') {
        [Console]::Out.WriteLine("$id ERROR")
    } else {
        [Console]::Out.WriteLine("$id $wav")
    }
}
