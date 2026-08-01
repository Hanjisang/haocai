$ErrorActionPreference = 'Stop'

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Python = 'C:\Users\wdebe\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe'
$PyInstaller = Join-Path $Root '.build_tools\pyinstaller'

if (-not (Test-Path -LiteralPath $Python)) {
    throw "未找到构建用 Python：$Python"
}
if (-not (Test-Path -LiteralPath $PyInstaller)) {
    throw '未找到 PyInstaller。请先安装项目构建依赖。'
}

$Version = (& $Python -c "import sys; sys.path.insert(0, r'$Root\app'); import pathology_inventory; print(pathology_inventory.__version__)").Trim()
if (-not $Version) {
    throw '未读取到应用版本号。'
}
$Tag = "v$Version-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
$ExeName = "病理科耗材管理_$Tag"
$Release = Join-Path $Root 'release'
$OldArtifacts = @(Get-ChildItem -LiteralPath $Release -File -ErrorAction SilentlyContinue)
if ($OldArtifacts.Count -gt 0) {
    $Archive = Join-Path $Root ("backups\releases\before-$Tag")
    New-Item -ItemType Directory -Path $Archive -Force | Out-Null
    foreach ($Artifact in $OldArtifacts) {
        Move-Item -LiteralPath $Artifact.FullName -Destination $Archive
    }
}

$env:PYTHONPATH = $PyInstaller
& $Python -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --name $ExeName `
    --add-data "$(Join-Path $Root 'app\templates');templates" `
    --distpath $Release `
    --workpath (Join-Path $Root '.build') `
    --specpath (Join-Path $Root '.build') `
    (Join-Path $Root 'app\main.py')

if ($LASTEXITCODE -ne 0) {
    throw "程序打包失败，退出码：$LASTEXITCODE"
}

Write-Host "构建完成：$(Join-Path $Root "release\$ExeName.exe")"
