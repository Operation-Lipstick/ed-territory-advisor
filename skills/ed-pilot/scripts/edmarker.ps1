<#
Centre the on-screen target marker (the light blue ring Elite draws round the locked target) by pitch/yaw pulses.
Works only when the target is in view; use the compass (edlook.ps1) to bring it into view first.
  edmarker.ps1 -Seconds 20             centre and keep centred
  edmarker.ps1 -Seconds 60 -Throttle 75   also hold that throttle while centred
Rates measured 2026-12-05 in supercruise at 30 km/s (Anaconda Mk II, 1280x720): pitch ~157 px/s, yaw ~97 px/s.
Prints one line per reading and logs as 'marker'. Exits early when the ship leaves supercruise.
#>
param([int]$Seconds = 20, [int]$Throttle = -1, [int]$Tol = 18)
$d = $PSScriptRoot
. (Join-Path $d 'edloglib.ps1')
Add-Type -AssemblyName System.Drawing
Add-Type -Namespace EdMk -Name W -MemberDefinition '[DllImport("user32.dll")] public static extern bool ClientToScreen(System.IntPtr h, ref POINT p); public struct POINT { public int X,Y; }' -ErrorAction SilentlyContinue
$statusFile = Join-Path $env:USERPROFILE 'Saved Games\Frontier Developments\Elite Dangerous\Status.json'
$k = Join-Path $d 'edkey.ps1'
$cx = 640; $cy = 360   # client centre (720 tall client)

function Find-Marker {
  $p = Get-Process EliteDangerous64 | Where-Object MainWindowHandle -ne 0 | Select-Object -First 1
  $pt = New-Object EdMk.W+POINT; [EdMk.W]::ClientToScreen($p.MainWindowHandle, [ref]$pt) | Out-Null
  $b = New-Object System.Drawing.Bitmap 1280, 440; $g = [System.Drawing.Graphics]::FromImage($b)
  $g.CopyFromScreen($pt.X, $pt.Y, 0, 0, $b.Size); $g.Dispose()
  $sx = 0; $sy = 0; $n = 0
  for ($y = 90; $y -lt 440; $y += 2) { for ($x = 230; $x -lt 1050; $x += 2) {
    $c = $b.GetPixel($x, $y)
    if ($c.B -gt 170 -and $c.G -gt 150 -and $c.R -lt 170 -and ($c.B - $c.R) -gt 40) { $sx += $x; $sy += $y; $n++ } } }
  $b.Dispose()
  if ($n -lt 12) { return $null }
  [pscustomobject]@{ x = [int]($sx / $n); y = [int]($sy / $n); n = $n }
}

$t0 = Get-Date; $held = $false
while (((Get-Date) - $t0).TotalSeconds -lt $Seconds) {
  $st = Get-Content $statusFile -Raw | ConvertFrom-Json
  if (-not ([int64]$st.Flags -band 16)) { Write-EdLog 'marker' 'left supercruise'; 'LEFT SUPERCRUISE'; return }
  $m = Find-Marker
  if (-not $m) { Write-EdLog 'marker' 'no marker in view'; 'NO MARKER'; if ($Throttle -ge 0) { & $k action:SetSpeedZero | Out-Null }; return }
  $dx = $m.x - $cx; $dy = $m.y - $cy; $keys = @()
  if ([math]::Abs($dy) -gt $Tol) { $ms = [int][math]::Min(900, [math]::Max(60, [math]::Abs($dy) / 157 * 1000 * 0.8)); $keys += $(if ($dy -lt 0) { "action:PitchUpButton@$ms" } else { "action:PitchDownButton@$ms" }) }
  if ([math]::Abs($dx) -gt $Tol) { $ms = [int][math]::Min(900, [math]::Max(60, [math]::Abs($dx) / 97 * 1000 * 0.8)); $keys += $(if ($dx -gt 0) { "action:YawRightButton@$ms" } else { "action:YawLeftButton@$ms" }) }
  $line = "marker x=$($m.x) y=$($m.y) n=$($m.n) dx=$dx dy=$dy -> " + $(if ($keys) { $keys -join ' ' } else { 'hold' })
  Write-EdLog 'marker' $line; $line
  if ($keys) { & $k -GapMs 30 @keys | Out-Null }
  elseif ($Throttle -ge 0 -and -not $held) { & $k "action:SetSpeed$Throttle" | Out-Null; $held = $true }
  Start-Sleep -Milliseconds 350
}
'DONE'
