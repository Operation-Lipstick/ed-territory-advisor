<#
Escape a star's exclusion zone ("Align with escape vector").
The player's rule: the moment the FSD starts charging, turn toward the escape vector (the cyan dot on the HUD compass)
and keep maximum throttle and full engine pips (no boost during the charge since 12-11: Supercruise Overcharge). The dot only shows while charging, so steering starts on the
FsdCharging flag, not before. Filled dot = vector ahead (fine steering), hollow dot = vector behind (hard turn
toward the dot's side; hollow and centred = straight behind, pitch up).
If the charge drops (heat, "FSD malfunctioned"), it presses the key again as soon as the FSD can charge.
  edalign.ps1                            J (HyperSuperCombination): supercruise with a local target, jump with a system target
  edalign.ps1 -Key Supercruise           the Supercruise bind instead (Ctrl+1 failed on 2026-12-04)
  edalign.ps1 -Seconds 90 -BoostEvery 6
Logs every reading and pulse as 'align'; saves a compass crop every few readings.
#>
param([string]$Key = 'HyperSuperCombination', [int]$Seconds = 90, [int]$BoostEvery = 6, [double]$Deadband = 0.12, [switch]$NoPips)

$d = $PSScriptRoot
. (Join-Path $d 'edloglib.ps1')
. (Join-Path $d 'edcompass.ps1') -Load
$statusFile = Join-Path $env:USERPROFILE 'Saved Games\Frontier Developments\Elite Dangerous\Status.json'
function Get-Flags { try { [int64]((Get-Content $statusFile -Raw | ConvertFrom-Json).Flags) } catch { 0 } }
function Test-Flag($f, $bit) { [bool]($f -band ([int64]1 -shl $bit)) }
function Send-Keys { $k = @($args | ForEach-Object { $_ }); & (Join-Path $d 'edkey.ps1') -GapMs 30 @k | Out-Null }

Write-EdLog 'align' "start key=$Key seconds=$Seconds"
$f0 = Get-Flags
if (Test-Flag $f0 4) { Write-EdLog 'align' 'already in supercruise, nothing to escape'; 'ALREADY IN SUPERCRUISE: nothing done. Line up on the target and jump.'; return }
# deployed hardpoints give "FSD disrupted" (12-05, 12-06)
if (Test-Flag $f0 6) { Send-Keys action:DeployHardpointToggle; Write-EdLog 'align' 'retracted hardpoints' }
$method = "edalign $Key boost=$(if ($BoostEvery -ge 900) { 'no' } else { "every $BoostEvery s" })"
if (-not $NoPips) { Send-Keys action:ResetPowerDistribution action:IncreaseEnginesPower action:IncreaseEnginesPower action:IncreaseEnginesPower action:IncreaseEnginesPower }
Send-Keys action:SetSpeed100

$t0 = Get-Date; $lastPress = [datetime]0; $lastBoost = Get-Date; $charges = 0; $wasCharging = $false; $i = 0
while (((Get-Date) - $t0).TotalSeconds -lt $Seconds) {
  $f = Get-Flags
  if ((Test-Flag $f 4) -or (Test-Flag $f 30)) { Write-EdLog 'align' "success after $charges charge(s)"; Write-EdOutcome 'escape' $method 'ok' "$charges charge(s), $([int]((Get-Date) - $t0).TotalSeconds) s"; "OK: escaped after $charges charge(s)"; return }
  $charging = Test-Flag $f 17
  if (-not $charging) {
    if ($wasCharging) { Write-EdLog 'align' "charge $charges dropped" }
    $wasCharging = $false
    # FsdCooldown (18) blocks a new charge; otherwise press again, at most every 2 s
    if (-not (Test-Flag $f 18) -and ((Get-Date) - $lastPress).TotalSeconds -gt 2) {
      Send-Keys "action:$Key"; $lastPress = Get-Date; $charges++
      Write-EdLog 'align' "press $charges"
    }
    Start-Sleep -Milliseconds 150
    continue
  }
  if (-not $wasCharging) { Write-EdLog 'align' "charge $charges started: steering to the vector"; $wasCharging = $true; Send-Keys action:SetSpeed100 }
  # Boost is held off while the FSD charges (Send-EdBoost): a boost that lands as supercruise engages turns on
  # Supercruise Overcharge, which burned a whole tank on 12-11. Both ships fly overcharge drives.
  if (((Get-Date) - $lastBoost).TotalSeconds -ge $BoostEvery) { Send-EdBoost | Out-Null; $lastBoost = Get-Date }

  $i++
  $c = Get-EdCompass -Save:($i % 5 -eq 1)   # strict 12-04 reader
  $hot = if (Test-Flag $f 20) { ' HOT' } else { '' }
  if (-not $c.found) { Write-EdLog 'align' "i$i no dot ring=$($c.ring)$hot -> hold" $c.file; Start-Sleep -Milliseconds 200; continue }
  $keys = @()
  if (-not $c.front) {
    $dist = [math]::Sqrt($c.dx * $c.dx + $c.dy * $c.dy)
    if ($dist -lt 0.3) { $keys += 'action:PitchUpButton@1500' }
    elseif ([math]::Abs($c.dy) -ge [math]::Abs($c.dx)) { $keys += $(if ($c.dy -lt 0) { 'action:PitchUpButton@1200' } else { 'action:PitchDownButton@1200' }) }
    else { $keys += $(if ($c.dx -gt 0) { 'action:YawRightButton@1200' } else { 'action:YawLeftButton@1200' }) }
  } else {
    if ([math]::Abs($c.dy) -gt $Deadband) { $ms = [int][math]::Min(1000, [math]::Max(100, [math]::Abs($c.dy) * 1300)); $keys += $(if ($c.dy -lt 0) { "action:PitchUpButton@$ms" } else { "action:PitchDownButton@$ms" }) }
    if ([math]::Abs($c.dx) -gt $Deadband) { $ms = [int][math]::Min(1000, [math]::Max(100, [math]::Abs($c.dx) * 1800)); $keys += $(if ($c.dx -gt 0) { "action:YawRightButton@$ms" } else { "action:YawLeftButton@$ms" }) }
  }
  Write-EdLog 'align' ("i$i dx=$($c.dx) dy=$($c.dy) front=$($c.front) px=$($c.dot_px) fill=$($c.fill)$hot -> " + $(if ($keys) { $keys -join ' ' } else { 'hold' })) $c.file
  if ($keys) { Send-Keys @keys } else { Start-Sleep -Milliseconds 250 }
}
Write-EdLog 'align' "gave up after $Seconds s, $charges charge(s)"
Write-EdOutcome 'escape' $method 'fail' "$charges charges in $Seconds s$(if (Test-Flag (Get-Flags) 20) { ', overheating' })"
"FAILED: no escape in $Seconds s ($charges charges). Check the flags before trusting this: on 12-06 it once said FAILED after reaching supercruise."
exit 2
