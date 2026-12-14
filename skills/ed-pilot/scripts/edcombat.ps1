<#
Under attack (the player, 12-11): flee, and fight back only if fleeing fails.
  edcombat.ps1 [-By "<attacker>"] [-Reason attack|interdiction]
One line out: FLED ..., FOUGHT ... (fought, then got away), or FAILED ...
Flee: power to systems and engines, hardpoints in, full throttle, boost every 5 s (never in supercruise or during an
FSD charge: Supercruise Overcharge burned a whole tank on 12-11), and J as soon as the FSD is
ready: supercruise when not mass locked, or a hyperspace jump through the mass lock when the target is another
system (steering at it through the charge). The journals show this works: after 3 interdictions on 12-10 and
12-11 the jump came 17 to 58 s after the drop.
Fight (only when the flee has not got away in -FleeSec): select the highest threat, wait for its scan, and fire
only at a Wanted ship or in a lawless system; never at police, system authority or a clean ship (12-06 the
attackers were the law, after a crime). Hardpoints out, pips to systems and weapons, half throttle, steer at it
on the HUD compass and fire short bursts when it is centred (all weapons are gimballed on the Anaconda). Keep
trying to jump whenever the FSD is ready and the mass lock clears. Hull under 30%: stop fighting, run.
Needs a bind for SelectHighestThreat; without one it cannot pick the attacker and says so.
Every result goes into the outcome memory as 'combat'.
#>
param([string]$By = '', [string]$Reason = 'attack', [int]$FleeSec = 150, [int]$FightSec = 240)

$d = $PSScriptRoot
. (Join-Path $d 'edloglib.ps1')
. (Join-Path $d 'edcompass.ps1') -Load
$ed = Join-Path $env:USERPROFILE 'Saved Games\Frontier Developments\Elite Dangerous'
$statusFile = Join-Path $ed 'Status.json'
function Get-Status { for ($i = 0; $i -lt 5; $i++) { try { $o = Get-Content $statusFile -Raw | ConvertFrom-Json; if ($o -and $o.Flags) { return $o } } catch { }; Start-Sleep -Milliseconds 120 }; $null }
function Has($s, $bit) { [bool]([int64]$s.Flags -band ([int64]1 -shl $bit)) }
function Key { $k = @($args | ForEach-Object { $_ }); & (Join-Path $d 'edkey.ps1') -GapMs 40 @k | Out-Null }
function JournalFile { (Get-ChildItem (Join-Path $ed 'Journal.*.log') | Sort-Object LastWriteTime | Select-Object -Last 1).FullName }
$jf = JournalFile; $jn = @(Get-Content $jf).Count
function Since($pattern) {
  $f = JournalFile
  $lines = if ($f -eq $jf) { Get-Content $f | Select-Object -Skip $jn } else { Get-Content $f }
  $lines | Where-Object { $_ -match $pattern } | ForEach-Object { $_ | ConvertFrom-Json }
}
$sys = Get-Content $jf | Where-Object { $_ -match '"event":"(FSDJump|Location|CarrierJump)"' } | Select-Object -Last 1 | ConvertFrom-Json
$who = if ($By) { " from $By" } else { '' }
$t0 = Get-Date; $hull = $null; $lastJ = [datetime]::MinValue
function Get-Hull { $h = Since '"event":"HullDamage"' | Where-Object { -not $_.Fighter } | Select-Object -Last 1; if ($h) { $script:hull = [double]$h.Health }; $script:hull }
function HullText { if ($null -ne $script:hull) { ", hull $([int]($script:hull * 100))%" } else { '' } }
# J whenever it can get the ship out: FSD not cooling or charging, last press over 10 s ago.
function Try-Jump {
  $s = Get-Status
  if ((Has $s 18) -or (Has $s 17) -or ((Get-Date) - $script:lastJ).TotalSeconds -lt 10) { return }
  $other = $s.Destination -and $script:sys -and [int64]$s.Destination.System -ne [int64]$script:sys.SystemAddress
  if (-not (Has $s 16)) {
    if (Has $s 6) { Key action:DeployHardpointToggle }
    Key action:SetSpeed100 action:HyperSuperCombination; $script:lastJ = Get-Date; Write-EdLog 'combat' 'FSD ready, not mass locked: J'
  } elseif ($other) {
    if (Has $s 6) { Key action:DeployHardpointToggle }
    Key action:SetSpeed100 action:HyperSuperCombination; $script:lastJ = Get-Date
    Write-EdLog 'combat' 'FSD ready, mass locked: hyperspace jump to the target system'
    & (Join-Path $d 'edtrack.ps1') -Seconds 25 -UntilChargeEnds | Out-Null
  }
}
function Test-Away { $s = Get-Status; (Has $s 4) -or (Has $s 30) -or (Has $s 0) }
function Done($word, $how, $result) {
  $s = Get-Status
  $where = if (Has $s 30) { 'hyperspace' } elseif (Has $s 4) { 'supercruise' } elseif (Has $s 0) { 'docked' } else { 'normal space' }
  $msg = "$word$who into $where after $([int]((Get-Date) - $t0).TotalSeconds) s$(Get-Hull | Out-Null; HullText)"
  if ($word -eq 'FAILED') { $msg = "FAILED to get away$who in $([int]((Get-Date) - $t0).TotalSeconds) s$(HullText)" }
  if ($where -eq 'supercruise') { $oc = Test-EdOverchargeDrain; if ($oc -ne 'OK') { $msg += ", overcharge $oc" } }
  Write-EdOutcome 'combat' $how $result "$msg ($Reason)"
  Write-EdLog 'combat' $msg; $msg; exit $(if ($word -eq 'FAILED') { 2 } else { 0 })
}

# ---- flee
Write-EdLog 'combat' "under attack$who ($Reason): fleeing"
Key action:ResetPowerDistribution action:IncreaseSystemsPower action:IncreaseSystemsPower action:IncreaseEnginesPower action:IncreaseEnginesPower
if (Has (Get-Status) 6) { Key action:DeployHardpointToggle }
Key action:SetSpeed100; Send-EdBoost | Out-Null
$lastBoost = Get-Date
while (((Get-Date) - $t0).TotalSeconds -lt $FleeSec) {
  if (Test-Away) { Done 'FLED' 'flee: SYS and ENG pips, boost, jump when the FSD is ready' 'ok' }
  Get-Hull | Out-Null
  if (Has (Get-Status) 6) { Key action:DeployHardpointToggle }
  if (((Get-Date) - $lastBoost).TotalSeconds -ge 5) { Send-EdBoost | Out-Null; $lastBoost = Get-Date }   # never in supercruise or during a charge (overcharge)
  Try-Jump
  Start-Sleep -Milliseconds 800
}
Write-EdOutcome 'combat' 'flee: SYS and ENG pips, boost, jump when the FSD is ready' 'fail' "no jump in $FleeSec s$(HullText)"

# ---- fight back (the flee failed)
$bindsDir = Join-Path $env:LOCALAPPDATA 'Frontier Developments\Elite Dangerous\Options\Bindings'
# the active preset's binds file, as edkey.ps1 finds it
$preset = (Get-Content (Get-ChildItem $bindsDir -Filter 'StartPreset*.start' | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName -TotalCount 1).Trim()
$bf = Get-ChildItem $bindsDir -Filter "$preset.*.binds" | Sort-Object Name -Descending | Select-Object -First 1
$bx = if ($bf) { Get-Content $bf.FullName -Raw } else { '' }
$canTarget = $bx -match '<SelectHighestThreat>\s*<Primary Device="Keyboard" Key="Key_'
if (-not $canTarget) {
  Write-EdLog 'combat' 'cannot fight back: SelectHighestThreat has no keyboard bind, so the attacker cannot be selected'
  Done 'FAILED' 'fight back' 'fail'
}
Add-Type -Namespace EdCombat -Name M -MemberDefinition @'
[System.Runtime.InteropServices.DllImport("user32.dll")] public static extern void mouse_event(uint f, uint x, uint y, uint d, System.UIntPtr e);
'@ -ErrorAction SilentlyContinue
# Primary fire is the left mouse button (Mouse_1); edkey sends only keys.
function Fire([int]$ms) { [EdCombat.M]::mouse_event(0x0002, 0, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds $ms; [EdCombat.M]::mouse_event(0x0004, 0, 0, 0, [UIntPtr]::Zero) }
$police = '(?i)police|security|system authority|authority vessel|military'
$tf = Get-Date; $shots = 0; $kills = 0; $lastTarget = [datetime]::MinValue
Key action:ResetPowerDistribution action:IncreaseSystemsPower action:IncreaseWeaponsPower action:IncreaseSystemsPower action:IncreaseWeaponsPower
Write-EdLog 'combat' 'flee failed: fighting back'
while (((Get-Date) - $tf).TotalSeconds -lt $FightSec) {
  if (Test-Away) { Done 'FOUGHT' "fight back ($shots bursts, $kills kills), then jumped" 'ok' }
  Get-Hull | Out-Null
  if ($null -ne $hull -and $hull -lt 0.30) {
    Write-EdLog 'combat' 'hull under 30%: stop fighting, run'
    if (Has (Get-Status) 6) { Key action:DeployHardpointToggle }
    Key action:SetSpeed100; Send-EdBoost | Out-Null; Try-Jump; Start-Sleep 2; continue
  }
  Try-Jump
  if ((Since '"event":"Bounty"') -and @(Since '"event":"Bounty"').Count -gt $kills) { $kills = @(Since '"event":"Bounty"').Count; Write-EdLog 'combat' "kill $kills" }
  if (((Get-Date) - $lastTarget).TotalSeconds -ge 6) { Key action:SelectHighestThreat; $lastTarget = Get-Date; Start-Sleep -Milliseconds 600 }
  $tg = Since '"event":"ShipTargeted"' | Select-Object -Last 1
  if (-not $tg -or -not $tg.TargetLocked) { Key action:SetSpeed50; Start-Sleep 1; continue }
  if ([int]$tg.ScanStage -lt 3) { Start-Sleep -Milliseconds 700; continue }      # legal status comes with the full scan
  $name = "$($tg.PilotName_Localised) $($tg.PilotName) $($tg.Faction)"
  $ok = ($tg.LegalStatus -in 'Wanted', 'Lawless') -and $name -notmatch $police
  if (-not $ok) {
    if (Has (Get-Status) 6) { Key action:DeployHardpointToggle }
    Write-EdLog 'combat' "target $($tg.PilotName_Localised) is $($tg.LegalStatus): not firing"
    Key action:SetSpeed100; Send-EdBoost | Out-Null; Start-Sleep 2; continue
  }
  if (-not (Has (Get-Status) 6)) { Key action:DeployHardpointToggle; Start-Sleep -Milliseconds 800 }
  Key action:SetSpeed50
  $r = Get-EdCompass
  if (-not $r.found) { Start-Sleep -Milliseconds 400; continue }
  $keys = @()
  if (-not $r.front) {
    $keys += $(if ($r.dy -lt 0) { 'action:PitchUpButton@700' } else { 'action:PitchDownButton@700' })
  } else {
    if ([math]::Abs($r.dy) -gt 0.08) { $keys += $(if ($r.dy -lt 0) { "action:PitchUpButton@$([int][math]::Min(600, [math]::Max(80, [math]::Abs($r.dy) * 800)))" } else { "action:PitchDownButton@$([int][math]::Min(600, [math]::Max(80, [math]::Abs($r.dy) * 800)))" }) }
    if ([math]::Abs($r.dx) -gt 0.08) { $keys += $(if ($r.dx -gt 0) { "action:YawRightButton@$([int][math]::Min(600, [math]::Max(80, [math]::Abs($r.dx) * 1100)))" } else { "action:YawLeftButton@$([int][math]::Min(600, [math]::Max(80, [math]::Abs($r.dx) * 1100)))" }) }
  }
  if ($keys) { Key @keys }
  if ($r.front -and [math]::Abs($r.dx) -lt 0.15 -and [math]::Abs($r.dy) -lt 0.15) { Fire 900; $shots++ }
}
if (Has (Get-Status) 6) { Key action:DeployHardpointToggle }
Done 'FAILED' "fight back ($shots bursts, $kills kills)" 'fail'
