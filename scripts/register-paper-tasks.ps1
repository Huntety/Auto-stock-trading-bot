[CmdletBinding()]
param([Parameter(Mandatory)][datetime]$TestDay)

$ErrorActionPreference = 'Stop'
if ((Get-TimeZone).Id -ne 'Korea Standard Time') {
    throw 'This schedule requires Windows Korea Standard Time.'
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
$day = $TestDay.ToString('yyyy-MM-dd')
$weekdays = @('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday')

$specs = @(
    @{
        Name = 'AutoStock-PaperAutomation'
        Arguments = 'paper-auto'
        Report = 'paper-auto-latest.json'
        Triggers = @(New-ScheduledTaskTrigger -Weekly -DaysOfWeek $weekdays -At $TestDay.Date.AddHours(9))
        Timeout = New-TimeSpan -Hours 7
    },
    @{
        Name = 'AutoStock-PaperLiveTest'
        Arguments = "paper-live-test 005930 --session $day"
        Report = 'paper-live-test-latest.json'
        Triggers = @(
            New-ScheduledTaskTrigger -Once -At $TestDay.Date.AddHours(9).AddMinutes(5)
            New-ScheduledTaskTrigger -Once -At $TestDay.Date.AddHours(9).AddMinutes(20)
            New-ScheduledTaskTrigger -Once -At $TestDay.Date.AddHours(10)
        )
        Timeout = New-TimeSpan -Minutes 6
    }
)

foreach ($spec in $specs) {
    $report = Join-Path $reports $spec.Report
    $argsText = '"{0}" --config "{1}" {2} --report "{3}"' -f $entrypoint, $config, $spec.Arguments, $report
    $action = New-ScheduledTaskAction -Execute $python -Argument $argsText -WorkingDirectory $root
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -WakeToRun -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit $spec.Timeout
    $null = Register-ScheduledTask -TaskName $spec.Name -Action $action -Trigger $spec.Triggers -Principal $principal -Settings $settings -Force
    Get-ScheduledTaskInfo -TaskName $spec.Name | Select-Object TaskName, NextRunTime
}

$testReport = Join-Path $reports 'paper-live-test-latest.json'
$current = if (Test-Path -LiteralPath $testReport) { Get-Content -Raw -LiteralPath $testReport | ConvertFrom-Json }
if ($null -eq $current -or $current.session -ne $day) {
    $scheduled = [ordered]@{ outcome = 'scheduled'; session = $day; symbol = '005930'; start_kst = '09:05' } |
        ConvertTo-Json -Compress
    [System.IO.File]::WriteAllText($testReport, $scheduled)
}
