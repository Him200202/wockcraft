# Builds build_out\proxy\nethernet-proxy.exe (FlowLabsWorks/NetherNetProxy
# v0.2.1, MIT) for the Servers tab, plus its licence files next to it.
#
# Why this exists (1.0.58): 1.0.56/1.0.57 shipped WITHOUT the proxy.
# The proxy build steps were added to .github/workflows/build-windows-exe.yml
# in the source tree, but the tree-swap shipping route never updated the
# workflow file on GitHub (only its version comment was edited there), so
# CI ran the old workflow: no proxy checkout/build, old verify list with
# no proxy check, and build_windows.bat only warned and skipped the
# --add-binary. Join then said "Server proxy is missing".
#
# Fix: build_windows.bat calls this script, so the proxy is built (or the
# build FAILS) no matter which workflow version runs it. Source comes
# from proxy-src\ if the workflow checked it out, else the pinned v0.2.1
# tag zip is downloaded from GitHub. Needs Go on PATH (windows-latest
# runners ship Go; local builds need Go installed).
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$outDir = Join-Path $root 'build_out\proxy'
$exe = Join-Path $outDir 'nethernet-proxy.exe'
New-Item -ItemType Directory -Force $outDir | Out-Null

# Licence files travel with the binary so build_windows.bat can bundle
# them into _internal even when the workflow verify step is an old one.
$repoLicense = Join-Path $root 'licenses\NETHERNETPROXY-LICENSE.txt'
if (-not (Test-Path $repoLicense)) { throw "missing $repoLicense" }
Copy-Item $repoLicense (Join-Path $outDir 'NETHERNETPROXY-LICENSE.txt') -Force

if ((Test-Path $exe) -and (Test-Path (Join-Path $outDir 'NETHERNETPROXY-THIRD-PARTY.md'))) {
    & $exe -version
    if ($LASTEXITCODE -ne 0) { throw 'existing nethernet-proxy.exe -version failed' }
    Write-Host "nethernet-proxy.exe already built: $((Get-Item $exe).Length) bytes"
    exit 0
}

$src = Join-Path $root 'proxy-src'
if (-not (Test-Path (Join-Path $src 'go.mod'))) {
    $zip = Join-Path $outDir 'nethernetproxy-v0.2.1.zip'
    $url = 'https://codeload.github.com/FlowLabsWorks/NetherNetProxy/zip/refs/tags/v0.2.1'
    Write-Host "downloading pinned proxy source: $url"
    Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
    $extract = Join-Path $outDir 'src'
    if (Test-Path $extract) { Remove-Item $extract -Recurse -Force }
    Expand-Archive -Path $zip -DestinationPath $extract -Force
    $src = Join-Path $extract 'NetherNetProxy-0.2.1'
    if (-not (Test-Path (Join-Path $src 'go.mod'))) {
        throw "proxy source download did not contain go.mod at $src"
    }
}

if (-not (Get-Command go -ErrorAction SilentlyContinue)) {
    throw 'Go not found on PATH: cannot build nethernet-proxy.exe. Install Go 1.25 (CI runners already have it). Refusing to build Wockcraft without the Servers proxy.'
}

Push-Location $src
try {
    go build -trimpath -ldflags '-s -w' -o $exe ./cmd/nethernet-proxy
    if ($LASTEXITCODE -ne 0) { throw 'go build nethernet-proxy failed' }
} finally {
    Pop-Location
}
& $exe -version
if ($LASTEXITCODE -ne 0) { throw 'nethernet-proxy.exe -version failed' }

foreach ($pair in @(@('LICENSE', 'NETHERNETPROXY-LICENSE.txt'),
                    @('THIRD_PARTY_NOTICES.md', 'NETHERNETPROXY-THIRD-PARTY.md'))) {
    $from = Join-Path $src $pair[0]
    if (-not (Test-Path $from)) { throw "proxy source missing $($pair[0])" }
    if ($pair[1] -eq 'NETHERNETPROXY-LICENSE.txt') {
        # Keep the repo copy (it carries the Wockcraft bundling note);
        # it already contains the upstream MIT text.
        continue
    }
    Copy-Item $from (Join-Path $outDir $pair[1]) -Force
}
Write-Host "nethernet-proxy.exe $((Get-Item $exe).Length) bytes + licence files in $outDir"
