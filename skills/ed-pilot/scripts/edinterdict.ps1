<#
Handle an interdiction (the player, 12-11: "Fight the pull itself, if that does not work then flee upon failure").
  edinterdict.ps1               fight if the ship is being interdicted, flee if it lost (edcombat.ps1, which
                                fights back only if the flee fails); one line out: ESCAPED, FLED, FOUGHT or FAILED
Fight: while Status.json flag 23 (being interdicted) is on, 75% throttle and steer at the escape vector on the
HUD compass, which shows it during an interdiction (the player, 12-11) (edtrack.ps1 -WhileBit 23). Won: journal EscapeInterdiction, or still in supercruise once the flag
clears. Lost (journal Interdicted, or out of supercruise): flee. Power to systems and engines, hardpoints in,
full throttle, boost every 5 s (held off in supercruise and during a charge, see Send-EdBoost), and jump as soon as the FSD is ready: supercruise when not mass locked, or a
hyperspace jump while mass locked if the target is another system (that works through mass lock), steering at
it through the charge. Never shoots back. Hull from the journal's HullDamage is reported when under 60%.
Every result goes into the outcome memory as 'interdiction'.
#>
param([int]$FightSec = 45, [int]$FleeSec = 150)

$d = $PSScriptRoot
. (Join-Path $d 'edloglib.ps1')
$ed = Join-Path $env:USERPROFILE 'Saved Games\Frontier Developments\Elite Dangerous'
$statusFile = Join-Path $ed 'Status.json'
function Get-Status { for ($i = 0; $i -lt 5; $i++) { try { $o = Get-Content $statusFile -Raw | ConvertFrom-Json; if ($o -and $o.Flags) { return $o } } catch { }; Start-Sleep -Milliseconds 120 }; $null }
function Has($s, $bit) { [bool]([int64]$s.Flags -band ([int64]1 -shl $bit)) }
function Key { $k = @($args | ForEach-Object { $_ }); & (Join-Path $d 'edkey.ps1') -GapMs 40 @k | Out-Null }
function JournalFile { (Get-ChildItem (Join-Path $ed 'Journal.*.log') | Sort-Object LastWriteTime | Select-Object -Last 1).FullName }
$jf = JournalFile; $jn = @(Get-Content $jf).Count
# events since the start, including those written just before (the Interdicted line can come first)
function Since($pattern) {
  $f = JournalFile
  $lines = if ($f -eq $jf) { Get-Content $f | Select-Object -Skip ([math]::Max(0, $jn - 6)) } else { Get-Content $f }
  $lines | Where-Object { $_ -match $pattern } | ForEach-Object { $_ | ConvertFrom-Json }
}
$t0 = Get-Date
$sys = (Get-Content $jf | Where-Object { $_ -match '"event":"(FSDJump|Location|CarrierJump)"' } | Select-Object -Last 1 | ConvertFrom-Json)
$by = $null

# ---- fight
$s = Get-Status
if (Has $s 23) {
  Write-EdLog 'interdict' 'being interdicted: fighting the pull at the escape vector'
  Key action:SetSpeed75
  $tr = "$(& (Join-Path $d 'edtrack.ps1') -Seconds $FightSec -WhileBit 23 -Deadband 0.08)"
  Write-EdLog 'interdict' "fight ended: $tr"
}
$tw = Get-Date
while (((Get-Date) - $tw).TotalSeconds -lt 6) {
  if (Since '"event":"(EscapeInterdiction|Interdicted)"') { break }
  if (-not (Has (Get-Status) 23) -and (Has (Get-Status) 4) -and ((Get-Date) - $tw).TotalSeconds -gt 3) { break }
  Start-Sleep -Milliseconds 500
}
$esc = Since '"event":"EscapeInterdiction"' | Select-Object -Last 1
$lost = Since '"event":"Interdicted"' | Select-Object -Last 1
if ($lost) { $by = "$($lost.Interdictor)$(if ($lost.IsPlayer) { ' (a player)' })" } elseif ($esc) { $by = "$($esc.Interdictor)$(if ($esc.IsPlayer) { ' (a player)' })" }
$s = Get-Status
if (-not $lost -and (Has $s 4)) {
  $msg = "ESCAPED the interdiction$(if ($by) { " by $by" }) in $([int]((Get-Date) - $t0).TotalSeconds) s"
  Write-EdOutcome 'interdiction' 'fight the pull at the escape vector, 75%' 'ok' $msg
  Write-EdLog 'interdict' $msg; $msg; exit 0
}
Write-EdOutcome 'interdiction' 'fight the pull at the escape vector, 75%' 'fail' "pulled out$(if ($by) { " by $by" })"

# ---- flee, and fight back only if the flee fails (edcombat.ps1)
$r = "$(@(& (Join-Path $d 'edcombat.ps1') -By $by -Reason 'interdiction')[-1])"
Write-EdLog 'interdict' $r; $r; exit $(if ($r -match '^(FLED|FOUGHT)') { 0 } else { 2 })
