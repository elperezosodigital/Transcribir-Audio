# Crea una tarea programada que arranca el servidor cada vez que se inicia sesión en Windows
# y lo vuelve a levantar si se cae. Correr una vez en PowerShell desde esta carpeta.
$carpeta = $PSScriptRoot
$accion = New-ScheduledTaskAction -Execute "$carpeta\iniciar.bat" -WorkingDirectory $carpeta
$disparador = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$ajustes = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName "Transcribir Audio" -Action $accion -Trigger $disparador -Settings $ajustes -Force
Start-ScheduledTask -TaskName "Transcribir Audio"
Write-Host "Listo: el servidor arranca solo al iniciar sesión. Registro en datos\servidor.log"
