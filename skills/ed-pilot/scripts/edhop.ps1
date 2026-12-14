<#
One route hop in supercruise, right after arriving at a star: scoop to full (scoopable stars only),
pull away, align on the route target with edtrack.ps1, jump with HyperSuperCombination, wait for FSDJump.
  edhop.ps1                 one hop
  edhop.ps1 -NoScoop        skip scooping
Prints one line: OK <system> <class> fuel, or STOP <reason>. Every step is logged as 'hop', and the scoop, jump and
arrival results go into the outcome memory (edlearn.ps1).
Safety built in (lessons 12-05/12-06): hardpoints retracted before the charge, throttle cut the moment the jump
starts so the ship arrives slow, and an arrival drop next to the star is recorded and reported.
Checks the target is the next system in NavRoute.json (TargetNextRouteSystem if not). A charge that does not start
within 3 s or drops before the jump means the target is obscured: it turns 90 degrees, flies 30 s at 75% and
tries again, 3 tries, and gets back into supercruise first if the blocked J dropped it to normal space.
Scoops to the tank size from the journal Loadout (none without a fuel scoop), pulls out at the first HeatWarning,
nudges back in if scooping stops (twice), and jumps only with fuel for every jump up to the next scoopable star on
the route (fuel per jump fitted from this ship's own jumps, plus 15%).
An interdiction is fought, then fled if lost (edinterdict.ps1); the hop then stops with "STOP interdicted: <result>".
Stops (does not jump) on overheating that will not clear, no target, or too little fuel.
#>
param([switch]$NoScoop, [switch]$NoJump, [switch]$FromNormal, [double]$MinFuelToJump = 0)

$d = $PSScriptRoot
. (Join-Path $d 'edloglib.ps1')
$ed = Join-Path $env:USERPROFILE 'Saved Games\Frontier Developments\Elite Dangerous'
$statusFile = Join-Path $ed 'Status.json'
# retry: a read while the game rewrites the file gives no flags (12-07: read as "left supercruise" mid-scoop)
function Get-Status { for ($i = 0; $i -lt 5; $i++) { try { $o = Get-Content $statusFile -Raw | ConvertFrom-Json; if ($o -and $o.Flags) { return $o } } catch { }; Start-Sleep -Milliseconds 150 }; $null }
function Has($s, $bit) { [bool]([int64]$s.Flags -band ([int64]1 -shl $bit)) }
function Key { $k = @($args | ForEach-Object { $_ }); & (Join-Path $d 'edkey.ps1') -GapMs 40 @k | Out-Null }
function Journal { Get-Content (Get-ChildItem (Join-Path $ed 'Journal.*.log') | Sort-Object LastWriteTime | Select-Object -Last 1).FullName }
function Stop-Hop($why) { Write-EdLog 'hop' "STOP $why"; "STOP $why"; exit 2 }

$last = Journal | Where-Object { $_ -match '"event":"(FSDJump|Location)"' } | Select-Object -Last 1 | ConvertFrom-Json
$star = Journal | Where-Object { $_ -match '"event":"Scan"' -and $_ -match '"DistanceFromArrivalLS":0\.0' } | Select-Object -Last 1 | ConvertFrom-Json
$cls = if ($star -and $star.StarSystem -eq $last.StarSystem) { $star.StarType } else { '?' }
# 12-07: no Scan of the arrival star (VV-I b11-0) gave '?', no scoop, then a stop on low fuel. Fall back to the route's class.
if ($cls -eq '?') {
  try { $nr = (Get-Content (Join-Path $ed 'NavRoute.json') -Raw | ConvertFrom-Json).Route | Where-Object { $_.StarSystem -eq $last.StarSystem } | Select-Object -First 1; if ($nr.StarClass) { $cls = $nr.StarClass } } catch { }
}
$scoopable = $cls -match '^(O|B|A|F|G|K|M)'
# Interdiction (the player, 12-11): fight the pull, flee if lost (edinterdict.ps1), then stop this hop with the
# result; edrun starts the hop again after an escape or a flight.
$script:hopMark = @(Journal).Count
function Test-HopInterdiction {
  $tail = @(Journal | Select-Object -Skip $script:hopMark)
  $new = $tail | Where-Object { $_ -match '"event":"Interdicted"' }
  $st = Get-Status
  if ((Has $st 23) -or $new) {
    $r = "$(@(& (Join-Path $d 'edinterdict.ps1'))[-1])"
    Stop-Hop "interdicted: $r"
  }
  # attacked in normal space (an arrival drop next to the star, or right after a launch): flee, fight back only if that fails
  if (-not (Has $st 4) -and -not (Has $st 0) -and ($tail | Where-Object { $_ -match '"event":"UnderAttack"' -and $_ -match '"Target":"You"' })) {
    $r = "$(@(& (Join-Path $d 'edcombat.ps1'))[-1])"
    Stop-Hop "attacked: $r"
  }
}
Write-EdLog 'hop' "start in $($last.StarSystem) class=$cls scoopable=$scoopable"

$s = Get-Status
Test-HopInterdiction
# ship health before the jump (edhealth.ps1: hull under 60% or power plant at 0% stop it; a needed module at 0%
# gets Reboot/Repair in normal space first)
$hh = "$(@(& (Join-Path $d 'edhealth.ps1') -Fix)[-1])"
if ($hh -like 'STOP*' -or $hh -like 'REBOOT*') { Stop-Hop "health: $hh" }
if ($hh -like 'WARN*') { Write-EdLog 'hop' "health: $hh" }
if (-not (Has $s 4) -and -not $FromNormal) { Stop-Hop 'not in supercruise (after a launch use -FromNormal)' }
if ($FromNormal) { $NoScoop = $true }

# ---------------------------------------------------------------- the ship and its fuel, from the journals
# Tank, reserve, fuel scoop and jump range from the newest Loadout; fuel per jump fitted from this ship's own
# FSDJumps (fuel = c * distance^p: on the Anaconda 12 ly took 2.6 t and 23 ly 17.7 t, so not per light year).
$jfiles = Get-ChildItem (Join-Path $ed 'Journal.*.log') | Sort-Object LastWriteTime | Select-Object -Last 40
$ship = $null; $legs = @()
foreach ($f in $jfiles) {
  foreach ($l in (Select-String -Path $f.FullName -Pattern '"event":"(Loadout|FSDJump)"').Line) {
    $e = $l | ConvertFrom-Json
    if ($e.event -eq 'Loadout') {
      if (-not $ship -or $ship.id -ne $e.ShipID) { $legs = @() }
      $ship = @{ id = $e.ShipID; tank = [double]$e.FuelCapacity.Main; range = [double]$e.MaxJumpRange
                 scoop = [bool](@($e.Modules | Where-Object { "$($_.Item)" -like 'int_fuelscoop*' }).Count) }
    } elseif ($e.JumpDist -gt 3 -and $e.FuelUsed -gt 0) { $legs += , @([double]$e.JumpDist, [double]$e.FuelUsed) }
  }
}
if (-not $ship) { $ship = @{ tank = 64.0; range = 30.0; scoop = $true }; Write-EdLog 'hop' 'no Loadout in the journals: assuming a 64 t tank with a scoop' }
$full = $ship.tank - 0.5
$fc = $null
if ($legs.Count -ge 5) {
  $n = $legs.Count; $sx = 0; $sy = 0; $sxx = 0; $sxy = 0
  foreach ($g in $legs) { $x = [math]::Log($g[0]); $y = [math]::Log($g[1]); $sx += $x; $sy += $y; $sxx += $x * $x; $sxy += $x * $y }
  $den = $n * $sxx - $sx * $sx
  if ([math]::Abs($den) -gt 1e-9) { $pw = ($n * $sxy - $sx * $sy) / $den; $fc = @{ p = $pw; c = [math]::Exp(($sy - $pw * $sx) / $n) } }
  # The ship's mass changes (cargo, fuel), so the fit can run low for today's jumps (12-11: 21.6 ly took
  # 14.3 t, the fit said 12.0). Scale it to cover the worst of the last 15 jumps, then add 10%.
  if ($fc) {
    $worst = 1.0
    foreach ($g in @($legs | Select-Object -Last 15)) { $worst = [math]::Max($worst, $g[1] / ($fc.c * [math]::Pow($g[0], $fc.p))) }
    $fc.m = 1.10 * $worst
  }
}
# Fuel for one jump, with that margin; no fit yet: 0.8 t per ly (the worst seen on the Anaconda was 0.79).
function Get-JumpFuel([double]$ly) { if ($fc) { $fc.m * $fc.c * [math]::Pow($ly, $fc.p) } else { 0.8 * $ly } }
Write-EdLog 'hop' ("ship tank=$($ship.tank) t scoop=$($ship.scoop) fuel fit=" + $(if ($fc) { "$([math]::Round($fc.c, 4)) x ly^$([math]::Round($fc.p, 2)) x $([math]::Round($fc.m, 2)) from $($legs.Count) jumps" } else { 'none (0.8 t/ly)' }))

# Fuel needed to reach the next scoopable star on the route: every jump up to and including the one into it.
# No route: $null (the caller falls back to a floor).
function Get-FuelPlan {
  try { $rt = @((Get-Content (Join-Path $ed 'NavRoute.json') -Raw | ConvertFrom-Json).Route) } catch { return $null }
  $ix = [array]::IndexOf(@($rt | ForEach-Object { [int64]$_.SystemAddress }), [int64]$last.SystemAddress)
  if ($ix -lt 0 -or $ix + 1 -ge $rt.Count) { return $null }
  $need = 0.0; $hops = 0; $dry = @()
  for ($k = $ix + 1; $k -lt $rt.Count; $k++) {
    $a = $rt[$k - 1].StarPos; $b = $rt[$k].StarPos
    $ly = [math]::Sqrt([math]::Pow($b[0] - $a[0], 2) + [math]::Pow($b[1] - $a[1], 2) + [math]::Pow($b[2] - $a[2], 2))
    $need += Get-JumpFuel $ly; $hops++
    if ("$($rt[$k].StarClass)" -match '^(O|B|A|F|G|K|M)') { break }
    $dry += $rt[$k].StarSystem
  }
  @{ need = [math]::Round($need, 1); hops = $hops; dry = $dry }
}

# ---------------------------------------------------------------- scoop
# Pull out at the first HeatWarning in the journal: it came 5 to 10 s before any HeatDamage in 101 heat
# episodes (12-10 to 12-11), and most scoops that warned took no damage. The Overheating flag also counts.
# If ScoopingFuel goes off before the tank is full, the ship drifted out of the scoop zone: nudge back in
# by turning the nose 0.6 s down toward the star and staying at zero throttle (at arrival distance any throttle
# pulls the ship into the star's drop zone; zero still moves at supercruise's minimum speed), at most twice.
if (-not $ship.scoop -and $scoopable -and -not $NoScoop) { Write-EdLog 'hop' 'no fuel scoop fitted: not scooping'; $NoScoop = $true }
if ($scoopable -and -not $NoScoop -and $s.Fuel.FuelMain -lt $full) {
  $jm = @(Journal).Count
  Key action:PitchUpButton@1200 action:SetSpeed50
  $t0 = Get-Date; $zeroed = $false; $lastScoop = $null; $restarts = 0; $why = 'time limit'
  while (((Get-Date) - $t0).TotalSeconds -lt 180) {
    Test-HopInterdiction
    $s = Get-Status
    $sc = Has $s 11
    if ($sc) { $lastScoop = Get-Date; if (-not $zeroed) { Key action:SetSpeedZero; $zeroed = $true } }
    $heat = @(Journal | Select-Object -Skip $jm | Where-Object { $_ -match '"event":"Heat(Warning|Damage)"' }).Count
    if ($heat -or (Has $s 20)) { Key action:PitchUpButton@2000 action:SetSpeed75; $why = 'heat warning: pulled out'; Write-EdLog 'hop' $why; break }
    if ($s.Fuel.FuelMain -ge $full) { $why = 'full'; break }
    if (-not $zeroed -and ((Get-Date) - $t0).TotalSeconds -gt 25) { $why = 'no scooping after 25 s'; Write-EdLog 'hop' $why; break }
    if ($zeroed -and -not $sc -and ((Get-Date) - $lastScoop).TotalSeconds -gt 4) {
      if ($restarts -ge 2) { $why = 'drifted out of the scoop zone 3 times'; Write-EdLog 'hop' $why; break }
      $restarts++
      Write-EdLog 'hop' "scooping stopped at $([math]::Round($s.Fuel.FuelMain, 1)) t: nudging back in ($restarts of 2)"
      Key action:SetSpeedZero action:PitchDownButton@600; Start-Sleep 3
      $lastScoop = Get-Date
    }
    Start-Sleep -Milliseconds 1000
  }
  $s = Get-Status
  Write-EdLog 'hop' "scoop done fuel=$([math]::Round($s.Fuel.FuelMain,1)) ($why)"
  Write-EdOutcome 'scoop' 'edhop pitch up 1.2 s, 50% then zero on ScoopingFuel, out at HeatWarning' $(if ($s.Fuel.FuelMain -ge $full) { 'ok' } elseif ($zeroed) { 'partial' } else { 'fail' }) "fuel $([math]::Round($s.Fuel.FuelMain,1)) of $($ship.tank) t ($why)" @{ restarts = $restarts }
}

# Enough fuel to reach the next scoopable star (with margin), else no jump. No route: the -MinFuelToJump floor,
# 30 t when not given.
$s = Get-Status
$plan = Get-FuelPlan
$fuelNow = [double]$s.Fuel.FuelMain
if ($plan) {
  $needT = [math]::Max($plan.need, $MinFuelToJump)
  Write-EdLog 'hop' "fuel plan: $($plan.need) t for $($plan.hops) jump(s) to the next scoopable star$(if ($plan.dry) { ' (unscoopable: ' + ($plan.dry -join ', ') + ')' }); have $([math]::Round($fuelNow,1)) t"
  if ($fuelNow -lt $needT) { Stop-Hop "fuel $([math]::Round($fuelNow,1)) t, need $needT t to reach the next scoopable star ($($plan.hops) jump(s)$(if ($plan.dry) { ' through ' + ($plan.dry -join ', ') }))" }
} else {
  $floor = if ($MinFuelToJump -gt 0) { $MinFuelToJump } else { 30 }
  if ($fuelNow -lt $floor) { Stop-Hop "fuel $([math]::Round($fuelNow,1)) t below $floor t (no route to plan by)" }
}
$t0 = Get-Date; while ((Has (Get-Status) 20) -and ((Get-Date) - $t0).TotalSeconds -lt 60) { Start-Sleep 2 }
if (Has (Get-Status) 20) { Stop-Hop 'still overheating' }

# The next jump's target: the system after this one in NavRoute.json, never the final one (a direct jump can
# be out of range). The game targets it on arrival, but not always after a launch (12-06); check Status.json
# Destination by SystemAddress and press TargetNextRouteSystem up to 3 times.
$next = $null
try {
  $rt = @((Get-Content (Join-Path $ed 'NavRoute.json') -Raw | ConvertFrom-Json).Route)
  $ix = [array]::IndexOf(@($rt | ForEach-Object { [int64]$_.SystemAddress }), [int64]$last.SystemAddress)
  if ($ix -ge 0 -and $ix + 1 -lt $rt.Count) { $next = $rt[$ix + 1] }
} catch { }
for ($i = 0; $i -lt 4; $i++) {
  $dst = (Get-Status).Destination
  $ok = if ($next) { $dst -and [int64]$dst.System -eq [int64]$next.SystemAddress } else { $dst -and [int64]$dst.System -ne [int64]$last.SystemAddress }
  if ($ok -or $i -eq 3) { break }
  Key action:TargetNextRouteSystem; Start-Sleep -Milliseconds 900
}
if (-not $ok) { Stop-Hop $(if ($next) { "could not target the next route system $($next.StarSystem) (target is $($dst.Name))" } else { 'no route and no system targeted' }) }
$tgName = if ($next) { $next.StarSystem } else { $dst.Name }
Write-EdLog 'hop' "target $tgName"

# Turn the ship 90 degrees off the line to the target and fly 30 s at 75%: around whatever blocks the jump.
# Pitch up 4 s is about 90 degrees on the Anaconda (7.8 s gave 180, 12-10).
function Invoke-GoAround($why) {
  Write-EdLog 'hop' "go around: $why"
  Key action:PitchUpButton@4000 action:SetSpeed75
  Start-Sleep 30
}

# pull away from the star, then up to 3 tries: face the target, charge, and if the charge does not start or
# drops before the jump, go around and try again.
# 12-07: 8 s was not enough; the next target lay behind the star, edface turned back into it and the charge cooked the ship
if (-not $FromNormal) { Key action:PitchUpButton@3000 action:SetSpeed75; Start-Sleep 20 }
$jumped = $false
for ($try = 1; $try -le 3 -and -not $jumped; $try++) {
  Test-HopInterdiction
  # gate: J only with the target dot filled (ahead) and centred on the compass. On 12-07 a jump was charged with the
  # target straight behind: edtrack steered blind for 25 s because the reader missed the dim hollow dot.
  $face = & (Join-Path $d 'edface.ps1') -Seconds 45 -OffsetY -0.1
  if ("$face" -notmatch 'AHEAD') { Key action:SetSpeedZero; Stop-Hop "target not ahead on the compass after 45 s ($face)" }
  # facing the target with the Overheating flag on means the star is in the way: go around it (try $try of 3)
  Start-Sleep 2
  if (Has (Get-Status) 20) {
    Write-EdOutcome 'obstructed' 'edhop go around' 'fail' "star in the way of $tgName, try $try"
    Invoke-GoAround 'overheating while facing the target: the star is in the way'; continue
  }
  if ($FromNormal) { Key action:SetSpeed100 }
  Test-HopInterdiction
  # deployed hardpoints give "FSD disrupted"; they deploy on their own after some arrivals (12-05, 12-06)
  if (Has (Get-Status) 6) { Key action:DeployHardpointToggle; Write-EdLog 'hop' 'retracted hardpoints'; Start-Sleep -Milliseconds 600 }
  # jump. -NoJump stops here so the caller can check the target is centred and unobscured first.
  if ($NoJump) { Write-EdLog 'hop' 'scooped and pulled away, not jumping (-NoJump)'; 'READY'; exit 0 }
  # FSD cooling down after the last jump: wait it out (not an obstruction)
  $t0 = Get-Date; while ((Has (Get-Status) 18) -and ((Get-Date) - $t0).TotalSeconds -lt 30) { Start-Sleep 1 }
  $wasSc = Has (Get-Status) 4
  Key action:HyperSuperCombination
  # The charge shows as FsdCharging (bit 17) within a second or two. None after 3 s, with the target
  # locked, hardpoints in, no heat and the throttle up: the target is obscured.
  $t0 = Get-Date; $charging = $false
  while (((Get-Date) - $t0).TotalSeconds -lt 3) { $st = Get-Status; if ((Has $st 17) -or (Has $st 30)) { $charging = $true; break }; Start-Sleep -Milliseconds 250 }
  if ($charging) {
    $tr = "$(& (Join-Path $d 'edtrack.ps1') -Seconds 25 -UntilChargeEnds -OffsetY -0.1)"   # never steer once the charge ends: steering on arrival flew into the Frendian star
    if ($tr -match 'jump started' -or (Has (Get-Status) 30)) { $jumped = $true; break }
    $t0 = Get-Date; while (((Get-Date) - $t0).TotalSeconds -lt 3) { if (Has (Get-Status) 30) { $jumped = $true; break }; Start-Sleep -Milliseconds 300 }
    if ($jumped) { break }
    $why = "charge dropped before the jump ($tr)"
  } else { $why = 'charge did not start within 3 s' }
  Write-EdOutcome 'obstructed' 'edhop go around' 'fail' "$why, target $tgName, try $try"
  # J with a blocked target in supercruise can drop the ship to normal space next to the star (Mannona, 12-05):
  # back into supercruise along the escape vector first.
  Start-Sleep 2
  if ($wasSc -and -not (Has (Get-Status) 4)) {
    Write-EdLog 'hop' 'dropped to normal space after J: escape vector back into supercruise'
    & (Join-Path $d 'edalign.ps1') -Key Supercruise -Seconds 60 | Out-Null
    if (-not (Has (Get-Status) 4)) { Key action:SetSpeedZero; Stop-Hop "dropped to normal space by a blocked jump to $tgName and could not get back into supercruise" }
  }
  if ($try -lt 3) { Invoke-GoAround $why }
}
if (-not $jumped) {
  Key action:SetSpeedZero
  Stop-Hop "destination obscured: $tgName still blocked after 3 tries (flew around 90 degrees, 30 s, each time)"
}
if ($try -gt 1) { Write-EdOutcome 'obstructed' 'edhop go around' 'ok' "jumped to $tgName on try $try" @{ tries = $try } }
# arrive slow: full throttle on arrival ran the ship into the star's drop zone (HIP 70426, 12-05)
if (Has (Get-Status) 30) { Key action:SetSpeedZero; Write-EdLog 'hop' 'jumping: throttle zero for the arrival' }
$t0 = Get-Date; $j = $null
while (((Get-Date) - $t0).TotalSeconds -lt 40) {
  $j = Journal | Select-Object -Last 30 | Where-Object { $_ -match '"event":"FSDJump"' } | Select-Object -Last 1 | ConvertFrom-Json
  if ($j -and $j.StarSystem -ne $last.StarSystem) { break }
  $j = $null; Start-Sleep 2
}
if (-not $j) { Write-EdOutcome 'jump' 'edhop J + edtrack' 'fail' 'no FSDJump within 40 s'; Stop-Hop 'no jump (charge did not start or was cancelled)' }
Key action:SetSpeedZero
Write-EdOutcome 'jump' 'edhop J + edtrack' 'ok' "$($j.StarSystem) $([math]::Round($j.JumpDist,1)) ly"
Start-Sleep 3
$star = Journal | Where-Object { $_ -match '"event":"Scan"' -and $_ -match '"DistanceFromArrivalLS":0\.0' } | Select-Object -Last 1 | ConvertFrom-Json
$cls = if ($star -and $star.StarSystem -eq $j.StarSystem) { $star.StarType } else { '?' }
# arrival check: a drop to normal space next to the star in the first seconds
Start-Sleep 8
$dropped = Journal | Select-Object -Last 40 | Where-Object { $_ -match '"event":"SupercruiseExit"' -and $_ -match '"BodyType":"Star"' } | ConvertFrom-Json | Where-Object { $_.StarSystem -eq $j.StarSystem } | Select-Object -Last 1
if ($dropped) { Write-EdOutcome 'arrive' 'edhop throttle zero on jump' 'fail' 'dropped to normal space next to the arrival star' @{ star = $cls }; Write-EdLog 'hop' 'ARRIVAL DROP next to the star'; "STOP dropped next to the star in $($j.StarSystem): pitch away now, then edlearn.ps1 advise escape"; exit 2 }
Write-EdOutcome 'arrive' 'edhop throttle zero on jump' 'ok' '' @{ star = $cls }
$msg = "OK $($j.StarSystem) class=$cls fuel=$([math]::Round($j.FuelLevel,1))t used=$([math]::Round($j.FuelUsed,1))t dist=$([math]::Round($j.JumpDist,1))ly"
Write-EdLog 'hop' $msg
$msg


