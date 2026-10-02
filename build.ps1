param(
    [string]$Python = 'python',
    [string]$BuildDirectory = (Join-Path $env:TEMP 'TelegramRepeatAlarm-build')
)
$ErrorActionPreference = 'Stop'
$projectRoot = $PSScriptRoot
$releaseDirectory = Join-Path $projectRoot 'release'
New-Item -ItemType Directory -Path $BuildDirectory,$releaseDirectory -Force | Out-Null
$arguments = @('-m', 'PyInstaller', '--noconfirm', '--onefile', '--windowed',
    '--name', 'TelegramRepeatAlarm', '--paths', $projectRoot,
    '--distpath', $releaseDirectory, '--workpath', (Join-Path $BuildDirectory 'work'),
    '--specpath', $BuildDirectory, (Join-Path $projectRoot 'launcher.py'))
& $Python @arguments
if ($LASTEXITCODE -ne 0) { throw 'Executable build failed.' }
$deliveryFiles = @(
    (Join-Path $releaseDirectory 'TelegramRepeatAlarm.exe'),
    (Join-Path $projectRoot '사용방법.md'),
    (Join-Path $projectRoot '검증결과.md'),
    (Join-Path $projectRoot 'THIRD_PARTY_NOTICES.md')
)
Compress-Archive -LiteralPath $deliveryFiles -DestinationPath (Join-Path $releaseDirectory 'TelegramRepeatAlarm.zip') -Force
Get-Item -LiteralPath (Join-Path $releaseDirectory 'TelegramRepeatAlarm.exe'),(Join-Path $releaseDirectory 'TelegramRepeatAlarm.zip') | Select-Object Name,Length
