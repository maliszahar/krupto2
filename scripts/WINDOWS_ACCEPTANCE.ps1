[CmdletBinding()]
param(
    [string]$AppRoot = '',
    [int]$StartupTimeoutSeconds = 90,
    [int]$CloseTimeoutSeconds = 20,
    [string]$LogPath = (Join-Path $env:TEMP ("krupto2-windows-acceptance-{0}.json" -f (Get-Date -Format 'yyyyMMdd-HHmmss')))
)

$ErrorActionPreference = 'Stop'
if ([string]::IsNullOrWhiteSpace($AppRoot)) {
    $AppRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
}
$AppRoot = (Resolve-Path $AppRoot).Path
$StartBat = Join-Path $AppRoot 'START.bat'
$Results = [System.Collections.Generic.List[object]]::new()
$Launches = [System.Collections.Generic.List[object]]::new()
$Overall = 'FAILED'

function Add-Result([string]$Name, [string]$Status, [string]$Details) {
    $Results.Add([pscustomobject]@{ name = $Name; status = $Status; details = $Details })
    Write-Host ("[{0}] {1}: {2}" -f $Status, $Name, $Details)
}

function Get-ProcessTable {
    @(Get-CimInstance -ClassName Win32_Process | Select-Object ProcessId, ParentProcessId, Name, CommandLine, CreationDate)
}

function Get-DescendantIds([int]$RootPid, [object[]]$ProcessTable) {
    $ids = [System.Collections.Generic.HashSet[int]]::new()
    [void]$ids.Add($RootPid)
    $changed = $true
    while ($changed) {
        $changed = $false
        foreach ($item in $ProcessTable) {
            $childId = [int]$item.ProcessId
            $parentPid = [int]$item.ParentProcessId
            if (-not $ids.Contains($childId) -and $ids.Contains($parentPid)) {
                [void]$ids.Add($childId)
                $changed = $true
            }
        }
    }
    @($ids | Where-Object { $_ -ne $RootPid })
}

function Get-AppWindows([int]$RootPid) {
    $table = Get-ProcessTable
    $descendants = Get-DescendantIds -RootPid $RootPid -ProcessTable $table
    $windows = [System.Collections.Generic.List[object]]::new()
    foreach ($processId in $descendants) {
        try {
            $process = Get-Process -Id $processId -ErrorAction Stop
            if ($process.MainWindowHandle -and $process.MainWindowHandle.ToInt64() -ne 0) {
                $cim = $table | Where-Object { [int]$_.ProcessId -eq $processId } | Select-Object -First 1
                $windows.Add([pscustomobject]@{
                    processId = [int]$processId
                    processName = $process.ProcessName
                    windowTitle = $process.MainWindowTitle
                    creationDate = if ($cim) { $cim.CreationDate.ToString('o') } else { $null }
                })
            }
        } catch {
            # The process exited while the snapshot was being collected.
        }
    }
    @($windows)
}

function Get-UvicornChildren([int]$RootPid) {
    $table = Get-ProcessTable
    $descendants = Get-DescendantIds -RootPid $RootPid -ProcessTable $table
    @($table | Where-Object {
        ([int]$_.ProcessId -in $descendants) -and
        ($_.Name -match '^pythonw?\.exe$') -and
        ($_.CommandLine -match 'uvicorn\s+backend\.app\.main:app')
    } | ForEach-Object {
        [pscustomobject]@{
            processId = [int]$_.ProcessId
            creationDate = $_.CreationDate.ToString('o')
            commandLine = $_.CommandLine
        }
    })
}

function Get-FreshBackendLogText([string]$LogPath, [long]$LogOffset) {
    if (-not (Test-Path -LiteralPath $LogPath)) { return '' }
    for ($attempt = 0; $attempt -lt 20; $attempt++) {
        $stream = $null
        try {
            # Main appends to this file while the probe polls; permit concurrent writes and retry transient Windows sharing locks.
            $stream = [System.IO.File]::Open($LogPath, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::ReadWrite)
            $length = $stream.Length
            if ($length -eq 0) { return '' }
            $offset = [long][Math]::Min([long]$LogOffset, $length)
            [void]$stream.Seek($offset, [System.IO.SeekOrigin]::Begin)
            $buffer = New-Object byte[] ([int]($length - $offset))
            $read = 0
            while ($read -lt $buffer.Length) {
                $count = $stream.Read($buffer, $read, $buffer.Length - $read)
                if ($count -eq 0) { break }
                $read += $count
            }
            return [System.Text.Encoding]::UTF8.GetString($buffer, 0, $read)
        } catch [System.IO.IOException] {
            if ($attempt -eq 19) { throw }
            Start-Sleep -Milliseconds 100
        } finally {
            if ($stream) { $stream.Dispose() }
        }
    }
    ''
}

function Get-LoggedUvicornChildren([int]$RootPid, [string]$LogPath, [long]$LogOffset) {
    $logText = Get-FreshBackendLogText -LogPath $LogPath -LogOffset $LogOffset
    if (-not $logText) { return @() }
    $table = Get-ProcessTable
    $descendants = Get-DescendantIds -RootPid $RootPid -ProcessTable $table
    $records = @(
        foreach ($match in [regex]::Matches($logText, 'Started server process\s+\[(\d+)\]')) {
            $serverPid = [int]$match.Groups[1].Value
            $process = $table | Where-Object {
                ([int]$_.ProcessId -eq $serverPid) -and
                ($serverPid -in $descendants) -and
                ($_.Name -match '^pythonw?\.exe$') -and
                ($_.CommandLine -match 'uvicorn\s+backend\.app\.main:app')
            } | Select-Object -First 1
            if ($process) {
                [pscustomobject]@{
                    processId = $serverPid
                    creationDate = $process.CreationDate.ToString('o')
                    commandLine = $process.CommandLine
                }
            }
        }
    )
    @($records | Sort-Object processId -Unique)
}

function Test-RecordedProcessesGone([object[]]$Recorded) {
    $table = Get-ProcessTable
    $remaining = [System.Collections.Generic.List[object]]::new()
    foreach ($record in $Recorded) {
        $match = $table | Where-Object {
            [int]$_.ProcessId -eq [int]$record.processId -and
            $_.CreationDate.ToString('o') -eq [string]$record.creationDate
        } | Select-Object -First 1
        if ($match) { $remaining.Add($record) }
    }
    @($remaining)
}

function Start-DevApp([string]$Label) {
    $commandLine = '/c npm run dev'
    $stdoutPath = Join-Path $OutputLogDirectory "$Label.stdout.log"
    $stderrPath = Join-Path $OutputLogDirectory "$Label.stderr.log"
    $rootProcess = Start-Process -FilePath $env:ComSpec -ArgumentList $commandLine `
        -WorkingDirectory $AppRoot -PassThru -WindowStyle Hidden `
        -RedirectStandardOutput $stdoutPath -RedirectStandardError $stderrPath
    $Launches.Add([pscustomobject]@{
        rootPid = $rootProcess.Id; process = $rootProcess; stdoutPath = $stdoutPath; stderrPath = $stderrPath
    })
    $rootProcess
}

function Wait-ForAppWindow([int]$RootPid, [int]$TimeoutSeconds) {
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    do {
        $found = @(Get-AppWindows -RootPid $RootPid)
        if ($found.Count -gt 0) { return $found[0] }
        Start-Sleep -Seconds 1
    } while ((Get-Date) -lt $deadline)
    $null
}

function Request-GracefulClose([object]$WindowRecord) {
    if (-not $WindowRecord) { return $false }
    try {
        $process = Get-Process -Id ([int]$WindowRecord.processId) -ErrorAction Stop
        if ($process.MainWindowHandle -and $process.MainWindowHandle.ToInt64() -ne 0) {
            return [bool]$process.CloseMainWindow()
        }
    } catch {
        return $true # It has already exited.
    }
    $false
}

try {
    if (-not (Test-Path $StartBat)) { throw "Не знайдено START.bat: $StartBat" }
    if (-not (Test-Path (Join-Path $AppRoot 'node_modules'))) { throw 'Не знайдено node_modules. Спершу виконайте SETUP.bat.' }
    if (-not (Test-Path (Join-Path $AppRoot '.venv\Scripts\python.exe'))) { throw 'Не знайдено .venv\Scripts\python.exe. Спершу виконайте SETUP.bat.' }

    $OutputLogDirectory = "$LogPath.logs"
    New-Item -ItemType Directory -Path $OutputLogDirectory -Force | Out-Null
    $package = Get-Content (Join-Path $AppRoot 'package.json') -Raw | ConvertFrom-Json
    if ($package.version -ne '0.1.14') { throw "Source build version mismatch: expected 0.1.14, found $($package.version)." }
    $log = [ordered]@{
        outputLogDirectory = $OutputLogDirectory
        startedAtUtc = [DateTime]::UtcNow.ToString('o')
        appVersion = $package.version
        appRoot = $AppRoot
        windowsVersion = [Environment]::OSVersion.VersionString
        nodeVersion = (& node --version 2>&1 | Out-String).Trim()
        tests = $Results
        launches = @()
        safety = 'Only descendants of npm run dev roots created here are inspected. The script terminates exactly one revalidated app-owned Uvicorn PID to simulate a crash; it never targets unknown PIDs or legacy port 8765.'
    }

    $BackendLogPath = Join-Path $AppRoot '.local\backend-start.log'
    $BackendLogStartOffset = 0
    if (Test-Path -LiteralPath $BackendLogPath) {
        $BackendLogStartOffset = [long](Get-Item -LiteralPath $BackendLogPath).Length
    }

    $firstRoot = Start-DevApp 'first'
    $firstWindow = Wait-ForAppWindow -RootPid $firstRoot.Id -TimeoutSeconds $StartupTimeoutSeconds
    if (-not $firstWindow) {
        Add-Result 'Initial launch' 'FAIL' "No app window appeared within $StartupTimeoutSeconds seconds; no process was terminated."
        throw 'Початковий запуск не відкрив вікно.'
    }
    Add-Result 'Initial launch' 'PASS' ("Window PID {0}; title: {1}" -f $firstWindow.processId, $firstWindow.windowTitle)

    $firstBackend = @(Get-LoggedUvicornChildren -RootPid $firstRoot.Id -LogPath $BackendLogPath -LogOffset $BackendLogStartOffset)
    $RecordedBackends = @($firstBackend)
    if ($firstBackend.Count -eq 1) {
        Add-Result 'Owned backend count' 'PASS' ("One app-owned Uvicorn PID confirmed by its fresh startup log: {0}." -f $firstBackend[0].processId)
    } else {
        Add-Result 'Owned backend count' 'FAIL' ("Expected one live app-owned Uvicorn PID from the fresh startup log; observed {0} (PIDs: {1})." -f $firstBackend.Count, (($firstBackend | ForEach-Object processId) -join ', '))
    }

    if ($firstBackend.Count -eq 1) {
        $crashTarget = $firstBackend[0]
        $crashInjected = $false
        $targetProcess = $null
        try {
            $targetProcess = [System.Diagnostics.Process]::GetProcessById([int]$crashTarget.processId)
            # Open/cache this process handle before the final CIM identity check so PID reuse cannot redirect Kill().
            $targetStartTime = $targetProcess.StartTime.ToUniversalTime()
            $targetTable = Get-ProcessTable
            $targetDescendants = Get-DescendantIds -RootPid $firstRoot.Id -ProcessTable $targetTable
            $verifiedTarget = @($targetTable | Where-Object {
                ([int]$_.ProcessId -eq [int]$crashTarget.processId) -and
                ($_.CreationDate.ToString('o') -eq [string]$crashTarget.creationDate) -and
                ([Math]::Abs(($_.CreationDate.ToUniversalTime() - $targetStartTime).TotalSeconds) -lt 2) -and
                ([int]$_.ProcessId -in $targetDescendants) -and
                ($_.Name -match '^pythonw?\.exe$') -and
                ($_.CommandLine -match 'uvicorn\s+backend\.app\.main:app')
            })
            if ($verifiedTarget.Count -ne 1 -or $targetProcess.HasExited) {
                throw 'Refused crash injection: the recorded Uvicorn PID is no longer the verified live child of this test launch.'
            }
            Write-Host ("Controlled crash test: terminating only verified app-owned Uvicorn PID {0}." -f $crashTarget.processId)
            $targetProcess.Kill()
            if (-not $targetProcess.WaitForExit(10000)) {
                throw 'The test-owned Uvicorn child did not exit within 10 seconds after the controlled crash injection.'
            }
            $crashInjected = $true
        } catch {
            Add-Result 'Backend crash recovery' 'FAIL' $_.Exception.Message
        } finally {
            if ($targetProcess) { $targetProcess.Dispose() }
        }

        if ($crashInjected) {
            $recoveryDeadline = (Get-Date).AddSeconds(35)
            $recoveredBackend = @()
            $recoveryMarkerObserved = $false
            $recoveryMarker = 'Backend recovered and passed authenticated readiness.'
            do {
                $freshBackendLog = Get-FreshBackendLogText -LogPath $BackendLogPath -LogOffset $BackendLogStartOffset
                if ($freshBackendLog.Contains($recoveryMarker)) { $recoveryMarkerObserved = $true }
                $activeBackends = @(Get-LoggedUvicornChildren -RootPid $firstRoot.Id -LogPath $BackendLogPath -LogOffset $BackendLogStartOffset)
                $recoveredBackend = @($activeBackends | Where-Object { [int]$_.processId -ne [int]$crashTarget.processId })
                if ($recoveryMarkerObserved -and $activeBackends.Count -eq 1 -and $recoveredBackend.Count -eq 1) { break }
                Start-Sleep -Milliseconds 500
            } while ((Get-Date) -lt $recoveryDeadline)

            if ($recoveryMarkerObserved -and $activeBackends.Count -eq 1 -and $recoveredBackend.Count -eq 1) {
                $RecordedBackends += $recoveredBackend
                Add-Result 'Backend crash recovery' 'PASS' ("Main restarted its backend after the controlled child crash (old PID {0}, replacement PID {1}) and authenticated readiness passed." -f $crashTarget.processId, $recoveredBackend[0].processId)
            } else {
                $RecordedBackends += $activeBackends
                Add-Result 'Backend crash recovery' 'FAIL' ("No single authenticated replacement backend observed before timeout; recoveryMarker={0}; activePids={1}." -f $recoveryMarkerObserved, (($activeBackends | ForEach-Object processId) -join ', '))
            }
        }
    } else {
        Add-Result 'Backend crash recovery' 'FAIL' 'Skipped crash injection because exactly one app-owned Uvicorn PID was not verified; no process was terminated.'
    }

    $secondRoot = Start-DevApp 'second'
    $secondLockDeniedObserved = $false
    $secondLockMarker = 'Secondary Main process rejected by single-instance lock; exiting.'
    $observationDeadline = (Get-Date).AddSeconds(12)
    do {
        $freshBackendLog = Get-FreshBackendLogText -LogPath $BackendLogPath -LogOffset $BackendLogStartOffset
        if ($freshBackendLog.Contains($secondLockMarker)) { $secondLockDeniedObserved = $true }
        if (-not $secondLockDeniedObserved) { Start-Sleep -Milliseconds 250 }
    } while (-not $secondLockDeniedObserved -and (Get-Date) -lt $observationDeadline)
    $firstStillOpen = @(Get-AppWindows -RootPid $firstRoot.Id)
    $secondWindows = @(Get-AppWindows -RootPid $secondRoot.Id)
    $secondBackend = @(Get-UvicornChildren -RootPid $secondRoot.Id)
    if ($secondLockDeniedObserved -and $firstStillOpen.Count -gt 0 -and $secondWindows.Count -eq 0 -and $secondBackend.Count -eq 0) {
        Add-Result 'Second launch lock' 'PASS' 'Secondary Main logged lock denial; original app remains, with no second app window or backend child.'
    } else {
        Add-Result 'Second launch lock' 'FAIL' ("lockDenialMarker={0}; firstWindows={1}; secondWindows={2}; secondBackendProcesses={3}." -f $secondLockDeniedObserved, $firstStillOpen.Count, $secondWindows.Count, $secondBackend.Count)
    }

    # Gracefully close only visible app windows proven to be descendants of these test roots.
    # The sole intentional crash termination above targets a revalidated app-owned Uvicorn PID.
    foreach ($window in $secondWindows) { [void](Request-GracefulClose $window) }
    [void](Request-GracefulClose $firstWindow)
    Start-Sleep -Seconds $CloseTimeoutSeconds

    $remainingBackend = @(Test-RecordedProcessesGone -Recorded $RecordedBackends)
    if ($remainingBackend.Count -eq 0) {
        Add-Result 'Child process cleanup' 'PASS' 'Every recorded app-owned Uvicorn PID exited after graceful window close.'
    } else {
        Add-Result 'Child process cleanup' 'FAIL' ("App-owned Uvicorn PID(s) still present: {0}. They were left untouched." -f (($remainingBackend | ForEach-Object processId) -join ', '))
    }

    $firstRoot.Refresh()
    $secondRoot.Refresh()
    if ($firstRoot.HasExited -and $secondRoot.HasExited) {
        Add-Result 'Dev process cleanup' 'PASS' 'Both npm run dev launch roots exited gracefully.'
    } else {
        $aliveRoots = @($Launches | Where-Object { -not $_.process.HasExited } | ForEach-Object rootPid)
        Add-Result 'Dev process cleanup' 'FAIL' ("Tracked launch root(s) still running: {0}. No additional process termination was attempted." -f ($aliveRoots -join ', '))
    }

    if (($Results | Where-Object status -eq 'FAIL').Count -eq 0) { $Overall = 'PASS' }
} catch {
    $logError = $_.Exception.Message
    if ($Results.Count -eq 0 -or ($Results | Where-Object status -eq 'FAIL').Count -eq 0) {
        Add-Result 'Script execution' 'FAIL' $logError
    }
} finally {
    # Best-effort graceful cleanup is limited to visible windows descended from
    # roots created here. There is deliberately no force-stop fallback.
    try {
        foreach ($launch in $Launches) {
            foreach ($window in @(Get-AppWindows -RootPid $launch.rootPid)) {
                [void](Request-GracefulClose $window)
            }
        }
        if ($Launches.Count -gt 0) { Start-Sleep -Seconds 3 }
    } catch {
        Add-Result 'Graceful cleanup' 'WARN' ("Could not inspect/close one of this script's tracked app windows: {0}. No force termination attempted." -f $_.Exception.Message)
    }
    if (-not $log) {
        $log = [ordered]@{
            startedAtUtc = [DateTime]::UtcNow.ToString('o')
            appRoot = $AppRoot
            windowsVersion = [Environment]::OSVersion.VersionString
            tests = $Results
            launches = @()
            safety = 'No unknown process was inspected or terminated; any crash injection is limited to a revalidated app-owned Uvicorn child created by this harness.'
        }
    }
    $log.tests = @($Results)
    $backendLogPath = Join-Path $AppRoot '.local\backend-start.log'
    $log.backendStartupLog = if (Test-Path $backendLogPath) { $backendLogPath } else { $null }
    $log.launches = @($Launches | ForEach-Object {
        [pscustomobject]@{
            rootPid = $_.rootPid
            rootStillRunning = -not $_.process.HasExited
            stdoutLog = $_.stdoutPath
            stderrLog = $_.stderrPath
        }
    })
    $log.finishedAtUtc = [DateTime]::UtcNow.ToString('o')
    $log.overall = $Overall
    $log | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $LogPath -Encoding UTF8
    Write-Host "Acceptance log: $LogPath"
    Write-Host "Overall result: $Overall"
}

if ($Overall -ne 'PASS') { exit 1 }
exit 0
