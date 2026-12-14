<#
Trip frame: our own static coordinate system for flying in normal space inside a system, plotted at the
start of each approach. Dot-sourced by edflylib.ps1.

The game writes no ship position or attitude away from planets, so we keep them ourselves:
  frame     origin = where the ship is when the approach starts; axes = the ship's attitude then
            (x forward, y right, z up). It never moves.
  attitude  the ship's forward, right and up axes in the frame, turned by every pitch or yaw we send
            (rate x hold time), and corrected on every compass reading once the target is known.
  position  added up from speed x direction every update. Speed comes from the throttle we set and a
            simple acceleration model (we set every throttle change, so we know the throttle).
  target    fixed from compass bearings: each reading gives the direction to it from a known point; two
            from points apart give its place (the nearest point between the two lines).
The compass dot gives the direction exactly: dx = component along the ship's right axis, dy = along its
down axis, filled dot in front, hollow behind (forward = +/- sqrt(1 - dx^2 - dy^2)).

Constants are measured where it says so; the rest are first guesses that Measure-EdNavRates and the
docking answers correct. The state is written to %LOCALAPPDATA%\EDPilot\nav.json for the dashboard.
#>

# Measured 12-10 (Anaconda, zero throttle): pitch 180 degrees in 7.8 s. Yaw not measured yet: about a third
# of pitch is typical; Measure-EdNavRates replaces both from compass readings.
$script:NavRate = @{ pitch = 23.0; yaw = 8.0 }      # degrees per second of key hold
# Measured 12-10: full ahead reads about 182 m/s on the HUD. Acceleration not measured: a first guess.
$script:NavSpeed = @{ max = 182.0; accel = 35.0; decel = 45.0 }
$script:Nav = $null
$script:NavFile = Join-Path $env:LOCALAPPDATA 'EDPilot\nav.json'

function V3($x, $y, $z) { ,@([double]$x, [double]$y, [double]$z) }
function VAdd($a, $b) { V3 ($a[0] + $b[0]) ($a[1] + $b[1]) ($a[2] + $b[2]) }
function VSub($a, $b) { V3 ($a[0] - $b[0]) ($a[1] - $b[1]) ($a[2] - $b[2]) }
function VMul($a, [double]$k) { V3 ($a[0] * $k) ($a[1] * $k) ($a[2] * $k) }
function VDot($a, $b) { $a[0] * $b[0] + $a[1] * $b[1] + $a[2] * $b[2] }
function VCross($a, $b) { V3 ($a[1] * $b[2] - $a[2] * $b[1]) ($a[2] * $b[0] - $a[0] * $b[2]) ($a[0] * $b[1] - $a[1] * $b[0]) }
function VLen($a) { [math]::Sqrt((VDot $a $a)) }
function VUnit($a) { $l = VLen $a; if ($l -lt 1e-12) { return (V3 0 0 0) }; VMul $a (1 / $l) }
# Rotate v about unit axis k by angle (radians), Rodrigues.
function VRot($v, $k, [double]$ang) {
  $c = [math]::Cos($ang); $s = [math]::Sin($ang)
  VAdd (VAdd (VMul $v $c) (VMul (VCross $k $v) $s)) (VMul $k ((VDot $k $v) * (1 - $c)))
}

# The compass reading as a unit vector in the ship's own axes (forward, right, up), or $null.
function Get-EdBearingShip {
  $c = Get-EdCompass
  if (-not $c.found) { return $null }
  $dx = [math]::Max(-1.0, [math]::Min(1.0, [double]$c.dx)); $dy = [math]::Max(-1.0, [math]::Min(1.0, [double]$c.dy))
  $f = [math]::Sqrt([math]::Max(0.0, 1 - $dx * $dx - $dy * $dy))
  # Near the centre the compass cannot tell filled from hollow (12-10); the station label on screen can.
  $front = if ([math]::Abs($dx) -lt 0.12 -and [math]::Abs($dy) -lt 0.12) { (Get-EdCentreHud) -ge 30 } else { [bool]$c.front }
  if (-not $front) { $f = -$f }
  V3 $f $dx (-$dy)
}
function ShipToFrame($v) { VAdd (VAdd (VMul $script:Nav.fwd $v[0]) (VMul $script:Nav.right $v[1])) (VMul $script:Nav.up $v[2]) }
function FrameToShip($v) { V3 (VDot $v $script:Nav.fwd) (VDot $v $script:Nav.right) (VDot $v $script:Nav.up) }

function Save-EdNav {
  if (-not $script:Nav) { return }
  $n = $script:Nav
  $o = [ordered]@{ time = (Get-Date).ToUniversalTime().ToString('o'); trip = $n.trip; frame = 'origin: ship at the start; x forward, y right, z up of the ship then; metres'
    pos = $n.pos; fwd = $n.fwd; speed_ms = [math]::Round($n.speed, 1); throttle = $script:Thr
    target = $n.target; target_m = $(if ($n.target) { [math]::Round((VLen (VSub $n.target $n.pos))) } else { $null })
    bearings = $n.bearings.Count; path = $n.path }
  try { New-Item -ItemType Directory -Force (Split-Path $script:NavFile) | Out-Null; $o | ConvertTo-Json -Depth 5 -Compress | Set-Content -Encoding utf8 $script:NavFile } catch { }
}

# Plot the frame here and now. $Trip names it (the destination).
function Start-EdNav([string]$Trip) {
  $script:Nav = @{ trip = $Trip; pos = (V3 0 0 0); fwd = (V3 1 0 0); right = (V3 0 1 0); up = (V3 0 0 1)
    speed = 0.0; t = (Get-Date); target = $null; bearings = New-Object System.Collections.ArrayList; path = New-Object System.Collections.ArrayList }
  if ($script:Thr -eq 'full') { $script:Nav.speed = $script:NavSpeed.max }
  [void]$script:Nav.path.Add(@(0, 0, 0))
  Save-EdNav
}

# Move the ship along its forward axis for the time since the last update, at the modelled speed.
function Update-EdNav {
  $n = $script:Nav; if (-not $n) { return }
  $now = Get-Date; $dt = ($now - $n.t).TotalSeconds; $n.t = $now
  $goal = if ($script:Thr -eq 'full') { $script:NavSpeed.max } elseif ($script:Thr -eq 'zero') { 0.0 } else { $n.speed }
  $v0 = $n.speed
  $rate = if ($goal -gt $v0) { $script:NavSpeed.accel } else { $script:NavSpeed.decel }
  $tReach = [math]::Abs($goal - $v0) / $rate
  # distance = ramp part + steady part
  if ($dt -le $tReach) { $v1 = $v0 + [math]::Sign($goal - $v0) * $rate * $dt; $d = ($v0 + $v1) / 2 * $dt }
  else { $v1 = $goal; $d = ($v0 + $goal) / 2 * $tReach + $goal * ($dt - $tReach) }
  $n.speed = $v1
  if ($d -gt 0) {
    $n.pos = VAdd $n.pos (VMul $n.fwd $d)
    $last = $n.path[$n.path.Count - 1]
    if ((VLen (VSub $n.pos $last)) -gt 200) { [void]$n.path.Add($n.pos) }
  }
  Save-EdNav
}

# Turn by holding a key, and turn the frame by the same angle. The angle is measured, not assumed: the
# compass bearing to the target is read before and after, and a yaw swings it in the ship's forward-right
# plane by exactly the yaw angle (a pitch in the forward-up plane). Rate x time is used only when the target
# lies too close to the turn axis to measure; each measured turn also updates the rate.
function Invoke-EdNavTurn([ValidateSet('PitchUpButton', 'PitchDownButton', 'YawRightButton', 'YawLeftButton')][string]$Key, [int]$Ms) {
  Update-EdNav
  $isPitch = $Key -like 'Pitch*'; $j = if ($isPitch) { 2 } else { 1 }
  $b0 = Get-EdBearingShip
  Send-Keys "action:$Key@$Ms"
  Start-Sleep -Milliseconds 300
  $b1 = Get-EdBearingShip
  $rateKey = if ($isPitch) { 'pitch' } else { 'yaw' }
  $deg = $script:NavRate[$rateKey] * $Ms / 1000
  # The compass shows only the sideways parts of the bearing; the forward part is worked out from them, so it is
  # exact near the nose and poor far from it. Measure only when both readings are within 60 degrees of the nose.
  if ($b0 -and $b1 -and $b0[0] -gt 0.5 -and $b1[0] -gt 0.5 -and [math]::Sqrt($b0[0] * $b0[0] + $b0[$j] * $b0[$j]) -gt 0.5 -and [math]::Sqrt($b1[0] * $b1[0] + $b1[$j] * $b1[$j]) -gt 0.5) {
    $d = [math]::Abs([math]::Atan2($b1[$j], $b1[0]) - [math]::Atan2($b0[$j], $b0[0])) * 180 / [math]::PI
    if ($d -gt 180) { $d = 360 - $d }
    # A turn past 180 degrees reads short (the bearing wraps); only trust readings under 170.
    if ($d -lt 170 -and $Ms -ge 150) { $deg = $d; $script:NavRate[$rateKey] = [math]::Round(0.7 * $script:NavRate[$rateKey] + 0.3 * ($d * 1000 / $Ms), 2) }
  }
  $n = $script:Nav; if (-not $n) { return }
  $ang = $deg * [math]::PI / 180
  switch ($Key) {
    # forward x right = up (right-handed). About up by +a turns forward toward right; about right by -a
    # turns forward toward up.
    'PitchUpButton'   { $ax = $n.right; $ang = -$ang }
    'PitchDownButton' { $ax = $n.right; $ang = $ang }
    'YawRightButton'  { $ax = $n.up;    $ang = $ang }
    'YawLeftButton'   { $ax = $n.up;    $ang = -$ang }
  }
  $n.fwd = VUnit (VRot $n.fwd $ax $ang); $n.right = VUnit (VRot $n.right $ax $ang); $n.up = VUnit (VRot $n.up $ax $ang)
  Update-EdNav
}

# Take a compass bearing at the current position. Each one is a line from the ship toward the target; the
# target is the point nearest all of them (least squares), once two lines cross at more than 2 degrees.
function Add-EdNavBearing {
  Update-EdNav
  $b = Get-EdBearingShip
  if (-not $b) { return $null }
  $n = $script:Nav
  [void]$n.bearings.Add(@{ p = $n.pos; d = (VUnit (ShipToFrame $b)) })
  $r = Update-EdNavTarget
  Save-EdNav
  $r
}
# Nearest point to all bearing lines: solve (sum of (I - d d^T)) x = sum of (I - d d^T) p.
function Update-EdNavTarget {
  $n = $script:Nav
  if ($n.bearings.Count -lt 2) { return 'bearing' }
  $spread = 0.0
  foreach ($q in $n.bearings) { $c = VDot $q.d $n.bearings[0].d; $spread = [math]::Max($spread, 1 - $c * $c) }
  if ($spread -lt [math]::Pow([math]::Sin(2 * [math]::PI / 180), 2)) { return 'bearing' }
  $A = @(@(0.0, 0.0, 0.0), @(0.0, 0.0, 0.0), @(0.0, 0.0, 0.0)); $v = @(0.0, 0.0, 0.0)
  foreach ($q in $n.bearings) {
    for ($r = 0; $r -lt 3; $r++) { for ($c = 0; $c -lt 3; $c++) {
      $m = $(if ($r -eq $c) { 1.0 } else { 0.0 }) - $q.d[$r] * $q.d[$c]
      $A[$r][$c] += $m; $v[$r] += $m * $q.p[$c] } }
  }
  $det = $A[0][0] * ($A[1][1] * $A[2][2] - $A[1][2] * $A[2][1]) - $A[0][1] * ($A[1][0] * $A[2][2] - $A[1][2] * $A[2][0]) + $A[0][2] * ($A[1][0] * $A[2][1] - $A[1][1] * $A[2][0])
  if ([math]::Abs($det) -lt 1e-9) { return 'bearing' }
  $x = @(0.0, 0.0, 0.0)
  for ($k = 0; $k -lt 3; $k++) {
    $M = @(@($A[0][0], $A[0][1], $A[0][2]), @($A[1][0], $A[1][1], $A[1][2]), @($A[2][0], $A[2][1], $A[2][2]))
    for ($r = 0; $r -lt 3; $r++) { $M[$r][$k] = $v[$r] }
    $x[$k] = ($M[0][0] * ($M[1][1] * $M[2][2] - $M[1][2] * $M[2][1]) - $M[0][1] * ($M[1][0] * $M[2][2] - $M[1][2] * $M[2][0]) + $M[0][2] * ($M[1][0] * $M[2][1] - $M[1][1] * $M[2][0])) / $det
  }
  # The target must lie ahead along the lines, not behind where they were taken.
  $q = $n.bearings[$n.bearings.Count - 1]
  if ((VDot (VSub (V3 $x[0] $x[1] $x[2]) $q.p) $q.d) -le 0) { return 'bearing' }
  $was = $n.target; $n.target = V3 $x[0] $x[1] $x[2]
  if ($was) { 'refined' } else { 'fixed' }
}

# Where the target is from the ship now: in the ship's axes, and the distance in metres. $null before it is fixed.
function Get-EdNavAim {
  Update-EdNav
  $n = $script:Nav
  if (-not $n -or -not $n.target) { return $null }
  $rel = VSub $n.target $n.pos
  $s = FrameToShip (VUnit $rel)
  $deg = [math]::Acos([math]::Max(-1.0, [math]::Min(1.0, $s[0]))) * 180 / [math]::PI
  [pscustomobject]@{ dist_m = (VLen $rel); off_deg = $deg; right = $s[1]; up = $s[2]; ahead = ($deg -lt 6) }
}

# Turn the nose onto the target by the compass: the bearing gives the exact yaw and pitch angles, the turns
# are held for angle / rate, and the frame turns with them. Ends within 3 degrees, or after 8 tries.
function Invoke-EdNavFace {
  for ($i = 0; $i -lt 8; $i++) {
    $b = Get-EdBearingShip
    if (-not $b) { return $false }
    $off = [math]::Acos([math]::Max(-1.0, [math]::Min(1.0, $b[0]))) * 180 / [math]::PI
    if ($off -lt 3) { return $true }
    if ($b[0] -lt 0) { Invoke-EdNavTurn 'PitchUpButton' ([int](1000 * 150 / $script:NavRate.pitch)); Start-Sleep -Milliseconds 400; continue }
    $pitch = [math]::Atan2($b[2], $b[0]) * 180 / [math]::PI
    $yaw = [math]::Atan2($b[1], [math]::Sqrt($b[0] * $b[0] + $b[2] * $b[2])) * 180 / [math]::PI
    if ([math]::Abs($pitch) -gt 1) { Invoke-EdNavTurn $(if ($pitch -gt 0) { 'PitchUpButton' } else { 'PitchDownButton' }) ([int][math]::Max(100.0, 1000 * [math]::Abs($pitch) / $script:NavRate.pitch)) }
    if ([math]::Abs($yaw) -gt 1) { Invoke-EdNavTurn $(if ($yaw -gt 0) { 'YawRightButton' } else { 'YawLeftButton' }) ([int][math]::Max(100.0, 1000 * [math]::Abs($yaw) / $script:NavRate.yaw)) }
    Start-Sleep -Milliseconds 400
  }
  $false
}

# Fix the target: put it 45 degrees off the nose (flying then crosses the line of sight at half speed, and the
# compass still reads it well), fly straight for $FlySec taking a bearing every 5 s, and fit the point nearest
# all the lines. Repeats on the other side if the lines do not yet cross enough.
function Invoke-EdNavFix([int]$FlySec = 40) {
  for ($try = 0; $try -lt 3 -and -not $script:Nav.target; $try++) {
    Set-EdThrottle zero; Start-Sleep -Seconds 2
    $b = Get-EdBearingShip
    if (-not $b) { return $false }
    if ($b[0] -lt 0) { Invoke-EdNavTurn 'PitchUpButton' ([int](1000 * 150 / $script:NavRate.pitch)); Start-Sleep -Milliseconds 400; $b = Get-EdBearingShip; if (-not $b) { return $false } }
    $az = [math]::Atan2($b[1], $b[0]) * 180 / [math]::PI
    $turn = if ($az -ge 0) { $az - 45 } else { $az + 45 }
    if ([math]::Abs($turn) -gt 5) { Invoke-EdNavTurn $(if ($turn -gt 0) { 'YawRightButton' } else { 'YawLeftButton' }) ([int](1000 * [math]::Abs($turn) / $script:NavRate.yaw)); Start-Sleep -Milliseconds 400 }
    [void](Add-EdNavBearing)
    Set-EdThrottle full
    for ($t = 0; $t -lt $FlySec; $t += 5) { Start-Sleep -Seconds 5; [void](Add-EdNavBearing) }
  }
  Set-EdThrottle zero
  [bool]$script:Nav.target
}

# One approach leg: face the target, turn $Offset degrees to one side (alternating each leg so the ship weaves
# about the line), fly $Sec seconds at full ahead taking a bearing every 5 s. Weaving keeps the line of sight
# moving, so every leg sharpens the target's place; flying straight at it would add no range information.
function Invoke-EdNavLeg([double]$Sec, [double]$Offset = 20) {
  Set-EdThrottle zero; Start-Sleep -Seconds 2
  if (-not (Invoke-EdNavFace)) { return $false }
  if (-not $script:Nav.ContainsKey('side')) { $script:Nav.side = 1 }
  $script:Nav.side = -$script:Nav.side
  if ($Offset -gt 0) { Invoke-EdNavTurn $(if ($script:Nav.side -gt 0) { 'YawRightButton' } else { 'YawLeftButton' }) ([int](1000 * $Offset / $script:NavRate.yaw)); Start-Sleep -Milliseconds 300 }
  Set-EdThrottle full
  for ($t = 0; $t -lt $Sec; $t += 5) { Start-Sleep -Seconds ([math]::Min(5.0, $Sec - $t)); [void](Add-EdNavBearing) }
  $true
}

# Calibrate the turn rates from the compass, at zero throttle (where every turn is made). Face the target first:
# near the nose the compass reads it precisely. Then three short turns each way per axis, each measured by how
# far the bearing swung, back and forth so the ship ends where it started. Returns the rates.
function Measure-EdNavRates([int]$Ms = 1500) {
  Set-EdThrottle zero; Start-Sleep -Seconds 2
  [void](Invoke-EdNavFace)
  foreach ($pair in @(@('YawRightButton', 'yaw', 'YawLeftButton', 1), @('PitchUpButton', 'pitch', 'PitchDownButton', 2))) {
    $got = @()
    for ($k = 0; $k -lt 3; $k++) {
      foreach ($key in $pair[0], $pair[2]) {
        $b0 = Get-EdBearingShip; Send-Keys "action:$key@$Ms"; Start-Sleep -Milliseconds 300; $b1 = Get-EdBearingShip
        if (-not $b0 -or -not $b1 -or $b0[0] -lt 0.5 -or $b1[0] -lt 0.5) { continue }
        $j = $pair[3]
        $d = [math]::Abs([math]::Atan2($b1[$j], $b1[0]) - [math]::Atan2($b0[$j], $b0[0])) * 180 / [math]::PI
        if ($d -gt 0.5) { $got += $d * 1000 / $Ms }
      }
    }
    if ($got.Count) { $script:NavRate[$pair[1]] = [math]::Round((($got | Measure-Object -Average).Average), 2) }
  }
  $script:NavRate
}
