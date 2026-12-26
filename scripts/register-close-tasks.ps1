[CmdletBinding()]
param([datetime]$FirstDay)

$ErrorActionPreference = 'Stop'
if ((Get-TimeZone).Id -ne 'Korea Standard Time') {
    throw 'Register this schedule on a Windows PC set to Korea Standard Time.'
}
if (-not $PSBoundParameters.ContainsKey('FirstDay')) {
    $FirstDay = (Get-Date).Date.AddDays(1)
    while ($FirstDay.DayOfWeek -in @([DayOfWeek]::Saturday, [DayOfWeek]::Sunday)) {
        $FirstDay = $FirstDay.AddDays(1)
    }
}
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$python = Join-Path $root '.venv\Scripts\pythonw.exe'
$entrypoint = Join-Path $root 'main.py'
$config = Join-Path $root 'configs\config.yaml'
$reports = Join-Path $root 'data\operations'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Install the project Python environment before registering the tasks.'
}
$null = New-Item -ItemType Directory -Force -Path $reports
$ownerSid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$principal = New-ScheduledTaskPrincipal -UserId $ownerSid -LogonType Interactive -RunLevel Limited
$weekdays = @('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday')

$schedules = @(
    @{
        Name = 'AutoStock-CloseUniverse'
        Command = 'refresh-close-universe'
        Times = @('18:45')
        Description = 'Refresh the monthly universe and apply verified historical trading-status inputs.'
    },
    @{
        Name = 'AutoStock-CloseCapture'
        Command = 'capture-close'
        Times = @('20:30', '20:40', '20:50')
        Description = 'Capture domestic daily bars, investor flows and index bars before 21:00 KST.'
    },
    @{
        Name = 'AutoStock-CloseTraining'
        Command = 'prepare-close-training'
        Times = @('21:10')
        Description = 'Publish eligible features and matured labels for verified monthly universes.'
    }
)

foreach ($schedule in $schedules) {
    $report = Join-Path $reports "$($schedule.Command)-latest.json"
    $arguments = '"{0}" --config "{1}" {2} --report "{3}"' -f $entrypoint, $config, $schedule.Command, $report
    $action = New-ScheduledTaskAction -Execute $python -Argument $arguments -WorkingDirectory $root
    $triggers = foreach ($time in $schedule.Times) {
        $boundary = $FirstDay.Date.Add([timespan]::ParseExact($time, 'hh\:mm', $null))
        New-ScheduledTaskTrigger -Weekly -DaysOfWeek $weekdays -At $boundary
    }
    $taskOptions = @{
        MultipleInstances = 'IgnoreNew'
        StartWhenAvailable = $true
        WakeToRun = $true
        AllowStartIfOnBatteries = $true
        DontStopIfGoingOnBatteries = $true
        ExecutionTimeLimit = New-TimeSpan -Minutes 45
    }
    $settings = New-ScheduledTaskSettingsSet @taskOptions
    $registration = @{
        TaskName = $schedule.Name
        Action = $action
        Trigger = $triggers
        Principal = $principal
        Settings = $settings
        Description = $schedule.Description
        Force = $true
    }
    $null = Register-ScheduledTask @registration
    Get-ScheduledTaskInfo -TaskName $schedule.Name | Select-Object TaskName, NextRunTime
}
