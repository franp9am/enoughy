# update.ps1 -- what the launcher runs every ten minutes, by this name, from the
# latest release folder. The updater itself is update.py beside it, the same on
# every system; this runs it with the Python the setup brought. -Url is for the test.
param([string]$Url)
$python = Join-Path (Split-Path $PSScriptRoot) "python\python.exe"
$arguments = @("$PSScriptRoot\update.py")
if ($Url) { $arguments += "--url", $Url }
& $python $arguments
exit $LASTEXITCODE
