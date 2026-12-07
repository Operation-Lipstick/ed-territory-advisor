<#
Keep the locked target ahead by reading the HUD compass (orange ring, cyan dot) and steering with short pitch/yaw pulses.
Use it in supercruise when the ship drifts off heading. Stops after -Seconds, or when the stop flag (bit) is set.
  edtrack.ps1 -Seconds 60                 track for a minute
  edtrack.ps1 -Seconds 120 -StopBit 11    stop when ScoopingFuel shows
Every reading is logged as 'track'.
#>
param([int]$Seconds = 60, [int]$StopBit = -1, [switch]$UntilChargeEnds, [double]$Deadband = 0.15, [double]$OffsetY = 0)

$d = $PSScriptRoot
. (Join-Path $d 'edloglib.ps1')
. (Join-Path $d 'edcompass.ps1') -Load
Add-Type -AssemblyName System.Drawing
$statusFile = Join-Path $env:USERPROFILE 'Saved Games\Frontier Developments\Elite Dangerous\Status.json'
function Get-Flags { try { [int64]((Get-Content $statusFile -Raw | ConvertFrom-Json).Flags) } catch { 0 } }


$t0 = Get-Date; $nFront = 0
Write-EdLog 'track' "start seconds=$Seconds stopBit=$StopBit"
while (((Get-Date) - $t0).TotalSeconds -lt $Seconds) {
  if ($StopBit -ge 0 -and ((Get-Flags) -band ([int64]1 -shl $StopBit))) { Write-EdLog 'track' "stop bit $StopBit set"; "STOP: bit $StopBit"; return }
  if ($UntilChargeEnds) { $cf = Get-Flags; if ($cf -band 131072) { $seenCharge = $true } elseif ($seenCharge -or ($cf -band 0x40000010)) { Write-EdLog 'track' 'charge ended, stop steering'; 'STOP: charge ended'; return } }
  $r = Get-EdCompass   # the strict 12-04 reader; Get-EdDot misread against bright planets on 12-06
  if (-not $r.found) { if ($lastBehind) { Write-EdLog 'track' "no dot on the rim, repeat $($lastBehind -join ' ')"; & (Join-Path $d 'edkey.ps1') -GapMs 30 @lastBehind | Out-Null; $lastBehind = $null } else { Write-EdLog 'track' 'no dot'; Start-Sleep -Milliseconds 400 }; continue }
  $lastBehind = $null
  $keys = @()
  if (-not $r.front) {
    # Hollow dot = target behind. Centring it would point the nose away (12-06 bug). Turn hard toward
    # the dot's side until it crosses the rim and fills; dead centre behind: pitch up.
    if ([math]::Abs($r.dx) -lt 0.2 -and [math]::Abs($r.dy) -lt 0.2) { $keys += 'action:PitchUpButton@800' }
    else {
      if ([math]::Abs($r.dy) -ge 0.2) { $keys += $(if ($r.dy -lt 0) { 'action:PitchUpButton@800' } else { 'action:PitchDownButton@800' }) }
      if ([math]::Abs($r.dx) -ge 0.2) { $keys += $(if ($r.dx -gt 0) { 'action:YawRightButton@800' } else { 'action:YawLeftButton@800' }) }
    }
    Write-EdLog 'track' "behind dx=$($r.dx) dy=$($r.dy) fill=$($r.fill) -> $($keys -join ' ')"
    $lastBehind = $keys; & (Join-Path $d 'edkey.ps1') -GapMs 30 @keys | Out-Null; continue
  }
  $dy = $r.dy - $OffsetY
  if ([math]::Abs($dy) -gt $Deadband) { $ms = [int][math]::Min(800, [math]::Max(120, [math]::Abs($dy) * 900)); $keys += $(if ($dy -lt 0) { "action:PitchUpButton@$ms" } else { "action:PitchDownButton@$ms" }) }
  if ([math]::Abs($r.dx) -gt $Deadband) { $ms = [int][math]::Min(800, [math]::Max(120, [math]::Abs($r.dx) * 1200)); $keys += $(if ($r.dx -gt 0) { "action:YawRightButton@$ms" } else { "action:YawLeftButton@$ms" }) }
  Write-EdLog 'track' ("dx=$($r.dx) dy=$($r.dy) px=$($r.dot_px) fill=$($r.fill) -> " + $(if ($keys) { $keys -join ' ' } else { 'hold' }))
  if ($keys) { & (Join-Path $d 'edkey.ps1') -GapMs 30 @keys | Out-Null } else { Start-Sleep -Milliseconds 500 }
}
Write-EdLog 'track' 'time up'
'DONE'




