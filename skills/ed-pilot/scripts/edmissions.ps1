<#
Accepted missions from the journal, and a run plan to finish them.
  edmissions.ps1              list the active missions: where each is handed in, cargo, donation, time left
  edmissions.ps1 -Here        only the ones due at the station the ship is docked at (edrun's turnin uses this)
  edmissions.ps1 -Json        the list as JSON
  edmissions.ps1 -Plan        write a plan for edrun.ps1 (plans\missions-<time>.json) and print it; runs nothing
Reads MissionAccepted, MissionRedirected, CargoDepot, MissionCompleted/Failed/Abandoned and the newest Missions
list (which missions the game still has open), plus Cargo.json for what is in the hold and FSDJump/Location
StarPos for distances. The plan visits the current system first, then the nearest known system each time;
systems never visited (no position) go last, by deadline. Cargo a mission still needs and the hold lacks
becomes a handover step before that stop, because where to buy it is the player's call.
Board offers (not yet accepted) are not in any file and are not read here (the player, 12-09).
#>
param([switch]$Here, [switch]$Json, [switch]$Plan, [int]$MaxFiles = 80)
. (Join-Path $PSScriptRoot 'edloglib.ps1')
$ed = Join-Path $env:USERPROFILE 'Saved Games\Frontier Developments\Elite Dangerous'
$files = @(Get-ChildItem (Join-Path $ed 'Journal.*.log') | Sort-Object LastWriteTime | Select-Object -Last $MaxFiles)
$ms = [ordered]@{}; $pos = @{}; $active = $null; $activeAt = ''
$sys = ''; $stn = ''; $docked = $false
# The game keeps the newest journal open for writing: read with sharing allowed.
function Read-Shared($path) {
  $fs = [System.IO.File]::Open($path, 'Open', 'Read', 'ReadWrite'); $sr = New-Object System.IO.StreamReader($fs)
  try { while ($null -ne ($ln = $sr.ReadLine())) { $ln } } finally { $sr.Dispose(); $fs.Dispose() }
}
foreach ($f in $files) {
  foreach ($l in (Read-Shared $f.FullName)) {
    if ($l -notmatch '"event":"(Mission\w*|Missions|CargoDepot|Docked|Undocked|Location|FSDJump|CarrierJump)"') { continue }
    $e = $l | ConvertFrom-Json
    switch ($e.event) {
      { $_ -in 'FSDJump', 'CarrierJump', 'Location' } { $sys = $e.StarSystem; if ($e.StarPos) { $pos[$sys] = $e.StarPos }; $docked = [bool]$e.Docked; if ($docked) { $stn = $e.StationName } else { $stn = '' } }
      'Docked'   { $sys = $e.StarSystem; $stn = $e.StationName; $docked = $true }
      'Undocked' { $docked = $false }
      'MissionAccepted' {
        $ms["$($e.MissionID)"] = [ordered]@{
          id = [int64]$e.MissionID; accepted = "$($e.timestamp)"; name = "$($e.LocalisedName)"; kind = ("$($e.Name)" -replace '^Mission_', '' -replace '_name$', '')
          faction = "$($e.Faction)"; from_system = $sys; from_station = $stn
          system = $(if ($e.DestinationSystem) { "$($e.DestinationSystem)" } else { $sys })
          station = $(if ($e.DestinationStation) { "$($e.DestinationStation)" } else { $stn })
          commodity = $(if ($e.Commodity_Localised) { "$($e.Commodity_Localised)" } else { '' })
          commodity_key = $(if ($e.Commodity) { ("$($e.Commodity)" -replace '^\$|_Name;$', '').ToLower() } else { '' })
          count = $(if ($e.Count) { [int]$e.Count } else { 0 }); delivered = 0
          donation = $(if ($e.Donation) { [int64]$e.Donation } else { 0 })
          expiry = "$($e.Expiry)"; reward = $(if ($e.Reward) { [int64]$e.Reward } else { 0 }); wing = [bool]$e.Wing
        }
      }
      'MissionRedirected' { $m = $ms["$($e.MissionID)"]; if ($m) { $m.system = "$($e.NewDestinationSystem)"; $m.station = "$($e.NewDestinationStation)"; $m.redirected = $true } }
      'CargoDepot' { $m = $ms["$($e.MissionID)"]; if ($m -and $null -ne $e.ItemsDelivered) { $m.delivered = [int]$e.ItemsDelivered } }
      { $_ -in 'MissionCompleted', 'MissionFailed', 'MissionAbandoned' } { $ms.Remove("$($e.MissionID)") }
      'Missions' { $active = @($e.Active | ForEach-Object { "$($_.MissionID)" }); $activeAt = "$($e.timestamp)" }
    }
  }
}
$now = [datetime]::UtcNow
# still open by the newest Missions list (written at login), or accepted after it
$list = @($ms.Values | Where-Object { $null -eq $active -or $active -contains "$($_.id)" -or $_.accepted -gt $activeAt })
$hold = @{}
try { foreach ($c in (Get-Content (Join-Path $ed 'Cargo.json') -Raw | ConvertFrom-Json).Inventory) { $hold[("$($c.Name)").ToLower()] = [int]$c.Count } } catch { }
foreach ($m in $list) {
  $left = if ($m.expiry) { ([datetime]::Parse($m.expiry).ToUniversalTime() - $now) } else { $null }
  $m.minutes_left = if ($left) { [int]$left.TotalMinutes } else { $null }
  $m.expired = $left -and $left.TotalSeconds -le 0
  $m.need = [math]::Max(0, $m.count - $m.delivered)
}
$list = @($list | Where-Object { -not $_.expired })
# One hold for all missions wanting the same commodity: give it to the soonest deadline first.
$spare = @{} + $hold
foreach ($m in ($list | Sort-Object { if ($null -ne $_.minutes_left) { $_.minutes_left } else { 99999 } })) {
  if (-not $m.commodity_key -or $m.kind -like 'Courier*') { $m.in_hold = 0; $m.short = 0; continue }
  $have = [int]$spare[$m.commodity_key]; $use = [math]::Min($have, $m.need)
  $m.in_hold = $use; $m.short = $m.need - $use; $spare[$m.commodity_key] = $have - $use
}
if ($Here) { $list = @($list | Where-Object { $docked -and $_.station -eq $stn -and $_.system -eq $sys }) }
if ($Json) { [ordered]@{ system = $sys; station = $(if ($docked) { $stn } else { '' }); missions = $list } | ConvertTo-Json -Depth 5; exit 0 }

function Fmt($m) {
  $what = if ($m.donation) { "donate $($m.donation) cr" } elseif ($m.commodity) { "$($m.need) of $($m.count) $($m.commodity)$(if ($m.short) { ", $($m.short) short in the hold" })" } else { $m.kind }
  $t = if ($null -ne $m.minutes_left) { "{0}h{1:00}m left" -f [math]::Floor($m.minutes_left / 60), ($m.minutes_left % 60) } else { 'no deadline' }
  "$($m.name): $what, hand in at $($m.station), $($m.system); $t$(if ($m.reward) { ", reward $($m.reward) cr" })"
}
if (-not $Plan) {
  if (-not $list) { "no active missions$(if ($Here) { " due at $stn" })"; exit 0 }
  "$($list.Count) active mission(s)$(if ($Here) { " due at $stn" }):"
  $list | Sort-Object { $_.minutes_left } | ForEach-Object { "  $(Fmt $_)" }
  exit 0
}

# ---- plan: stops (system, station) in visiting order
function Dist($a, $b) { if (-not $pos[$a] -or -not $pos[$b]) { return $null }; $p = $pos[$a]; $q = $pos[$b]; [math]::Sqrt(($p[0]-$q[0])*($p[0]-$q[0]) + ($p[1]-$q[1])*($p[1]-$q[1]) + ($p[2]-$q[2])*($p[2]-$q[2])) }
$stops = @($list | Group-Object { "$($_.system)|$($_.station)" } | ForEach-Object {
  [pscustomobject]@{ system = $_.Group[0].system; station = $_.Group[0].station; missions = @($_.Group); soonest = ($_.Group | ForEach-Object { if ($null -ne $_.minutes_left) { $_.minutes_left } else { 99999 } } | Measure-Object -Minimum).Minimum }
})
if (-not $stops) { 'no active missions: nothing to plan'; exit 0 }
$order = @(); $at = $sys; $left = [System.Collections.ArrayList]@($stops)
while ($left.Count) {
  $same = @($left | Where-Object { $_.system -eq $at } | Sort-Object soonest)
  if ($same) { $next = $same[0] }
  else {
    $known = @($left | Where-Object { $null -ne (Dist $at $_.system) } | Sort-Object { Dist $at $_.system })
    $next = if ($known) { $known[0] } else { @($left | Sort-Object soonest)[0] }
  }
  $order += $next; [void]$left.Remove($next); $at = $next.system
}
$steps = @(); $where = $sys; $isDocked = $docked; $dockedAt = $stn
foreach ($st in $order) {
  $short = @($st.missions | Where-Object { $_.short -gt 0 } | Group-Object { $_.commodity } | ForEach-Object { $n = 0; $_.Group | ForEach-Object { $n += $_.short }; "$n t $($_.Name)" })
  if ($short) { $steps += [ordered]@{ do = 'handover'; text = "Missions at $($st.station) still need $($short -join ', ') that the hold does not have. Buy what fits, then resume (a partial delivery counts)." } }
  if ($isDocked -and $where -eq $st.system -and $dockedAt -eq $st.station) { $steps += [ordered]@{ do = 'turnin' }; continue }
  if ($isDocked) { $steps += [ordered]@{ do = 'launch' }; $isDocked = $false }
  if ($where -ne $st.system) { $steps += [ordered]@{ do = 'plot'; system = $st.system }; $steps += [ordered]@{ do = 'jumps' }; $where = $st.system }
  $steps += [ordered]@{ do = 'goto'; station = $st.station; dock = $true }
  $steps += [ordered]@{ do = 'turnin' }
  $isDocked = $true; $dockedAt = $st.station
}
$name = "missions-$(Get-Date -f yyyyMMdd-HHmm).json"
$dir = Join-Path $script:EdDataDir 'plans'; if (-not (Test-Path $dir)) { New-Item -ItemType Directory $dir | Out-Null }
$planObj = [ordered]@{ name = "Hand in $($list.Count) mission(s) at $($order.Count) stop(s)"; notes = 'Made by edmissions.ps1 -Plan from the journal. Check it before running.'; steps = $steps }
$planObj | ConvertTo-Json -Depth 5 | Set-Content (Join-Path $dir $name) -Encoding utf8
"plan $name ($($steps.Count) steps, $($order.Count) stop(s)); run with: edrun.ps1 -Plan $name"
$k = 0
foreach ($st in $order) {
  $k++; $d = Dist $sys $st.system
  "stop ${k}: $($st.station), $($st.system)$(if ($st.system -eq $sys) { ' (this system)' } elseif ($null -ne $d) { " ($([math]::Round($d, 1)) ly from here)" } elseif ($st.system -ne $sys) { ' (never visited: distance unknown)' })"
  $st.missions | ForEach-Object { "    $(Fmt $_)" }
}
$i = 0; $steps | ForEach-Object { $i++; "  step ${i}: $($_.do) $($_.system)$($_.station)$(if ($_.dock) { ' (dock)' })$($_.text)" }
