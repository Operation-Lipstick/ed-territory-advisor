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
  launch                         edgoto.ps1 -LaunchOnly: health check, Auto Launch picked on screen, clear the station or pad
  plot      system               plot through the dashboard (COVAS plotToTarget), retry, then the galaxy map search by mouse
  jumps                          fly every jump left in NavRoute.json, one edhop.ps1 per jump (target check, scoop, charge, go around if obscured)
  goto      station [dock]       edgoto.ps1: the in-system autopilot (grid pointing, supercruise assist, checked docking
                                 request, health, interdiction and attack handling); "dock": true to dock there
  approach  station              old name for goto without docking
  land      station              old name for goto with docking (surface ports by latitude and longitude)
  dock      [station]            goto with docking, to the station named or the last one flown to; nothing if docked there
  buy       commodity count      open the market, find the row from Market.json, check the dialog by OCR, set the count, buy
  refuel                         Refuel tab in the docked menu
  sell      commodity [count]    open the market, sell (all if no count); MarketSell confirms
  accept    title system count   open the mission board, read each mission by OCR, accept matching ones (MissionAccepted confirms)
  turnin                         hand in every mission due at this station (edmissions.ps1 knows which): deliver cargo,
                                 donate, claim the reward; MissionCompleted or CargoDepot confirms each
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
# Screen areas below were measured on a 1280x720 client; scale them to the real window size.
Add-Type -Namespace EdRun -Name W -MemberDefinition '[DllImport("user32.dll")] public static extern bool GetClientRect(System.IntPtr h, out RECT r); public struct RECT { public int L,T,R,B; }' -ErrorAction SilentlyContinue
function Get-Client {
  $p = Get-Process EliteDangerous64 -ErrorAction SilentlyContinue | Where-Object MainWindowHandle -ne 0 | Select-Object -First 1
  if (-not $p) { return @{ w = 1280; h = 720 } }
  $r = New-Object EdRun.W+RECT; [EdRun.W]::GetClientRect($p.MainWindowHandle, [ref]$r) | Out-Null
  @{ w = [math]::Max(640, $r.R - $r.L); h = [math]::Max(360, $r.B - $r.T) }
}
# edocr is loaded once here at script scope (dot-sourcing inside a function would lose its functions on return)
. (Join-Path $S 'edocr.ps1') -Load
function Ocr-Load { $script:Cs = Get-Client }
function RT([int]$x, [int]$y, [int]$w, [int]$h, [double]$sc = 1.5) {
  $c = $script:Cs; $kx = $c.w / 1280; $ky = $c.h / 720
  Read-EdText ([int]($x * $kx)) ([int]($y * $ky)) ([int]($w * $kx)) ([int]($h * $ky)) ($sc / [math]::Max(1, $kx))
}
function FW([string]$pat, [int]$x, [int]$y, [int]$w, [int]$h) {
  $c = $script:Cs; $kx = $c.w / 1280; $ky = $c.h / 720
  Find-EdWord $pat ([int]($x * $kx)) ([int]($y * $ky)) ([int]($w * $kx)) ([int]($h * $ky)) (2 / [math]::Max(1, $kx))
}
# A highlighted row or button is filled orange with dark text (measured 12-10: lit 72%, unlit 0%).
function Lit($wd) {
  if (-not $wd) { return $false }
  $x0 = [math]::Max(0, $wd.x - 40); $w = $wd.w + 80; $y0 = [math]::Max(0, $wd.y - 4); $h = $wd.h + 8
  $n = Get-EdOrangeCount $x0 $y0 $w $h
  ($n / ([math]::Ceiling($w / 2) * [math]::Ceiling($h / 2))) -gt 0.35
}
# Starport Services from the docked menu, picked by its highlight (not a blind Select).
function Open-Services {
  Ocr-Load
  Key action:UI_Back action:UI_Back action:UI_Back; Start-Sleep -Milliseconds 800
  for ($i = 0; $i -lt 8; $i++) {
    $sv = FW '^STARPORT$' 380 400 520 300
    if (-not $sv) { Key action:UI_Down; Start-Sleep -Milliseconds 600; continue }
    if (Lit $sv) { Key action:UI_Select; Start-Sleep -Seconds 4; return }
    Key action:UI_Up; Start-Sleep -Milliseconds 500
  }
  Fail 'could not see STARPORT SERVICES highlighted in the docked menu'
}
function CheckCockpit { $g = (St).GuiFocus; if ($g -ne 0) { Fail "screen is not the cockpit (GuiFocus $g). The player may be driving." } }

function Do-Launch {
  if (-not (Flag 0) -and -not (Flag 1)) { Say 'not docked, skipping launch'; return }
  $out = & (Join-Path $S 'edgoto.ps1') -LaunchOnly
  if ($LASTEXITCODE -ne 0) { Fail "launch: $(@($out)[-1])" }
  Say "$(@($out)[-1])"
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
  # One jump routine for everything: edhop checks the next route target, scoops, faces, charges, goes around
  # an obscured target (3 tries) and checks the arrival. Its last line is OK ... or STOP <reason>.
  $ints = 0
  while ((Here) -ne $dest) {
    CheckCockpit
    $hopArgs = @()
    if (-not (Flag 4)) { $hopArgs += '-FromNormal' }      # right after a launch: no star to scoop or pull off
    $out = & (Join-Path $S 'edhop.ps1') @hopArgs
    $line = "$(@($out)[-1])"
    # Interdicted: escaped or fled, so start the hop again from the new state; 3 in one route is enough.
    if ($line -match '^STOP (interdicted|attacked): (ESCAPED|FLED|FOUGHT)') { $ints++; Say $line; if ($ints -ge 3) { Fail "3 interdictions or attacks on this route: $line" }; continue }
    if ($line -notmatch '^OK ') { Fail "jump: $line" }
    Say "jumped: $($line.Substring(3))"
  }
  Say "arrived at $dest"
}

# In-system flying is edgoto.ps1 (the autopilot): grid pointing, supercruise assist, coordinate approach for
# surface ports, checked docking request, health check, interdiction and attack handling.
$script:LastStation = $null
function Do-Goto($station, [bool]$dock) {
  if (-not $station) { $station = $script:LastStation }
  if (-not $station) { Fail 'no station named for this step and none flown to before' }
  $script:LastStation = $station
  $a = @($station); if ($dock) { $a += '-Dock' }
  $out = & (Join-Path $S 'edgoto.ps1') @a
  $code = $LASTEXITCODE
  $out | Where-Object { $_ -match 'docked at|granted|dropped|orbit|arrived|STOPPED|done in' } | Select-Object -Last 3 | ForEach-Object { Say "  $_" }
  if ($code -ne 0) { Fail "goto $station$(if ($dock) { ' (dock)' }): $(@($out)[-1])" }
  if ($dock -and -not (Flag 0) -and -not (Flag 1)) { Fail "goto $station ended but the ship is not docked: $(@($out)[-1])" }
}

function Open-Market {
  # Starport Services (by its highlight), then the Commodities Market tile, picked the same way.
  Open-Services
  for ($i = 0; $i -lt 8; $i++) {
    $cm = FW '^COMMODIT' 0 70 1280 600
    if ($cm -and (Lit $cm)) { Key action:UI_Select; Start-Sleep -Seconds 3; return }
    Key $(if ($i -lt 3) { 'action:UI_Down' } else { 'action:UI_Right' }); Start-Sleep -Milliseconds 500
  }
  Fail 'could not see the Commodities Market tile highlighted'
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
  Ocr-Load
  $txt = RT 300 100 680 500 1.5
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
  Open-Services
  Key action:UI_Up action:UI_Up action:UI_Left action:UI_Left; Start-Sleep -Milliseconds 600
  Key action:UI_Select; Start-Sleep -Seconds 3
  # Some stations ask "Select Mission Board" (Mission Board or Passenger Lounge); Mission Board is highlighted first.
  if ((RT 480 130 500 80 2) -match 'SELECT MISSION') { Key action:UI_Select; Start-Sleep -Seconds 4 }
  # Not $h: dot-sourcing edocr.ps1 declares [int]$X/$Y/$W/$H in this scope.
  $hdr = RT 180 30 500 100 2
  if ($hdr -notmatch 'MISSION BOARD') { Key action:UI_Back action:UI_Back action:UI_Back; Fail "mission board did not open (header read: $hdr)" }
  # The board opens on category tiles (All, Combat, Transportation, Support...) with All highlighted (12-06).
  Key action:UI_Select; Start-Sleep -Seconds 3
  if ((RT 180 250 400 50 2) -notmatch 'MISSIONS') { Fail 'mission list did not open after the category tiles' }
  Say 'mission board open (All)'
}

# Walk the board row by row, open each mission, read it by OCR, accept the ones whose title and
# destination system match, until $count are accepted. Each accept is confirmed by MissionAccepted.
function Do-Accept($title, $system, [int]$count) {
  if (-not (Flag 0)) { Fail 'not docked' }
  Open-Board
  $got = 0; $advance = $true
  for ($row = 1; $row -le 45 -and $got -lt $count; $row++) {
    if ($advance) { Key action:UI_Down; Start-Sleep -Milliseconds 400 }
    $advance = $true
    Key action:UI_Select; Start-Sleep -Milliseconds 1500
    $d = RT 330 130 620 270 1.5
    if ($d -notmatch 'STARPORT|DELIVER|TIME LEFT|OBJECTIVE') { continue }   # nothing opened (locked row or header): stay on the list
    $btn = RT 960 560 320 50 2
    if ($d -match [regex]::Escape($title.ToUpper()) -and $d -match [regex]::Escape($system.ToUpper()) -and $btn -match 'ACCEPT') {
      # The Accept button must be the highlighted control before Select.
      $ab = FW '^ACCEPT' 940 540 340 90
      for ($k = 0; $k -lt 3 -and -not (Lit $ab); $k++) { Key action:UI_Down; Start-Sleep -Milliseconds 500; $ab = FW '^ACCEPT' 940 540 340 90 }
      if (-not (Lit $ab)) { Key action:UI_Back; Fail "the Accept button on row $row is not highlighted (read: $btn)" }
      $m = Mark
      Key action:UI_Select
      # A NOTICE dialog can come up with Cancel highlighted and Accept Mission to its right (12-06).
      $a = WaitEvent $m '"event":"MissionAccepted"' 3
      if (-not $a -and (RT 320 360 400 50 2) -match 'ACCEPT') { Key action:UI_Right; Start-Sleep -Milliseconds 500; Key action:UI_Select; $a = WaitEvent $m '"event":"MissionAccepted"' 6 }
      if (-not $a) { Key action:UI_Back; Fail "pressed Accept on row $row but no MissionAccepted (button read: $btn)" }
      $got++
      Say "accepted $($a.LocalisedName) to $($a.DestinationStation), $($a.DestinationSystem) ($got/$count)"
      Start-Sleep -Milliseconds 1500
      # The accepted row leaves the list, so the next mission moves up into this row.
      if ((RT 330 130 620 270 1.5) -match 'STARPORT|DELIVER|TIME LEFT') { Key action:UI_Back; Start-Sleep -Milliseconds 1000 }
      $advance = $false; $row--
    } else {
      Key action:UI_Back; Start-Sleep -Milliseconds 1000
    }
  }
  if ($got -lt $count) { Fail "accepted only $got of $count '$title' missions to $system" }
  Key action:UI_Back action:UI_Back action:UI_Back
}

# Sell from the market: the commodity's row must be the highlighted one, and the dialog must name it and say
# SELL, before anything is confirmed. count 0 = all of it. MarketSell confirms.
function Do-Sell($commodity, [int]$count) {
  if (-not (Flag 0)) { Fail 'not docked' }
  $have = 0
  try { $c = (Get-Content (Join-Path $ed 'Cargo.json') -Raw | ConvertFrom-Json).Inventory | Where-Object { "$($_.Name_Localised)$($_.Name)" -match [regex]::Escape($commodity) } | Select-Object -First 1; if ($c) { $have = [int]$c.Count } } catch { }
  if ($have -le 0) { Fail "no $commodity in the hold (Cargo.json)" }
  if ($count -le 0 -or $count -gt $have) { $count = $have }
  Open-Market
  $first = ($commodity -split '\s+')[0]
  for ($tab = 0; $tab -lt 2; $tab++) {
    Key action:UI_Right; Start-Sleep -Milliseconds 300
    Key action:UI_Up@4000; Start-Sleep -Milliseconds 300
    $found = $false
    for ($i = 0; $i -lt 90 -and -not $found; $i++) {
      $w = FW "(?i)^$([regex]::Escape($first))" 0 100 1280 560
      if ($w -and (Lit $w)) { $found = $true; break }
      & (Join-Path $S 'edkey.ps1') action:UI_Down -GapMs 150 | Out-Null
    }
    if (-not $found) { Fail "could not find $commodity highlighted in the market list" }
    Key action:UI_Select; Start-Sleep -Seconds 2
    $txt = RT 300 100 680 500 1.5
    if ($txt -match [regex]::Escape($commodity.ToUpper()) -and $txt -match 'SELL') { break }
    Key action:UI_Back; Start-Sleep -Milliseconds 800
    if ($tab -eq 0) { Say '  the dialog is not a sell dialog: switching market tab'; Key action:CycleNextPanel; Start-Sleep -Milliseconds 1200 }
    else { Fail "sell dialog not found for $commodity (read: $txt)" }
  }
  Key action:UI_Left@3000
  for ($i = 1; $i -lt $count; $i++) { & (Join-Path $S 'edkey.ps1') action:UI_Right -GapMs 60 | Out-Null }
  $m = Mark
  Key action:UI_Down; Key action:UI_Select
  $e = WaitEvent $m '"event":"MarketSell"' 10
  if (-not $e) { Fail 'no MarketSell event' }
  Say "sold $($e.Count) $($e.Type) for $($e.TotalSale) cr"
  Key action:UI_Back action:UI_Back action:UI_Back
}

# Hand in every mission due at this station (edmissions.ps1 -Here): deliver cargo, donate, claim the reward.
# Walks the board row by row like accept, opens each, and acts only when the detail names a due mission and the
# hand-in button is highlighted. Proof per mission: CargoDepot (cargo delivered) or MissionCompleted.
function Do-TurnIn {
  if (-not (Flag 0)) { Fail 'not docked' }
  $due = @(((& (Join-Path $S 'edmissions.ps1') -Here -Json) -join "`n" | ConvertFrom-Json).missions)
  if (-not $due) { Say 'no missions due at this station'; return }
  Say "$($due.Count) mission(s) due here: $(($due | ForEach-Object { $_.name }) -join '; ')"
  # match on the first words of each mission's name, as the board prints it (upper case)
  $keys = @($due | ForEach-Object { (("$($_.name)".ToUpper() -replace '[^A-Z0-9 ]', '') -split '\s+' | Select-Object -First 4) -join ' ' })
  Open-Board
  $done = @{}; $events = 0
  for ($row = 1; $row -le 45 -and $done.Count -lt $due.Count; $row++) {
    Key action:UI_Down; Start-Sleep -Milliseconds 400
    Key action:UI_Select; Start-Sleep -Milliseconds 1500
    $d = RT 330 130 620 270 1.5
    $dn = ($d.ToUpper() -replace '[^A-Z0-9 |]', '')
    $hit = $null; for ($k = 0; $k -lt $keys.Count; $k++) { if (-not $done[$k] -and $dn -match [regex]::Escape($keys[$k])) { $hit = $k; break } }
    if ($null -eq $hit) { if ($d -match 'STARPORT|DELIVER|TIME LEFT|OBJECTIVE|REWARD') { Key action:UI_Back; Start-Sleep -Milliseconds 900 }; continue }
    $btn = $null
    for ($t = 0; $t -lt 4 -and -not $btn; $t++) {
      $b = FW '^(DELIVER|HAND|COMPLETE|DONATE|CLAIM|COLLECT)' 900 480 380 200
      if ($b -and (Lit $b)) { $btn = $b } elseif ($b) { Key action:UI_Down; Start-Sleep -Milliseconds 500 } else { Start-Sleep -Milliseconds 500 }
    }
    if (-not $btn) { Say "  row ${row}: '$($due[$hit].name)' open but no highlighted hand-in button"; Key action:UI_Back; Start-Sleep -Milliseconds 900; continue }
    $m = Mark
    Say "  row ${row}: $($btn.text) for '$($due[$hit].name)'"
    Key action:UI_Select; Start-Sleep -Milliseconds 1500
    # A quantity, reward-choice or confirm screen may follow: press the highlighted CONFIRM / ACCEPT / DELIVER / COLLECT.
    $ev = $null
    for ($t = 0; $t -lt 6 -and -not $ev; $t++) {
      $ev = Since $m '"event":"(MissionCompleted|CargoDepot)"' | Select-Object -Last 1
      if ($ev) { break }
      $c = FW '^(CONFIRM|ACCEPT|DELIVER|COLLECT|DONATE|CLAIM)' 200 200 1080 500
      if ($c -and (Lit $c)) { Key action:UI_Select } elseif ($c) { Key action:UI_Down }
      Start-Sleep -Milliseconds 1200
    }
    if (-not $ev) { $ev = WaitEvent $m '"event":"(MissionCompleted|CargoDepot)"' 4 }
    if (-not $ev) { Key action:UI_Back; Fail "pressed $($btn.text) for '$($due[$hit].name)' but the journal shows no CargoDepot or MissionCompleted" }
    $events++
    if ($ev.event -eq 'MissionCompleted') { $done[$hit] = $true; Say "  completed '$($ev.LocalisedName)'$(if ($ev.Reward) { ", $($ev.Reward) cr" })" }
    else { Say "  delivered $($ev.ItemsDelivered) of $($ev.TotalItemsToDeliver) $($ev.CargoType)"; $done[$hit] = $true }
    Start-Sleep -Milliseconds 1500
    if ((RT 330 130 620 270 1.5) -match 'STARPORT|DELIVER|TIME LEFT|REWARD') { Key action:UI_Back; Start-Sleep -Milliseconds 1000 }
    $row--   # a handed-in mission leaves the list: the next one moves up into this row
  }
  Key action:UI_Back action:UI_Back action:UI_Back
  Write-EdOutcome 'mission' 'edrun turnin' $(if ($done.Count -ge $due.Count) { 'ok' } else { 'partial' }) "$($done.Count) of $($due.Count) handed in, $events journal events"
  if ($done.Count -lt $due.Count) { Fail "handed in $($done.Count) of $($due.Count): the rest were not found on the board" }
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
  $desc = "step $($i + 1)/$($steps.Count): $($step.do) $($step.title) $($step.system)$($step.station)$(if ($step.dock) { ' (dock)' })$($step.commodity) $($step.count)$($step.text)".Trim()
  Say $desc
  if ($DryRun) { continue }
  try {
    switch ($step.do) {
      'launch'   { Do-Launch }
      'goto'     { Do-Goto $step.station ([bool]$step.dock) }
      'plot'     { Do-Plot $step.system }
      'jumps'    { Do-Jumps }
      'approach' { Do-Goto $step.station $false }
      'dock'     {
        if (Flag 0) {
          $dk = Since @{ file = (Journal).FullName; n = 0 } '"event":"Docked"' | Select-Object -Last 1
          if ($dk -and (-not $step.station -or $dk.StationName -eq $step.station)) { Say "already docked at $($dk.StationName)"; break }
        }
        Do-Goto $step.station $true
      }
      'land'     { Do-Goto $step.station $true }
      'sell'     { Do-Sell $step.commodity $(if ($step.count) { [int]$step.count } else { 0 }) }
      'turnin'   { Do-TurnIn }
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
