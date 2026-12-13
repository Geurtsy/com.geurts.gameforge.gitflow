param(
    [string]$RepositoryRoot = ([IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../..'))),
    [string]$TemporaryRoot = ([IO.Path]::Combine([IO.Path]::GetTempPath(), 'gitflow-release'))
)
$ErrorActionPreference = 'Stop'
$allowed = [IO.Path]::GetFullPath($TemporaryRoot).TrimEnd('\','/') + [IO.Path]::DirectorySeparatorChar
$fixture = Join-Path $allowed ([Guid]::NewGuid().ToString('N'))
$gate = Join-Path $fixture 'Tools~/Validate-Release.ps1'

function Check-Rejection([string]$Relative, [scriptblock]$Change, [string]$ExpectedError) {
    $path = Join-Path $fixture $Relative
    $before = [IO.File]::ReadAllBytes($path)
    try {
        & $Change $path
        try {
            & $gate -RepositoryRoot $fixture -RequireUnityEvidence | Out-Null
        }
        catch {
            if (-not $_.Exception.Message.Contains($ExpectedError)) { throw }
            return
        }
        throw "Release gate accepted invalid evidence. Expected failure: $ExpectedError"
    }
    finally { [IO.File]::WriteAllBytes($path, $before) }
}

New-Item -ItemType Directory -Path $fixture -Force | Out-Null
try {
    $head = (& git -C $RepositoryRoot rev-parse HEAD)
    if ($LASTEXITCODE -ne 0 -or $head -cnotmatch '^[0-9a-f]{40}$') { throw 'The regression requires a committed repository.' }
    & git -C $fixture init --quiet
    if ($LASTEXITCODE -ne 0) { throw 'Could not initialize the release fixture.' }
    & git -C $fixture fetch --quiet --no-tags -- $RepositoryRoot $head
    if ($LASTEXITCODE -ne 0) { throw 'Could not copy the exact release history.' }
    & git -C $fixture checkout --quiet --detach FETCH_HEAD
    if ($LASTEXITCODE -ne 0 -or (& git -C $fixture rev-parse HEAD) -cne $head) { throw 'Could not check out the expected release candidate.' }
    & $gate -RepositoryRoot $fixture -RequireUnityEvidence | Out-Null
    $record = 'Documentation~/AIUsabilityValidation.json'
    Check-Rejection $record {
        param($path)
        $data = Get-Content -LiteralPath $path -Raw | ConvertFrom-Json
        $testedPackage = @($data.testedPackageSources | Where-Object { $_.packageId -ceq $data.packageId })
        if ($testedPackage.Count -ne 1) { throw 'Expected one package source matching the release identity.' }
        $testedPackage[0].source = 'embedded'
        $data | ConvertTo-Json -Depth 40 | Set-Content -LiteralPath $path
    } 'Unity did not resolve the exact candidate'
    Check-Rejection 'Tools~/Queue/GitFlowPublisher.py' {
        param($path)
        [IO.File]::AppendAllText($path, "`r`n# Unqualified publisher change.")
    } 'differs from the Unity-tested Git candidate'
    $currentEvidence = Get-Content -LiteralPath (Join-Path $fixture $record) -Raw | ConvertFrom-Json
    Check-Rejection $currentEvidence.compilerGate.report {
        param($path)
        $data = Get-Content -LiteralPath $path -Raw | ConvertFrom-Json
        $data.unity = '6000.6.3f1'
        $data | ConvertTo-Json -Depth 40 | Set-Content -LiteralPath $path
    } 'Native compilation evidence does not match the Git candidate'
    Check-Rejection $record {
        param($path)
        $data = Get-Content -LiteralPath $path -Raw | ConvertFrom-Json
        $data.failed = 1
        $data | ConvertTo-Json -Depth 40 | Set-Content -LiteralPath $path
    } 'Unity validation/examples did not pass'
    [pscustomobject]@{Passed=5;Failed=0} | ConvertTo-Json -Compress
}
finally {
    $resolved = [IO.Path]::GetFullPath($fixture)
    if (-not $resolved.StartsWith($allowed, [StringComparison]::OrdinalIgnoreCase)) { throw 'Unsafe release fixture cleanup refused.' }
    Remove-Item -LiteralPath $resolved -Recurse -Force
}
