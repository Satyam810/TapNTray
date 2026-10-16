# Blocks a push that would leak secrets, real data or production identifiers.
# Same rules as prepush_check.sh.
#
#   scripts\prepush_check.ps1                  scan `git diff origin/<current branch>...HEAD`
#                                              (origin/main when the branch is not on origin yet)
#   scripts\prepush_check.ps1 -Staged          scan the staged diff
#   scripts\prepush_check.ps1 -DiffFile F      scan a unified diff from a file (used by the tests)
#
# Only added lines are scanned. Exit 0 = clean, 1 = findings (file:line printed).
# Matched values are never printed, only the location and the rule.
param(
    [switch]$Staged,
    [string]$DiffFile
)

$ErrorActionPreference = 'Stop'

if ($DiffFile) {
    $diff = Get-Content -LiteralPath $DiffFile
} elseif ($Staged) {
    $diff = git diff --cached --no-color -U0
} else {
    $branch = (git rev-parse --abbrev-ref HEAD).Trim()
    $base = "origin/$branch"
    git rev-parse --verify -q $base *> $null
    if ($LASTEXITCODE -ne 0) { $base = 'origin/main' }
    $diff = git diff --no-color -U0 "$base...HEAD"
}

$files = New-Object System.Collections.Generic.List[string]
$added = New-Object System.Collections.Generic.List[object]
$path = $null
$deleted = $false
$inHunk = $false
$ln = 0

function Close-File {
    if ($script:path -and -not $script:deleted) { $script:files.Add($script:path) }
    $script:path = $null
    $script:deleted = $false
}

foreach ($line in $diff) {
    if ($line -match '^diff --git a/.* b/(.*)$') {
        Close-File
        $path = $Matches[1]
        $inHunk = $false
    } elseif ($line -match '^deleted file mode') {
        $deleted = $true
    } elseif ($line -match '^@@ .*\+([0-9]+)') {
        $ln = [int]$Matches[1]
        $inHunk = $true
    } elseif ($inHunk -and $line.StartsWith('+')) {
        $added.Add([pscustomobject]@{ Path = $path; Line = $ln; Text = $line.Substring(1) })
        $ln++
    }
}
Close-File

$found = $false
function Report($where, $why) {
    Write-Output "BLOCKED ${where}: $why"
    $script:found = $true
}

# Files that must never be pushed
foreach ($f in $files) {
    $name = Split-Path -Leaf $f
    if ($name -notin @('.env.example', '.env.sample', '.env.template') -and $name -match '^\.env(\..*)?$') {
        Report $f 'env file'
    }
    if ($name -match '\.(db|sqlite|sqlite3)$') { Report $f 'database file' }
    elseif ($name -match '\.(xlsx|xls)$') { Report $f 'spreadsheet (campus data stays local)' }
    elseif ($name -match '^credentials' -or $name -match '\.(pem|key|p12|pfx)$' -or $name -match '^(service[-_]account|client_secret).*\.json$') {
        Report $f 'credentials file'
    }
    elseif ($name -match '\.(dump|bak)$' -or $name -match '\.sql\.gz$' -or $name -match 'snapshot.*\.(sql|json|gz)$') {
        Report $f 'database snapshot'
    }
}

# Content rules: label, regex, whether tests/ is exempt
$rules = @(
    @('production database host (ep-purple-dew)', 'ep-purple-dew', $false),
    @('production database host (ep-late-feather)', 'ep-late-feather', $false),
    @('production database user (neondb_owner)', 'neondb_owner', $false),
    @('live Razorpay key (rzp_live)', 'rzp_live', $false),
    @('Meta access token (EAA...)', 'EAA[A-Za-z0-9]{20,}', $false),
    @('private key block', '-----BEGIN [A-Z ]*PRIVATE KEY-----', $false),
    @('real phone number (+91 and 10 digits; allowed in tests/)', '\+91[ -]?[0-9]{10}', $true)
)
foreach ($rule in $rules) {
    foreach ($a in $added) {
        if ($a.Path -like 'scripts/prepush_check.*') { continue }
        if ($rule[2] -and $a.Path -like 'tests/*') { continue }
        if ($a.Text -cmatch $rule[1]) { Report "$($a.Path):$($a.Line)" $rule[0] }
    }
}

if ($found) {
    [Console]::Error.WriteLine('prepush_check: push blocked. Remove the above (or fix the diff) and run again.')
    exit 1
}
Write-Output 'prepush_check: clean'
