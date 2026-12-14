<#
Put the ship on the system grid: read the distance to every body from the left panel's Navigation tab and
write them to %LOCALAPPDATA%\EDPilot\navdist.json. The dashboard (ed_territory_bodies.fix_from_panel) turns
them into the ship's x, y, z from body 0: each distance is a sphere round a body whose point we know from
its orbit at that moment, and the ship is where four or more spheres meet. Two readings while flying straight
give the ship's velocity, so its heading on the grid, and the course line to the destination is redrawn
from the ship's point to the destination's point on arrival every time.
  edgrid.ps1               open the panel, read it, close it, print the fix
  edgrid.ps1 -Open:$false  the panel is already open (it stays open)
  edgrid.ps1 -X 120 -Y 120 -W 560 -H 480    the panel's list region (client coords, 1280x720)
NOT TESTED IN GAME (2026-12-10). Check on the first run: the region (each run saves its capture to
logs\shots\navpanel-*.png), that OCR keeps each name and distance on one line, and that the list holds the
bodies at all (it is sorted by distance; scroll with UI_Down for more rows if fewer than 4 bodies show).
#>
param([switch]$Open = $true, [int]$X = 120, [int]$Y = 120, [int]$W = 560, [int]$H = 480, [double]$Scale = 2)
$d = $PSScriptRoot
. (Join-Path $d 'edocr.ps1') -Load
. (Join-Path $d 'edloglib.ps1')
function Key([string[]]$k) { & (Join-Path $d 'edkey.ps1') @k -GapMs 150 | Out-Null }
$jdir = Join-Path $env:USERPROFILE 'Saved Games\Frontier Developments\Elite Dangerous'

# The system we are in, from the newest journal (its address ties the reading to the bodies store).
$addr = $null
$jf = Get-ChildItem $jdir -Filter 'Journal.*.log' | Sort-Object LastWriteTime -Descending | Select-Object -First 1
if ($jf) {
  foreach ($ln in [System.Linq.Enumerable]::Reverse([string[]](Get-Content $jf.FullName))) {
    if ($ln -match '"SystemAddress":(\d+)') { $addr = [int64]$Matches[1]; break }
  }
}
if (-not $addr) { 'No SystemAddress in the journal yet.'; exit 1 }

if ($Open) {
  Key 'action:FocusLeftPanel'; Start-Sleep -Milliseconds 900
  # The panel reopens on its last tab: move to Navigation (the other tabs show filled orange).
  for ($i = 0; $i -lt 4 -and (Get-EdLeftTab) -ne 'nav'; $i++) { Key 'action:CycleNextPanel'; Start-Sleep -Milliseconds 700 }
}
$t = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() / 1000.0
$text = Read-EdText -X $X -Y $Y -W $W -H $H -Scale $Scale
try {
  $shots = Join-Path $env:LOCALAPPDATA 'EDPilot\logs\shots'; New-Item -ItemType Directory -Force $shots | Out-Null
  $p = Get-Process EliteDangerous64 | Where-Object MainWindowHandle -ne 0 | Select-Object -First 1
  $pt = New-Object EdOcr.W+POINT; [EdOcr.W]::ClientToScreen($p.MainWindowHandle, [ref]$pt) | Out-Null
  $b = New-Object System.Drawing.Bitmap $W, $H; $g = [System.Drawing.Graphics]::FromImage($b)
  $g.CopyFromScreen($pt.X + $X, $pt.Y + $Y, 0, 0, $b.Size); $g.Dispose()
  $b.Save((Join-Path $shots ("navpanel-{0:HHmmss}.png" -f (Get-Date)))); $b.Dispose()
} catch { }
if ($Open) { Key 'action:UI_Back' }

# Each OCR line: a name, then a number and unit (LS, AU, KM, M).
$rows = @()
foreach ($line in ($text -split ' \| ')) {
  if ($line -match '^(.*?[A-Za-z0-9].*?)\s+([0-9][0-9,.]*\s*(?:LS|Ls|ls|AU|au|KM|km|Km|M|m))\b') {
    $rows += [pscustomobject]@{ name = $Matches[1].Trim(); text = $Matches[2].Trim() }
  }
}
# Near a planet, Status.json gives one exact distance: the body's radius plus the altitude (the dashboard adds
# the radius it knows; the altitude is recorded here as read).
$out_body = $null
try {
  $st = Get-Content (Join-Path $jdir 'Status.json') -Raw | ConvertFrom-Json
  if (($st.Flags -band (1 -shl 21)) -and $null -ne $st.Altitude) { $out_alt = [double]$st.Altitude; $out_body = $st.BodyName }
} catch { }
$nd = [ordered]@{ time = $t; address = $addr; rows = $rows; ocr = $text }
if ($out_body) { $nd.altitude_m = $out_alt; $nd.altitude_body = $out_body }
$f = Join-Path $env:LOCALAPPDATA 'EDPilot\navdist.json'
($nd | ConvertTo-Json -Depth 4) | Set-Content $f -Encoding UTF8
"read $($rows.Count) rows with distances"
foreach ($r in $rows) { "  $($r.name): $($r.text)" }
if ($rows.Count -lt 4) {
  Write-EdOutcome 'grid' 'edgrid nav panel distances' 'fail' "$($rows.Count) rows read; OCR: $text"
  'Fewer than 4 distances: the ship cannot be placed. Check the saved navpanel capture and the -X -Y -W -H region.'
  exit 1
}
Write-EdOutcome 'grid' 'edgrid nav panel distances' 'ok' "$($rows.Count) rows"
