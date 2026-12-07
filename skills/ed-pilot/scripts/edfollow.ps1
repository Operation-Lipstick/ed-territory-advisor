<#
Supercruise approach by the target's on-screen label (OCR), not the compass dot.
The compass reader misreads against bright planets; the label sits just right of the target ring.
  edfollow.ps1 -Name 'HERJ|JULF' -Throttle SetSpeed75 -Seconds 240   (-Name: a regex for the start of the target's HUD label)
Steers the ring to the screen centre with short yaw/pitch pulses, holds throttle, presses
HyperSuperCombination when the HUD shows DISENGAGE, stops when supercruise ends.
Rates measured 12-06 in supercruise at 30 km/s: yaw about 115 px/s, pitch about 180 px/s.
#>
param([Parameter(Mandatory)][string]$Name, [string]$Throttle = 'SetSpeed75', [int]$Seconds = 240, [int]$Dead = 25)
$d = $PSScriptRoot
. (Join-Path $d 'edloglib.ps1')
. (Join-Path $d 'edocr.ps1') -Load
$sf = Join-Path $env:USERPROFILE 'Saved Games\Frontier Developments\Elite Dangerous\Status.json'
function Key { & (Join-Path $d 'edkey.ps1') -GapMs 30 @args | Out-Null }
Key "action:$Throttle"
$t0 = Get-Date; $miss = 0
while (((Get-Date) - $t0).TotalSeconds -lt $Seconds) {
  $f = [int64](Get-Content $sf -Raw | ConvertFrom-Json).Flags
  if (-not ($f -band 16)) { Write-EdLog 'follow' 'out of supercruise'; 'OUT OF SUPERCRUISE'; return }
  $txt = Read-EdText 340 140 600 380 1.5
  if ($txt -match 'DISENG') { Write-EdLog 'follow' "DISENGAGE: $txt"; Key action:HyperSuperCombination; Start-Sleep 4; 'DROPPED'; return }
  $w = Find-EdWord $Name 60 60 1160 380 1.5
  if (-not $w) {
    $miss++; Write-EdLog 'follow' "label not found ($miss)"
    if ($miss -ge 4) { Key action:SetSpeedZero; 'LABEL LOST'; return }
    Start-Sleep -Milliseconds 300; continue
  }
  $miss = 0
  $mx = $w.x - 28; $my = $w.y + 14
  $ex = $mx - 640; $ey = $my - 360
  $k = @()
  if ([math]::Abs($ex) -gt $Dead) { $ms = [int][math]::Min(1500, [math]::Abs($ex) / 115 * 1000 * 0.7); $k += $(if ($ex -gt 0) { "action:YawRightButton@$ms" } else { "action:YawLeftButton@$ms" }) }
  if ([math]::Abs($ey) -gt $Dead) { $ms = [int][math]::Min(1500, [math]::Abs($ey) / 180 * 1000 * 0.7); $k += $(if ($ey -gt 0) { "action:PitchDownButton@$ms" } else { "action:PitchUpButton@$ms" }) }
  Write-EdLog 'follow' "ring=($mx,$my) err=($ex,$ey) -> $(if ($k) { $k -join ' ' } else { 'hold' })"
  if ($k) { Key @k } else { Start-Sleep -Milliseconds 400 }
}
'TIME UP'
