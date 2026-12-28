# Local protocol fixture. PCM is synthetic and the test client is silent.
$ErrorActionPreference='Stop'
$memory=[IO.MemoryStream]::new()
$writer=[IO.BinaryWriter]::new($memory)
$writer.Write([Text.Encoding]::ASCII.GetBytes('RIFF'))
$writer.Write([int]32036)
$writer.Write([Text.Encoding]::ASCII.GetBytes('WAVEfmt '))
$writer.Write([int]16)
$writer.Write([int16]1)
$writer.Write([int16]1)
$writer.Write([int]40000)
$writer.Write([int]80000)
$writer.Write([int16]2)
$writer.Write([int16]16)
$writer.Write([Text.Encoding]::ASCII.GetBytes('data'))
$writer.Write([int]32000)
$block=[byte[]]::new(800)
for($i=0;$i -lt 400;$i++){
    $sample=[int16](5100*[Math]::Sin(2*[Math]::PI*400*$i/40000))
    [BitConverter]::GetBytes($sample).CopyTo($block,2*$i)
}
for($i=0;$i -lt 40;$i++){ $writer.Write($block) }
$wav=[Convert]::ToBase64String($memory.ToArray())
$silent=$memory.ToArray()
[Array]::Clear($silent,44,$silent.Length-44)
$silence=[Convert]::ToBase64String($silent)
$writer.Dispose()
[Console]::Error.WriteLine('GANYU_READY')
while ($null -ne ($line=[Console]::ReadLine())) {
    $fields=$line.Split(' ')
    $id=$fields[0]
    $text=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($fields[1]))
    if($text -eq 'silent'){
        [Console]::Out.WriteLine("$id $silence")
        continue
    }
    if($text -ne 'single'){
        [Console]::Out.WriteLine("$id +$wav")
        if($text -eq 'gap'){ Start-Sleep -Milliseconds 640 }else{ Start-Sleep -Milliseconds 185 }
        if($text -eq 'partial'){
            [Console]::Out.WriteLine("$id ERROR")
            continue
        }
        [Console]::Out.WriteLine("$id +$wav")
        Start-Sleep -Milliseconds 185
    }
    [Console]::Out.WriteLine("$id $wav")
}
