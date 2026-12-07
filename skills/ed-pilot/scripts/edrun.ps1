<#
EXPERIMENTAL (12-06): several runs stopped in the first three steps. Watch the first run of any plan.
Run a whole mission from a plan file, step after step, with no pause between steps.
Confirms every step from the game files (journal, Status.json, NavRoute.json, Market.json) and the COVAS log,
reads the screen only for the compass. Stops and says why the moment a step fails or the player takes over.

  edrun.ps1 -Plan hoses.json                     run it (a bare name is looked up in %LOCALAPPDATA%\EDPilot\plans)
  edrun.ps1 -Plan hoses.json -DryRun             print the steps only
  edrun.ps1 -Plan hoses.json -From 4             start at step 4 (1-based)
Every step's result goes into the outcome memory (edlearn.ps1) as action = the step name, method = edrun.

Plan steps (JSON array "steps"), each {"do": ..., ...}:
  launch                         Auto Launch from the docked menu, wait for the docking computer to finish, boost out of mass lock
  plot      system               plot through the dashboard (COVAS plotToTarget), retry, then the galaxy map search by mouse
  jumps                          fly every jump left in NavRoute.json (off the star, charge, track the compass dot, escape vector if blocked)
  approach  station              COVAS targets the station, supercruise at 50%, track the compass dot, drop when the HUD shows DISENGAGE
  dock                           COVAS requests docking, throttle zero, wait for Docked
  buy       commodity count      open the market, find the row from Market.json, check the dialog by OCR, set the count, buy
  refuel                         Refuel tab in the docked menu
  accept    title system count   open the mission board, read each mission by OCR, accept matching ones (MissionAccepted confirms)
  handover  text                 stop and tell the player (for steps no script can do, such as landing at a settlement)
#>
param([Parameter(Mandatory)][string]$Plan, [int]$From = 1, [switch]$DryRun)
$ErrorActionPreference = 'Continue'
$S = $PSScriptRoot
. (Join-Path $S 'edloglib.ps1')
$ed = Join-Path $env:USERPROFILE 'Saved Games\Frontier Developments\Elite Dangerous'
$statusFile = Join-Path $ed 'Status.json'

function Say($t) { $line = "$(Get-Date -f HH:mm:ss) $t"; Write-Output $line; Write-EdLog 'run' $t }
function Key { & (Join-Path $S 'edkey.ps1') @args | Out-Null }
function St { for ($i = 0; $i -lt 5; $i++) { try { return Get-Content $statusFile -Raw | ConvertFrom-Json } catch { Start-Sleep -Milliseconds 100 } } }
function Flag([int]$bit) { [bool]((St).Flags -band (1 -shl $bit)) }
function Journal { Get-ChildItem (Join-Path $ed 'Journal.*.log') | Sort-Object LastWriteTime | Select-Object -Last 1 }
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
function Route { try { (Get-Content (Join-Path $ed 'NavRoute.json') -Raw | ConvertFrom-Json).Route } catch { @() } }
function Here { (& (Join-Path $S 'edstate.ps1') | Select-String '^system:') -replace '^system:\s*', '' }
function Track([int]$sec) { & (Join-Path $S 'edtrack.ps1') -Seconds $sec | Out-Null }
function Covas([string]$t) { & (Join-Path $S 'edcovas.ps1') $t | Out-Null }
function Fail($why) { Say "STOPPED: $why"; throw $why }
# The player driving: any GUI we did not open while we expect the cockpit.
function CheckCockpit { $g = (St).GuiFocus; if ($g -ne 0) { Fail "screen is not the cockpit (GuiFocus $g). The player may be driving." } }

function Do-Launch {
  if (-not (Flag 0)) { Say 'not docked, skipping launch'; return }
  # Close any station screen (mission board, outfitting) back to the docked menu first (failed run 1, 12-06).
  Key action:UI_Back action:UI_Back action:UI_Back; Start-Sleep -Milliseconds 800
  $m = Mark
  Key action:UI_Down action:UI_Down action:UI_Down; Start-Sleep -Milliseconds 300; Key action:UI_Up; Start-Sleep -Milliseconds 300; Key action:UI_Select
  if (-not (WaitEvent $m '"event":"Undocked"' 45)) { Fail 'no Undocked event after Auto Launch' }
  Say 'undocked; waiting for the docking computer to hand back control'
  $t0 = Get-Date
  while (((Get-Date) - $t0).TotalSeconds -lt 60) {
    $mus = Since $m '"event":"Music"' | Select-Object -Last 1
    if ($mus -and $mus.MusicTrack -ne 'DockingComputer' -and ((Get-Date) - $t0).TotalSeconds -gt 8) { break }
    Start-Sleep 1
  }
  Key action:SetSpeed100 action:UseBoostJuice
  $t = 0; while ((Flag 16) -and $t -lt 90) { Start-Sleep 2; $t += 2; if ($t % 8 -eq 0) { Key action:UseBoostJuice } }
  if (Flag 16) { Fail 'still mass locked after 90 s' }
  Say "clear of mass lock after $t s"
}

function Do-Plot($system) {
  $before = (Get-Item (Join-Path $ed 'NavRoute.json')).LastWriteTime
  for ($try = 1; $try -le 2; $try++) {
    CheckCockpit
    & (Join-Path $S 'edcovas.ps1') -Plot $system | Out-Null
    $t = 0
    while ($t -lt 30) {
      Start-Sleep 2; $t += 2
      $r = Route
      if ((Get-Item (Join-Path $ed 'NavRoute.json')).LastWriteTime -gt $before -and $r.Count -gt 0 -and $r[-1].StarSystem -eq $system) { Say "route via COVAS: $(($r | % StarSystem) -join ' > ')"; return }
    }
    $reply = & (Join-Path $S 'edcovas.ps1') -Read 1
    Say "COVAS plot try $try failed: $reply"
    # COVAS leaves the galaxy map open when it fails; close it before the next try.
    if ((St).GuiFocus -eq 6) { Key action:GalaxyMapOpen; Start-Sleep -Milliseconds 1200 }
  }
  Say 'plotting in the galaxy map by mouse'
  Key action:GalaxyMapOpen; Start-Sleep -Milliseconds 2500
  if ((St).GuiFocus -ne 6) { Fail 'galaxy map did not open' }
  & (Join-Path $S 'edmouse.ps1') 600 84 -Text $system -Enter | Out-Null; Start-Sleep -Milliseconds 1800
  & (Join-Path $S 'edmouse.ps1') 550 104 | Out-Null; Start-Sleep -Seconds 3
  & (Join-Path $S 'edmouse.ps1') 640 358 -Hold 3000 | Out-Null; Start-Sleep -Seconds 2
  $r = Route
  Key action:GalaxyMapOpen; Start-Sleep -Milliseconds 1200
  Key action:HeadLookReset   # mouse head look: the clicks leave the cockpit view turned (12-06)
  if ($r.Count -gt 0 -and $r[-1].StarSystem -eq $system) { Say "route via map: $(($r | % StarSystem) -join ' > ')" } else { Fail "route to $system not set" }
}

function Do-Jumps {
  $r = Route; if ($r.Count -lt 2) { Fail 'no route in NavRoute.json' }
  $dest = $r[-1].StarSystem
  while ((Here) -ne $dest) {
    CheckCockpit
    $stat = St
    if ($stat.Flags -band 64) { Key action:DeployHardpointToggle }
    Key action:HeadLookReset action:SetSpeed100
    if ($stat.Flags -band 65536) { Key action:UseBoostJuice; Start-Sleep 4; continue }
    # Target the next system in the route, never the final one (a direct jump can exceed the range).
    $here = Here; $rt = Route; $k = [array]::IndexOf(@($rt.StarSystem), $here)
    $next = if ($k -ge 0 -and $k + 1 -lt $rt.Count) { $rt[$k + 1].StarSystem } else { $rt[1].StarSystem }
    for ($try = 0; $try -lt 3; $try++) {
      $tg = "$(& (Join-Path $S 'edstate.ps1') | Select-String '^target:')" -replace '^target:\s*', ''
      if ($tg -eq $next) { break }
      Key action:TargetNextRouteSystem; Start-Sleep -Milliseconds 800
    }
    if ($tg -ne $next) { Fail "could not target the next route system $next (target is $tg)" }
    Say "target $next"
    $m = Mark
    Key action:HyperSuperCombination
    Start-Sleep -Milliseconds 1500
    if (-not (Flag 17) -and -not (Since $m '"event":"StartJump"')) {
      Say 'charge did not start or dropped: destination obscured, using the escape vector'
      & (Join-Path $S 'edalign.ps1') -Seconds 60 | Out-Null
    } else {
      # One continuous tracker run through the whole charge (2 s pieces were choppy, 12-06).
      & (Join-Path $S 'edtrack.ps1') -Seconds 25 -UntilChargeEnds | Out-Null
      if (-not (Since $m '"event":"StartJump"') -and -not (Flag 17)) { Say 'charge dropped while aligning: escape vector'; & (Join-Path $S 'edalign.ps1') -Seconds 60 | Out-Null }
    }
    $j = WaitEvent $m '"event":"FSDJump"' 60
    if (-not $j) { Fail 'no FSDJump within 60 s of the charge' }
    Say "jumped: $($j.StarSystem) ($([math]::Round($j.FuelLevel,1)) t fuel)"
    Start-Sleep -Seconds 4
    # Arrival faces the star: turn off it before the next charge.
    Key action:HeadLookReset action:PitchUpButton@2500
  }
  Say "arrived at $dest"
}

function Do-Approach($station) {
  CheckCockpit
  Covas "Target the station $station in this system. Only set the target, do not touch throttle or steering."
  $t = 0; while ($t -lt 20) { if ("$(& (Join-Path $S 'edstate.ps1') | Select-String 'target:')" -match [regex]::Escape($station)) { break }; Start-Sleep 1; $t++ }
  if ($t -ge 20) { Fail "COVAS did not target $station" }
  Say "target $station set"
  if (-not (Flag 4)) {
    Key action:SetSpeed50; Track 3; $m = Mark; Key action:HyperSuperCombination
    if (-not (WaitEvent $m '"event":"SupercruiseEntry"' 30)) { Fail 'no SupercruiseEntry' }
  }
  # 50% keeps it out of the overspeed drop near planets (A 4 b, 12-06).
  Key action:SetSpeed50
  . (Join-Path $S 'edocr.ps1') -Load
  $m = Mark; $t0 = Get-Date; $lastPress = (Get-Date).AddSeconds(-30)
  while (((Get-Date) - $t0).TotalMinutes -lt 15) {
    Track 4
    $ex = Since $m '"event":"SupercruiseExit"' | Select-Object -Last 1
    if ($ex) { Say "dropped out near $($ex.Body)"; break }
    # Drop only when the HUD says DISENGAGE (in range and slow enough); a blind press far out dropped us in deep space.
    $txt = Read-EdText 340 140 600 380 1.5
    if ($txt -match 'DISENGAGE' -and ((Get-Date) - $lastPress).TotalSeconds -ge 6) {
      Say "DISENGAGE seen, dropping"; Key action:Supercruise; $lastPress = Get-Date
    }
  }
  if (Flag 4) { Fail 'still in supercruise after 15 min' }
  $stn = Since $m '"event":"SupercruiseExit"' | Select-Object -Last 1
  if ($stn.BodyType -and $stn.BodyType -ne 'Station') { Say "dropped at a $($stn.BodyType), not the station; check distance" }
  Key action:SetSpeed100; Track 15; Key action:SetSpeedZero
}

# Planetary settlement: never press drop. 75% throttle far out (it slows itself near the target),
# 50% once orbital cruise starts (ApproachBody), and the game glides us out on its own.
function Do-Land($station) {
  CheckCockpit
  Covas "Target the station $station in this system. Only set the target, do not touch throttle or steering."
  $t = 0; while ($t -lt 20) { if ("$(& (Join-Path $S 'edstate.ps1') | Select-String 'target:')" -match [regex]::Escape($station)) { break }; Start-Sleep 1; $t++ }
  if ($t -ge 20) { Fail "COVAS did not target $station" }
  Say "target $station set"
  if (-not (Flag 4)) {
    Key action:SetSpeed50; Track 3; $m = Mark; Key action:HyperSuperCombination
    if (-not (WaitEvent $m '"event":"SupercruiseEntry"' 30)) { Fail 'no SupercruiseEntry' }
  }
  Key action:SetSpeed75
  $m = Mark; $t0 = Get-Date; $slowed = $false
  while (((Get-Date) - $t0).TotalMinutes -lt 20) {
    Track 4
    if (-not $slowed -and (Since $m '"event":"(ApproachBody|ApproachSettlement)"')) { Key action:SetSpeed50; $slowed = $true; Say 'orbital cruise, 50%' }
    $x = Since $m '"event":"SupercruiseExit"' | Select-Object -Last 1
    if ($x) { Say "glided out near $($x.Body)"; break }
  }
  if (Flag 4) { Fail 'still in supercruise after 20 min' }
  if (Since $m '"event":"Touchdown"') { Fail 'touched down before the pad' }
  Key action:SetSpeedZero
}

function Do-Dock {
  $m = Mark
  Covas 'Request docking at the station we are next to.'
  $g = WaitEvent $m '"event":"Docking(Granted|Denied)"' 25
  if (-not $g) { Fail 'no docking reply within 25 s' }
  if ($g.event -eq 'DockingDenied') { Fail "docking denied: $($g.Reason)" }
  Key action:SetSpeedZero
  Say "docking granted, pad $($g.LandingPad); docking computer has it"
  if (-not (WaitEvent $m '"event":"Docked"' 300)) { Fail 'not docked within 5 min' }
  Say 'docked'
}

function Open-Market {
  # Docked menu: Starport Services, then Commodities Market (below Mission Board).
  Key action:UI_Back action:UI_Back action:UI_Back; Start-Sleep -Milliseconds 500
  Key action:UI_Select; Start-Sleep -Seconds 3
  Key action:UI_Down; Start-Sleep -Milliseconds 400; Key action:UI_Select; Start-Sleep -Seconds 3
}

function Do-Buy($commodity, [int]$count) {
  if (-not (Flag 0)) { Fail 'not docked' }
  $t0 = Get-Date
  Open-Market
  $mf = Join-Path $ed 'Market.json'
  $w = 0; while ((Get-Item $mf).LastWriteTime -lt $t0.AddSeconds(-2) -and $w -lt 20) { Start-Sleep 1; $w++ }
  if ((Get-Item $mf).LastWriteTime -lt $t0.AddSeconds(-2)) { Fail 'market did not open (Market.json not rewritten in 20 s)' }
  Start-Sleep -Milliseconds 500
  $mk = Get-Content $mf -Raw | ConvertFrom-Json
  $list = @($mk.Items | Where-Object { $_.Stock -gt 0 } | Sort-Object Category_Localised, Name_Localised)
  $row = [array]::IndexOf(@($list.Name_Localised), $commodity)
  if ($row -lt 0) { Fail "$commodity not on sale at $($mk.StationName)" }
  Say "$commodity is row $row at $($mk.StationName)"
  # The list keeps the last selected row, so go to the top first.
  Key action:UI_Right; Start-Sleep -Milliseconds 300
  Key action:UI_Up@4000; Start-Sleep -Milliseconds 300
  for ($i = 0; $i -lt $row; $i++) { & (Join-Path $S 'edkey.ps1') action:UI_Down -GapMs 120 | Out-Null }
  Key action:UI_Select; Start-Sleep -Seconds 2
  . (Join-Path $S 'edocr.ps1') -Load
  $txt = Read-EdText 300 100 680 500 1.5
  if ($txt -and $txt -notmatch [regex]::Escape($commodity.ToUpper()) -and $txt -notmatch [regex]::Escape($commodity)) { Key action:UI_Back; Fail "buy dialog shows something else: $txt" }
  # Quantity: hold left to the minimum, then tap right up to the count.
  Key action:UI_Left@3000
  for ($i = 1; $i -lt $count; $i++) { & (Join-Path $S 'edkey.ps1') action:UI_Right -GapMs 60 | Out-Null }
  $m = Mark
  Key action:UI_Down; Key action:UI_Select
  $b = WaitEvent $m '"event":"MarketBuy"' 10
  if (-not $b) { Fail 'no MarketBuy event' }
  Say "bought $($b.Count) $($b.Type) for $($b.TotalCost) cr"
  if ($b.Count -ne $count) { Say "WARNING: wanted $count, bought $($b.Count)" }
  Key action:UI_Back action:UI_Back action:UI_Back
}

function Open-Board {
  # Docked menu: Starport Services, then Mission Board (first item). Opened fresh, no row is highlighted
  # and the first UI_Down lands on row 1 (seen 12-06).
  # Starport Services is a grid with Mission Board top-left; it remembers the last tile, so steer up and
  # left before selecting, and confirm the board by OCR (12-06: a blind Select opened the market instead).
  . (Join-Path $S 'edocr.ps1') -Load
  Key action:UI_Back action:UI_Back action:UI_Back; Start-Sleep -Milliseconds 800
  Key action:UI_Select; Start-Sleep -Seconds 4
  Key action:UI_Up action:UI_Up action:UI_Left action:UI_Left; Start-Sleep -Milliseconds 600
  Key action:UI_Select; Start-Sleep -Seconds 3
  # Some stations ask "Select Mission Board" (Mission Board or Passenger Lounge); Mission Board is highlighted first.
  if ((Read-EdText 480 130 500 80 2) -match 'SELECT MISSION') { Key action:UI_Select; Start-Sleep -Seconds 4 }
  # Not $h: dot-sourcing edocr.ps1 declares [int]$X/$Y/$W/$H in this scope.
  $hdr = Read-EdText 180 30 500 100 2
  if ($hdr -notmatch 'MISSION BOARD') { Key action:UI_Back action:UI_Back action:UI_Back; Fail "mission board did not open (header read: $hdr)" }
  # The board opens on category tiles (All, Combat, Transportation, Support...) with All highlighted (12-06).
  Key action:UI_Select; Start-Sleep -Seconds 3
  if ((Read-EdText 180 250 400 50 2) -notmatch 'MISSIONS') { Fail 'mission list did not open after the category tiles' }
  Say 'mission board open (All)'
}

# Walk the board row by row, open each mission, read it by OCR, accept the ones whose title and
# destination system match, until $count are accepted. Each accept is confirmed by MissionAccepted.
function Do-Accept($title, $system, [int]$count) {
  if (-not (Flag 0)) { Fail 'not docked' }
  . (Join-Path $S 'edocr.ps1') -Load
  Open-Board
  $got = 0; $advance = $true
  for ($row = 1; $row -le 45 -and $got -lt $count; $row++) {
    if ($advance) { Key action:UI_Down; Start-Sleep -Milliseconds 400 }
    $advance = $true
    Key action:UI_Select; Start-Sleep -Milliseconds 1500
    $d = Read-EdText 330 130 620 270 1.5
    if ($d -notmatch 'STARPORT|DELIVER|TIME LEFT|OBJECTIVE') { continue }   # nothing opened (locked row or header): stay on the list
    $btn = Read-EdText 960 560 320 50 2
    if ($d -match [regex]::Escape($title.ToUpper()) -and $d -match [regex]::Escape($system.ToUpper()) -and $btn -match 'ACCEPT') {
      $m = Mark
      Key action:UI_Select
      # A NOTICE dialog can come up with Cancel highlighted and Accept Mission to its right (12-06).
      $a = WaitEvent $m '"event":"MissionAccepted"' 3
      if (-not $a -and (Read-EdText 320 360 400 50 2) -match 'ACCEPT') { Key action:UI_Right; Start-Sleep -Milliseconds 500; Key action:UI_Select; $a = WaitEvent $m '"event":"MissionAccepted"' 6 }
      if (-not $a) { Key action:UI_Back; Fail "pressed Accept on row $row but no MissionAccepted (button read: $btn)" }
      $got++
      Say "accepted $($a.LocalisedName) to $($a.DestinationStation), $($a.DestinationSystem) ($got/$count)"
      Start-Sleep -Milliseconds 1500
      # The accepted row leaves the list, so the next mission moves up into this row.
      if ((Read-EdText 330 130 620 270 1.5) -match 'STARPORT|DELIVER|TIME LEFT') { Key action:UI_Back; Start-Sleep -Milliseconds 1000 }
      $advance = $false; $row--
    } else {
      Key action:UI_Back; Start-Sleep -Milliseconds 1000
    }
  }
  if ($got -lt $count) { Fail "accepted only $got of $count '$title' missions to $system" }
  Key action:UI_Back action:UI_Back action:UI_Back
}

function Do-Refuel {
  if (-not (Flag 0)) { Fail 'not docked' }
  $m = Mark
  Key action:UI_Back action:UI_Back action:UI_Back; Start-Sleep -Milliseconds 500
  Key action:UI_Up; Start-Sleep -Milliseconds 400; Key action:UI_Select
  $r = WaitEvent $m '"event":"Refuel(All|Partial)"' 6
  if ($r) { Say "refuelled $([math]::Round($r.Amount,1)) t for $($r.Cost) cr" } else { Say 'no refuel event (tank may already be full)' }
}

if (-not (Test-Path $Plan)) { $p2 = Join-Path (Join-Path $script:EdDataDir 'plans') $Plan; if (-not (Test-Path $p2)) { $p2 = "$p2.json" }; if (Test-Path $p2) { $Plan = $p2 } else { throw "plan not found: $Plan" } }
$steps = (Get-Content $Plan -Raw | ConvertFrom-Json).steps
for ($i = $From - 1; $i -lt $steps.Count; $i++) {
  $step = $steps[$i]
  $desc = "step $($i + 1)/$($steps.Count): $($step.do) $($step.title) $($step.system)$($step.station)$($step.commodity) $($step.count)$($step.text)".Trim()
  Say $desc
  if ($DryRun) { continue }
  try {
    switch ($step.do) {
      'launch'   { Do-Launch }
      'plot'     { Do-Plot $step.system }
      'jumps'    { Do-Jumps }
      'approach' { Do-Approach $step.station }
      'dock'     { Do-Dock }
      'land'     { Do-Land $step.station }
      'buy'      { Do-Buy $step.commodity $step.count }
      'refuel'   { Do-Refuel }
      'accept'   { Do-Accept $step.title $step.system $step.count }
      'handover' { Say "HANDOVER: $($step.text)"; exit 3 }
      default    { Fail "unknown step $($step.do)" }
    }
    Write-EdOutcome $step.do 'edrun' 'ok' $desc
  } catch { Write-EdOutcome $step.do 'edrun' 'fail' "$($_.Exception.Message)"; Say "ERROR: $($_.Exception.Message) at line $($_.InvocationInfo.ScriptLineNumber)"; Say "resume with: edrun.ps1 -Plan `"$Plan`" -From $($i + 1)"; exit 2 }
}
Say 'plan finished'
