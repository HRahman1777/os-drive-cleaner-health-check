# Runs the tests, then builds "dist\C Drive Cleaner.exe".
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (-not (Test-Path .venv)) { py -3.12 -m venv .venv }
$python = '.\.venv\Scripts\python.exe'
& $python -m pip install --quiet --disable-pip-version-check -r requirements.txt
& $python -m pytest -q
if ($LASTEXITCODE) { throw 'Tests failed, so nothing was built.' }
& $python -m PyInstaller --noconfirm --clean --onefile --windowed --name 'C Drive Cleaner' --icon icon.ico --paths . --log-level WARN cleaner\__main__.py
if ($LASTEXITCODE) { throw 'The build failed.' }
