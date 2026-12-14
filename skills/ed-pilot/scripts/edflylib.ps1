<#
Shared flying steps for edgoto.ps1 and edtour.ps1: launch, lock an in-system destination, fly to it with
supercruise assist at the normal blue-zone throttle, and ask for docking. Dot-source it:
  . (Join-Path $PSScriptRoot 'edflylib.ps1')
Every step checks the result in Status.json or the journal and throws "STOPPED: <why>" when it fails or
when the player takes over (a screen other than the cockpit, or a destination this script did not lock).
The ship is pointed by the system grid, not the compass (the player, 12-10): fly forward, read the Navigation
panel's distances, and the change in the ship's x, y, z against the moving bodies is its heading; turn to the
destination's coordinates (Invoke-EdGridAlign), then switch the assist on from the destination's dialog (second
button). After that no step sends pitch, yaw, roll or throttle while the assist flies: steering input takes the
ship off the assist.
Throttle presets are sent as timed W/S holds (see Key).

Status.json Flags used: 0 docked, 1 landed, 2 gear down, 4 supercruise, 6 hardpoints out, 9 cargo scoop out,
16 FSD mass locked.
#>
. (Join-Path $PSScriptRoot 'edloglib.ps1')
$script:FlyDir = $PSScriptRoot
$script:EdJournalDir = Join-Path $env:USERPROFILE 'Saved Games\Frontier Developments\Elite Dangerous'
$script:EdStatusFile = Join-Path $script:EdJournalDir 'Status.json'
if (-not $script:FlyTag) { $script:FlyTag = 'fly' }

function Say($t) { $line = "$(Get-Date -f HH:mm:ss) $t"; Write-Output $line; Write-EdLog $script:FlyTag $t }
# Throttle. The SetSpeed preset keys (F1 to F4, X) did nothing in the game on 2026-12-10, so the throttle is
# moved by holding W or S, timed (measured 12-10 on the Anaconda): zero to full ahead W 3.5 s, full ahead to
# zero S 3.5 s, full reverse to zero W 2.5 s. Holding S does NOT stop at zero, it carries on into reverse (that
# flew the ship backwards), so S is only ever held from a known full ahead; from an unknown setting the way to
# zero is S 6 s to full reverse (a hard end) then W 2.5 s. W past full stays at full.
# $script:Thr remembers the setting: zero, full, part or unknown.
$script:Thr = 'unknown'
function Send-Keys { if ($args.Count) { & (Join-Path $script:FlyDir 'edkey.ps1') @args | Out-Null } }
# The throttle step from the binds file (ThrottleIncrement): 0.1 means each W or S press moves it 10%
# (the player's setting since 12-10), 0 means continuous while held. Read once per run.
function Get-EdThrottleStep {
  if ($null -ne $script:ThrStep) { return $script:ThrStep }
  $script:ThrStep = 0.0
  try {
    $f = Join-Path $env:LOCALAPPDATA 'Frontier Developments\Elite Dangerous\Options\Bindings\Custom.4.2.binds'
    $m = [regex]::Match((Get-Content $f -Raw), '<ThrottleIncrement Value="([0-9.]+)"')
    if ($m.Success) { $script:ThrStep = [double]$m.Groups[1].Value }
  } catch { }
  $script:ThrStep
}
# Throttle to zero, full or a percentage (25, 50, 75). Stepped throttle: X (SetSpeedZero) for zero, then one
# W press per step; nothing is held, so it works through single key presses. Continuous throttle: the old holds.
function Set-EdThrottle([ValidateSet('zero', 'full', '25', '50', '75')][string]$To, [switch]$Force) {
  if ($script:Thr -eq $To -and -not $Force) { return }
  # The trip frame adds up movement at the old throttle before it changes.
  if ($script:Nav) { Update-EdNav }
  $step = Get-EdThrottleStep
  if ($step -gt 0) {
    $pct = switch ($To) { 'zero' { 0 } 'full' { 100 } default { [int]$To } }
    $taps = [int][math]::Round(($pct / 100.0) / $step)
    $keys = @('action:SetSpeedZero', 'wait300') + @(1..$taps | Where-Object { $taps -gt 0 } | ForEach-Object { 'action:ForwardKey', 'wait120' })
    Send-Keys @keys
  } elseif ($To -eq 'full') { Send-Keys "action:ForwardKey@$(if ($script:Thr -eq 'zero') { 3500 } else { 6000 })" }
  elseif ($To -ne 'zero') { Send-Keys 'action:BackwardKey@6000' 'action:ForwardKey@2500' "action:ForwardKey@$($script:Preset["SetSpeed$To"])" }
  elseif ($script:Thr -eq 'full') { Send-Keys 'action:BackwardKey@3500' }
  # Supercruise has no reverse: S stops at zero there, so a plain long S is zero.
  elseif (Flag 4) { Send-Keys 'action:BackwardKey@6000' }
  else { Send-Keys 'action:BackwardKey@6000' 'action:ForwardKey@2500' }
  $script:Thr = $To
}
# Key: sends keys; the old preset names still work and go through Set-EdThrottle.
$script:Preset = @{ SetSpeed25 = 900; SetSpeed50 = 1750; SetSpeed75 = 2600 }
# Which left-panel tab is showing: the panel reopens on the last one. 'nav' after a lock; 'contacts' after a
# docking request, which is also the guess on a restart that skipped the lock (the last run was docking).
$script:LeftTab = 'contacts'
function Key {
  # @() keeps a single key an array: splatting a bare string sends it character by character (12-10)
  $buf = @()
  foreach ($a in $args) {
    $n = "$a" -replace '^action:', ''
    if ($n -in 'SetSpeedZero', 'SetSpeed100' -or $script:Preset.ContainsKey($n)) {
      Send-Keys @buf; $buf = @()
      if ($n -eq 'SetSpeed100') { Set-EdThrottle full }
      elseif ($n -eq 'SetSpeedZero') { Set-EdThrottle zero }
      else { Set-EdThrottle ($n -replace 'SetSpeed', '') }
    } else { $buf += $a }
  }
  Send-Keys @buf
}
function St { for ($i = 0; $i -lt 5; $i++) { try { return Get-Content $script:EdStatusFile -Raw | ConvertFrom-Json } catch { Start-Sleep -Milliseconds 100 } } }
function Flag([int]$bit) { [bool]((St).Flags -band (1 -shl $bit)) }
function Journal { Get-ChildItem (Join-Path $script:EdJournalDir 'Journal.*.log') | Sort-Object LastWriteTime | Select-Object -Last 1 }
function Mark { $j = Journal; @{ file = $j.FullName; n = (Get-Content $j.FullName).Count } }
function Since($m, $pattern) {
  $j = Journal
  $lines = if ($j.FullName -eq $m.file) { Get-Content $j.FullName | Select-Object -Skip $m.n } else { Get-Content $j.FullName }
  $lines | Where-Object { $_ -match $pattern } | ForEach-Object { $_ | ConvertFrom-Json }
}
function WaitEvent($m, $pattern, [int]$sec) {
  $t0 = Get-Date
  while (((Get-Date) - $t0).TotalSeconds -lt $sec) { $e = Since $m $pattern; if ($e) { return @($e)[-1] }; Start-Sleep -Milliseconds 400 }
  $null
}
function Stop-Fly($why) { throw "STOPPED: $why" }
function Assert-Cockpit { Watch-EdInterdiction; $g = (St).GuiFocus; if ($g -ne 0) { Stop-Fly "screen is not the cockpit (GuiFocus $g). The player may be driving." } }

# Interdiction (the player, 12-11): fight the pull, flee if it is lost (edinterdict.ps1). Checked on every pass of
# the trip loop and wherever Assert-Cockpit runs: Status flag 23 (being interdicted) or a new journal
# Interdicted. After an escape or a flight it throws ED-INTERDICTED so the trip loop starts its next pass from
# the new state (assist off, or out of supercruise); anything else stops the run.
# Attacked in normal space (the player, 12-11): flee, fight back only if the flee fails (edcombat.ps1). The journal's
# UnderAttack (Target You) is the signal. Not acted on when docked or in supercruise, nor inside a station's
# no-fire zone (the station's guns are on our side and docking ends it: carry on, and say so).
$script:IntMark = $null
function Test-EdNoFireNow {
  $ev = Get-Content (Journal).FullName | Where-Object { $_ -match '"event":"(Undocked|FSDJump|SupercruiseEntry)"|NoFireZone_e(ntered|xited)' } | Select-Object -Last 1
  $ev -and ($ev -match '"event":"Undocked"' -or $ev -match 'NoFireZone_entered')
}
function Watch-EdInterdiction {
  if (-not $script:IntMark) { $script:IntMark = Mark }
  $fl = [int64](St).Flags
  $being = [bool]($fl -band (1 -shl 23))
  $kind = $null
  if ($being -or (Since $script:IntMark '"event":"Interdicted"')) { $kind = 'interdiction' }
  elseif (Since $script:IntMark '"event":"UnderAttack"' | Where-Object { "$($_.Target)" -eq 'You' }) {
    if (($fl -band 1) -or ($fl -band 16)) { $script:IntMark = Mark; return }          # docked or in supercruise
    if (Test-EdNoFireNow) { Say '  under attack inside the no-fire zone: the station defends, carrying on'; $script:IntMark = Mark; return }
    $kind = 'attack'
  }
  if (-not $kind) { return }
  if ($kind -eq 'interdiction') { Say 'INTERDICTION: fighting the pull'; $r = "$(@(& (Join-Path $script:FlyDir 'edinterdict.ps1'))[-1])" }
  else { Say 'UNDER ATTACK: fleeing'; $r = "$(@(& (Join-Path $script:FlyDir 'edcombat.ps1'))[-1])" }
  $script:IntMark = Mark
  Say "  $r"
  $script:Interdicted += , $r
  if ($r -match '^(ESCAPED|FLED|FOUGHT)') { throw 'ED-INTERDICTED' }
  Stop-Fly "$($kind): $r"
}

# The territory skill: the repo copy next to this skill, else the installed one.
function Invoke-Territory {
  $tool = @((Join-Path $script:FlyDir '..\..\elite-territory\scripts\ed_territory.py'),
            (Join-Path $env:USERPROFILE '.claude\skills\elite-territory\scripts\ed_territory.py')) |
          Where-Object { Test-Path $_ } | Select-Object -First 1
  if (-not $tool) { Stop-Fly 'territory skill not found (ed_territory.py)' }
  $out = & python -I $tool @args 2>&1
  if ($LASTEXITCODE) { Stop-Fly "ed_territory.py failed: $out" }
  $out
}

function Assert-SupercruiseAssist {
  $a = Get-EdAssists
  if (-not $a) { Stop-Fly 'no Loadout in the recent journals: cannot tell whether supercruise assist is fitted' }
  if (-not $a.supercruise_assist) { Stop-Fly "supercruise assist not fitted or off on $($a.ship). Fly by hand." }
  $a
}

# The blue "SUPERCRUISE ASSIST ACTIVE" text shows in the centre (client band x 560-820, y 225-275 at
# 1366x768). Status.json has no flag for the assist, so count its blue pixels: 36 with it, 2 without (12-10).
. (Join-Path $PSScriptRoot 'edocr.ps1') -Load
# Both centre status lines, "SUPERCRUISE ASSIST ACTIVE" and "ORBITING DESTINATION", are white text in client
# rows 262-268 under the same blue triangle icon; "ALIGN WITH TARGET DESTINATION" has a red icon. So the blue
# icon means the assist is on, and the text width tells the two apart: 133 px cruising (122 by Get-EdWhiteSpan), about 105 orbiting
# (12-10). Windows OCR reads nothing there, hence pixels.
function Test-EdAssistOn { (Get-EdBlueCount 560 248 260 32) -gt 8 }
# Arrival at a body with no settlement: the assist parks the ship in orbit and the journal says nothing
# (no ApproachBody for a non-landable planet), so this screen text is the only arrival signal.
function Test-EdOrbiting { if (-not (Test-EdAssistOn)) { return $false }; $w = Get-EdWhiteSpan; ($w -gt 70) -and ($w -lt 112) }

<#
Read the Navigation panel's distances into navdist.json (edgrid.ps1) and make sure the cockpit view is back.
#>
function Read-EdGrid {
  Watch-EdInterdiction
  $out = & (Join-Path $script:FlyDir 'edgrid.ps1') 2>&1
  $ok = $LASTEXITCODE -eq 0
  for ($i = 0; $i -lt 3 -and (St).GuiFocus -ne 0; $i++) { Key action:UI_Back; Start-Sleep -Milliseconds 600 }
  if (-not $ok) { Say "  grid: panel not read ($(($out | Select-Object -Last 1)))" }
  $ok
}

# Carry out one align answer: turn (send the holds, then mark the end of the turn), aligned (returns $true),
# fail (stops), read (nothing: the caller measures again).
function Invoke-EdAlignAct($r, [string]$Method, [double]$Tol, [int]$N) {
  switch ($r.do) {
    'aligned' {
      Say "  pointed at the destination, $($r.off_deg) degrees off (heading known to $($r.heading_err_deg))"
      Write-EdOutcome 'align' $Method 'ok' "$($r.off_deg) deg off after $N readings" @{ off_deg = $r.off_deg; tol = $Tol; readings = $N }
      return $true
    }
    'fail' {
      Write-EdOutcome 'align' $Method 'fail' "$($r.why)" @{ tol = $Tol; readings = $N }
      Stop-Fly "pointing ($Method): $($r.why)"
    }
    'turn' {
      Say "  $($r.why) ($($r.off_deg) degrees off)"
      $keys = @()
      foreach ($k in $r.keys) { $keys += "action:$($k.action)@$($k.ms)"; $keys += 'wait300' }
      Send-Keys @keys
      Start-Sleep -Milliseconds 700
      Invoke-Territory align mark | Out-Null
    }
    default { Start-Sleep -Seconds 1 }
  }
  $false
}

<#
Point the ship at the locked destination by the grid (the player's method, 12-10). The territory skill keeps the
state (align start / step / mark, %LOCALAPPDATA%\EDPilot\align.json); this sends what it asks for:
  read     another panel reading while the ship flies straight
  turn     hold the pitch and yaw keys it names, then 'align mark' (headings count from the end of the turn)
  aligned  the heading is within $Tol degrees of the line to where the destination will be on arrival
The first time it holds pitch up, then yaw right, and measures how the heading moved: that gives the ship's
up and right on the grid and its turn rates, so every later turn is worked out. -Keep reuses them.
#>
function Invoke-EdGridAlign([double]$Tol = 3.0, [switch]$Keep, [int]$MaxReads = 60) {
  $a = @('align', 'start', '--tol', $Tol.ToString([cultureinfo]::InvariantCulture), '--json')
  if ($Keep) { $a += '--keep' }
  Invoke-Territory @a | Out-Null
  $fails = 0
  for ($n = 0; $n -lt $MaxReads; $n++) {
    Assert-Cockpit
    if (-not (Read-EdGrid)) {
      $fails++
      if ($fails -ge 3) { Stop-Fly 'the Navigation panel could not be read 3 times in a row: no grid position, so no heading' }
      continue
    }
    $fails = 0
    $r = (Invoke-Territory align step --json) -join "`n" | ConvertFrom-Json
    if (Invoke-EdAlignAct $r 'edflylib grid heading' $Tol $n) { return $r }
  }
  Stop-Fly "pointing by the grid: no settled heading after $MaxReads panel readings"
}

<#
Turn the assist on for the locked destination, in the player's order: point the ship by the grid first (half
throttle, so the ship moves and its heading shows), then the left panel, the destination row (the cursor is
still on it after the lock), and the SECOND button in its dialog, "SUPERCRUISE ASSIST AND ORBIT" (the first is
Lock destination). Locking alone does not start it (12-10). If the HUD still shows red "ALIGN WITH TARGET
DESTINATION" (no blue icon), point again tighter, 2 then 1 degree, reusing the measured axes.
#>
function Invoke-EdAssist($Dest) {
  Assert-Cockpit
  # Already on (a restart mid-flight): pressing its button again would turn it off.
  if (Test-EdAssistOn) { Say 'supercruise assist already active'; return }
  Set-EdThrottle 50
  Invoke-EdGridAlign 3.0 | Out-Null
  Key action:FocusLeftPanel wait1200 action:UI_Select wait1000 action:UI_Right wait600 action:UI_Select wait800 action:UI_Back wait500 action:UI_Back
  Start-Sleep -Seconds 2
  for ($i = 0; $i -lt 3 -and (St).GuiFocus -ne 0; $i++) { Key action:UI_Back; Start-Sleep -Milliseconds 600 }
  $s = St
  if (-not $s.Destination -or [int]$s.Destination.Body -ne [int]$Dest.Body) { Stop-Fly "destination is $($s.Destination.Name) after the assist button, not $($Dest.Name)" }
  foreach ($tol in @($null, 2.0, 1.0)) {
    if ($null -ne $tol) { Say "  the assist is still waiting for alignment: pointing tighter, $tol degrees"; Invoke-EdGridAlign $tol -Keep | Out-Null }
    $t0 = Get-Date
    while (((Get-Date) - $t0).TotalSeconds -lt 8) {
      if (Test-EdAssistOn) { Say 'SUPERCRUISE ASSIST ACTIVE'; return }
      Start-Sleep -Milliseconds 500
    }
  }
  Stop-Fly 'supercruise assist did not come on (no blue SUPERCRUISE ASSIST ACTIVE) after pointing within 1 degree'
}

# Already dropped at this destination (a restart after the drop): the last supercruise event in the journal is
# the exit at it and the ship is in normal space. Without this check a restart charged the FSD for a new jump
# 10 km from the station (12-10).
function Test-EdArrived($Dest) {
  if (Flag 4) { return $false }
  $last = Get-Content (Journal).FullName | Where-Object { $_ -match '"event":"(SupercruiseExit|SupercruiseEntry|SupercruiseDestinationDrop|FSDJump|Undocked)"' } | Select-Object -Last 2 | ForEach-Object { $_ | ConvertFrom-Json }
  $exit = $last | Where-Object event -eq 'SupercruiseExit' | Select-Object -Last 1
  $drop = $last | Where-Object event -eq 'SupercruiseDestinationDrop' | Select-Object -Last 1
  if ($last[-1].event -ne 'SupercruiseExit') { return $false }
  ([int]$exit.BodyID -eq [int]$Dest.Body) -or ($drop -and "$($drop.Type)".ToLower() -eq "$($Dest.Name)".ToLower())
}

# ---------------------------------------------------------------- ship health and repairs
# Reboot/Repair (right panel, SHIP > FUNCTIONS): free, about 60 s, normal space only, revives modules at 0%.
# Picked by what the screen shows: REBOOT must be the highlighted row and SELF DESTRUCT must not be, before
# every Select. Never while in danger or being interdicted. Proof is the journal's RebootRepair event.
function Invoke-EdRebootRepair([string]$Why = '') {
  $s = St; $fl = [int64]$s.Flags
  if ($fl -band 1) { Say '  reboot/repair: docked, use the station repair instead'; return $false }
  if ($fl -band (1 -shl 4)) { Say '  reboot/repair: in supercruise, it only works in normal space'; return $false }
  if (($fl -band (1 -shl 22)) -or ($fl -band (1 -shl 23))) { Say '  reboot/repair: in danger, not now'; return $false }
  Say "REBOOT/REPAIR$(if ($Why) { ": $Why" })"
  $m0 = Mark
  Set-EdThrottle zero
  Key action:FocusRightPanel; Start-Sleep -Milliseconds 1500
  $cs = Get-EdClientSize
  $rx = [int]($cs.w * 0.40); $ry = [int]($cs.h * 0.10); $rw = $cs.w - $rx; $rh = [int]($cs.h * 0.80)
  $done = $false
  for ($i = 0; $i -lt 12 -and -not $done; $i++) {
    $rb = Find-EdWord '^REBOOT' $rx $ry $rw $rh 2
    if (-not $rb) { Key action:CycleNextPanel; Start-Sleep -Milliseconds 900; continue }      # not on FUNCTIONS yet
    $sd = Find-EdWord '^DESTRUCT' $rx $ry $rw $rh 2
    if ($sd -and (Test-EdRowLit $sd).lit) { Key action:UI_Up; Start-Sleep -Milliseconds 500; continue }  # never near it
    $lit = Test-EdRowLit $rb
    Say "  functions: REBOOT/REPAIR at y $($rb.y), filled $($lit.frac)"
    if (-not $lit.lit) {
      $k = if ($sd -and $sd.y -lt $rb.y) { 'action:UI_Down' } elseif ($sd) { 'action:UI_Up' } else { 'action:UI_Right' }
      Key $k; Start-Sleep -Milliseconds 500; continue
    }
    Send-Keys 'action:UI_Select@1200'; Start-Sleep -Milliseconds 1200
    for ($j = 0; $j -lt 4 -and -not $done; $j++) {
      $cf = Find-EdWord '^CONFIRM' $rx $ry $rw $rh 2
      if (-not $cf) { Start-Sleep -Milliseconds 600; continue }
      if ((Test-EdRowLit $cf).lit) { Key action:UI_Select; $done = $true } else { Key action:UI_Down; Start-Sleep -Milliseconds 500 }
    }
    if (-not $done) { Key action:UI_Back; Start-Sleep -Milliseconds 600 }
  }
  Key action:UI_Back action:UI_Back; Start-Sleep -Milliseconds 600
  if (-not $done) { Say '  reboot/repair: could not see REBOOT and CONFIRM highlighted'; Write-EdOutcome 'repair' 'reboot/repair' 'fail' "menu not found $Why"; return $false }
  $t = Get-Date
  while (((Get-Date) - $t).TotalSeconds -lt 90) {
    $rr = Since $m0 '"event":"RebootRepair"' | Select-Object -Last 1
    if ($rr) { Say "  reboot/repair done: $(@($rr.Modules) -join ', ')"; Write-EdOutcome 'repair' 'reboot/repair' 'ok' "$Why revived $(@($rr.Modules) -join ',')"; return $true }
    Start-Sleep -Seconds 2
  }
  Write-EdOutcome 'repair' 'reboot/repair' 'fail' "no RebootRepair event in 90 s $Why"; Say '  reboot/repair: no RebootRepair event in 90 s'; $false
}
# Health check before a trip (edhealth.ps1: the newest Loadout plus later repairs and hull damage).
# STOP stops the run; REBOOT runs Reboot/Repair in normal space; REPAIR and WARN are said, and when docked
# the station repair bill is read (edrepair.ps1) for the player to approve: never paid here.
function Test-EdShipHealth {
  $h = "$(@(& (Join-Path $script:FlyDir 'edhealth.ps1'))[-1])"
  Say "  health: $h"
  if ($h -like 'STOP*') { Stop-Fly "ship health: $h" }
  if ($h -like 'REBOOT*' -and -not (Flag 0)) {
    if (-not (Invoke-EdRebootRepair ($h -replace ' \(rebuy.*$', ''))) { Stop-Fly "a module the trip needs is at 0% and Reboot/Repair did not run: $h" }
  }
  if (($h -like 'REPAIR*' -or $h -like 'REBOOT*' -or $h -like 'WARN*') -and (Flag 0)) {
    $b = "$(@(& (Join-Path $script:FlyDir 'edrepair.ps1'))[-1])"
    Say "  station repair: $b"
    if ($h -like 'REBOOT*') { Stop-Fly "a module the trip needs is at 0%. $b. Approve the repair (edrepair.ps1 -Approve <cr>) or launch and Reboot/Repair in space." }
  }
}

# ---------------------------------------------------------------- leaving a station or port
Add-Type -Namespace EdFly -Name W -MemberDefinition '[DllImport("user32.dll")] public static extern bool GetClientRect(System.IntPtr h, out RECT r); public struct RECT { public int L,T,R,B; }' -ErrorAction SilentlyContinue
function Get-EdClientSize {
  $p = Get-Process EliteDangerous64 -ErrorAction SilentlyContinue | Where-Object MainWindowHandle -ne 0 | Select-Object -First 1
  if (-not $p) { return [pscustomobject]@{ w = 1280; h = 720 } }
  $r = New-Object EdFly.W+RECT; [EdFly.W]::GetClientRect($p.MainWindowHandle, [ref]$r) | Out-Null
  [pscustomobject]@{ w = $r.R - $r.L; h = $r.B - $r.T }
}
# Is a menu row highlighted? The docked menu (STARPORT SERVICES, AUTO LAUNCH, DISEMBARK; watch shot 12-10
# 18:03:58) fills the selected row orange with dark text, the others are orange text on dark. Counts orange
# pixels in a band round the row's word: a filled row is mostly orange. The fraction is logged so the first
# real launch can set the threshold.
function Test-EdRowLit($Word) {
  $x0 = [math]::Max(0, $Word.x - 40); $w = $Word.w + 80; $y0 = [math]::Max(0, $Word.y - 4); $h = $Word.h + 8
  $n = Get-EdOrangeCount $x0 $y0 $w $h
  $max = [math]::Ceiling($w / 2) * [math]::Ceiling($h / 2)
  $f = if ($max) { $n / $max } else { 0 }
  [pscustomobject]@{ lit = ($f -gt 0.35); frac = [math]::Round($f, 2) }
}
# Highlight AUTO LAUNCH by what the screen shows, then select it: no counting of blind key presses.
# Only "LAUNCH" (no AUTO) means no docking computer: the script will not fly the ship out of the station.
function Select-EdAutoLaunch {
  $cs = Get-EdClientSize
  $rx = [int]($cs.w * 0.30); $ry = [int]($cs.h * 0.66); $rw = [int]($cs.w * 0.40); $rh = [int]($cs.h * 0.30)
  for ($i = 0; $i -lt 8; $i++) {
    if (-not (Flag 0)) { return }
    $l = Find-EdWord '^LAUNCH$' $rx $ry $rw $rh 2
    if (-not $l) { Say '  launch menu: AUTO LAUNCH not on screen, waking the menu'; Key action:UI_Down; Start-Sleep -Milliseconds 700; continue }
    $auto = Find-EdWord '^AUTO$' $rx $ry $rw $rh 2
    if (-not $auto -or [math]::Abs($auto.y - $l.y) -gt 8) { Stop-Fly 'the menu says LAUNCH, not AUTO LAUNCH: no docking computer to fly out. Launch and fly out yourself, then run again.' }
    $lit = Test-EdRowLit $l
    Say "  launch menu: AUTO LAUNCH row at y $($l.y), filled $($lit.frac)"
    if ($lit.lit) { Key action:UI_Select; return }
    $dis = Find-EdWord '^DISEMBARK$' $rx $ry $rw $rh 2
    if ($dis -and (Test-EdRowLit $dis).lit) { Key action:UI_Up } else { Key action:UI_Down }
    Start-Sleep -Milliseconds 600
  }
  Stop-Fly 'could not see AUTO LAUNCH highlighted in the docked menu after 8 tries (check the region and the fill threshold in Test-EdRowLit)'
}
# Inside a station's no-fire zone (its speed limit applies): since the undock, the journal has not said
# "No fire zone exited", or has said "entered" since.
function Test-EdInNoFire($M) {
  $ev = Since $M '"event":"Undocked"|NoFireZone_e(ntered|xited)' | Select-Object -Last 1
  $ev -and ($ev.event -eq 'Undocked' -or "$($ev.Message)" -match 'entered')
}
# An orbital station: after the docking computer hands over, half throttle (about 90 m/s on the Anaconda, under
# the station's limit; on 12-10 boosting out showed LegalState Speeding) until mass lock clears. Drops to 25% if
# the game still says Speeding. No boost inside the no-fire zone.
function Invoke-EdClearStation($M) {
  Set-EdThrottle 50
  $t = 0
  while ((Flag 16) -and $t -lt 150) {
    if ((St).LegalState -eq 'Speeding') { Say '  speeding inside the station zone: 25%'; Set-EdThrottle 25 }
    Start-Sleep 2; $t += 2
  }
  if (Flag 16) { Stop-Fly 'still mass locked after 150 s at half speed' }
  Say "clear of the station's mass lock after $t s$(if (Test-EdInNoFire $M) { ', still inside the no-fire zone' })"
}
# A surface port: no boosting forward over the pad. Climb straight up on vertical thrust (UpThrustButton) by the
# Status.json altitude, at least 1.5 km above the pad, then point the nose up by latitude and longitude (a point
# 100 km straight above the ship) and climb until mass lock clears.
function Invoke-EdClimbOut($M) {
  $p0 = Get-EdPlanetPos
  if (-not $p0) { Stop-Fly 'undocked at a surface port but Status.json has no latitude, longitude or altitude' }
  Set-EdThrottle zero
  Say "lifting straight up on vertical thrust from $([math]::Round($p0.alt)) m"
  $climbed = 0
  for ($i = 0; $i -lt 25; $i++) {
    Assert-Cockpit
    Send-Keys 'action:UpThrustButton@3000'
    $p = Get-EdPlanetPos
    if (-not $p) { break }
    $climbed = $p.alt - $p0.alt
    if ($climbed -ge 1500 -or (Flag 29)) { break }       # bit 29: altitude now from the average radius, well up
  }
  if ($climbed -lt 1500 -and -not (Flag 29)) { Stop-Fly "vertical thrust lifted the ship only $([math]::Round($climbed)) m" }
  $p = Get-EdPlanetPos
  $n = [math]::Sqrt($p.x * $p.x + $p.y * $p.y + $p.z * $p.z)
  $up = [pscustomobject]@{ x = $p.x + 100000 * $p.x / $n; y = $p.y + 100000 * $p.y / $n; z = $p.z + 100000 * $p.z / $n }
  Say "  $([math]::Round($climbed)) m above the pad: pointing the nose up by coordinates"
  Set-EdThrottle 50
  Invoke-EdLatLonAlign $up 10.0 | Out-Null
  if (Test-EdInNoFire $M) { Set-EdThrottle 50 } else { Set-EdThrottle full }
  $t = 0
  while ((Flag 16) -and $t -lt 120) { Start-Sleep 2; $t += 2; if ((St).LegalState -eq 'Speeding') { Set-EdThrottle 25 } }
  if (Flag 16) { Stop-Fly 'still mass locked 2 minutes after climbing out' }
  Say "clear of the port's mass lock after $t s, $([math]::Round((Get-EdPlanetPos).alt)) m up"
}
# Auto Launch from the docked menu, wait for the docking computer to hand the ship back, then clear the station
# (orbital) or climb out (surface port). Never full speed or boost inside the no-fire zone.
function Invoke-EdLaunch {
  if (-not (Flag 0)) { return }
  Key action:UI_Back action:UI_Back action:UI_Back; Start-Sleep -Milliseconds 800
  $m = Mark
  Select-EdAutoLaunch
  $und = WaitEvent $m '"event":"Undocked"' 45
  if (-not $und) { Stop-Fly 'no Undocked event after Auto Launch' }
  $surface = Flag 21          # latitude and longitude right after the undock: a surface port
  Say "undocked from $($und.StationName)$(if ($surface) { ' (surface port)' }); the docking computer flies us out"
  # Hand-over: the journal's Music leaves DockingComputer (45 s out of Laconia Reclamation on 12-10). The
  # journal logs Music whatever the music volume.
  $t0 = Get-Date; $handed = $false
  while (((Get-Date) - $t0).TotalSeconds -lt 120) {
    Assert-Cockpit
    $mus = Since $m '"event":"Music"' | Select-Object -Last 1
    if ($mus -and $mus.MusicTrack -ne 'DockingComputer' -and ((Get-Date) - $t0).TotalSeconds -gt 5) { $handed = $true; break }
    Start-Sleep 1
  }
  if (-not $handed) { Stop-Fly 'the docking computer did not hand the ship back within 2 minutes (Music still DockingComputer)' }
  Say "the docking computer handed over after $([math]::Round(((Get-Date) - $t0).TotalSeconds)) s"
  if (Flag 2) { Key action:LandingGearToggle }
  if (Flag 9) { Key action:ToggleCargoScoop }
  if ($surface) { Invoke-EdClimbOut $m } else { Invoke-EdClearStation $m }
}

# Lock a destination in the left panel Navigation tab: by BodyID when known, else by name.
function Invoke-EdLock([string]$Name, [int]$BodyId = -1) {
  Assert-Cockpit
  # Already locked (a restart mid-flight): touch nothing, a second select could unlock it or drop the assist.
  $dst = (St).Destination
  if ($dst -and ((($BodyId -ge 0) -and [int]$dst.Body -eq $BodyId) -or (($BodyId -lt 0) -and "$($dst.Name)".ToLower().Contains($Name.ToLower())))) {
    Say "already locked $($dst.Name) (Body $($dst.Body))"; return $dst }
  $args2 = @{ Name = $Name; Open = $true; MaxRows = 40 }
  if ($BodyId -ge 0) { $args2.BodyId = $BodyId }
  $script:LeftTab = 'nav'
  & (Join-Path $script:FlyDir 'ednavlock.ps1') @args2 | ForEach-Object { Say "  $_" }
  $ok = $LASTEXITCODE -eq 0
  Key action:UI_Back
  Start-Sleep -Milliseconds 600
  $dst = (St).Destination
  $good = $dst -and ((($BodyId -ge 0) -and [int]$dst.Body -eq $BodyId) -or
                     (($BodyId -lt 0) -and "$($dst.Name)".ToLower().Contains($Name.ToLower())))
  if (-not $ok -or -not $good) { Stop-Fly "could not lock $Name (Destination now: $($dst.Name))" }
  Say "locked $($dst.Name) (Body $($dst.Body))"
  $dst
}

. (Join-Path $PSScriptRoot 'ednav.ps1')

# Position by coordinates. Near a planet (Status.json flag bit 21, HasLatLong) the game writes Latitude,
# Longitude, Altitude and PlanetRadius every moment, so the ship has live coordinates in that planet's frame:
# metres from its centre. Away from planets it writes none (12-10, 52 to 71 km from Laconia Reclamation:
# Flags 16777216, bit 21 off), so there this returns $null.
function Get-EdPlanetPos {
  $s = St
  if (-not ([int64]$s.Flags -band (1 -shl 21)) -or $null -eq $s.Latitude) { return $null }
  $r = [double]$s.PlanetRadius + [double]$s.Altitude
  $la = [double]$s.Latitude * [math]::PI / 180; $lo = [double]$s.Longitude * [math]::PI / 180
  [pscustomobject]@{ body = $s.BodyName; lat = [double]$s.Latitude; lon = [double]$s.Longitude; alt = [double]$s.Altitude
    x = $r * [math]::Cos($la) * [math]::Cos($lo); y = $r * [math]::Cos($la) * [math]::Sin($lo); z = $r * [math]::Sin($la); radius = [double]$s.PlanetRadius }
}
function Get-EdPlanetPoint([double]$Lat, [double]$Lon, [double]$Radius) {
  $la = $Lat * [math]::PI / 180; $lo = $Lon * [math]::PI / 180
  [pscustomobject]@{ x = $Radius * [math]::Cos($la) * [math]::Cos($lo); y = $Radius * [math]::Cos($la) * [math]::Sin($lo); z = $Radius * [math]::Sin($la) }
}
# Where a surface port is, as a point in the planet's frame: its latitude and longitude from the journal's
# ApproachSettlement (this visit, else any earlier visit or Spansh, which the goto answer carries as lat/lon),
# on the surface of the planet the ship is near.
function Get-EdSettlementPoint($G) {
  $p = Get-EdPlanetPos
  if (-not $p) { return $null }
  $m = @{ file = (Journal).FullName; n = 0 }
  $ev = Since $m '"event":"ApproachSettlement"' | Where-Object { "$($_.Name)".ToLower() -eq "$($G.lock_name)".ToLower() -and $null -ne $_.Latitude } | Select-Object -Last 1
  if ($ev) { return Get-EdPlanetPoint ([double]$ev.Latitude) ([double]$ev.Longitude) $p.radius }
  if ($null -ne $G.lat -and $null -ne $G.lon) { return Get-EdPlanetPoint ([double]$G.lat) ([double]$G.lon) $p.radius }
  $null
}
function Get-EdPointKm($Pt) {
  $p = Get-EdPlanetPos
  if (-not $p -or -not $Pt) { return $null }
  [math]::Round([math]::Sqrt([math]::Pow($Pt.x - $p.x, 2) + [math]::Pow($Pt.y - $p.y, 2) + [math]::Pow($Pt.z - $p.z, 2)) / 1000, 2)
}

<#
Point the ship at a surface port by latitude and longitude (the player, 12-10: no compass near planets either).
Status.json's live latitude, longitude and altitude put the ship at a point in the planet's frame; two points 3
s apart are its heading, and the port's point gives the direction to it. The same align steps as the grid
(first a pitch-up and a yaw-right hold to learn the ship's axes, then turns until within $Tol degrees).
#>
function Invoke-EdLatLonAlign($Pt, [double]$Tol = 3.0, [switch]$Keep, [int]$Max = 40) {
  $inv = [cultureinfo]::InvariantCulture
  $a = @('align', 'start', '--tol', $Tol.ToString($inv), '--json')
  if ($Keep) { $a += '--keep' }
  Invoke-Territory @a | Out-Null
  for ($n = 0; $n -lt $Max; $n++) {
    Assert-Cockpit
    $p0 = Get-EdPlanetPos; Start-Sleep -Seconds 3; $p1 = Get-EdPlanetPos
    if (-not $p0 -or -not $p1) { Stop-Fly 'no latitude and longitude in Status.json: not near the planet' }
    $h = @(($p1.x - $p0.x), ($p1.y - $p0.y), ($p1.z - $p0.z))
    $len = [math]::Sqrt($h[0] * $h[0] + $h[1] * $h[1] + $h[2] * $h[2])
    if ($len -lt 30) { Say '  coordinates: barely moving, half throttle'; Set-EdThrottle 50 -Force; continue }
    $d = @(($Pt.x - $p1.x), ($Pt.y - $p1.y), ($Pt.z - $p1.z))
    $err = [math]::Atan2(3.0, $len) * 180 / [math]::PI
    $hs = ($h | ForEach-Object { $_.ToString('R', $inv) }) -join ','
    $ds = ($d | ForEach-Object { $_.ToString('R', $inv) }) -join ','
    $r = (Invoke-Territory align step "--heading=$hs" "--dir=$ds" '--err' $err.ToString($inv) '--json') -join "`n" | ConvertFrom-Json
    if (Invoke-EdAlignAct $r 'edflylib latlon heading' $Tol $n) { return $r }
  }
  Stop-Fly "pointing by latitude and longitude: not within $Tol degrees after $Max headings"
}

# Send one docking request from the left panel's CONTACTS tab: open the panel, move to Contacts by what the
# screen shows (the panel reopens on its last tab), right onto REQUEST DOCKING, select, close. Without the
# right press nothing is sent (12-10). Returns $true only when the journal shows the request went out
# (DockingRequested, or straight to a reply), within 5 s; the reply itself is read by the caller.
function Send-EdDockRequest {
  $m = Mark
  Send-Keys action:FocusLeftPanel wait1000
  for ($i = 0; $i -lt 4 -and (Get-EdLeftTab) -ne 'contacts'; $i++) { Send-Keys action:CycleNextPanel wait700 }
  $onContacts = (Get-EdLeftTab) -eq 'contacts'
  if ($onContacts) { Send-Keys action:UI_Right wait400 action:UI_Select wait400 }
  $script:LeftTab = 'contacts'
  for ($i = 0; $i -lt 4 -and (St).GuiFocus -ne 0; $i++) { Send-Keys action:UI_Back wait600 }
  if (-not $onContacts) { Say '  docking request: CONTACTS tab not reached'; return $false }
  $ok = [bool](WaitEvent $m '"event":"Docking(Requested|Granted|Denied)"' 5)
  if (-not $ok) { Say '  docking request: no DockingRequested in the journal within 5 s' }
  $ok
}

# Ask for docking once per answer: one request out at a time, a new one only after the station replies
# (denied for distance, timed out, cancelled) or 20 s pass with no reply. A request that does not reach the
# journal is tried 3 times, then the run stops; 5 requests that each got an answer but no grant also stop.
function Step-EdDockRequest {
  $d = $script:Dk
  if ($d.mark) {
    $reply = Since $d.mark '"event":"Docking(Granted|Denied|Timeout|Cancelled)"' | Select-Object -Last 1
    if (-not $reply -and ((Get-Date) - $d.at).TotalSeconds -lt 20) { return }    # still waiting for the answer
    if ($reply) { Say "  station answered: $($reply.event)$(if ($reply.Reason) { " ($($reply.Reason))" })" }
    $d.mark = $null
  }
  if ($d.rounds -ge 5) { Stop-Fly "asked for docking 5 times without a grant" }
  $m = Mark
  if (Send-EdDockRequest) { $d.mark = $m; $d.at = Get-Date; $d.rounds++; $d.fails = 0; return }
  $d.fails++
  if ($d.fails -ge 3) { Stop-Fly 'the docking request did not go out 3 times (left panel CONTACTS, REQUEST DOCKING)' }
}

# Which docking computer the ship has, from the newest Loadout in the journals: advanced, standard, none, or
# unknown (no Loadout in the last 20 journals).
function Get-EdDockingComputer {
  $files = Get-ChildItem (Join-Path $script:EdJournalDir 'Journal.*.log') | Sort-Object LastWriteTime -Descending | Select-Object -First 20
  foreach ($f in $files) {
    $l = Select-String -Path $f.FullName -Pattern '"event":"Loadout"' | Select-Object -Last 1
    if ($l) {
      if ($l.Line -match '"Item":"int_dockingcomputer_advanced"') { return 'advanced' }
      if ($l.Line -match '"Item":"int_dockingcomputer_standard"') { return 'standard' }
      return 'none'
    }
  }
  'unknown'
}

<#
Check the assist on the system grid: read the Navigation panel's distances (edgrid.ps1), then ask the
territory skill for the ship's grid point, its heading from the readings of the last 30 s and the line to
the locked destination's point on arrival (ed_territory.py course). Returns the course answer, or $null when
the panel could not be read. Opens and closes the left panel; makes sure the cockpit view is back.
#>
function Test-EdCourse {
  if (-not (Read-EdGrid)) { return $null }
  $c = (Invoke-Territory course --json) -join "`n" | ConvertFrom-Json
  if (-not $c.ok) { Say "  grid: $($c.error)"; return $null }
  $c
}

<#
Invoke-EdGoto: the whole trip as one loop. Every pass reads the state (Status.json flags, the journal, the
screen) and does the one step that state calls for, then reads again. So it can start anywhere (docked
elsewhere, in supercruise, dropped short, overshot the station, facing away) and get back on course by itself:
  interdiction (any time)          fight the pull at the escape vector; lost: flee (boost, jump); then go on
  attacked in normal space         flee (boost, jump); fight back only if that fails, and only at Wanted ships;
                                   inside a station's no-fire zone carry on (the station defends)
  docked here (and -Dock)          done
  docked elsewhere                 AUTO LAUNCH seen highlighted on screen, then selected; wait for the docking
                                   computer's hand-over; orbital: half speed until mass lock clears (25% if
                                   Speeding); surface: straight up on vertical thrust 1.5 km, nose up by
                                   coordinates, climb; no full speed or boost inside the no-fire zone
  normal space, not arrived        lock the destination, throttle up, supercruise
  supercruise, assist off          point by the grid (heading from the ship's moving x, y, z), then press
                                   SUPERCRUISE ASSIST AND ORBIT; point tighter until it engages
  supercruise, assist on           wait (the assist owns throttle and steering); every $GridSec s check it on
                                   the system grid: on the line to the destination's arrival point and closing.
                                   3 checks in a row off the line (over 45 degrees) or not closing: stop.
  arrived, no -Dock                done (zero throttle at a station)
  arrived, docking granted         throttle zero; the docking computer turns the ship and lands it (its music
                                   must start within 20 s, Docked within 6 min); none fitted: hand over
  arrived at a station             the station's distance from the Navigation panel: over 12 km half speed,
                                   under 12 km 25%, inside 7.5 km ask for docking (one request at a time, each
                                   checked in the journal); never full speed;
                                   stop if the distance grows on two readings in a row
  surface port, assist orbiting    point at the port by latitude and longitude, half throttle, the game glides
  arrived at a surface port        point by latitude and longitude, half speed, docking request inside 7.5 km
$G is the territory skill's goto answer (lock_name, body_id, kind). Returns a short arrival text; throws
(Stop-Fly) when the player takes over, a step cannot work, or time runs out.
#>
function Invoke-EdGoto($G, [switch]$Dock, [int]$LimitMin = 30, [int]$GridSec = 45, [switch]$NoGrid) {
  $kind = $G.kind
  $bid = if ($null -ne $G.body_id) { [int]$G.body_id } else { -1 }
  $deadline = (Get-Date).AddMinutes($LimitMin)
  $m0 = Mark
  $dest = $null; $faceTries = 0; $seenCruise = $false
  $script:Nav = $null; $panelFails = 0; $lastKm = $null; $opening = 0
  $glide = $false; $nextCheck = [datetime]::MinValue; $surfAligned = $false
  $script:Dk = @{ mark = $null; at = [datetime]::MinValue; rounds = 0; fails = 0 }
  $script:IntMark = Mark; $script:Interdicted = @()
  $grantSkip = ''; $dcRebooted = $false
  Test-EdShipHealth
  $grantAt = $null; $dcOn = $false
  $dc = if ($Dock) { Get-EdDockingComputer } else { 'n/a' }
  if ($Dock) { Say "docking computer: $dc$(if ($dc -eq 'none') { ' (the run hands over to you once docking is granted)' })" }
  $gridOn = -not $NoGrid; $nextGrid = [datetime]::MinValue; $gridFails = 0; $offCount = 0; $cruiseSince = $null
  function Phase($p, $t) { if ($script:goPhase -ne $p) { $script:goPhase = $p; Say $t } }
  $script:goPhase = ''
  while ((Get-Date) -lt $deadline) {
    try {
      Watch-EdInterdiction
      $s = St
      if ($s.GuiFocus -ne 0) { Stop-Fly "screen is not the cockpit (GuiFocus $($s.GuiFocus)). The player may be driving." }
      $fl = [int64]$s.Flags
      $docked = [bool]($fl -band 1); $landed = [bool]($fl -band 2); $sc = [bool]($fl -band 16); $mass = [bool]($fl -band 65536)

      if ($docked) {
        $d = Since $m0 '"event":"Docked"' | Select-Object -Last 1
        if ($d -and "$($d.StationName)".ToLower() -eq "$($G.lock_name)".ToLower()) { $script:Thr = 'zero'; return "docked at $($d.StationName)" }
        Phase launch 'docked elsewhere: Auto Launch'; Invoke-EdLaunch; continue
      }
      if ($landed) { Stop-Fly 'landed on a planet: lift off first' }

      # Someone else changed the destination after we locked it: they are driving.
      if ($dest -and $s.Destination -and [int]$s.Destination.Body -ne [int]$dest.Body) { Stop-Fly "destination changed to $($s.Destination.Name): someone else is driving" }

      if ($sc) {
        if (-not $dest) { $dest = Invoke-EdLock $G.lock_name $bid }
        # Orbiting counts only after this run has seen the assist cruise: on a tour the ship starts the next
        # leg still orbiting the last body.
        if ($kind -in 'planet', 'star' -and $seenCruise -and (Test-EdOrbiting)) { return "orbiting $($dest.Name)" }
        # A surface port: the assist parks the ship in orbit of the planet (the player, 12-10); the glide is ours.
        # Point at the port by latitude and longitude and fly at it; the game glides when it gets close. Our own
        # turns take the ship off the assist, so from here $glide keeps this branch.
        if ($kind -eq 'surface' -and ($glide -or ($seenCruise -and (Test-EdOrbiting)))) {
          $pt = Get-EdSettlementPoint $G
          if (-not $pt) { Stop-Fly "no latitude and longitude for $($G.lock_name) (no ApproachSettlement in the journal, none from Spansh), or none for the ship" }
          $km = Get-EdPointKm $pt
          if (-not $glide) {
            Phase glide "orbiting: pointing at $($G.lock_name) by latitude and longitude ($km km)"
            Set-EdThrottle 50
            Invoke-EdLatLonAlign $pt 3.0 | Out-Null
            $glide = $true; $lastKm = Get-EdPointKm $pt; $nextCheck = (Get-Date).AddSeconds(10); continue
          }
          if ((Get-Date) -ge $nextCheck) {
            Say "  port $km km"
            if ($null -ne $lastKm -and $km -gt $lastKm - 0.05) { Say '  not closing on the port: pointing again'; Invoke-EdLatLonAlign $pt 3.0 -Keep | Out-Null }
            $lastKm = Get-EdPointKm $pt; $nextCheck = (Get-Date).AddSeconds(10)
          }
          Start-Sleep -Seconds 2; continue
        }
        if (-not (Test-EdAssistOn)) { Phase assist 'supercruise: turning the assist on'; Invoke-EdAssist $dest; $script:Thr = 'part'; continue }
        Phase cruise "supercruise assist flying to $($dest.Name)"
        if (-not $seenCruise -and -not (Test-EdOrbiting)) { $seenCruise = $true; $cruiseSince = Get-Date }
        # Watch the assist on the system grid. It steers; this only checks it is heading for the destination.
        if ($gridOn -and $seenCruise -and (Get-Date) -ge $nextGrid) {
          $nextGrid = (Get-Date).AddSeconds($GridSec)
          $c = Test-EdCourse
          if (-not $c) {
            $gridFails++
            if ($gridFails -ge 2) { $gridOn = $false; Say '  grid: two readings failed, checks off for this trip (the assist still flies)' }
          } else {
            $gridFails = 0
            $hd = if ($null -ne $c.off_line_deg) { "$($c.off_line_deg) deg off the line, closing $($c.closing_ls_s) ls/s" } else { 'heading after the next reading' }
            Say "  grid: ship at $($c.grid -join ', ') (within $($c.error_ls) ls); $($c.to) $($c.ls) ls ($($c.dest_km) km by the $($c.dest_km_src)), about $([math]::Round($c.eta_s / 60, 1)) min; $hd"
            Write-EdOutcome 'grid-check' 'edgoto grid watch' 'ok' $hd @{ grid = $c.grid; ls = $c.ls; eta_s = $c.eta_s; off_deg = $c.off_line_deg; closing = $c.closing_ls_s; heading_err = $c.heading_err_deg }
            # Judge only a settled heading: a minute into the cruise, and the heading known to within 10 degrees.
            $settled = $cruiseSince -and ((Get-Date) - $cruiseSince).TotalSeconds -ge 60 -and $null -ne $c.off_line_deg -and
                       $null -ne $c.heading_err_deg -and [double]$c.heading_err_deg -lt 10
            if ($settled -and ([double]$c.off_line_deg -gt 45 -or [double]$c.closing_ls_s -le 0)) {
              $offCount++
              Say "  grid: the assist is not heading for $($c.to) ($offCount of 3)"
              if ($offCount -ge 3) { Stop-Fly "supercruise assist not heading for $($c.to): $hd, 3 grid checks in a row" }
            } elseif ($settled) { $offCount = 0 }
          }
          continue
        }
        Start-Sleep -Seconds 2; continue
      }

      # Normal space.
      $arrived = $dest -and (Test-EdArrived $dest)
      if ($kind -eq 'surface' -and $glide -and -not $arrived) {
        # The glide ends in a SupercruiseExit; until then never charge the FSD.
        if (Since $m0 '"event":"SupercruiseExit"') { $arrived = $true }
        else { Phase gliding 'gliding down'; Start-Sleep -Seconds 2; continue }
      }
      if (-not $arrived -and -not $dest) {
        # A restart after the drop: the destination may still be locked from the last run.
        $cur = $s.Destination
        if ($cur -and (($bid -ge 0 -and [int]$cur.Body -eq $bid) -or ($bid -lt 0 -and "$($cur.Name)".ToLower().Contains("$($G.lock_name)".ToLower())))) {
          $dest = $cur; $arrived = Test-EdArrived $dest }
      }
      if (-not $arrived) {
        if ($mass) {
          # Inside a station's no-fire zone its speed limit applies: half speed, no boost.
          if (Test-EdInNoFire $m0) { Phase masslock 'mass locked in the no-fire zone: half speed to clear'; Set-EdThrottle 50 }
          else { Phase masslock 'mass locked: full ahead and boost to clear'; Set-EdThrottle full; Send-EdBoost | Out-Null }
          Start-Sleep -Seconds 4; continue
        }
        if (-not $dest) { $dest = Invoke-EdLock $G.lock_name $bid }
        Phase charge 'throttle up and jump to supercruise'
        # The charge only needs the throttle up; inside the no-fire zone keep under its speed limit.
        if (Test-EdInNoFire $m0) { Set-EdThrottle 50 } else { Set-EdThrottle full }
        Send-Keys action:HyperSuperCombination
        $t = 0; while (-not (Flag 4) -and $t -lt 40) { Start-Sleep -Milliseconds 500; $t += 0.5 }
        if (-not (Flag 4)) { Stop-Fly 'did not enter supercruise (mass locked, FSD cooling or overheated?)' }
        $script:Thr = 'part'; continue
      }

      if (-not $Dock -or $kind -in 'planet', 'star') {
        if ($kind -eq 'station') { Set-EdThrottle zero -Force }
        return "dropped at $($dest.Name)"
      }

      # Docking. A grant holds until a Docked, or the station cancels it (too far, too slow, left the zone).
      $ev = Since $m0 '"event":"(DockingGranted|DockingDenied|DockingCancelled|DockingTimeout|Docked)"|DockingFailed' | Select-Object -Last 1
      if ($ev -and $ev.event -eq 'DockingGranted' -and "$($ev.timestamp)" -gt $grantSkip) {
        # The docking computer takes the controls on a grant and turns the ship to the slot itself (the player,
        # 12-11; journal 12-11: Music DockingComputer 2 s after the grant). Proof it engaged: that music.
        Set-EdThrottle zero
        if ($dc -eq 'none') { return "docking granted at $($ev.StationName), pad $($ev.LandingPad): no docking computer, yours to land" }
        if (-not $grantAt) { $grantAt = Get-Date; $dcOn = $false; Say "docking granted, pad $($ev.LandingPad): throttle zero, waiting for the docking computer" }
        if (-not $dcOn) {
          $mus = Since $m0 '"MusicTrack":"DockingComputer"' | Where-Object { $_.timestamp -ge $ev.timestamp } | Select-Object -Last 1
          if ($mus) { $dcOn = $true; Say '  docking computer engaged: it steers to the pad' }
          elseif (((Get-Date) - $grantAt).TotalSeconds -gt 20) {
            # 12-06: a docking computer at 0% after a collision never engaged. Reboot/Repair once, then ask again.
            if ($dcRebooted) { Stop-Fly "docking granted (pad $($ev.LandingPad)) but the docking computer did not engage in 20 s, even after Reboot/Repair: land by hand" }
            $dcRebooted = $true
            if (-not (Invoke-EdRebootRepair 'the docking computer did not engage')) { Stop-Fly "docking granted (pad $($ev.LandingPad)) but the docking computer did not engage and Reboot/Repair did not run: land by hand" }
            $grantSkip = "$($ev.timestamp)"; $grantAt = $null; $script:Dk = @{ mark = $null; at = [datetime]::MinValue; rounds = 0; fails = 0 }
            continue
          }
        }
        if (((Get-Date) - $grantAt).TotalMinutes -gt 6) { Stop-Fly "granted 6 minutes ago and not docked yet (pad $($ev.LandingPad))" }
        Start-Sleep -Seconds 2; continue
      }
      $grantAt = $null
      if ($ev -and $ev.event -eq 'DockingDenied' -and $ev.Reason -ne 'Distance') { Stop-Fly "docking denied: $($ev.Reason)" }
      if (Flag 6) { Send-Keys action:DeployHardpointToggle; Start-Sleep -Seconds 2 }

      # A station: the assist has brought the ship close and slowed it (the player, 12-10). The station's own distance
      # comes from the Navigation panel (its grid point is only its host body's). Under 12 km go slow and, inside
      # 7.5 km (docking range), ask for docking. Never full speed. No compass: if the distance grows, stop.
      if ($kind -eq 'station') {
        if (-not (Read-EdGrid)) {
          $panelFails++
          if ($panelFails -ge 3) { Stop-Fly 'the Navigation panel could not be read 3 times: no distance to the station' }
          continue
        }
        $panelFails = 0
        $dd = (Invoke-Territory destdist --json) -join "`n" | ConvertFrom-Json
        if (-not $dd.ok) { Stop-Fly "no distance to the station: $($dd.error)" }
        $km = [double]$dd.km
        Say "  station $km km"
        if ($null -ne $lastKm -and $km -gt $lastKm + 0.3) {
          $opening++
          if ($opening -ge 2) { Set-EdThrottle zero; Stop-Fly "moving away from the station ($lastKm then $km km)" }
        } else { $opening = 0 }
        $lastKm = $km
        if ($km -le 7.5) {
          Phase request "station $km km: inside docking range, asking for docking"
          Set-EdThrottle 25
          Step-EdDockRequest
        } elseif ($km -le 12) {
          Phase close "station $km km: slow ahead until inside 7.5 km"
          Set-EdThrottle 25
        } else {
          Phase far "station $km km after the drop: half speed ahead"
          Set-EdThrottle 50
        }
        Start-Sleep -Seconds 1
        continue
      }

      # A surface port: the ship's live latitude, longitude and altitude against the port's. No compass. Point at
      # it, half speed, docking request inside 7.5 km, 25% while waiting, never full speed. Not closing: point again.
      if ($kind -eq 'surface') {
        $pt = Get-EdSettlementPoint $G
        $km = Get-EdPointKm $pt
        if ($null -eq $km) { Stop-Fly "no coordinates for the approach to $($G.lock_name)" }
        Say "  port $km km"
        if (-not $surfAligned -or ($null -ne $lastKm -and $km -gt $lastKm + 0.05)) {
          Phase surfturn "port $km km: pointing at it by latitude and longitude"
          Set-EdThrottle 50
          # The axes from orbit do not hold after the glide: measure them again the first time here.
          Invoke-EdLatLonAlign $pt 3.0 -Keep:$surfAligned | Out-Null
          $surfAligned = $true; $lastKm = $null; continue
        }
        $lastKm = $km
        if ($km -le 7.5) {
          Phase surfreq "port $km km: inside docking range, asking for docking"
          Set-EdThrottle 25
          Step-EdDockRequest
        } else {
          Phase surfclose "port $km km: half speed"
          Set-EdThrottle 50
        }
        Start-Sleep -Seconds 3; continue
      }
      Stop-Fly "no way to find $($G.lock_name): not a station, body, or surface port with coordinates"
    } catch {
      # After an interdiction was escaped or fled, start again from whatever state the ship is in now.
      if ("$($_.Exception.Message)" -eq 'ED-INTERDICTED') { $script:goPhase = ''; $seenCruise = $false; $cruiseSince = $null; $glide = $false; continue }
      throw
    }
  }
  Stop-Fly "not there after $LimitMin min"
}
