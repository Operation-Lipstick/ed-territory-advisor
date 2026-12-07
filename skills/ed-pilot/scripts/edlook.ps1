<#
Send optional keys, then save an enlarged crop of the HUD compass (and the target panel) for a visual check.
  edlook.ps1 action:PitchUpButton@1500     press, then capture
  edlook.ps1                               capture only
Prints the PNG path. Filled cyan dot = target ahead, hollow = behind; position on the ring = direction.
Window position comes from the live Elite window, so it survives a restart.
#>
param([Parameter(ValueFromRemainingArguments)][string[]]$Keys)
$d = $PSScriptRoot
if ($Keys) { & (Join-Path $d 'edkey.ps1') @Keys | Out-Null; Start-Sleep -Milliseconds 400 }
Add-Type -AssemblyName System.Drawing
Add-Type -Namespace EdLook -Name W -MemberDefinition '[DllImport("user32.dll")] public static extern bool GetClientRect(System.IntPtr h, out RECT r); [DllImport("user32.dll")] public static extern bool ClientToScreen(System.IntPtr h, ref POINT p); public struct RECT { public int L,T,R,B; } public struct POINT { public int X,Y; }' -ErrorAction SilentlyContinue
$p = Get-Process EliteDangerous64 | Where-Object MainWindowHandle -ne 0 | Select-Object -First 1
$pt = New-Object EdLook.W+POINT; [EdLook.W]::ClientToScreen($p.MainWindowHandle, [ref]$pt) | Out-Null
# compass crop in 1280x720 client coords, plus the target panel bottom-left
$crops = @(@{x=462;y=505;w=60;h=50;s=4}, @{x=95;y=515;w=200;h=60;s=2})
$out = New-Object System.Drawing.Bitmap 400, 320
$g = [System.Drawing.Graphics]::FromImage($out); $g.InterpolationMode = 'NearestNeighbor'; $oy = 0
foreach ($c in $crops) {
  $b = New-Object System.Drawing.Bitmap $c.w, $c.h; $gb = [System.Drawing.Graphics]::FromImage($b)
  $gb.CopyFromScreen($pt.X + $c.x, $pt.Y + $c.y, 0, 0, $b.Size); $gb.Dispose()
  $g.DrawImage($b, 0, $oy, $c.w * $c.s, $c.h * $c.s); $oy += $c.h * $c.s; $b.Dispose()
}
. (Join-Path $d 'edloglib.ps1'); $f = Join-Path (Get-EdShotDir) "look-$(Get-Date -f HHmmss).png"; $out.Save($f); (Resolve-Path $f).Path
