# Synthesizes benchmark corpus clips with locally installed Windows Japanese TTS voices.
# Called by tools/generate_benchmark_corpus_fixture.py; it does not compose audio or
# write ground truth. No network access, cloud voice or downloaded model is used.
#   -Mode list        : write the installed ja-JP voices (System.Speech and OneCore) to -OutJson
#   -Mode synthesize  : read [{id, engine, voice, text}] from -Requests, write <id>.wav to -OutDir
param(
    [Parameter(Mandatory = $true)][ValidateSet("list", "synthesize")][string]$Mode,
    [Parameter(Mandatory = $true)][string]$OutJson,
    [string]$Requests = "",
    [string]$OutDir = ""
)

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Speech

function Get-OneCoreSynthesizerType {
    try {
        Add-Type -AssemblyName System.Runtime.WindowsRuntime
        return [Windows.Media.SpeechSynthesis.SpeechSynthesizer, Windows.Media.SpeechSynthesis, ContentType = WindowsRuntime]
    }
    catch {
        return $null
    }
}

function Wait-WinRtOperation($Operation, [Type]$ResultType) {
    $asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq "AsTask" -and $_.GetParameters().Count -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
    } | Select-Object -First 1
    $task = $asTask.MakeGenericMethod($ResultType).Invoke($null, @($Operation))
    $task.Wait() | Out-Null
    return $task.Result
}

function Get-JapaneseVoices {
    $voices = @()
    $sapi = [System.Speech.Synthesis.SpeechSynthesizer]::new()
    try {
        foreach ($installed in $sapi.GetInstalledVoices()) {
            $info = $installed.VoiceInfo
            if ($installed.Enabled -and $info.Culture.Name -eq "ja-JP") {
                $voices += [ordered]@{ engine = "sapi"; name = $info.Name; culture = $info.Culture.Name; gender = "$($info.Gender)" }
            }
        }
    }
    finally {
        $sapi.Dispose()
    }
    $oneCore = Get-OneCoreSynthesizerType
    if ($null -ne $oneCore) {
        foreach ($info in $oneCore::AllVoices) {
            if ($info.Language -eq "ja-JP") {
                $voices += [ordered]@{ engine = "onecore"; name = $info.DisplayName; culture = $info.Language; gender = "$($info.Gender)" }
            }
        }
    }
    return $voices
}

function Invoke-SapiClip([string]$Voice, [string]$Text, [string]$Path) {
    $synth = [System.Speech.Synthesis.SpeechSynthesizer]::new()
    try {
        $synth.SelectVoice($Voice)
        $format = [System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(
            16000,
            [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,
            [System.Speech.AudioFormat.AudioChannel]::Mono
        )
        $synth.SetOutputToWaveFile($Path, $format)
        $synth.Speak($Text)
    }
    finally {
        $synth.Dispose()
    }
}

function Invoke-OneCoreClip([string]$Voice, [string]$Text, [string]$Path) {
    $oneCore = Get-OneCoreSynthesizerType
    if ($null -eq $oneCore) { throw "OneCore speech synthesis is not available" }
    $null = [Windows.Storage.Streams.DataReader, Windows.Storage.Streams, ContentType = WindowsRuntime]
    $selected = $oneCore::AllVoices | Where-Object { $_.DisplayName -eq $Voice } | Select-Object -First 1
    if ($null -eq $selected) { throw "OneCore voice not installed: $Voice" }
    $synth = $oneCore::new()
    try {
        $synth.Voice = $selected
        $stream = Wait-WinRtOperation ($synth.SynthesizeTextToStreamAsync($Text)) ([Windows.Media.SpeechSynthesis.SpeechSynthesisStream])
        $size = [uint32]$stream.Size
        $reader = [Windows.Storage.Streams.DataReader]::new($stream.GetInputStreamAt(0))
        $null = Wait-WinRtOperation ($reader.LoadAsync($size)) ([uint32])
        $bytes = New-Object byte[] $size
        $reader.ReadBytes($bytes)
        [IO.File]::WriteAllBytes($Path, $bytes)
        $reader.Dispose()
        $stream.Dispose()
    }
    finally {
        $synth.Dispose()
    }
}

$utf8 = [Text.UTF8Encoding]::new($false)
$speechVersion = [System.Speech.Synthesis.SpeechSynthesizer].Assembly.GetName().Version.ToString()
$environmentInfo = [ordered]@{
    os_version = [Environment]::OSVersion.VersionString
    system_speech_version = $speechVersion
    powershell_version = $PSVersionTable.PSVersion.ToString()
}

if ($Mode -eq "list") {
    $payload = [ordered]@{ environment = $environmentInfo; voices = @(Get-JapaneseVoices) }
    [IO.File]::WriteAllText($OutJson, (ConvertTo-Json $payload -Depth 5), $utf8)
    exit 0
}

if (-not $Requests -or -not $OutDir) { throw "-Requests and -OutDir are required for synthesize" }
New-Item -ItemType Directory -Path $OutDir -Force | Out-Null
$items = [IO.File]::ReadAllText($Requests, [Text.Encoding]::UTF8) | ConvertFrom-Json
foreach ($item in $items) {
    $path = Join-Path $OutDir ("{0}.wav" -f $item.id)
    if ($item.engine -eq "sapi") {
        Invoke-SapiClip $item.voice $item.text $path
    }
    elseif ($item.engine -eq "onecore") {
        Invoke-OneCoreClip $item.voice $item.text $path
    }
    else {
        throw "unknown engine: $($item.engine)"
    }
}
$payload = [ordered]@{ environment = $environmentInfo; clip_count = @($items).Count }
[IO.File]::WriteAllText($OutJson, (ConvertTo-Json $payload -Depth 5), $utf8)
