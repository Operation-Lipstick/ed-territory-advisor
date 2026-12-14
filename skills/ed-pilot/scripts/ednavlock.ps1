<#
Lock an in-system destination (station, settlement, planet, star) from the left panel's Navigation tab,
with no screen reading: it steps down the list and locks each row until Status.json Destination names the target.
  ednavlock.ps1 -Name "girard city"            search from the row the cursor is on now
  ednavlock.ps1 -Name "laconia" -MaxRows 30
  ednavlock.ps1 -Name "Col 285 Sector EN-N b9-0 A 4" -Exact   whole name only, so "A 4" never locks "A 4 a"
  ednavlock.ps1 -Name "A 4" -BodyId 13                         match Status.json Destination.Body (the BodyID) instead
How it works (tested docked at Laconia Reclamation, 2026-12-10):
  FocusLeftPanel opens the panel on the Navigation tab. UI_Select on a row opens an info card whose first button,
  already highlighted, is LOCK DESTINATION; a second UI_Select locks it and Status.json Destination changes at once
  ({System, Body, Name}). There is no journal event for it. The cursor stays on the locked row.
The list is sorted by distance, so its order changes as the ship moves: search, do not count rows.
It leaves the panel open on the match; UI_Back closes it.
#>
param([Parameter(Mandatory)][string]$Name, [int]$MaxRows = 25, [switch]$Open, [switch]$Exact, [int]$BodyId = -1)
$d = $PSScriptRoot
. (Join-Path $d 'edloglib.ps1')
$statusPath = Join-Path $env:USERPROFILE 'Saved Games\Frontier Developments\Elite Dangerous\Status.json'
function Get-Dest {
  for ($k = 0; $k -lt 3; $k++) {
    try { $s = Get-Content $statusPath -Raw | ConvertFrom-Json; return $s.Destination } catch { Start-Sleep -Milliseconds 100 }
  }
  $null
}
function Key([string[]]$k) { & (Join-Path $d 'edkey.ps1') @k -GapMs 150 | Out-Null }
$want = $Name.ToLower()
$t0 = Get-Date
if ($Open) { Key 'action:FocusLeftPanel'; Start-Sleep -Milliseconds 800 }
# The row under the cursor first, then one row down at a time.
for ($i = 0; $i -le $MaxRows; $i++) {
  if ($i -gt 0) { Key 'action:UI_Down' }
  Key 'action:UI_Select', 'wait400', 'action:UI_Select'
  Start-Sleep -Milliseconds 500
  $dst = Get-Dest
  $n = if ($dst) { [string]$dst.Name } else { '' }
  "row $i : $n"
  $hit = if ($BodyId -ge 0) { $dst -and [int]$dst.Body -eq $BodyId } elseif ($Exact) { $n.ToLower().Trim() -eq $want.Trim() } else { $n.ToLower().Contains($want) }
  if ($hit -and ($n -or $BodyId -ge 0)) {
    $sec = [math]::Round(((Get-Date) - $t0).TotalSeconds, 1)
    Write-EdOutcome 'target' 'ednavlock nav panel lock destination' 'ok' "$n after $i rows, $sec s" @{ body = $dst.Body }
    "LOCKED $n (Body $($dst.Body)) in $sec s"
    exit 0
  }
}
Write-EdOutcome 'target' 'ednavlock nav panel lock destination' 'fail' "no row matched '$Name' in $MaxRows rows"
"NOT FOUND: no row matched '$Name'. The list may be filtered, or the target is further down: raise -MaxRows."
exit 1
