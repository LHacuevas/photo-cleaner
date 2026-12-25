<#
.SYNOPSIS
    Crea en el escritorio un acceso directo a Photo Cleaner, con su icono.

.DESCRIPTION
    Apunta al start.bat de esta carpeta. Se puede relanzar (por ejemplo si se mueve
    el proyecto): sustituye el acceso directo anterior. Para quitarlo, basta con borrarlo.

.EXAMPLE
    .\create-shortcut.ps1
    .\create-shortcut.ps1 -Carpeta "$env:APPDATA\Microsoft\Windows\Start Menu\Programs"
#>
param(
    [string]$Carpeta = [Environment]::GetFolderPath('Desktop')
)

$ErrorActionPreference = 'Stop'
$path = Join-Path (Resolve-Path $Carpeta).Path 'Photo Cleaner.lnk'

$shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut($path)
$shortcut.TargetPath = Join-Path $PSScriptRoot 'start.bat'
$shortcut.WorkingDirectory = $PSScriptRoot
$shortcut.IconLocation = (Join-Path $PSScriptRoot 'frontend\public\favicon.ico') + ',0'
$shortcut.Description = 'Organiza y limpia tus fotos'
$shortcut.Save()

Write-Host "Acceso directo creado: $path"
