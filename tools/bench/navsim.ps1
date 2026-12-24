param([int]$Seed = 1)
# Simulated ship for ednav.ps1: true turn rates and acceleration differ from the model's guesses, compass
# readings get noise, the clock is virtual. Checks the frame fixes the station and flies the ship inside 7.5 km.
# Run: powershell -File tools/bench/navsim.ps1 -Seed N (NAVDBG=1 prints each leg). Pass mark 12-10: all 8 seeds
# stop within 1.1 km of where the frame says the station is.
$ErrorActionPreference = 'Stop'
$rng = New-Object System.Random $Seed
. (Join-Path $PSScriptRoot '..\..\skills\ed-pilot\scripts\ednav.ps1')
$script:NavFile = Join-Path $env:TEMP 'navsim.json'
$script:Thr = 'zero'
$script:clock = [datetime]'2026-12-10T12:00:00'
function Get-Date { $script:clock }
$script:Truth = @{ pitch = 21.0 + $rng.NextDouble() * 4; yaw = 7.0 + $rng.NextDouble() * 5; accel = 25.0 + $rng.NextDouble() * 20; decel = 40.0; max = 182.0 }
function RandV { VUnit (V3 ($rng.NextDouble() - 0.5) ($rng.NextDouble() - 0.5) ($rng.NextDouble() - 0.5)) }
$script:Ship = @{ pos = (V3 0 0 0); fwd = (V3 1 0 0); right = (V3 0 1 0); up = (V3 0 0 1); v = 0.0 }
# random starting attitude
$k = RandV; $a = $rng.NextDouble() * 6.28; foreach ($n in 'fwd', 'right', 'up') { $script:Ship[$n] = VUnit (VRot $script:Ship[$n] $k $a) }
$script:Stn = VMul (RandV) (9000 + $rng.NextDouble() * 25000)
$script:F0 = $script:Ship.fwd; $script:R0 = $script:Ship.right; $script:U0 = $script:Ship.up
function Step([double]$dt) {
  for ($t = 0; $t -lt $dt; $t += 0.05) {
    $goal = if ($script:Thr -eq 'full') { $script:Truth.max } else { 0.0 }
    if ($script:Ship.v -lt $goal) { $script:Ship.v = [math]::Min($goal, $script:Ship.v + $script:Truth.accel * 0.05) } else { $script:Ship.v = [math]::Max($goal, $script:Ship.v - $script:Truth.decel * 0.05) }
    $script:Ship.pos = VAdd $script:Ship.pos (VMul $script:Ship.fwd ($script:Ship.v * 0.05))
  }
  $script:clock = $script:clock.AddSeconds($dt)
}
function Start-Sleep { param([double]$Seconds, [int]$Milliseconds) if ($Milliseconds) { Step ($Milliseconds / 1000) } else { Step $Seconds } }
function Send-Keys {
  foreach ($x in $args) {
    if ("$x" -match '^action:(\w+)@(\d+)$') {
      $key = $Matches[1]; $ms = [int]$Matches[2]
      if ($key -match 'Pitch|Yaw') {
        $ang = $(if ($key -like 'Pitch*') { $script:Truth.pitch } else { $script:Truth.yaw }) * $ms / 1000 * [math]::PI / 180
        switch ($key) { 'PitchUpButton' { $ax = $script:Ship.right; $ang = -$ang } 'PitchDownButton' { $ax = $script:Ship.right } 'YawRightButton' { $ax = $script:Ship.up } 'YawLeftButton' { $ax = $script:Ship.up; $ang = -$ang } }
        foreach ($n in 'fwd', 'right', 'up') { $script:Ship[$n] = VUnit (VRot $script:Ship[$n] $ax $ang) }
      }
      Step ($ms / 1000)
    }
  }
}
function Set-EdThrottle([string]$To) { if ($script:Thr -eq $To) { return }; if ($script:Nav) { Update-EdNav }; $script:Thr = $To; Step 3.5 }
function Get-EdCompass {
  $d = VUnit (VSub $script:Stn $script:Ship.pos)
  [pscustomobject]@{ found = $true; front = ((VDot $d $script:Ship.fwd) -gt 0); dx = [math]::Round((VDot $d $script:Ship.right) + ($rng.NextDouble() - 0.5) * 0.02, 3); dy = [math]::Round(-(VDot $d $script:Ship.up) + ($rng.NextDouble() - 0.5) * 0.02, 3) }
}
function Get-EdCentreHud { if ((VDot (VUnit (VSub $script:Stn $script:Ship.pos)) $script:Ship.fwd) -gt 0) { 100 } else { 0.0 } }

Start-EdNav 'sim'
$r = Measure-EdNavRates
$ok = Invoke-EdNavFix
$t0 = $script:clock
$out = "seed ${Seed}: true yaw $([math]::Round($script:Truth.yaw,1)) pitch $([math]::Round($script:Truth.pitch,1)) accel $([math]::Round($script:Truth.accel,1)); measured yaw $($r.yaw) pitch $($r.pitch); start $([math]::Round((VLen $script:Stn)/1000,1)) km; fixed $ok"
if ($ok) {
  $errFix = VLen (VSub $script:Nav.target (V3 (VDot $script:Stn $script:F0) (VDot $script:Stn $script:R0) (VDot $script:Stn $script:U0)))
  for ($i = 0; $i -lt 60; $i++) {
    $aim = Get-EdNavAim
    if ($aim.dist_m -lt 7000) { break }
    [void](Invoke-EdNavLeg ([math]::Max(5.0, [math]::Min(40.0, ($aim.dist_m - 6000) / 182))))
    if ($env:NAVDBG) { $tp = V3 (VDot $script:Ship.pos $script:F0) (VDot $script:Ship.pos $script:R0) (VDot $script:Ship.pos $script:U0); $ts = V3 (VDot $script:Stn $script:F0) (VDot $script:Stn $script:R0) (VDot $script:Stn $script:U0)
      Write-Host ("leg {0}: pos err {1:n0} m, tgt err {2:n0} m, model {3:n1} km, true {4:n1} km" -f $i, (VLen (VSub $tp $script:Nav.pos)), (VLen (VSub $ts $script:Nav.target)), ((Get-EdNavAim).dist_m/1000), ((VLen (VSub $script:Stn $script:Ship.pos))/1000)) }
  }
  $aim = Get-EdNavAim
  $true_d = VLen (VSub $script:Stn $script:Ship.pos)
  $out += "; fix error $([math]::Round($errFix/1000,2)) km; stop: model $([math]::Round($aim.dist_m/1000,2)) km, true $([math]::Round($true_d/1000,2)) km after $([math]::Round(($script:clock-$t0).TotalSeconds)) s"
}
$out
