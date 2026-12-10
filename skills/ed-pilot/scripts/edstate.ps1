<#
Read where the ship is and what it is doing, from Status.json, the newest journal and NavRoute.json.
  edstate.ps1                          summary: status flags, fuel, target, flight assists fitted, last journal events, route left
  edstate.ps1 -Events 20               show more journal events
  edstate.ps1 -WaitFor FSDJump -TimeoutSec 90
                                       wait until that journal event appears after now, then print the summary
                                       (several: -WaitFor FSDJump,Docked). Exit code 2 on timeout.
#>
param([int]$Events = 8, [string[]]$WaitFor, [int]$TimeoutSec = 90)

$dir = Join-Path $env:USERPROFILE 'Saved Games\Frontier Developments\Elite Dangerous'
function Get-Journal { Get-ChildItem $dir -Filter 'Journal.*.log' | Sort-Object LastWriteTime -Descending | Select-Object -First 1 }
function Read-Json($path) { try { Get-Content $path -Raw -ErrorAction Stop | ConvertFrom-Json } catch { $null } }

$waitResult = $null
if ($WaitFor) {
  $start = (Get-Date).ToUniversalTime()
  $deadline = (Get-Date).AddSeconds($TimeoutSec)
  while ((Get-Date) -lt $deadline -and -not $waitResult) {
    $j = Get-Journal
    if ($j) {
      foreach ($line in (Get-Content $j.FullName -Tail 60)) {
        try { $o = $line | ConvertFrom-Json } catch { continue }
        if ($WaitFor -contains $o.event -and ([datetime]$o.timestamp).ToUniversalTime() -ge $start.AddSeconds(-2)) { $waitResult = $o }
      }
    }
    if (-not $waitResult) { Start-Sleep -Milliseconds 1500 }
  }
}

$flagNames = [ordered]@{
  0='Docked';1='Landed';2='GearDown';3='ShieldsUp';4='Supercruise';5='FlightAssistOff';6='HardpointsOut';7='InWing'
  8='LightsOn';9='CargoScoopOut';10='SilentRunning';11='ScoopingFuel';12='SrvHandbrake';13='SrvTurret';14='SrvUnderShip';15='SrvDriveAssist'
  16='MassLocked';17='FsdCharging';18='FsdCooldown';19='LowFuel';20='Overheating';21='HasLatLong';22='InDanger';23='Interdicted'
  24='InMainShip';25='InFighter';26='InSrv';27='HudAnalysisMode';28='NightVision';29='AltitudeFromAvgRadius';30='FsdJump';31='SrvHighBeam'
}
$flag2Names = @{ 0='OnFoot';1='InTaxi';2='InMulticrew';3='OnFootInStation';4='OnFootOnPlanet';5='AimDownSight';6='LowOxygen';7='LowHealth'
  8='Cold';9='Hot';10='VeryCold';11='VeryHot';12='GlideMode';13='OnFootInHangar';14='OnFootSocialSpace';15='OnFootExterior';16='BreathableAtmosphere'
  17='TelepresenceMulticrew';18='PhysicalMulticrew';19='FsdHyperdriveCharging' }
$gui = @{ 0='cockpit';1='internal panel';2='external panel';3='comms panel';4='role panel';5='station services';6='galaxy map';7='system map';8='orrery';9='FSS';10='SAA';11='codex' }

$s = Read-Json (Join-Path $dir 'Status.json')
$out = [ordered]@{}
if ($s) {
  $f = [int64]$s.Flags
  $out.status_time = $s.timestamp
  $out.flags = @($flagNames.Keys | Where-Object { $f -band ([int64]1 -shl $_) } | ForEach-Object { $flagNames[$_] }) -join ', '
  if ($s.Flags2) { $f2 = [int64]$s.Flags2; $out.flags2 = @($flag2Names.Keys | Where-Object { $f2 -band ([int64]1 -shl $_) } | ForEach-Object { $flag2Names[$_] }) -join ', ' }
  $out.gui = $gui[[int]$s.GuiFocus]
  if ($s.Fuel) { $out.fuel = "{0:N1} t main, {1:N2} t reservoir" -f $s.Fuel.FuelMain, $s.Fuel.FuelReservoir }
  $out.target = $s.Destination.Name
  $out.legal = $s.LegalState
} else { $out.status = 'Status.json missing or unreadable (game not running?)' }

$proc = Get-Process EliteDangerous64 -ErrorAction SilentlyContinue
$out.game_running = [bool]$proc

$j = Get-Journal
$loc = $null
if ($j) {
  $lines = Get-Content $j.FullName
  $parsed = foreach ($line in $lines) { try { $line | ConvertFrom-Json } catch { } }
  $loc = $parsed | Where-Object { $_.event -in 'Location', 'FSDJump', 'CarrierJump' } | Select-Object -Last 1
  $dock = $parsed | Where-Object { $_.event -in 'Docked', 'Undocked' } | Select-Object -Last 1
  $load = $parsed | Where-Object { $_.event -eq 'Loadout' } | Select-Object -Last 1
  if ($loc) { $out.system = $loc.StarSystem; if ($loc.StationName) { $out.station = $loc.StationName } }
  if ($dock) { $out.last_dock_event = "$($dock.event) $($dock.StationName) at $($dock.timestamp)" }
  if ($load) {
    $out.ship = "$($load.Ship) tank $($load.FuelCapacity.Main) t, max jump $([math]::Round($load.MaxJumpRange,1)) ly"
  }
  $skip = 'Music', 'ReceiveText', 'Friends', 'FSSSignalDiscovered', 'NavBeaconScan', 'Scan', 'ShipLocker', 'Backpack', 'Cargo', 'Materials', 'Missions', 'SuitLoadout', 'Loadout', 'Statistics', 'Reputation', 'EngineerProgress', 'Progress', 'Rank', 'Fileheader', 'Commander', 'Powerplay', 'Squadron', 'SquadronStartup', 'LoadGame'
  $out.recent_events = @($parsed | Where-Object { $skip -notcontains $_.event } | Select-Object -Last $Events | ForEach-Object {
      $bits = foreach ($k in 'StarSystem', 'StationName', 'Body', 'Name', 'StarClass', 'JumpDist', 'FuelUsed', 'FuelLevel', 'Scooped', 'Total', 'Reason', 'Message_Localised') {
        if ($null -ne $_.$k -and "$($_.$k)" -ne '') { "$k=$($_.$k)" } }
      "$($_.timestamp) $($_.event) $($bits -join ' ')" })
}

. (Join-Path $PSScriptRoot 'edloglib.ps1')
$as = Get-EdAssists
if ($as) {
  $sc = if ($as.supercruise_assist) { 'YES' } else { 'NO (press J at DISENGAGE yourself)' }
  $out.assists = "supercruise assist $sc; docking computer $($as.docking_computer); AFMU $(if ($as.afmu) { 'yes' } else { 'no' }); fuel scoop $(if ($as.fuel_scoop) { 'yes' } else { 'no' }) (Loadout $($as.loadout_time), $($as.ship))"
} else { $out.assists = 'unknown: no Loadout in the recent journals' }

$nr = Read-Json (Join-Path $dir 'NavRoute.json')
if ($nr -and $nr.Route) {
  $route = @($nr.Route)
  $here = if ($loc) { [array]::FindIndex([object[]]$route, [Predicate[object]] { param($r) $r.StarSystem -eq $loc.StarSystem }) } else { -1 }
  $left = if ($here -ge 0) { $route[($here + 1)..($route.Count - 1)] } else { $route }
  if ($here -ge $route.Count - 1) { $left = @() }
  $out.route_destination = $route[-1].StarSystem
  $out.route_jumps_left = $left.Count
  $out.route_next = @($left | Select-Object -First 6 | ForEach-Object {
      $scoop = if ($_.StarClass -match '^[KGBFOAM]$') { 'scoopable' } else { 'NOT scoopable' }
      "$($_.StarSystem) ($($_.StarClass), $scoop)" })
  $noScoop = @($left | Where-Object { $_.StarClass -notmatch '^[KGBFOAM]$' } | ForEach-Object { "$($_.StarSystem) ($($_.StarClass))" })
  if ($noScoop) { $out.route_unscoopable = $noScoop }
}

if ($WaitFor) {
  if ($waitResult) { $out.waited_for = "$($waitResult.event) at $($waitResult.timestamp)" }
  else { $out.waited_for = "timed out after $TimeoutSec s waiting for $($WaitFor -join '/')" }
}

$logText = if ($WaitFor) { "wait $($WaitFor -join '/') -> $($out.waited_for)" } else { 'read' }
if ($out.target) { $logText += " target=$($out.target)" }
if ($out.recent_events) { $logText += ' | last: ' + (($out.recent_events | Select-Object -Last 3) -join ' ; ') }
Write-EdLog 'state' $logText

$out.GetEnumerator() | ForEach-Object {
  if ($_.Value -is [array]) { "$($_.Key):"; $_.Value | ForEach-Object { "  $_" } } else { "$($_.Key): $($_.Value)" }
}
if ($WaitFor -and -not $waitResult) { exit 2 }
