<#
EXPERIMENTAL (12-10, not flown yet). Fly a tour of several bodies in this system with supercruise assist.
For one destination use edgoto.ps1; this chains legs. The territory skill plans the order from each body's
orbit (ed_territory.py tour); each leg is flown like edgoto: lock by BodyID, supercruise, blue-zone
throttle, the assist steers. No pitch, yaw or roll is sent.

  edtour.ps1 -Plan                               plan a tour of the landable bodies here (prints it, flies nothing)
  edtour.ps1 -Plan -Targets "A 4 b,A 4 e"        plan named bodies (or planets, stars, all)
  edtour.ps1                                     fly the NEXT leg of the saved tour, then stop
  edtour.ps1 -All -DwellSec 60                   fly every leg left, pausing DwellSec at each stop
  edtour.ps1 -DryRun                             show the legs it would fly, send no keys
Arrival counts on SupercruiseExit, ApproachBody or Touchdown at the leg's BodyID.
#>
param([switch]$Plan, [string]$Targets = 'landable', [switch]$All, [int]$DwellSec = 30, [switch]$DryRun,
      [string]$Throttle = 'SetSpeed75', [int]$MaxLegMinutes = 0)
$ErrorActionPreference = 'Continue'
$script:FlyTag = 'tour'
. (Join-Path $PSScriptRoot 'edflylib.ps1')

if ($Plan) { Invoke-Territory tour --targets $Targets; exit 0 }

$flying = $false
$leg = $null
try {
  $tour = (Invoke-Territory tour --next --json) -join "`n" | ConvertFrom-Json
  if (-not $tour.ok) { Stop-Fly "no tour: $($tour.error) Plan one with -Plan." }
  $legs = @($tour.legs | Where-Object { -not $_.done })
  if (-not $legs) { Say "tour of $($tour.system) finished"; exit 0 }
  if (-not $All) { $legs = @($legs[0]) }
  if (-not $DryRun) { $a = Assert-SupercruiseAssist; Say "supercruise assist fitted on $($a.ship)" }
  foreach ($leg in $legs) {
    $limit = if ($MaxLegMinutes -gt 0) { $MaxLegMinutes } else { [math]::Max(10, [math]::Ceiling(3 * $leg.minutes + 5)) }
    Say "leg $($leg.n): $($leg.from) to $($leg.to), $($leg.ls) ls, about $($leg.minutes) min (BodyID $($leg.body_id), limit $limit min)"
    if ($DryRun) { continue }
    $flying = $true
    $c0 = Get-Date
    $kind = if ($leg.kind -eq 'star') { 'star' } else { 'planet' }
    $arr = Invoke-EdGoto ([pscustomobject]@{ lock_name = $leg.lock_name; body_id = $leg.body_id; kind = $kind }) -LimitMin $limit
    $sec = [math]::Round(((Get-Date) - $c0).TotalSeconds)
    Say "$arr after $sec s (planned $([math]::Round($leg.minutes * 60)) s)"
    Write-EdOutcome 'tour-leg' 'edtour supercruise assist' 'ok' "$arr, $($leg.ls) ls in $sec s" @{ body = $leg.body_id; ls = $leg.ls; planned_s = [math]::Round($leg.minutes * 60); real_s = $sec }
    if ($All -and $leg -ne $legs[-1]) { Say "dwell $DwellSec s"; Start-Sleep -Seconds $DwellSec }
  }
  Invoke-Territory tour --next | Select-Object -Last 1
  exit 0
} catch {
  $why = "$($_.Exception.Message)"
  Say $why
  Write-EdOutcome 'tour-leg' 'edtour supercruise assist' 'fail' $why @{ body = $(if ($leg) { $leg.body_id }); to = $(if ($leg) { $leg.to }) }
  if ($flying -and $why -notmatch 'driving|not the cockpit') { Key action:SetSpeedZero }
  exit 1
}
