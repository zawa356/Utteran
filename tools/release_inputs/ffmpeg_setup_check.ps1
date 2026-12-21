<#
.SYNOPSIS
    0.2.0 sprint 3 (#125/#105): check the FFmpeg archive that setup.ps1 fetches, and the real
    Install-Ffmpeg code of setup.ps1, on a disposable CI runner.

.DESCRIPTION
    Release-inputs workflow only (parse-only in the CI startup table): it downloads from the
    network and writes below -WorkRoot.

    Probe: reads the official source's current release version and, for the version pinned in
    setup.ps1 (or the current one when nothing is pinned yet), downloads the versioned gyan.dev
    package and its GitHub mirror, and records digests, sizes, the archive layout, the version
    line and the build configuration of the real binary. Values are public upstream facts.

    Scenarios (only with a complete pin): loads the pin assignments and the FFmpeg functions from
    setup.ps1 by parsing it (the same code the GUI Setup runs), then exercises fresh install,
    reuse, notice repair, a user-provided ffmpeg.exe, digest mismatch and download failure, each
    in its own data root below -WorkRoot. Nothing outside -WorkRoot and the temp directory is
    written; PATH entries holding an ffmpeg executable are hidden from this process only.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$SetupScript,
    [Parameter(Mandatory = $true)][string]$WorkRoot,
    [Parameter(Mandatory = $true)][string]$Report
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$WorkRoot = [IO.Path]::GetFullPath($WorkRoot)
New-Item -ItemType Directory -Force -Path $WorkRoot | Out-Null
$Facts = [ordered]@{ schema = "utteran-release-inputs-ffmpeg/1" }
$Findings = New-Object System.Collections.Generic.List[string]

function Get-Sha256Hex([string]$Path) {
    (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

function Get-Url([string]$Url, [string]$OutFile) {
    try {
        Invoke-WebRequest -Uri $Url -OutFile $OutFile -UseBasicParsing
        return $true
    }
    catch {
        return $false
    }
}

function Get-UrlStatus([string]$Url) {
    try {
        $Response = Invoke-WebRequest -Uri $Url -Method Head -UseBasicParsing -MaximumRedirection 5
        return [int]$Response.StatusCode
    }
    catch {
        if ($_.Exception.Response) { return [int]$_.Exception.Response.StatusCode }
        return 0
    }
}

# ---- Load the pin and the FFmpeg functions of setup.ps1 (no other code of it runs) ----
$Tokens = $null
$ParseErrors = $null
$Ast = [System.Management.Automation.Language.Parser]::ParseFile(
    [IO.Path]::GetFullPath($SetupScript), [ref]$Tokens, [ref]$ParseErrors)
if ($ParseErrors.Count -gt 0) { throw "setup.ps1 does not parse" }
$PinNames = @("FfmpegVersion", "FfmpegUrl", "FfmpegArchiveSha256", "FfmpegArchiveSize",
    "FfmpegExeSha256", "FfmpegLicenseSha256", "FfmpegReadmeSha256")
$Definitions = New-Object System.Text.StringBuilder
foreach ($Statement in $Ast.EndBlock.Statements) {
    if ($Statement -is [System.Management.Automation.Language.AssignmentStatementAst] -and
        $Statement.Left -is [System.Management.Automation.Language.VariableExpressionAst] -and
        $PinNames -contains $Statement.Left.VariablePath.UserPath) {
        [void]$Definitions.AppendLine($Statement.Extent.Text)
    }
    elseif ($Statement -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
        $Statement.Name -like "*Ffmpeg*") {
        [void]$Definitions.AppendLine($Statement.Extent.Text)
    }
}
. ([scriptblock]::Create($Definitions.ToString()))
$Pinned = @($PinNames | Where-Object { -not (Get-Variable -Name $_ -Scope Script -ErrorAction SilentlyContinue) }).Count -eq 0
$Facts.pin_complete = $Pinned
if ($Pinned) {
    $Facts.pin = [ordered]@{
        version = $FfmpegVersion; url = $FfmpegUrl; archive_sha256 = $FfmpegArchiveSha256
        archive_size = $FfmpegArchiveSize; exe_sha256 = $FfmpegExeSha256
        license_sha256 = $FfmpegLicenseSha256; readme_sha256 = $FfmpegReadmeSha256
    }
}

# ---- Probe: official source facts ----
$ProbeDir = Join-Path $WorkRoot "probe"
New-Item -ItemType Directory -Force -Path $ProbeDir | Out-Null
$ReleaseVersionFile = Join-Path $ProbeDir "release-version.txt"
$Current = $null
if (Get-Url "https://www.gyan.dev/ffmpeg/builds/release-version" $ReleaseVersionFile) {
    $Current = (Get-Content -LiteralPath $ReleaseVersionFile -Raw).Trim()
}
$Facts.upstream_release_version = $Current
$ProbeVersion = if ($Pinned) { $FfmpegVersion } else { $Current }
if (-not $ProbeVersion) { $Findings.Add("ffmpeg_release_version_unavailable") }
else {
    $Sources = [ordered]@{
        gyan_package = "https://www.gyan.dev/ffmpeg/builds/packages/ffmpeg-$ProbeVersion-essentials_build.zip"
        github_mirror = "https://github.com/GyanD/codexffmpeg/releases/download/$ProbeVersion/ffmpeg-$ProbeVersion-essentials_build.zip"
    }
    $Facts.probe_version = $ProbeVersion
    $Facts.sources = [ordered]@{}
    $Extracted = $null
    foreach ($Name in $Sources.Keys) {
        $Archive = Join-Path $ProbeDir "$Name.zip"
        $Entry = [ordered]@{ url = $Sources[$Name]; downloaded = (Get-Url $Sources[$Name] $Archive) }
        if ($Entry.downloaded) {
            $Entry.sha256 = Get-Sha256Hex $Archive
            $Entry.size = (Get-Item -LiteralPath $Archive).Length
            if (-not $Extracted) {
                $Extracted = Join-Path $ProbeDir "expanded"
                Expand-Archive -LiteralPath $Archive -DestinationPath $Extracted -Force
            }
        }
        $Entry.sha256_sidecar_status = Get-UrlStatus "$($Sources[$Name]).sha256"
        $Facts.sources[$Name] = $Entry
    }
    $Facts.latest_url_sha256_sidecar = $null
    $LatestSidecar = Join-Path $ProbeDir "latest.sha256"
    if (Get-Url "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip.sha256" $LatestSidecar) {
        $Facts.latest_url_sha256_sidecar = ((Get-Content -LiteralPath $LatestSidecar -Raw).Trim() -split "\s+")[0].ToLowerInvariant()
    }
    if ($Extracted) {
        $Top = @(Get-ChildItem -LiteralPath $Extracted)
        $Facts.archive_top_level = @($Top | ForEach-Object { $_.Name })
        $Root = $Top | Where-Object { $_.PSIsContainer } | Select-Object -First 1
        if ($Root) {
            $Facts.archive_root_files = @(Get-ChildItem -LiteralPath $Root.FullName -Recurse -File |
                ForEach-Object { $_.FullName.Substring($Root.FullName.Length + 1).Replace("\", "/") } | Sort-Object)
            $Exe = Join-Path $Root.FullName "bin\ffmpeg.exe"
            foreach ($Pair in @(@("exe_sha256", "bin\ffmpeg.exe"), @("ffprobe_sha256", "bin\ffprobe.exe"),
                    @("license_sha256", "LICENSE"), @("readme_sha256", "README.txt"))) {
                $Candidate = Join-Path $Root.FullName $Pair[1]
                $Facts[$Pair[0]] = if (Test-Path -LiteralPath $Candidate -PathType Leaf) { Get-Sha256Hex $Candidate } else { $null }
            }
            if (Test-Path -LiteralPath $Exe -PathType Leaf) {
                $Facts.version_line = "$(& $Exe -hide_banner -version 2>&1 | Select-Object -First 1)".Trim()
                $BuildConf = (& $Exe -hide_banner -buildconf 2>&1 | Out-String)
                $Facts.configure_flags = @([regex]::Matches($BuildConf, '--(?:enable|disable)-[A-Za-z0-9_-]+') |
                    ForEach-Object { $_.Value } | Sort-Object -Unique)
                $Facts.gpl = $Facts.configure_flags -contains "--enable-gpl"
                $Facts.version3 = $Facts.configure_flags -contains "--enable-version3"
                $Facts.nonfree = $Facts.configure_flags -contains "--enable-nonfree"
            }
            $Readme = Join-Path $Root.FullName "README.txt"
            if (Test-Path -LiteralPath $Readme -PathType Leaf) {
                Write-Host "---- README.txt (first 30 lines, upstream text) ----"
                Get-Content -LiteralPath $Readme -TotalCount 30 | ForEach-Object { Write-Host $_ }
            }
            $License = Join-Path $Root.FullName "LICENSE"
            if (Test-Path -LiteralPath $License -PathType Leaf) {
                $Facts.license_first_line = "$(Get-Content -LiteralPath $License -TotalCount 1)".Trim()
            }
        }
    }
    if ($Pinned) {
        $Gyan = $Facts.sources["gyan_package"]
        $Mirror = $Facts.sources["github_mirror"]
        $PinnedSource = @($Facts.sources.Values | Where-Object { $_.url -eq $FfmpegUrl })
        if ($PinnedSource.Count -ne 1) { $Findings.Add("ffmpeg_pin_url_unexpected") }
        elseif (-not $PinnedSource[0].downloaded) { $Findings.Add("ffmpeg_pin_url_unreachable") }
        elseif ($PinnedSource[0].sha256 -ne $FfmpegArchiveSha256 -or $PinnedSource[0].size -ne $FfmpegArchiveSize) {
            $Findings.Add("ffmpeg_pin_archive_mismatch")
        }
        if ($Gyan.downloaded -and $Mirror.downloaded -and $Gyan.sha256 -ne $Mirror.sha256) {
            $Findings.Add("ffmpeg_sources_differ")
        }
        if ($Facts.exe_sha256 -ne $FfmpegExeSha256) { $Findings.Add("ffmpeg_pin_exe_mismatch") }
        if ($Facts.license_sha256 -ne $FfmpegLicenseSha256) { $Findings.Add("ffmpeg_pin_license_mismatch") }
        if ($Facts.readme_sha256 -ne $FfmpegReadmeSha256) { $Findings.Add("ffmpeg_pin_readme_mismatch") }
        if ("$($Facts.version_line)" -notlike "ffmpeg version $FfmpegVersion*") { $Findings.Add("ffmpeg_pin_version_mismatch") }
    }
}

# ---- Scenarios against the real setup.ps1 functions ----
if (-not $Pinned) {
    $Findings.Add("ffmpeg_pin_missing")
}
else {
    $env:PATH = (@($env:PATH -split ";" | Where-Object {
                $_ -and -not (Test-Path -LiteralPath (Join-Path $_ "ffmpeg.exe") -PathType Leaf) -and
                -not (Test-Path -LiteralPath (Join-Path $_ "ffmpeg") -PathType Leaf)
            })) -join ";"
    if (Get-Command ffmpeg -ErrorAction SilentlyContinue) { throw "ffmpeg still on PATH" }
    $RealUrl = $FfmpegUrl
    $RealArchiveSha256 = $FfmpegArchiveSha256
    $Unreachable = "https://invalid.invalid/ffmpeg-essentials_build.zip"
    $SkipFfmpeg = $false
    $TempPattern = "utteran-setup-*"
    $Scenarios = [ordered]@{}

    function Use-Root([string]$Name) {
        $Root = Join-Path $WorkRoot "data-$Name"
        if (Test-Path -LiteralPath $Root) { Remove-Item -LiteralPath $Root -Recurse -Force }
        $script:BinDir = Join-Path $Root "bin"
        $script:BundledFfmpeg = Join-Path $script:BinDir "ffmpeg.exe"
        $script:FfmpegUrl = $RealUrl
        $script:FfmpegArchiveSha256 = $RealArchiveSha256
    }
    function Get-State {
        $Result = [ordered]@{}
        foreach ($Name in @("ffmpeg.exe", "ffprobe.exe", "ffmpeg-LICENSE.txt", "ffmpeg-README.txt")) {
            $Path = Join-Path $BinDir $Name
            $Result[$Name] = if (Test-Path -LiteralPath $Path -PathType Leaf) { Get-Sha256Hex $Path } else { $null }
        }
        return $Result
    }
    function Invoke-Install {
        $Before = @(Get-ChildItem -LiteralPath ([IO.Path]::GetTempPath()) -Filter $TempPattern -ErrorAction SilentlyContinue).Count
        # Install-Ffmpeg returns $true (usable) or $false (failed; setup.ps1 then exits 1).
        $Threw = $false
        try {
            $Output = @(Install-Ffmpeg 6>$null)
            $Threw = -not ($Output.Count -gt 0 -and $Output[-1] -eq $true)
        }
        catch { $Threw = $true }
        $After = @(Get-ChildItem -LiteralPath ([IO.Path]::GetTempPath()) -Filter $TempPattern -ErrorAction SilentlyContinue).Count
        return [ordered]@{ threw = $Threw; temp_left = ($After -gt $Before) }
    }
    $Expected = [ordered]@{
        "ffmpeg.exe" = $FfmpegExeSha256; "ffprobe.exe" = $Facts.ffprobe_sha256
        "ffmpeg-LICENSE.txt" = $FfmpegLicenseSha256; "ffmpeg-README.txt" = $FfmpegReadmeSha256
    }
    function Test-Pinned($State) {
        foreach ($Name in $Expected.Keys) { if ($State[$Name] -ne $Expected[$Name]) { return $false } }
        return $true
    }

    # 1. Fresh install from the pinned source.
    Use-Root "fresh"
    $Run = Invoke-Install
    $State = Get-State
    $Line = if ($State["ffmpeg.exe"]) { "$(& $BundledFfmpeg -hide_banner -version 2>&1 | Select-Object -First 1)" } else { "" }
    $Scenarios.fresh = [ordered]@{ ok = (-not $Run.threw -and -not $Run.temp_left -and (Test-Pinned $State) -and
            $Line -like "ffmpeg version $FfmpegVersion*") }

    # 2. Reuse: a verified install is kept without any download.
    $script:FfmpegUrl = $Unreachable
    $Stamp = (Get-Item -LiteralPath $BundledFfmpeg -ErrorAction SilentlyContinue).LastWriteTimeUtc
    $Run = Invoke-Install
    $State = Get-State
    $Scenarios.reuse = [ordered]@{ ok = (-not $Run.threw -and (Test-Pinned $State) -and
            (Get-Item -LiteralPath $BundledFfmpeg).LastWriteTimeUtc -eq $Stamp) }

    # 3. A missing or altered notice next to the pinned exe is fetched again.
    $script:FfmpegUrl = $RealUrl
    Remove-Item -LiteralPath (Join-Path $BinDir "ffmpeg-README.txt") -Force
    Set-Content -LiteralPath (Join-Path $BinDir "ffmpeg-LICENSE.txt") -Value "stale" -Encoding ascii
    $Run = Invoke-Install
    $State = Get-State
    $Scenarios.notice_repair = [ordered]@{ ok = (-not $Run.threw -and -not $Run.temp_left -and (Test-Pinned $State)) }

    # 4. A user-provided ffmpeg.exe is kept; notices that no longer describe it are removed.
    $script:FfmpegUrl = $Unreachable
    Copy-Item -LiteralPath (Join-Path $BinDir "ffprobe.exe") -Destination $BundledFfmpeg -Force
    $Foreign = Get-Sha256Hex $BundledFfmpeg
    $Run = Invoke-Install
    $State = Get-State
    $Scenarios.user_provided = [ordered]@{ ok = (-not $Run.threw -and $State["ffmpeg.exe"] -eq $Foreign -and
            $null -eq $State["ffmpeg-LICENSE.txt"] -and $null -eq $State["ffmpeg-README.txt"]) }

    # 5. Digest mismatch: setup fails, nothing is placed, no temp left.
    Use-Root "mismatch"
    $script:FfmpegArchiveSha256 = "0" * 64
    $Run = Invoke-Install
    $State = Get-State
    $Scenarios.digest_mismatch = [ordered]@{ ok = ($Run.threw -and -not $Run.temp_left -and
            @($State.Values | Where-Object { $_ }).Count -eq 0) }

    # 6. Download failure: setup fails, stale notices of an absent exe are removed.
    Use-Root "unreachable"
    New-Item -ItemType Directory -Force -Path $BinDir | Out-Null
    Set-Content -LiteralPath (Join-Path $BinDir "ffmpeg-README.txt") -Value "stale" -Encoding ascii
    $script:FfmpegUrl = $Unreachable
    $Run = Invoke-Install
    $State = Get-State
    $Scenarios.download_failure = [ordered]@{ ok = ($Run.threw -and -not $Run.temp_left -and
            @($State.Values | Where-Object { $_ }).Count -eq 0) }

    $Facts.scenarios = $Scenarios
    foreach ($Name in $Scenarios.Keys) {
        if (-not $Scenarios[$Name].ok) { $Findings.Add("ffmpeg_scenario_failed:$Name") }
    }
}

$Facts.findings = @($Findings)
$Facts.passed = ($Findings.Count -eq 0)
$Facts | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $Report -Encoding utf8
$Facts | ConvertTo-Json -Depth 6 | Write-Host
if ($Findings.Count -gt 0) {
    Write-Error "release-inputs: $($Findings -join ', ')"
    exit 1
}
exit 0
