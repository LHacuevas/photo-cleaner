<#
.SYNOPSIS
    Copia de seguridad de las carpetas de Photo Cleaner.

.DESCRIPTION
    Sin -Destino, compara cuánto ocupa cada modo y no copia nada.

    completo  todos los originales
    ligero    favoritas en original; el resto de fotos, reducidas a -Lado px por el
              lado largo (3072 por defecto), con su EXIF (fecha, cámara, GPS) y fechas

    Se copia también todo lo que la app no indexa (vídeos...), y nunca thumbs\, web\,
    preferite\ ni cancellate\. En el destino no se borra nada; lo ya copiado se salta,
    así que se puede relanzar para continuar o actualizar.

.EXAMPLE
    .\backup.ps1
    .\backup.ps1 -Lado 2560
    .\backup.ps1 -Destino D:\Backup\Fotos -Modo ligero -Simular
    .\backup.ps1 -Destino D:\Backup\Fotos -Modo ligero -Lado 2560 -Calidad 2
    .\backup.ps1 -Destino D:\Backup\Fotos -Modo completo -Carpetas 5,6
#>
param(
    [string]$Destino,
    [ValidateSet('completo', 'ligero')][string]$Modo,
    [int]$Lado,
    [ValidateRange(2, 10)][int]$Calidad = 3,
    [switch]$Simular,
    [int[]]$Carpetas
)

$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) {
    Write-Error "No encuentro $python. Ejecuta antes start.bat para crear el entorno."
}

$arguments = @('backup.py')
if ($Destino) {
    if (-not $Modo) { Write-Error 'Indica -Modo completo o -Modo ligero.' }
    $arguments += $Destino, '--modo', $Modo
}
if ($Lado) { $arguments += '--lado', "$Lado" }
$arguments += '--calidad', "$Calidad"
if ($Simular) { $arguments += '--simular' }
if ($Carpetas) { $arguments += '--carpetas'; $arguments += $Carpetas | ForEach-Object { "$_" } }

$env:PYTHONIOENCODING = 'utf-8'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Push-Location (Join-Path $PSScriptRoot 'backend')
try {
    & $python @arguments
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
