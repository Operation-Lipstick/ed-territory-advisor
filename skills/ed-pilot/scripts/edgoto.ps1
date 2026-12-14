<#
EXPERIMENTAL (12-10). Autopilot to one place inside this system, like the docking computer
but for the trip: a station, outpost, surface port, settlement, planet, moon or star.

  edgoto.ps1 "Hashimoto Reach"                 launch if docked, lock it, supercruise assist flies there
  edgoto.ps1 "Hashimoto Reach" -Dock           and ask for docking; the advanced docking computer lands
  edgoto.ps1 "A 4 b"                           a scanned planet or moon (short or full name)
  edgoto.ps1 "Laconia Reclamation" -DryRun     say what it would do, send no keys
  edgoto.ps1 "A 4 b" -GridSec 60               check the assist on the system grid every 60 s (default 45)
  edgoto.ps1 "A 4 b" -NoGrid                   no grid checks (no Navigation panel reading in supercruise)
  edgoto.ps1 -LaunchOnly                       health check, then leave the station or port and stop clear of it

How: the territory skill (ed_territory.py goto) resolves the name: a scanned body gets its BodyID from the
journal's Scan events, a station or settlement its type, and both a distance and a rough time worked out
from the bodies' orbits. Then one loop (Invoke-EdGoto in edflylib.ps1) flies the whole trip. Every pass it
reads the state (Status.json flags, the journal, the screen) and does the one step that state calls for:
launch, lock, supercruise, point the ship by the system grid (its heading from how its x, y, z changes
against the moving bodies; no compass), turn the assist on, wait for the drop, then for -Dock read the
station's distance from the Navigation panel, go slow under 12 km, ask for docking inside 7.5 km, and on the
grant zero the throttle so the docking computer lands. Never full speed near a station.
It stops the moment another screen opens or the destination changes (the player driving), or time runs out.
#>
param([Parameter(Position = 0)][string]$Name, [switch]$Dock, [switch]$DryRun, [switch]$LaunchOnly,
      [string]$Throttle = 'SetSpeed75', [int]$LimitMin = 0, [int]$GridSec = 45, [switch]$NoGrid)
$ErrorActionPreference = 'Continue'
$script:FlyTag = 'goto'
. (Join-Path $PSScriptRoot 'edflylib.ps1')

$t0 = Get-Date
if ($LaunchOnly) {
  try {
    if (-not (Flag 0) -and -not (Flag 1)) { Say 'not docked: nothing to launch from'; exit 0 }
    $script:IntMark = Mark; $script:Interdicted = @()
    if ($DryRun) { Say "would: health check ($(@(& (Join-Path $PSScriptRoot 'edhealth.ps1'))[-1])), Auto Launch (row checked on screen), wait for the hand-over, half speed clear of the station or straight up off a surface pad"; exit 0 }
    Test-EdShipHealth
    Invoke-EdLaunch
    Say "launched, clear of the station in $([math]::Round(((Get-Date) - $t0).TotalSeconds)) s"
    Write-EdOutcome 'launch' 'edgoto -LaunchOnly' 'ok' ''
    exit 0
  } catch { Say "$($_.Exception.Message)"; Write-EdOutcome 'launch' 'edgoto -LaunchOnly' 'fail' "$($_.Exception.Message)"; exit 1 }
}
if (-not $Name) { Say 'STOPPED: give a place to go, or -LaunchOnly'; exit 1 }
$g = $null
$flying = $false
try {
  $g = (Invoke-Territory goto $Name --json) -join "`n" | ConvertFrom-Json
  if (-not $g.ok) { Stop-Fly $g.error }
  if ($g.here) { Say "already docked at $($g.lock_name)"; exit 0 }
  $dist = if ($null -ne $g.ls) { "$($g.ls) ls, about $($g.minutes) min" } else { 'distance not known' }
  Say "go to $($g.lock_name) ($($g.kind)$(if ($g.near_body) { ", by $($g.near_body)" })) from $($g.from): $dist"
  $limit = if ($LimitMin -gt 0) { $LimitMin } elseif ($g.minutes) { [math]::Max(10, [math]::Ceiling(3 * $g.minutes + 5)) } else { 30 }
  if ($Dock -and $g.kind -in 'planet', 'star') { Say 'no docking at a planet or star: -Dock ignored'; $Dock = $false }
  if ($DryRun) {
    $plan = @()
    if ($g.docked) { $plan += 'Auto Launch (row checked on screen), wait for the hand-over, half speed clear of the station or straight up off a surface pad' }
    $plan += "lock $($g.lock_name)" + $(if ($null -ne $g.body_id) { " by BodyID $($g.body_id)" } else { ' by name' })
    $plan += 'in supercruise at half throttle: read the Navigation panel while flying straight, heading from the change in the ship''s x, y, z; first time hold pitch up and yaw right to learn the ship''s axes and turn rates; turn to the destination''s coordinates on arrival until within 3 degrees'
    $plan += 'press SUPERCRUISE ASSIST AND ORBIT; if it still asks to align, point again within 2 then 1 degree'
    $plan += "the assist flies (limit $limit min); arrival: $($g.arrive)"
    if (-not $NoGrid) { $plan += "every $GridSec s in supercruise: read the Navigation panel, check the assist is on the line to the destination and closing (stop after 3 bad checks)" }
    if ($Dock -and $g.kind -eq 'station') { $plan += 'after the drop: station distance from the Navigation panel; half speed over 12 km, 25% under, ask for docking inside 7.5 km, throttle zero on the grant, docking computer lands' }
    elseif ($Dock) { $plan += 'surface port: from the orbit the assist leaves, point at the port by latitude and longitude (Status.json against ApproachSettlement or Spansh), glide, then half speed, ask for docking inside 7.5 km, throttle zero on the grant' }
    $plan | ForEach-Object { Say "would: $_" }
    exit 0
  }
  $a = Assert-SupercruiseAssist
  Say "supercruise assist fitted on $($a.ship)"
  if ($Dock -and $a.docking_computer -eq 'none') { Say 'no docking computer: the request goes out, you land it' }
  $flying = $true
  $cruiseStart = Get-Date
  $arr = Invoke-EdGoto $g -Dock:$Dock -LimitMin ($limit + $(if ($Dock) { 15 } else { 0 })) -GridSec $GridSec -NoGrid:$NoGrid
  $sec = [math]::Round(((Get-Date) - $cruiseStart).TotalSeconds)
  Say "$arr after $sec s$(if ($g.minutes) { " (planned supercruise $([math]::Round($g.minutes * 60)) s)" })"
  Write-EdOutcome 'goto' 'edgoto supercruise assist' 'ok' "$($g.kind) $($g.lock_name): $arr after $sec s" @{ kind = $g.kind; ls = $g.ls; planned_s = $(if ($g.minutes) { [math]::Round($g.minutes * 60) } else { $null }); real_s = $sec; dock = [bool]$Dock }
  Say "done in $([math]::Round(((Get-Date) - $t0).TotalSeconds)) s"
  exit 0
} catch {
  $why = "$($_.Exception.Message)"
  Say $why
  Write-EdOutcome 'goto' 'edgoto supercruise assist' 'fail' $why @{ kind = $(if ($g) { $g.kind }); to = $Name }
  # Throttle to zero only if we were flying and nobody else has the controls.
  if ($flying -and $why -notmatch 'driving|not the cockpit') { Key action:SetSpeedZero }
  exit 1
}
