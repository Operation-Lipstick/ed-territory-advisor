<#
Watch the player fly, without sending any input, so the pilot can learn from how they do it.
Records Status.json changes (flags, GUI, pips, fuel, destination), new journal events, and a small
screenshot of the Elite window every few seconds while Elite is in front. It does not read the keyboard.
  edwatch.ps1 -Minutes 45 -ShotEvery 2
Output: %LOCALAPPDATA%\EDPilot\watch\<date-time>\ with watch.log and shots\*.jpg.
Stop early by creating a file named "stop" in that folder, or when the time runs out.
#>
param([int]$Minutes = 45, [double]$ShotEvery = 2, [int]$Width = 640)
. (Join-Path $PSScriptRoot 'edloglib.ps1')
Add-Type -AssemblyName System.Drawing
Add-Type @'
using System; using System.Runtime.InteropServices;
public static class EdWatchWin {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X, Y; }
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern bool GetClientRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool ClientToScreen(IntPtr h, ref POINT p);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
}
'@

$dir = Join-Path $script:EdDataDir ('watch\' + (Get-Date -Format 'yyyy-MM-dd_HHmmss'))
$shots = Join-Path $dir 'shots'
New-Item -ItemType Directory -Force $shots | Out-Null
$log = Join-Path $dir 'watch.log'
function W([string]$kind, [string]$text) { "{0}`t{1}`t{2}" -f (Get-Date -Format 'HH:mm:ss.fff'), $kind, $text | Add-Content -Path $log -Encoding utf8 }

$flagNames = @{ 0='Docked';1='Landed';2='GearDown';3='ShieldsUp';4='Supercruise';5='FAOff';6='Hardpoints';7='InWing';8='Lights';9='CargoScoop';10='SilentRunning';11='Scooping';16='MassLocked';17='FsdCharging';18='FsdCooldown';19='LowFuel';20='Overheating';21='LowHealth';22='InDanger';23='Interdicted';24='InMainShip';25='InFighter';26='InSRV';27='HudAnalysis';28='NightVision';30='FsdJump';31='SrvHighBeam' }
function Decode([int64]$f) { ($flagNames.Keys | Sort-Object | Where-Object { $f -band ([int64]1 -shl $_) } | ForEach-Object { $flagNames[$_] }) -join ',' }

$sf = Join-Path $script:EdDir 'Status.json'
$jf = Get-ChildItem (Join-Path $script:EdDir 'Journal.*.log') | Sort-Object LastWriteTime | Select-Object -Last 1
$jpos = (Get-Item $jf.FullName).Length
$elite = Get-Process EliteDangerous64 -ErrorAction SilentlyContinue | Select-Object -First 1
$jpeg = [System.Drawing.Imaging.ImageCodecInfo]::GetImageEncoders() | Where-Object { $_.MimeType -eq 'image/jpeg' }
$ep = New-Object System.Drawing.Imaging.EncoderParameters 1
$ep.Param[0] = New-Object System.Drawing.Imaging.EncoderParameter ([System.Drawing.Imaging.Encoder]::Quality), 70L

W 'start' "minutes=$Minutes shot_every=$ShotEvery journal=$($jf.Name)"
"watching: $dir"
$prev = ''; $lastShot = [datetime]::MinValue; $t0 = Get-Date
while (((Get-Date) - $t0).TotalMinutes -lt $Minutes) {
  if (Test-Path (Join-Path $dir 'stop')) { W 'stop' 'stop file'; break }
  # status
  try {
    $s = Get-Content $sf -Raw | ConvertFrom-Json
    $line = "flags={0} gui={1} pips={2} fuel={3:N1} dest={4} legal={5}" -f (Decode ([int64]$s.Flags)), $s.GuiFocus, ($s.Pips -join '/'), $s.Fuel.FuelMain, $s.Destination.Name, $s.LegalState
    if ($s.Flags -ne 0 -and $line -ne $prev) { W 'status' $line; $prev = $line }
  } catch {}
  # journal (follows a new journal file too)
  $nj = Get-ChildItem (Join-Path $script:EdDir 'Journal.*.log') | Sort-Object LastWriteTime | Select-Object -Last 1
  if ($nj.FullName -ne $jf.FullName) { $jf = $nj; $jpos = 0 }
  $len = (Get-Item $jf.FullName).Length
  if ($len -gt $jpos) {
    $fs = [IO.File]::Open($jf.FullName, 'Open', 'Read', 'ReadWrite'); $fs.Position = $jpos
    $sr = New-Object IO.StreamReader $fs; $txt = $sr.ReadToEnd(); $sr.Close(); $jpos = $len
    foreach ($l in ($txt -split "`n")) { if ($l.Trim()) { W 'journal' $l.Trim() } }
  }
  # screenshot of the Elite client area, only while Elite is the front window
  if (((Get-Date) - $lastShot).TotalSeconds -ge $ShotEvery -and $elite) {
    $h = [EdWatchWin]::GetForegroundWindow(); $fpid = 0; [EdWatchWin]::GetWindowThreadProcessId($h, [ref]$fpid) | Out-Null
    if ($fpid -eq $elite.Id) {
      $r = New-Object EdWatchWin+RECT; [EdWatchWin]::GetClientRect($h, [ref]$r) | Out-Null
      $p = New-Object EdWatchWin+POINT; [EdWatchWin]::ClientToScreen($h, [ref]$p) | Out-Null
      $cw = $r.R - $r.L; $ch = $r.B - $r.T
      if ($cw -gt 0 -and $ch -gt 0) {
        $full = New-Object System.Drawing.Bitmap $cw, $ch
        $g = [System.Drawing.Graphics]::FromImage($full); $g.CopyFromScreen($p.X, $p.Y, 0, 0, $full.Size); $g.Dispose()
        $hgt = [int]($ch * $Width / $cw)
        $small = New-Object System.Drawing.Bitmap $full, $Width, $hgt
        $name = (Get-Date -Format 'HHmmss_ff') + '.jpg'
        $small.Save((Join-Path $shots $name), $jpeg, $ep); $small.Dispose(); $full.Dispose()
      }
    }
    $lastShot = Get-Date
  }
  Start-Sleep -Milliseconds 250
}
W 'end' 'done'
"done: $dir"
