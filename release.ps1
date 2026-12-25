# release.ps1 -- write the version into monitor\VERSION, zip what every machine's
# update.ps1 updates from, sign it, build the setup exe and sign that too, commit VERSION,
# tag the commit v<version> and publish the three files as a GitHub release.
#
#   powershell -ExecutionPolicy Bypass -File .\release.ps1 0.9.0 "What changed, in a sentence for the parent." [-Prerelease] [-NoSign] [-KeyFile ...]
#
# The bypass is for a window whose policy refuses scripts.
#
# -Prerelease publishes the same files marked as a prerelease, which no installed
# machine takes: they fetch GitHub's latest release, and a prerelease is never that.
# Once it is tested, the same release becomes the real one:
#
#   gh release edit v0.9.0 --prerelease=false --latest
#
# Needs the private key (release_key.txt is its public half), a logged-in gh,
# Inno Setup's iscc on the PATH and, for the exe's signature, SimplySign Desktop
# connected. Lose the key and no installed machine updates without a visit.
param(
    [Parameter(Mandatory)][version]$Version,
    [Parameter(Mandatory)][string]$Notes,   # the tag's message and the release's notes
    [switch]$Prerelease,                    # for testing: no installed machine updates to it
    [switch]$NoSign,                        # leave the setup exe unsigned; SmartScreen warns about it
    [string]$KeyFile = (Join-Path $HOME ".enoughy\release_key.pfx")
)
$ErrorActionPreference = "Stop"
$src = $PSScriptRoot
$SignTool = "C:\Program Files (x86)\Windows Kits\10\bin\10.0.28000.0\x64\signtool.exe"   # x64 as the SimplySign provider is; the arm64 one finds no certificate
$Thumbprint = "EC442E0D7C1D47B8F530D3E799C468A173BE2268"   # the Certum certificate, valid to 2027-09-22

if (-not (Test-Path $KeyFile)) { throw "No signing key at $KeyFile." }
$VersionFile = "$src\monitor\VERSION"
if (git status --porcelain | Where-Object { $_ -notmatch "monitor/VERSION$" }) { throw "The working tree is not clean; commit first." }   # VERSION may be left changed by a run that failed
if ($Version -lt [version](git show HEAD:monitor/VERSION)) { throw "$Version is lower than the committed version; no launcher would take it." }
$Tag = "v$Version"
if (git ls-remote --tags origin $Tag) { throw "$Tag is released already." }   # on origin: a local tag may be gone
Set-Content $VersionFile $Version -Encoding ascii -NoNewline

$password = Read-Host "Password for $KeyFile" -AsSecureString
$cert = New-Object Security.Cryptography.X509Certificates.X509Certificate2($KeyFile, $password, [Security.Cryptography.X509Certificates.X509KeyStorageFlags]::EphemeralKeySet)
# release_key.txt is what the machines check with: the key's two public numbers, in hex.
$numbers = [Security.Cryptography.X509Certificates.RSACertificateExtensions]::GetRSAPublicKey($cert).ExportParameters($false)
$hex = { param($bytes) ([BitConverter]::ToString($bytes) -replace '-', '').TrimStart('0').ToLower() }
if (((Get-Content "$src\monitor\release_key.txt") -join ' ') -ne "$(& $hex $numbers.Modulus) $(& $hex $numbers.Exponent)") { throw "release_key.txt is not the public half of $KeyFile; no machine would accept the release." }
$key = [Security.Cryptography.X509Certificates.RSACertificateExtensions]::GetRSAPrivateKey($cert)

# Flat, whatever the repo's folders: the files a child's machine runs, which are
# all those of monitor and widget, without the folders in them (__pycache__).
$stage = Join-Path $env:TEMP "enoughy-release"
if (Test-Path $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
New-Item -ItemType Directory "$stage\files" | Out-Null
Get-ChildItem "$src\monitor", "$src\widget" -File | Copy-Item -Destination "$stage\files"

# They have to start with nothing else around. -B: no __pycache__, since no machine takes a zip with a folder in it.
& "$src\installer\build-python.ps1"
Push-Location "$stage\files"
& "$src\installer\build\python\python.exe" -B -c "import monitor, update, remaining_time_widget, enter_code"
Pop-Location
if ($LASTEXITCODE -ne 0) { throw "The files of the release do not start; is one missing?" }
if (Get-ChildItem "$stage\files" -Directory) { throw "The release has a folder in it; no machine would take it." }

Add-Type -AssemblyName System.IO.Compression.FileSystem   # Compress-Archive would do the same; both write backslashes, which Expand-Archive reads
$zip = "$stage\enoughy.zip"
[IO.Compression.ZipFile]::CreateFromDirectory("$stage\files", $zip)
$signature = $key.SignData([IO.File]::ReadAllBytes($zip), [Security.Cryptography.HashAlgorithmName]::SHA256, [Security.Cryptography.RSASignaturePadding]::Pkcs1)
[IO.File]::WriteAllBytes("$zip.sig", $signature)

# The setup exe, before the commit, so that a failed build leaves nothing pushed.
iscc /Q "$src\installer\installer.iss"
if ($LASTEXITCODE -ne 0) { throw "iscc could not build the setup exe." }
$exe = "$src\installer\dist\enoughy-setup.exe"
if (-not $NoSign) {
    & $SignTool sign /sha1 $Thumbprint /fd SHA256 /tr http://time.certum.pl /td SHA256 $exe
    if ($LASTEXITCODE -ne 0) { throw "Could not sign the setup exe; connect SimplySign Desktop, or pass -NoSign." }
}

if (git status --porcelain) {   # nothing to commit when VERSION held the number already
    git commit -q -m "VERSION $Version" -- monitor/VERSION
    if ($LASTEXITCODE -ne 0) { throw "Could not commit VERSION." }
}
# Annotated, so the notes live in git and GitHub shows them for the tag too.
git tag -a $Tag -m $Notes
if ($LASTEXITCODE -ne 0) { throw "Could not tag." }
git push --atomic origin HEAD $Tag
if ($LASTEXITCODE -ne 0) { throw "Could not push; the commit and the tag $Tag are local, delete the tag before retrying." }
$mark = @(); if ($Prerelease) { $mark = @("--prerelease") }
gh release create $Tag $zip "$zip.sig" $exe --title $Tag --notes-from-tag @mark
if ($LASTEXITCODE -ne 0) { throw "gh release create failed; the tag is pushed, delete it before retrying." }
if ($Prerelease) {
    Write-Host "Published $Tag as a prerelease; no installed machine takes it. To release it: gh release edit $Tag --prerelease=false --latest"
} else {
    Write-Host "Released $Tag."
}
