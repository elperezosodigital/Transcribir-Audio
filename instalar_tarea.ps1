# Deja el server arrancando solo:
#  - al prender o reiniciar la PC, aunque nadie inicie sesión en Windows;
#  - al iniciar sesión (si ya estaba andando, no abre otro);
#  - y si se cierra, Windows lo vuelve a levantar al minuto.
# Correr UNA vez en PowerShell COMO ADMINISTRADOR, desde esta carpeta:
#   powershell -ExecutionPolicy Bypass -File instalar_tarea.ps1
$ErrorActionPreference = "Stop"
$esAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $esAdmin) {
    Write-Host "Abrí PowerShell como administrador (clic derecho > Ejecutar como administrador) y corré esto de nuevo." -ForegroundColor Yellow
    exit 1
}

$carpeta = $PSScriptRoot
$nombre = "Transcribir Audio"
$usuario = "$env:USERDOMAIN\$env:USERNAME"

$accion = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\cmd.exe" `
    -Argument "/c `"$carpeta\iniciar.bat`"" -WorkingDirectory $carpeta
$alPrender = New-ScheduledTaskTrigger -AtStartup
$alPrender.Delay = "PT30S"  # medio minuto para que arranquen la red y Tailscale
$alEntrar = New-ScheduledTaskTrigger -AtLogOn -User $usuario
$ajustes = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -MultipleInstances IgnoreNew

# Si quedó una tarea vieja (la que solo arrancaba al iniciar sesión), se reemplaza
if (Get-ScheduledTask -TaskName $nombre -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName $nombre -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $nombre -Confirm:$false
}

try {
    # Corre con tu usuario aunque nadie haya iniciado sesión, sin guardar tu contraseña
    $principal = New-ScheduledTaskPrincipal -UserId $usuario -LogonType S4U -RunLevel Limited
    Register-ScheduledTask -TaskName $nombre -Action $accion -Trigger @($alPrender, $alEntrar) -Settings $ajustes `
        -Principal $principal | Out-Null
} catch {
    Write-Host "Windows pide tu contraseña para poder arrancarlo sin que inicies sesión." -ForegroundColor Yellow
    $cred = Get-Credential -UserName $usuario -Message "Tu contraseña de Windows (se guarda solo en la tarea programada)"
    Register-ScheduledTask -TaskName $nombre -Action $accion -Trigger @($alPrender, $alEntrar) -Settings $ajustes `
        -User $usuario -Password $cred.GetNetworkCredential().Password -RunLevel Limited | Out-Null
}

# Cierra el server que esté abierto a mano (la ventana negra) para que lo tome la tarea
Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" |
    Where-Object { $_.CommandLine -match "servidor\.(vigilante|app)" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 3
Start-ScheduledTask -TaskName $nombre

Write-Host ""
Write-Host "Listo. El server ahora arranca solo al prender la PC (aunque nadie inicie sesión) y se levanta solo si se cae." -ForegroundColor Green
Write-Host "Ya no vas a ver la ventana negra: el registro queda en datos\servidor.log y datos\actualizaciones.log"
