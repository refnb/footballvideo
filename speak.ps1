# Plain text in a local JSON file. No SSML, shell interpolation, or online voices.
$ErrorActionPreference = 'Stop'
$lines = Get-Content -LiteralPath 'voice.json' -Raw -Encoding UTF8 | ConvertFrom-Json
$voice = New-Object -ComObject SAPI.SpVoice
$voices = @()
foreach ($branch in 'Speech_OneCore', 'Speech') {
    $key = "HKLM:\SOFTWARE\Microsoft\$branch\Voices\Tokens"
    if (Test-Path -LiteralPath $key) {
        foreach ($item in Get-ChildItem -LiteralPath $key) {
            if ($item.PSChildName -match 'zh[._-]?cn') {
                $token = New-Object -ComObject SAPI.SpObjectToken
                $token.SetId($item.Name)
                $voices += $token
            }
        }
    }
}
if (!$voices.Count) { throw 'No installed Chinese voice' }
$voices = @($voices | Sort-Object { $_.Id -notmatch 'Kangkang' })
for ($i = 0; $i -lt $lines.Count; $i++) {
    if (!$lines[$i].text) { continue }
    $part = $lines[$i].speaker
    $voice.Voice = $voices[$part % $voices.Count]
    # Distinguish the presenter, analyst and brief reaction even with shared voices.
    $voice.Rate = @(1, 0, 3)[$part]
    $stream = New-Object -ComObject SAPI.SpFileStream
    $stream.Format.Type = 22 # 22050 Hz 16-bit mono
    $stream.Open((Join-Path (Get-Location) "voice-$i.wav"), 3, $false)
    try {
        $voice.AudioOutputStream = $stream
        $null = $voice.Speak($lines[$i].text, 16) # SVSFIsNotXML
    } finally {
        $stream.Close()
    }
}
