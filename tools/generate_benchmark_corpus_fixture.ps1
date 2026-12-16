<#
.SYNOPSIS
    Synthesize one WAV clip per utterance of a benchmark corpus plan with local Windows voices.
.DESCRIPTION
    Reads <Dir>\plan.json written by tools/generate_benchmark_corpus.py and writes
    <Dir>\clips\<id>.wav plus <Dir>\clips\clips.json. Each speaker gets a different local
    Japanese voice persona; the script fails if there are not enough distinct voices, because
    one voice must not pose as two speakers. Voices come from System.Speech (Desktop voices)
    and, under Windows PowerShell 5.1, from the Windows OneCore voices (WinRT). No cloud or
    paid API is used. Then run: uv run python tools/generate_benchmark_corpus.py assemble --dir <Dir>
.EXAMPLE
    ./tools/generate_benchmark_corpus_fixture.ps1 -ListVoices
.EXAMPLE
    ./tools/generate_benchmark_corpus_fixture.ps1 -Dir output/benchmark_corpus/10min
.EXAMPLE
    ./tools/generate_benchmark_corpus_fixture.ps1 -Dir output/benchmark_corpus/short -Voices "S1=Microsoft Ichiro","S2=Microsoft Haruka Desktop","S3=Microsoft Sayaka"
#>
param(
    [string]$Dir = "",
    [string[]]$Voices = @(),
    [switch]$ListVoices
)

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Speech
$GeneratorVersion = "1"
$PreferredPersonas = @("Ichiro", "Haruka", "Sayaka", "Ayumi")

function Get-Persona([string]$Name) {
    $persona = $Name -replace "^Microsoft\s+", "" -replace "\s+Desktop$", "" -replace "\s+-\s+.*$", ""
    return $persona.Trim()
}

$OneCoreAvailable = $false
$AsTaskGeneric = $null
try {
    [void][Windows.Media.SpeechSynthesis.SpeechSynthesizer, Windows.Media.SpeechSynthesis, ContentType = WindowsRuntime]
    [void][Windows.Storage.Streams.DataReader, Windows.Storage.Streams, ContentType = WindowsRuntime]
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $AsTaskGeneric = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq "AsTask" -and $_.GetParameters().Count -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
    } | Select-Object -First 1
    $OneCoreAvailable = $null -ne $AsTaskGeneric
}
catch {
    $OneCoreAvailable = $false
}

function Wait-WinRt($Operation, [Type]$ResultType) {
    $task = $AsTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($Operation))
    [void]$task.Wait(-1)
    return $task.Result
}

function Get-JapaneseVoices {
    $list = @()
    $desktop = [System.Speech.Synthesis.SpeechSynthesizer]::new()
    try {
        foreach ($installed in $desktop.GetInstalledVoices()) {
            $info = $installed.VoiceInfo
            if ($installed.Enabled -and $info.Culture.Name -eq "ja-JP") {
                $list += [pscustomobject]@{
                    engine = "system-speech"; name = $info.Name; persona = (Get-Persona $info.Name)
                    culture = $info.Culture.Name; gender = [string]$info.Gender; id = $info.Id
                }
            }
        }
    }
    finally { $desktop.Dispose() }
    if ($OneCoreAvailable) {
        foreach ($info in [Windows.Media.SpeechSynthesis.SpeechSynthesizer]::AllVoices) {
            if ($info.Language -eq "ja-JP") {
                $list += [pscustomobject]@{
                    engine = "onecore"; name = $info.DisplayName; persona = (Get-Persona $info.DisplayName)
                    culture = $info.Language; gender = [string]$info.Gender; id = $info.Id
                }
            }
        }
    }
    return $list
}

$available = @(Get-JapaneseVoices)
if ($ListVoices) {
    $available | Format-Table engine, name, persona, gender -AutoSize | Out-String | Write-Output
    if (-not $OneCoreAvailable) { Write-Output "OneCore voices need Windows PowerShell 5.1 (powershell.exe)." }
    exit 0
}
if (-not $Dir) { throw "-Dir is required (folder containing plan.json)" }

$planPath = Join-Path $Dir "plan.json"
$plan = [IO.File]::ReadAllText((Resolve-Path $planPath), [Text.Encoding]::UTF8) | ConvertFrom-Json
$speakers = @($plan.speakers.PSObject.Properties.Name)

# Resolve one voice per speaker: explicit -Voices first, then distinct personas by preference.
$assignment = [ordered]@{}
$explicit = @{}
foreach ($entry in $Voices) {
    $pair = $entry -split "=", 2
    if ($pair.Count -ne 2) { throw "-Voices entries must look like S1=<voice name>: $entry" }
    $explicit[$pair[0].Trim()] = $pair[1].Trim()
}
$usedPersonas = @{}
foreach ($speaker in $speakers) {
    if ($explicit.ContainsKey($speaker)) {
        $match = $available | Where-Object { $_.name -eq $explicit[$speaker] } | Select-Object -First 1
        if (-not $match) { throw "voice not installed: $($explicit[$speaker])" }
        if ($usedPersonas.ContainsKey($match.persona)) { throw "voice persona $($match.persona) is already used by $($usedPersonas[$match.persona])" }
        $assignment[$speaker] = $match
        $usedPersonas[$match.persona] = $speaker
    }
}
$candidates = @($available | Sort-Object @{ Expression = {
            $rank = [Array]::IndexOf($PreferredPersonas, $_.persona); if ($rank -lt 0) { 99 } else { $rank } } },
    @{ Expression = { if ($_.engine -eq "system-speech") { 0 } else { 1 } } }, name)
foreach ($speaker in $speakers) {
    if ($assignment.Contains($speaker)) { continue }
    $match = $candidates | Where-Object { -not $usedPersonas.ContainsKey($_.persona) } | Select-Object -First 1
    if (-not $match) {
        $names = ($available | ForEach-Object { "$($_.name) [$($_.engine)]" }) -join ", "
        throw "need $($speakers.Count) distinct Japanese voices, found only $($usedPersonas.Count + 0) usable. Installed: $names. Add voices in Settings > Time & language > Speech, or run under powershell.exe for OneCore voices."
    }
    $assignment[$speaker] = $match
    $usedPersonas[$match.persona] = $speaker
}

$clipsDir = Join-Path $Dir "clips"
New-Item -ItemType Directory -Path $clipsDir -Force | Out-Null
$desktopSynth = [System.Speech.Synthesis.SpeechSynthesizer]::new()
$oneCoreSynth = if ($OneCoreAvailable) { [Windows.Media.SpeechSynthesis.SpeechSynthesizer]::new() } else { $null }
$format = [System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(
    16000,
    [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,
    [System.Speech.AudioFormat.AudioChannel]::Mono
)
$clips = @()
try {
    $index = 0
    foreach ($utterance in $plan.utterances) {
        $index++
        $voice = $assignment[$utterance.speaker]
        $file = "$($utterance.id).wav"
        $path = Join-Path (Resolve-Path $clipsDir) $file
        if ($voice.engine -eq "system-speech") {
            $desktopSynth.SelectVoice($voice.name)
            $desktopSynth.SetOutputToWaveFile($path, $format)
            $desktopSynth.Speak([string]$utterance.text)
            $desktopSynth.SetOutputToNull()
        }
        else {
            $oneCoreSynth.Voice = [Windows.Media.SpeechSynthesis.SpeechSynthesizer]::AllVoices |
                Where-Object { $_.Id -eq $voice.id } | Select-Object -First 1
            $stream = Wait-WinRt ($oneCoreSynth.SynthesizeTextToStreamAsync([string]$utterance.text)) ([Windows.Media.SpeechSynthesis.SpeechSynthesisStream])
            try {
                $reader = [Windows.Storage.Streams.DataReader]::new($stream.GetInputStreamAt(0))
                [void](Wait-WinRt ($reader.LoadAsync([uint32]$stream.Size)) ([uint32]))
                $bytes = New-Object byte[] ([int]$stream.Size)
                $reader.ReadBytes($bytes)
                [IO.File]::WriteAllBytes($path, $bytes)
            }
            finally { $stream.Dispose() }
        }
        $clips += [ordered]@{ id = $utterance.id; file = $file }
        if ($index % 50 -eq 0) { Write-Output "synthesized $index / $($plan.utterances.Count)" }
    }
}
finally {
    $desktopSynth.Dispose()
    if ($oneCoreSynth) { $oneCoreSynth.Dispose() }
}

$planHash = (Get-FileHash -Algorithm SHA256 -LiteralPath (Resolve-Path $planPath)).Hash.ToLowerInvariant()
$voiceRecord = [ordered]@{}
foreach ($speaker in $speakers) {
    $v = $assignment[$speaker]
    $voiceRecord[$speaker] = [ordered]@{ engine = $v.engine; name = $v.name; persona = $v.persona; culture = $v.culture; gender = $v.gender }
}
$engines = @($assignment.Values | ForEach-Object { $_.engine } | Sort-Object -Unique)
$manifest = [ordered]@{
    schema_version = 1
    kind = "utteran-benchmark-corpus-clips"
    engine = "windows-tts:" + ($engines -join "+")
    is_speech = $true
    generator = [ordered]@{ name = "tools/generate_benchmark_corpus_fixture.ps1"; version = $GeneratorVersion }
    environment = [ordered]@{
        os_version = [Environment]::OSVersion.VersionString
        powershell = $PSVersionTable.PSVersion.ToString()
        system_speech = [System.Speech.Synthesis.SpeechSynthesizer].Assembly.GetName().Version.ToString()
        onecore_available = $OneCoreAvailable
        output_format = "system-speech: 16 kHz 16-bit mono; onecore: engine default (resampled by assemble)"
    }
    plan_sha256 = $planHash
    voices = $voiceRecord
    clips = $clips
}
$json = $manifest | ConvertTo-Json -Depth 6
[IO.File]::WriteAllText((Join-Path (Resolve-Path $clipsDir) "clips.json"), $json, [Text.UTF8Encoding]::new($false))
Write-Output (Join-Path $clipsDir "clips.json")
