# update.ps1 -- what the launcher runs every ten minutes, by this name, from the
# latest release folder. The updater itself is update.py beside it, the same on
# every system; this runs it with the Python the setup brought. -Url is for the test.
param([string]$Url)

# Remove later: setups up to 1.5.3 gave the child their whole shared folder, where a
# link planted under a name the monitor writes to aims that write at any file.
# These are the rights the 1.5.4 setup gives. A folder the child has replaced by a
# link is left alone.
foreach ($child in Get-ChildItem "$env:ProgramData\Enoughy\data" -Directory -Name -ErrorAction SilentlyContinue) {
    $shared = "$env:ProgramData\EnoughyShared\$child"
    if ((Get-Item $shared -Force -ErrorAction SilentlyContinue).Attributes -band [IO.FileAttributes]::ReparsePoint) { continue }
    icacls "$shared\extra_time.txt" /L /grant:r "${child}:W" *> $null
    if ($LASTEXITCODE -eq 0) { icacls $shared /L /grant:r "${child}:(OI)(CI)RX" *> $null }
}

$python = Join-Path (Split-Path $PSScriptRoot) "python\python.exe"
$arguments = @("$PSScriptRoot\update.py")
if ($Url) { $arguments += "--url", $Url }
& $python $arguments
exit $LASTEXITCODE
