<#
Mouse click or hold in the Elite client (1280x720 client coords). For the galaxy map only: in flight the mouse swings the view.
  edmouse.ps1 600 84            click
  edmouse.ps1 640 352 -Hold 3000   hold the left button (plots a route on a selected system marker)
  edmouse.ps1 600 84 -Text "Shinrarta Dezhra" -Enter   click, type, press Enter
#>
param([int]$X, [int]$Y, [int]$Hold = 0, [string]$Text, [switch]$Enter)
Add-Type -Namespace EdMouse -Name M -MemberDefinition '[DllImport("user32.dll")] public static extern bool SetCursorPos(int x,int y); [DllImport("user32.dll")] public static extern void mouse_event(int f,int x,int y,int d,int e); [DllImport("user32.dll")] public static extern bool ClientToScreen(System.IntPtr h, ref POINT p); [DllImport("user32.dll")] public static extern bool SetForegroundWindow(System.IntPtr h); public struct POINT { public int X,Y; }' -ErrorAction SilentlyContinue
$sf = Join-Path $env:USERPROFILE 'Saved Games\Frontier Developments\Elite Dangerous\Status.json'
$gui = [int](Get-Content $sf -Raw | ConvertFrom-Json).GuiFocus
# mouse head look is on: in the cockpit a click or move swings the view (12-06: a turned view hid the star and the ship flew into it)
if ($gui -notin 6, 7) { throw "edmouse is for the galaxy or system map only (GuiFocus is $gui). Use edkey.ps1 in the cockpit." }
$hw = (Get-Process EliteDangerous64).MainWindowHandle
[EdMouse.M]::SetForegroundWindow($hw) | Out-Null
$p = New-Object EdMouse.M+POINT; $p.X = $X; $p.Y = $Y
[EdMouse.M]::ClientToScreen($hw, [ref]$p) | Out-Null
[EdMouse.M]::SetCursorPos($p.X, $p.Y) | Out-Null; Start-Sleep -Milliseconds 150
[EdMouse.M]::mouse_event(2, 0, 0, 0, 0)
Start-Sleep -Milliseconds ([Math]::Max(80, $Hold))
[EdMouse.M]::mouse_event(4, 0, 0, 0, 0)
if ($Text) {
  Start-Sleep -Milliseconds 400; Add-Type -AssemblyName System.Windows.Forms
  [System.Windows.Forms.SendKeys]::SendWait($Text)
  if ($Enter) { Start-Sleep -Milliseconds 300; [System.Windows.Forms.SendKeys]::SendWait('{ENTER}') }
}
. (Join-Path $PSScriptRoot 'edloglib.ps1'); Write-EdLog 'mouse' "($X,$Y) hold $Hold text '$Text'"
"mouse ($X,$Y) hold $Hold. Press action:HeadLookReset after closing the map."
