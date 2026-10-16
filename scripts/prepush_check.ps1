# Blocks a push that would leak secrets, real data or production identifiers.
# Thin wrapper: the rules live in scripts/prepush_check.py.
#
#   scripts\prepush_check.ps1                  scan `git diff origin/develop...HEAD` (origin/main without develop)
#   scripts\prepush_check.ps1 -Base REF        scan `git diff REF...HEAD`
#   scripts\prepush_check.ps1 -Staged          scan the staged diff
#   scripts\prepush_check.ps1 -DiffFile F      scan a unified diff from a file (used by the tests)
#
# Exit 0 = clean, 1 = findings (file:line printed), 2 = usage or git error.
param(
    [switch]$Staged,
    [string]$DiffFile,
    [string]$Base
)

$ErrorActionPreference = 'Stop'

$py = $null
foreach ($candidate in @((Join-Path $PSScriptRoot '../venv/Scripts/python.exe'), (Join-Path $PSScriptRoot '../venv/bin/python'))) {
    if (Test-Path -LiteralPath $candidate) { $py = $candidate; break }
}
if (-not $py) {
    foreach ($name in @('python', 'python3')) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd) { $py = $cmd.Source; break }
    }
}
if (-not $py) {
    [Console]::Error.WriteLine('prepush_check: no Python found')
    exit 2
}

$argsList = @(Join-Path $PSScriptRoot 'prepush_check.py')
if ($Staged) { $argsList += '--staged' }
if ($DiffFile) { $argsList += @('--diff-file', $DiffFile) }
if ($Base) { $argsList += @('--base', $Base) }

& $py @argsList
exit $LASTEXITCODE
