[CmdletBinding()]
param([switch]$Offline, [switch]$Test, [switch]$SmokeTest)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $root
try {
    if (!(Get-Command cargo.exe -ErrorAction SilentlyContinue)) {
        $env:Path = "$HOME\.cargo\bin;$env:Path"
    }
    $npm = @('--prefix','frontend','--no-audit','--no-fund')
    $rust = @('--release','--locked','--manifest-path','desktop/Cargo.toml')
    if ($Offline) {
        $rust += '--offline'
        $npm += '--offline'
    }
    if (!$Offline -or !(Test-Path -LiteralPath 'frontend/node_modules/.bin/vite.cmd')) {
        npm.cmd ci @npm
        if ($LASTEXITCODE) { throw 'npm ci failed' }
    }
    npm.cmd run build --prefix frontend
    if ($LASTEXITCODE) { throw 'Vite build failed' }

    if ($Test) {
        cargo.exe test @rust
        if ($LASTEXITCODE) { throw 'Rust tests failed' }
    }
    cargo.exe build @rust
    if ($LASTEXITCODE) { throw 'Rust build failed' }
    $out = Join-Path $root 'dist-release'
    New-Item -ItemType Directory -Path $out -Force | Out-Null
    $exe = Join-Path $out '公众号下载器.exe'
    Copy-Item -LiteralPath 'desktop/target/release/wechat-archive.exe' -Destination $exe -Force
    if ($SmokeTest) {
        $process = Start-Process -FilePath $exe -ArgumentList '--smoke-test' -WindowStyle Hidden -Wait -PassThru
        if ($process.ExitCode -ne 0) { throw "Desktop smoke test failed ($($process.ExitCode))" }
    }
    Get-FileHash -Algorithm SHA256 -LiteralPath $exe
} finally {
    Pop-Location
}
