<#
Face the locked target by the compass dot (Get-EdCompass, the strict 12-04 reader: filled = ahead, hollow = behind), and optionally fly in and drop.
Hollow and centred: pitch up hard to turn round. Otherwise turn toward the dot's side (short way round either way).
  edface.ps1                                   turn until the target is ahead and centred, then exit (AHEAD)
  edface.ps1 -Approach -Throttle SetSpeed75 -Seconds 300
                                               keep it centred, fly in, press Supercruise when the HUD shows DISENGAGE
Throttle actions must be bound: SetSpeedZero, SetSpeed50, SetSpeed75, SetSpeed100 are; SetSpeed25 is NOT.
Written 2026-12-06: edtrack centred a hollow dot and flew away from the station.
#>
param([switch]$Approach, [string]$Throttle = 'SetSpeed75', [int]$Seconds = 120, [double]$Tol = 0.12, [double]$OffsetY = 0, [switch]$UntilAssist)
$d = $PSScriptRoot
. (Join-Path $d 'edloglib.ps1')
. (Join-Path $d 'edcompass.ps1') -Load
. (Join-Path $d 'edocr.ps1') -Load
$sf = Join-Path $env:USERPROFILE 'Saved Games\Frontier Developments\Elite Dangerous\Status.json'
function Key { & (Join-Path $d 'edkey.ps1') -GapMs 30 @args | Out-Null }
$aheadRun = 0; $t0 = Get-Date; $throttleSet = $false; $lastDrop = (Get-Date).AddSeconds(-30); $n = 0
while (((Get-Date) - $t0).TotalSeconds -lt $Seconds) {
  $f = [int64](Get-Content $sf -Raw | ConvertFrom-Json).Flags
  if ($Approach -and -not ($f -band 16)) { Write-EdLog 'face' 'not in supercruise'; if ($pressedDrop) { Write-EdOutcome 'drop' 'edface DISENGAGE + J' 'ok' "after $([int]((Get-Date) - $t0).TotalSeconds) s" } else { Write-EdOutcome 'approach' "edface $Throttle" 'fail' 'left supercruise before DISENGAGE (dropped early or too close)' }; 'NOT IN SUPERCRUISE'; return }
  # -UntilAssist: stop the moment supercruise assist takes over (its blue icon in the centre), so no steering
  # tap lands after it and switches it off again (12-10).
  if ($UntilAssist -and (Get-EdBlueCount 560 248 260 32) -gt 8) { Write-EdLog 'face' 'supercruise assist active'; 'ASSIST'; return }
  $c = Get-EdCompass; if ($c.found) { $c.dy = [math]::Round($c.dy - $OffsetY, 2) }
  # a missed frame right after a filled reading is a reader miss (bright planet behind the HUD), not a lost target:
  # keep the last reading (12-06: the miss rule pitched up 1.5 s every few seconds and undid the approach)
  # 12-07: the stale reading used to be dx 0, dy 0, which counted as centred and returned a false AHEAD with the
  # dot really at dx 0.8. Keep the last real dx/dy, and never decide AHEAD on a stale reading.
  $stale = $false
  if (-not $c.found -and $lastFront -and $lastFrontMiss -lt 6) { $lastFrontMiss++; $stale = $true; $c = [pscustomobject]@{ found = $true; front = $true; fill = 'stale'; dx = $lastFront.dx; dy = $lastFront.dy } } elseif ($c.found) { $lastFrontMiss = 0; $lastFront = $(if ($c.front) { $c } else { $null }) } else { $lastFront = $null }
  # hysteresis: once flying, stay at speed until the dot is twice the tolerance off (12-06: 0.18/0.24 flicker toggled the throttle)
  $tolNow = if ($throttleSet) { 2 * $Tol } else { $Tol }
  # 12-10: a hollow dot near the centre read fill 0.67 once and passed as ahead, and the ship flew away from the
  # station. A real filled dot reads 1.0, so demand 0.9, and two such readings in a row before AHEAD.
  $solid = ("$($c.fill)" -ne 'stale') -and ([double]$c.fill -ge 0.9)
  $ahead = $c.found -and $c.front -and $solid -and [math]::Abs($c.dx) -lt $tolNow -and [math]::Abs($c.dy) -lt $tolNow
  $k = @()
  if ($ahead) {
    if (-not $Approach -and -not $stale) { $aheadRun++; if ($aheadRun -ge 2) { Write-EdLog 'face' "ahead dx=$($c.dx) dy=$($c.dy) fill=$($c.fill)"; 'AHEAD'; return }; Start-Sleep -Milliseconds 400; continue }
    if (-not $throttleSet) { $k += "action:$Throttle"; $throttleSet = $true }
  } else {
    $aheadRun = 0
    # off target: stop flying away while turning (12-06: 75% left on during the hunt carried the ship off)
    if ($throttleSet -or $n -eq 0) { $k += 'action:SetSpeedZero'; $throttleSet = $false }
  }
  $behindCentre = -not $c.found -or (-not $c.front -and [math]::Abs($c.dx) -lt 0.2 -and [math]::Abs($c.dy) -lt 0.2)
  if ($behindCentre) { $miss++ } else { $miss = 0 }
  if ($ahead -and [math]::Abs($c.dx) -lt $Tol -and [math]::Abs($c.dy) -lt $Tol) { } elseif (-not $c.found -and $lastTurn) {
    # dot lost on the rim mid-turn: keep the same turn going (12-06: pitching up here undid every pitch down)
    # keep it going (up to 5 times) until the dot shows again (12-06: one repeat then a blind pitch-up undid every turn)
    $k += $lastTurn; $turnRepeats++; if ($turnRepeats -ge 5) { $lastTurn = $null; $turnRepeats = 0 }
  } elseif ($behindCentre) {
    # only a real hollow dot at the centre means turn round; a missing dot with no turn in progress means hold and look again
    if ($c.found) { $k += 'action:PitchUpButton@1500' }
  } else {
    $turnRepeats = 0
    $g = if ($c.front) { 700 } else { 1200 }
    if ([math]::Abs($c.dy) -ge [math]::Min(0.1, $Tol)) { $ms = [int][math]::Max(150, [math]::Min($g, [math]::Abs($c.dy) * $g)); $k += $(if ($c.dy -lt 0) { "action:PitchUpButton@$ms" } else { "action:PitchDownButton@$ms" }) }
    if ([math]::Abs($c.dx) -ge [math]::Min(0.1, $Tol)) { $ms = [int][math]::Max(150, [math]::Min($g, [math]::Abs($c.dx) * $g * 1.5)); $k += $(if ($c.dx -gt 0) { "action:YawRightButton@$ms" } else { "action:YawLeftButton@$ms" }) }
    $lastTurn = $(if ($c.front) { $null } else { $k | Where-Object { $_ -notmatch 'SetSpeed' } | ForEach-Object { $_ -replace '@\d+', '@600' } })
  }
  Write-EdLog 'face' "found=$($c.found) front=$($c.front) fill=$($c.fill) dx=$($c.dx) dy=$($c.dy) -> $(if ($k) { $k -join ' ' } else { 'hold' })"
  if ($k) { Key @k }
  $n++
  if ($Approach -and $n % 2 -eq 0) {
    $txt = "$(Test-EdDisengage)"
    if ($txt -match 'DISENG' -and ((Get-Date) - $lastDrop).TotalSeconds -ge 6) { Write-EdLog 'face' "DISENGAGE: $txt"; Key action:HyperSuperCombination; $lastDrop = Get-Date; $pressedDrop = $true; Start-Sleep 2 }
  }
  Start-Sleep -Milliseconds 250
}
if ($Approach) { Write-EdOutcome 'approach' "edface $Throttle" 'fail' "no DISENGAGE in $Seconds s" }
'TIME UP'

