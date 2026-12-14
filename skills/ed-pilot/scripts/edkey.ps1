<#
Send held keys to Elite Dangerous with scan-code SendInput.
Elite ignores window messages and very short taps, so every key is held (default 100 ms)
and the game window is brought to the front first.

Tokens, run in order:
  action:Name[@ms]   look the action up in the active binds file and press its keyboard bind
                     (Primary first, then Secondary), modifiers included. Example: action:HyperSuperCombination
  action:A+B         hold action A's keys while pressing action B. Example: action:UIFocus+UI_Up
  ctrl+s[@ms]        a raw key with optional modifiers (ctrl, rctrl, shift, rshift, alt, ralt)
  waitNNN            pause NNN ms

  -DryRun   resolve and print what would be pressed, send nothing
Examples:
  edkey.ps1 action:UI_Down action:UI_Select
  edkey.ps1 action:PitchUpButton@1500 wait300 action:HyperSuperCombination
#>
[CmdletBinding(PositionalBinding = $false)]
param([Parameter(Position = 0, ValueFromRemainingArguments = $true)][string[]]$Keys, [int]$HoldMs = 100, [int]$GapMs = 400, [switch]$DryRun)

. (Join-Path $PSScriptRoot 'edloglib.ps1')
trap { if (-not $DryRun) { Write-EdLog 'key-error' (($Keys -join ' ') + ' :: ' + $_.Exception.Message) }; break }

$scan = @{
  q=0x10;w=0x11;e=0x12;r=0x13;t=0x14;y=0x15;u=0x16;i=0x17;o=0x18;p=0x19;a=0x1E;s=0x1F;d=0x20;f=0x21;g=0x22;h=0x23;j=0x24;k=0x25;l=0x26
  z=0x2C;x=0x2D;c=0x2E;v=0x2F;b=0x30;n=0x31;m=0x32
  '1'=0x02;'2'=0x03;'3'=0x04;'4'=0x05;'5'=0x06;'6'=0x07;'7'=0x08;'8'=0x09;'9'=0x0A;'0'=0x0B
  f1=0x3B;f2=0x3C;f3=0x3D;f4=0x3E;f5=0x3F;f6=0x40;f7=0x41;f8=0x42;f9=0x43;f10=0x44;f11=0x57;f12=0x58
  comma=0x33;period=0x34;slash=0x35;semicolon=0x27;apostrophe=0x28;minus=0x0C;equals=0x0D
  leftbracket=0x1A;rightbracket=0x1B;backslash=0x2B;grave=0x29
  space=0x39;enter=0x1C;backspace=0x0E;tab=0x0F;escape=0x01
  shift=0x2A;rshift=0x36;ctrl=0x1D;alt=0x38
  numpad_0=0x52;numpad_1=0x4F;numpad_2=0x50;numpad_3=0x51;numpad_4=0x4B;numpad_5=0x4C;numpad_6=0x4D;numpad_7=0x47;numpad_8=0x48;numpad_9=0x49
  numpad_add=0x4E;numpad_subtract=0x4A;numpad_multiply=0x37;numpad_decimal=0x53
}
$extended = @{ rctrl=0x1D;ralt=0x38;up=0x48;down=0x50;left=0x4B;right=0x4D;home=0x47;end=0x4F;pageup=0x49;pagedown=0x51;insert=0x52;delete=0x53;numpad_enter=0x1C;numpad_divide=0x35 }

# Elite key names (Key_LeftControl) to the names above
$edNames = @{ leftcontrol='ctrl';rightcontrol='rctrl';leftshift='shift';rightshift='rshift';leftalt='alt';rightalt='ralt'
  uparrow='up';downarrow='down';leftarrow='left';rightarrow='right';pageup='pageup';pagedown='pagedown' }
function ConvertFrom-EdKey([string]$k) { $n = $k -replace '^Key_', ''; $n = $n.ToLower(); if ($edNames.ContainsKey($n)) { return $edNames[$n] }; return $n }

function Get-Code([string]$n) {
  if ($extended.ContainsKey($n)) { return ,@([uint16]$extended[$n], $true) }
  if ($scan.ContainsKey($n)) { return ,@([uint16]$scan[$n], $false) }
  throw "unknown key '$n'"
}

$bindsDir = Join-Path $env:LOCALAPPDATA 'Frontier Developments\Elite Dangerous\Options\Bindings'
$script:binds = $null
function Resolve-Action([string]$name) {
  if (-not $script:binds) {
    $preset = (Get-Content (Get-ChildItem $bindsDir -Filter 'StartPreset*.start' | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName -TotalCount 1).Trim()
    $file = Get-ChildItem $bindsDir -Filter "$preset.*.binds" | Sort-Object Name -Descending | Select-Object -First 1
    if (-not $file) { throw "binds file for preset '$preset' not found in $bindsDir" }
    $script:binds = [xml](Get-Content $file.FullName -Raw)
  }
  $node = $script:binds.Root.SelectSingleNode($name)
  if (-not $node) { throw "no action '$name' in the binds file" }
  foreach ($slot in 'Primary', 'Secondary') {
    $b = $node.SelectSingleNode($slot)
    if ($b -and $b.Device -eq 'Keyboard' -and $b.Key) {
      $mods = @($b.SelectNodes('Modifier') | ForEach-Object { ConvertFrom-EdKey $_.Key })
      return (($mods + (ConvertFrom-EdKey $b.Key)) -join '+')
    }
  }
  throw "action '$name' has no keyboard bind. Run edbinds.ps1 -Suggest to find a free key."
}

# Turning through the virtual pad: when the pilot setting pad_turning is on (%LOCALAPPDATA%\EDPilot\settings.json)
# and edpad_server.py answers, a held turn action becomes a full stick deflection for the same time.
$padAxis = @{ YawRightButton = @(1, 0, 0); YawLeftButton = @(-1, 0, 0); PitchUpButton = @(0, 1, 0); PitchDownButton = @(0, -1, 0)
  RollRightButton = @(0, 0, 1); RollLeftButton = @(0, 0, -1) }
function Get-PadOn {
  try {
    $f = Join-Path $(if ($env:ED_PILOT_DATA) { $env:ED_PILOT_DATA } else { Join-Path $env:LOCALAPPDATA 'EDPilot' }) 'settings.json'
    if (-not (Test-Path $f) -or -not (Get-Content $f -Raw | ConvertFrom-Json).pad_turning) { return $false }
    return (Send-Pad 'ping') -eq 'pong'
  } catch { return $false }
}
function Send-Pad([string]$line) {
  $c = New-Object System.Net.Sockets.TcpClient
  try {
    if (-not $c.ConnectAsync('127.0.0.1', 47799).Wait(500)) { return $null }
    $tf = Join-Path $(if ($env:ED_PILOT_DATA) { $env:ED_PILOT_DATA } else { Join-Path $env:LOCALAPPDATA 'EDPilot' }) 'pad_token.txt'
    if (-not (Test-Path $tf)) { return $null }
    $st = $c.GetStream(); $w = New-Object System.IO.StreamWriter($st); $r = New-Object System.IO.StreamReader($st)
    $w.NewLine = "`n"; $w.WriteLine("auth " + (Get-Content $tf -Raw).Trim()); $w.WriteLine($line); $w.Flush(); return $r.ReadLine()
  } finally { $c.Close() }
}
$padOn = $null
$plan = foreach ($t in $Keys) {
  if ($t -match '^wait(\d+)$') { [pscustomobject]@{ Wait = [int]$Matches[1] }; continue }
  $hold = $HoldMs
  if ($t -match '^(.+)@(\d+)$') { $t = $Matches[1]; $hold = [int]$Matches[2] }
  $an = $t -replace '^action:', ''
  if ($t -like 'action:*' -and $padAxis.ContainsKey($an)) {
    if ($null -eq $padOn) { $padOn = Get-PadOn }
    if ($padOn) { $v = $padAxis[$an]; [pscustomobject]@{ Label = "$t=pad"; Pad = "move $($v[0]) $($v[1]) $($v[2]) $hold"; Hold = $hold }; continue }
  }
  $label = $t
  # action:A+B holds A's keys while pressing B (for example action:UIFocus+UI_Up)
  if ($t -like 'action:*') { $t = (($t.Substring(7) -split '\+') | ForEach-Object { Resolve-Action $_ }) -join '+'; $label = "$label=$t" }
  $parts = $t.ToLower() -split '\+'
  [pscustomobject]@{ Label = $label; Mods = @($parts | Select-Object -SkipLast 1); Main = $parts[-1]; Hold = $hold }
}
foreach ($s in $plan) { if ($s.Main -and -not $s.Pad) { Get-Code $s.Main | Out-Null; $s.Mods | ForEach-Object { Get-Code $_ | Out-Null } } }

if ($DryRun) { $plan | ForEach-Object { if ($_.Wait) { "wait $($_.Wait) ms" } else { "$($_.Label) hold $($_.Hold) ms" } }; return }

Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class EdKey {
  [StructLayout(LayoutKind.Sequential)] struct KEYBDINPUT { public ushort wVk; public ushort wScan; public uint dwFlags; public uint time; public IntPtr dwExtraInfo; }
  [StructLayout(LayoutKind.Explicit, Size=40)] struct INPUT { [FieldOffset(0)] public uint type; [FieldOffset(8)] public KEYBDINPUT ki; }
  [DllImport("user32.dll")] static extern uint SendInput(uint n, INPUT[] i, int size);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  public static void Send(ushort scan, bool ext, bool up) {
    var i = new INPUT[1]; i[0].type = 1; i[0].ki.wScan = scan;
    i[0].ki.dwFlags = 0x0008u | (ext ? 0x0001u : 0u) | (up ? 0x0002u : 0u);
    SendInput(1, i, Marshal.SizeOf(typeof(INPUT)));
  }
}
"@

$p = Get-Process EliteDangerous64 -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
if (-not $p) { throw 'Elite Dangerous is not running' }
if ([EdKey]::GetForegroundWindow() -ne $p.MainWindowHandle) { [EdKey]::SetForegroundWindow($p.MainWindowHandle) | Out-Null; Start-Sleep -Milliseconds 300 }
if ([EdKey]::GetForegroundWindow() -ne $p.MainWindowHandle) { throw 'could not bring Elite to the front; nothing sent' }

foreach ($s in $plan) {
  if ($s.Wait) { Start-Sleep -Milliseconds $s.Wait; continue }
  if ($s.Pad) { $r = Send-Pad $s.Pad; if ($r -ne 'ok') { throw "virtual pad did not answer ($r); turn not sent" }; Start-Sleep -Milliseconds $GapMs; continue }
  foreach ($m in $s.Mods) { $c = Get-Code $m; [EdKey]::Send($c[0], $c[1], $false); Start-Sleep -Milliseconds 40 }
  $c = Get-Code $s.Main; [EdKey]::Send($c[0], $c[1], $false); Start-Sleep -Milliseconds $s.Hold; [EdKey]::Send($c[0], $c[1], $true)
  $rev = @($s.Mods); [array]::Reverse($rev); foreach ($m in $rev) { Start-Sleep -Milliseconds 40; $c = Get-Code $m; [EdKey]::Send($c[0], $c[1], $true) }
  Start-Sleep -Milliseconds $GapMs
}
$sent = ($plan | ForEach-Object { if ($_.Wait) { "wait$($_.Wait)" } else { "$($_.Label)@$($_.Hold)" } }) -join ' '
Start-Sleep -Milliseconds 300
Write-EdLog 'key' $sent
"sent: " + $sent
