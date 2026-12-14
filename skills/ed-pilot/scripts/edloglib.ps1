# Functions for the ed-pilot session log and outcome memory. Dot-source this file.
# edlog.ps1 is the command-line front end for the log, edlearn.ps1 for the memory.
#
# Everything personal lives in the data folder, never in the skill folder, so reinstalling the skill
# keeps the logs and what the pilot has learned:
#   %LOCALAPPDATA%\EDPilot\logs\YYYY-MM-DD.log      one line per key, reading and note
#   %LOCALAPPDATA%\EDPilot\logs\shots\              compass and HUD crops
#   %LOCALAPPDATA%\EDPilot\memory\outcomes.jsonl    every attempt: action, method, result, game conditions
#   %LOCALAPPDATA%\EDPilot\memory\lessons.md        rules learned from the outcomes, read before flying
#   %LOCALAPPDATA%\EDPilot\plans\                   mission plans for edrun.ps1
# Set ED_PILOT_DATA to use another folder.
$script:EdDataDir = if ($env:ED_PILOT_DATA) { $env:ED_PILOT_DATA } else { Join-Path $env:LOCALAPPDATA 'EDPilot' }
$script:EdLogDir = Join-Path $script:EdDataDir 'logs'
$script:EdShotDir = Join-Path $script:EdLogDir 'shots'
$script:EdMemDir = Join-Path $script:EdDataDir 'memory'
$script:EdDir = Join-Path $env:USERPROFILE 'Saved Games\Frontier Developments\Elite Dangerous'

function Get-EdShotDir { if (-not (Test-Path $script:EdShotDir)) { New-Item -ItemType Directory -Force $script:EdShotDir | Out-Null }; $script:EdShotDir }

# Supercruise Overcharge (Orin, 2026-12-11): on a ship with an overcharge drive, boost pressed in supercruise turns
# overcharge on, and it burned a 16.6 t tank in about 5 minutes. A boost sent during an FSD charge can land just
# after the ship enters supercruise (Status.json lags a few seconds), so boost only in normal space with no charge
# running. Every script boosts through Send-EdBoost; it returns $true when it pressed, $false when it held off.
function Get-EdStatusFlags {
  $f = Join-Path $script:EdDir 'Status.json'
  for ($i = 0; $i -lt 5; $i++) { try { $o = Get-Content $f -Raw -ErrorAction Stop | ConvertFrom-Json; if ($o -and $o.Flags) { return [int64]$o.Flags } } catch { }; Start-Sleep -Milliseconds 100 }
  $null
}
function Test-EdBoostSafe {
  $fl = Get-EdStatusFlags
  if ($null -eq $fl) { return $false }                       # unknown state: do not risk it
  $bit = { param($b) [bool]($fl -band ([int64]1 -shl $b)) }
  -not ((& $bit 4) -or (& $bit 17) -or (& $bit 30) -or (& $bit 0) -or (& $bit 1))   # supercruise, FSD charging, hyperspace, docked, landed
}
function Send-EdBoost {
  if (-not (Test-EdBoostSafe)) { Write-EdLog 'boost' 'held off: supercruise, FSD charging or status unknown (overcharge guard)'; return $false }
  & (Join-Path $PSScriptRoot 'edkey.ps1') action:UseBoostJuice | Out-Null
  $true
}
# After any flee or escape that ends in supercruise: watch FuelMain for a few seconds. A fall of more than
# 0.25 t in 8 s outside a jump means overcharge is on; one boost press turns it off. Returns OK, FIXED or DRAINING.
function Test-EdOverchargeDrain([int]$Seconds = 8) {
  $f = Join-Path $script:EdDir 'Status.json'
  function FuelNow { try { [double]((Get-Content $f -Raw -ErrorAction Stop | ConvertFrom-Json).Fuel.FuelMain) } catch { $null } }
  $a = FuelNow; Start-Sleep -Seconds $Seconds; $b = FuelNow
  if ($null -eq $a -or $null -eq $b -or ($a - $b) -lt 0.25) { return 'OK' }
  Write-EdLog 'boost' "fuel fell $([math]::Round($a - $b, 2)) t in $Seconds s: overcharge on, pressing boost once to turn it off"
  & (Join-Path $PSScriptRoot 'edkey.ps1') action:UseBoostJuice | Out-Null
  Start-Sleep -Seconds 2; $a = FuelNow; Start-Sleep -Seconds $Seconds; $b = FuelNow
  if ($null -ne $a -and $null -ne $b -and ($a - $b) -ge 0.25) { Write-EdLog 'boost' 'fuel still falling after the boost press'; return 'DRAINING' }
  'FIXED'
}

function Get-EdSnapshot {
  $flagNames = @{ 0='Docked';1='Landed';2='GearDown';3='Shields';4='Supercruise';5='FAOff';6='Hardpoints';9='CargoScoop';
    11='ScoopingFuel';16='MassLocked';17='FsdCharging';18='FsdCooldown';19='LowFuel';20='Overheating';22='InDanger';
    23='Interdicted';24='MainShip';30='FsdJump' }
  try {
    $s = Get-Content (Join-Path $script:EdDir 'Status.json') -Raw -ErrorAction Stop | ConvertFrom-Json
    $f = [int64]$s.Flags
    $set = @($flagNames.Keys | Sort-Object | Where-Object { $f -band ([int64]1 -shl $_) } | ForEach-Object { $flagNames[$_] }) -join ','
    $fuel = if ($s.Fuel) { '{0:N1}t' -f $s.Fuel.FuelMain } else { '?' }
    $sys = ''
    $j = Get-ChildItem $script:EdDir -Filter 'Journal.*.log' -ErrorAction SilentlyContinue | Sort-Object LastWriteTime | Select-Object -Last 1
    if ($j) {
      $loc = Get-Content $j.FullName -Tail 400 | Select-String '"event":"(Location|FSDJump|CarrierJump)"' | Select-Object -Last 1
      if ($loc -and $loc.Line -match '"StarSystem":"([^"]+)"') { $sys = $Matches[1] }
    }
    return "sys=$sys fuel=$fuel gui=$($s.GuiFocus) pips=$($s.Pips -join '/') flags=$set"
  } catch { return 'status=unreadable' }
}

function Write-EdLog([string]$kind, [string]$text, [string]$path) {
  try {
    if (-not (Test-Path $script:EdLogDir)) { New-Item -ItemType Directory -Force $script:EdLogDir | Out-Null }
    $file = Join-Path $script:EdLogDir ((Get-Date -Format 'yyyy-MM-dd') + '.log')
    $line = "{0}`t{1}`t{2}`t{3}" -f (Get-Date -Format 'HH:mm:ss.fff'), $kind, (Get-EdSnapshot), $text
    if ($path) { $line += "`t[$path]" }
    Add-Content -Path $file -Value $line -Encoding utf8
  } catch { }  # logging must never stop a key from being sent
}

# The game conditions an attempt happened under, read from Status.json and the journal.
# These are what edlearn.ps1 matches on when it advises which method to use.
function Get-EdConditions {
  $c = [ordered]@{}
  try {
    $s = Get-Content (Join-Path $script:EdDir 'Status.json') -Raw -ErrorAction Stop | ConvertFrom-Json
    $f = [int64]$s.Flags
    $bit = { param($b) [bool]($f -band ([int64]1 -shl $b)) }
    $c.place = if (& $bit 0) { 'docked' } elseif (& $bit 1) { 'landed' } elseif (& $bit 4) { 'supercruise' } else { 'normal' }
    $c.hardpoints = & $bit 6
    $c.mass_locked = & $bit 16
    $c.overheating = & $bit 20
    $c.in_danger = & $bit 22
    $c.fsd_charging = & $bit 17
    $c.scooping = & $bit 11
    $c.gui = [int]$s.GuiFocus
    if ($s.Fuel) { $c.fuel = [math]::Round([double]$s.Fuel.FuelMain, 1) }
    if ($s.Pips) { $c.eng_pips = [int]$s.Pips[1] }
    if ($s.Destination -and $s.Destination.Name) { $c.target = [string]$s.Destination.Name }
  } catch { $c.status = 'unreadable' }
  try {
    $j = Get-ChildItem $script:EdDir -Filter 'Journal.*.log' -ErrorAction SilentlyContinue | Sort-Object LastWriteTime | Select-Object -Last 1
    if ($j) {
      $tail = @(Get-Content $j.FullName -Tail 600)
      $now = [DateTime]::UtcNow
      $loc = $tail | Where-Object { $_ -match '"event":"(Location|FSDJump|CarrierJump)"' } | Select-Object -Last 1
      if ($loc) {
        $lj = $loc | ConvertFrom-Json; $c.system = [string]$lj.StarSystem
        if ($lj.event -eq 'FSDJump') { $c.secs_since_jump = [int]($now - [DateTime]::Parse($lj.timestamp).ToUniversalTime()).TotalSeconds }
      }
      $star = $tail | Where-Object { $_ -match '"event":"Scan"' -and $_ -match '"DistanceFromArrivalLS":0\.0' } | Select-Object -Last 1
      if ($star) { $sj = $star | ConvertFrom-Json; if ($sj.StarSystem -eq $c.system -and $sj.StarType) { $c.star = [string]$sj.StarType } }
      $heat = $tail | Where-Object { $_ -match '"event":"(HeatWarning|HeatDamage)"' } | Select-Object -Last 1
      if ($heat) { $hj = $heat | ConvertFrom-Json; $c.secs_since_heat = [int]($now - [DateTime]::Parse($hj.timestamp).ToUniversalTime()).TotalSeconds }
      $hull = $tail | Where-Object { $_ -match '"event":"(HullDamage|Loadout)"' } | Select-Object -Last 1
      if ($hull) { $hj = $hull | ConvertFrom-Json; $h = if ($hj.event -eq 'Loadout') { $hj.HullHealth } else { $hj.Health }; if ($h -ne $null) { $c.hull = [math]::Round([double]$h, 2) } }
      $drop = $tail | Where-Object { $_ -match '"event":"SupercruiseExit"' } | Select-Object -Last 1
      if ($drop) { $dj = $drop | ConvertFrom-Json; if ($dj.StarSystem -eq $c.system) { $c.last_drop_body = [string]$dj.BodyType } }
    }
  } catch { }
  $a = Get-EdAssists
  if ($a) { $c.sca = $a.supercruise_assist; $c.docking_computer = $a.docking_computer }
  $c
}

# The flight assists the current ship has, from the newest Loadout in the journals.
# A module counts only when it is fitted, switched on and above 0% health.
# Returns $null when no Loadout is found.
function Get-EdAssists {
  $load = $null
  $journals = Get-ChildItem $script:EdDir -Filter 'Journal.*.log' -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 5
  foreach ($j in $journals) {
    $line = Get-Content $j.FullName -ErrorAction SilentlyContinue | Where-Object { $_ -match '"event":"Loadout"' } | Select-Object -Last 1
    if ($line) { try { $load = $line | ConvertFrom-Json } catch { }; if ($load) { break } }
  }
  if (-not $load) { return $null }
  $mods = @($load.Modules)
  $works = { param($m) $m -and $m.On -ne $false -and ($null -eq $m.Health -or [double]$m.Health -gt 0) }
  $find = { param($pattern) $mods | Where-Object { $_.Item -match $pattern } | Select-Object -First 1 }
  $sca = & $find 'int_supercruiseassist'
  $adc = & $find 'int_dockingcomputer_advanced'
  $sdc = & $find 'int_dockingcomputer_standard'
  $afmu = & $find 'int_repairer'
  $scoop = & $find 'int_fuelscoop'
  $dc = if (& $works $adc) { 'advanced' } elseif (& $works $sdc) { 'standard' } else { 'none' }
  [ordered]@{
    ship = "$($load.Ship) (ShipID $($load.ShipID))"
    loadout_time = $load.timestamp
    supercruise_assist = [bool](& $works $sca)
    docking_computer = $dc
    afmu = [bool](& $works $afmu)
    fuel_scoop = [bool](& $works $scoop)
  }
}

# Record one attempt in the outcome memory. Scripts call this at the end of each manoeuvre;
# manual flying records through edlearn.ps1 record. result: ok, fail or partial.
function Write-EdOutcome([string]$action, [string]$method, [string]$result, [string]$note, [hashtable]$extra, [string]$source = 'script') {
  try {
    if (-not (Test-Path $script:EdMemDir)) { New-Item -ItemType Directory -Force $script:EdMemDir | Out-Null }
    $cond = Get-EdConditions
    if ($extra) { foreach ($k in $extra.Keys) { $cond[$k] = $extra[$k] } }
    $o = [ordered]@{ time = (Get-Date).ToString('s'); action = $action; method = $method; result = $result; note = $note; source = $source; cond = $cond }
    Add-Content -Path (Join-Path $script:EdMemDir 'outcomes.jsonl') -Value ($o | ConvertTo-Json -Compress -Depth 4) -Encoding utf8
    Write-EdLog 'outcome' "$action/$method -> $result $note"
  } catch { }
}
