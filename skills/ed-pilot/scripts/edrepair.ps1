<#
Station repair, docked only. The bill is the player's to approve: without -Approve this only reads it.
  edrepair.ps1                  open Starport Services > Repair, read the REPAIR ALL cost, back out.
                                One line: BILL <cr> cr ...  (or NOTHING ..., or FAILED ...)
  edrepair.ps1 -Approve 15000   the same, then press REPAIR ALL only if the bill is at most 15,000 cr.
                                One line: REPAIRED <cr> cr, or OVER <bill> cr (not paid), or FAILED ...
The repair is proved by the journal's RepairAll event; its Cost is what was paid.
Menus are picked by OCR and the highlight, never by counting key presses. Layout not yet seen in game.
#>
param([int]$Approve = -1)
$script:FlyTag = 'repair'
. (Join-Path $PSScriptRoot 'edflylib.ps1')
. (Join-Path $PSScriptRoot 'edocr.ps1') -Load
function Out-Line($t, [int]$code = 0) { Write-EdLog 'repair' $t; $t; exit $code }
if (-not (Flag 0)) { Out-Line 'FAILED not docked' 2 }
if ((St).GuiFocus -ne 0 -and (St).GuiFocus -ne 5) { Out-Line "FAILED the screen is not the cockpit or station menu (GuiFocus $((St).GuiFocus)): the player may be driving" 2 }
$m0 = Mark
$cs = Get-EdClientSize

# Starport Services from the docked menu (the row is picked by OCR and its highlight)
function Open-Services {
  $rx = [int]($cs.w * 0.30); $ry = [int]($cs.h * 0.55); $rw = [int]($cs.w * 0.40); $rh = [int]($cs.h * 0.42)
  for ($i = 0; $i -lt 8; $i++) {
    $sv = Find-EdWord '^STARPORT$' $rx $ry $rw $rh 2
    if (-not $sv) { Key action:UI_Back; Start-Sleep -Milliseconds 700; continue }
    if ((Test-EdRowLit $sv).lit) { Key action:UI_Select; Start-Sleep -Seconds 4; return $true }
    Key action:UI_Up; Start-Sleep -Milliseconds 500
  }
  $false
}
# The Repair tile in Starport Services
function Open-Repair {
  for ($i = 0; $i -lt 10; $i++) {
    $rp = Find-EdWord '^REPAIR' 0 ([int]($cs.h * 0.10)) $cs.w ([int]($cs.h * 0.80)) 1.5
    if (-not $rp) { Start-Sleep -Milliseconds 800; continue }
    if ((Test-EdRowLit $rp).lit) { Key action:UI_Select; Start-Sleep -Seconds 3; return $true }
    # step towards it: the grid remembers the last tile, so move by where the word sits against the screen centre
    Key $(if ($rp.y -gt $cs.h * 0.5) { 'action:UI_Down' } else { 'action:UI_Right' }); Start-Sleep -Milliseconds 500
  }
  $false
}
if (-not (Open-Services)) { Out-Line 'FAILED could not see STARPORT SERVICES highlighted in the docked menu' 2 }
if (-not (Open-Repair)) { Key action:UI_Back action:UI_Back; Out-Line 'FAILED could not find the Repair tile in Starport Services' 2 }

# The bill: the number on the REPAIR ALL line
$ra = Find-EdWord '^ALL$' 0 ([int]($cs.h * 0.10)) $cs.w ([int]($cs.h * 0.85)) 1.5
$txt = if ($ra) { Read-EdText ([math]::Max(0, $ra.x - 200)) ([math]::Max(0, $ra.y - 10)) ([math]::Min(900, $cs.w - [math]::Max(0, $ra.x - 200))) ($ra.h + 24) 2 } else { Read-EdText 0 ([int]($cs.h * 0.15)) $cs.w ([int]($cs.h * 0.75)) 1.5 }
$num = [regex]::Matches(($txt -replace '[,.\s](?=\d{3}\b)', ''), '(\d+)\s*CR') | ForEach-Object { [int64]$_.Groups[1].Value } | Sort-Object -Descending | Select-Object -First 1
if (-not $ra -and -not $num) { Key action:UI_Back action:UI_Back action:UI_Back; Out-Line 'NOTHING to repair (no REPAIR ALL line on the Repair screen)' }
if ($null -eq $num) { Key action:UI_Back action:UI_Back action:UI_Back; Out-Line "FAILED could not read the REPAIR ALL cost (read: $($txt -replace '\s+', ' '))" 2 }
$h = "$(@(& (Join-Path $PSScriptRoot 'edhealth.ps1'))[-1])"
if ($Approve -lt 0) { Key action:UI_Back action:UI_Back action:UI_Back; Out-Line "BILL $num cr for REPAIR ALL, waiting for the player's OK ($h)" 3 }
if ($num -gt $Approve) { Key action:UI_Back action:UI_Back action:UI_Back; Out-Line "OVER $num cr is more than the $Approve cr approved: not paid" 3 }

# Approved: REPAIR ALL must be the highlighted line before Select
for ($i = 0; $i -lt 6; $i++) {
  $ra = Find-EdWord '^ALL$' 0 ([int]($cs.h * 0.10)) $cs.w ([int]($cs.h * 0.85)) 1.5
  if ($ra -and (Test-EdRowLit $ra).lit) { Key action:UI_Select; break }
  Key action:UI_Up; Start-Sleep -Milliseconds 500
}
$t = Get-Date
while (((Get-Date) - $t).TotalSeconds -lt 10) {
  $ev = Since $m0 '"event":"RepairAll"' | Select-Object -Last 1
  if ($ev) { Key action:UI_Back action:UI_Back action:UI_Back; Write-EdOutcome 'repair' 'station repair all' 'ok' "$($ev.Cost) cr"; Out-Line "REPAIRED $($ev.Cost) cr (bill read $num cr)" }
  Start-Sleep -Milliseconds 700
}
Key action:UI_Back action:UI_Back action:UI_Back
Write-EdOutcome 'repair' 'station repair all' 'fail' "no RepairAll event after Select, bill $num"
Out-Line "FAILED pressed REPAIR ALL ($num cr) but the journal shows no RepairAll" 2
