<#
One route hop in supercruise, right after arriving at a star: scoop to full (scoopable stars only),
pull away, align on the route target with edtrack.ps1, jump with HyperSuperCombination, wait for FSDJump.
  edhop.ps1                 one hop
  edhop.ps1 -NoScoop        skip scooping
Prints one line: OK <system> <class> fuel, or STOP <reason>. Every step is logged as 'hop', and the scoop, jump and
arrival results go into the outcome memory (edlearn.ps1).
Safety built in (lessons 12-05/12-06): hardpoints retracted before the charge, throttle cut the moment the jump
starts so the ship arrives slow, and an arrival drop next to the star is recorded and reported.
Stops (does not jump) on overheating that will not clear, an interdiction, no target, or low fuel at an unscoopable star.
#>
param([switch]$NoScoop, [switch]$NoJump, [switch]$FromNormal, [double]$MinFuelToJump = 30)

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
Write-EdLog 'hop' "start in $($last.StarSystem) class=$cls scoopable=$scoopable"

$s = Get-Status
if (-not (Has $s 4) -and -not $FromNormal) { Stop-Hop 'not in supercruise (after a launch use -FromNormal)' }
if ($FromNormal) { $NoScoop = $true }

# scoop
if ($scoopable -and -not $NoScoop -and $s.Fuel.FuelMain -lt 63.5) {
  Key action:PitchUpButton@1200 action:SetSpeed50
  $t0 = Get-Date; $zeroed = $false
  while (((Get-Date) - $t0).TotalSeconds -lt 150) {
    $s = Get-Status
    if ((Has $s 11) -and -not $zeroed) { Key action:SetSpeedZero; $zeroed = $true }
    if (Has $s 20) { Write-EdLog 'hop' 'overheating while scooping, pulling up'; Key action:PitchUpButton@2000; break }
    if ($s.Fuel.FuelMain -ge 63.5) { break }
    if (-not $zeroed -and ((Get-Date) - $t0).TotalSeconds -gt 25) { Write-EdLog 'hop' 'no scooping after 25 s'; break }
    Start-Sleep -Milliseconds 1500
  }
  Write-EdLog 'hop' "scoop done fuel=$([math]::Round($s.Fuel.FuelMain,1))"
  Write-EdOutcome 'scoop' 'edhop pitch up 1.2 s, 50% then zero on ScoopingFuel' $(if ($s.Fuel.FuelMain -ge 63.5) { 'ok' } elseif ($zeroed) { 'partial' } else { 'fail' }) "fuel $([math]::Round($s.Fuel.FuelMain,1)) t"
}

$s = Get-Status
if ($s.Fuel.FuelMain -lt $MinFuelToJump) { Stop-Hop "fuel $([math]::Round($s.Fuel.FuelMain,1)) t below $MinFuelToJump" }
$t0 = Get-Date; while ((Has (Get-Status) 20) -and ((Get-Date) - $t0).TotalSeconds -lt 60) { Start-Sleep 2 }
if (Has (Get-Status) 20) { Stop-Hop 'still overheating' }

# pull away from the star and align
# 12-07: 8 s was not enough; the next target lay behind the star, edface turned back into it and the charge cooked the ship
if (-not $FromNormal) { Key action:PitchUpButton@3000 action:SetSpeed75; Start-Sleep 20 }
# gate: J only with the target dot filled (ahead) and centred on the compass. On 12-07 a jump was charged with the
# target straight behind: edtrack steered blind for 25 s because the reader missed the dim hollow dot.
$face = & (Join-Path $d 'edface.ps1') -Seconds 45 -OffsetY -0.1
if ("$face" -notmatch 'AHEAD') { Key action:SetSpeedZero; Stop-Hop "target not ahead on the compass after 45 s ($face)" }
# facing the target with the Overheating flag on means the star is in the way: turn off it and stop, no charge
Start-Sleep 2
if (Has (Get-Status) 20) { Key action:PitchUpButton@3000 action:SetSpeed100; Stop-Hop 'overheating while facing the target: the star is in the way, flew off it' }
if ($FromNormal) { Key action:SetSpeed100 }
if (Journal | Select-Object -Last 15 | Where-Object { $_ -match '"event":"Interdicted"|"event":"Interdiction"' }) { Stop-Hop 'interdiction' }

# deployed hardpoints give "FSD disrupted"; they deploy on their own after some arrivals (12-05, 12-06)
if (Has (Get-Status) 6) { Key action:DeployHardpointToggle; Write-EdLog 'hop' 'retracted hardpoints'; Start-Sleep -Milliseconds 600 }

# jump. -NoJump stops here so the caller can check the target is centred and unobscured first:
# J in supercruise with a blocked or off-screen target dropped the ship to normal space next to the star (Mannona, 2026-12-05).
if ($NoJump) { Write-EdLog 'hop' 'scooped and pulled away, not jumping (-NoJump)'; 'READY'; exit 0 }
Key action:HyperSuperCombination
& (Join-Path $d 'edtrack.ps1') -Seconds 25 -UntilChargeEnds -OffsetY -0.1 | Out-Null   # never steer once the charge ends: steering on arrival flew into the Frendian star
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


