<#
Ship health from the journals: hull and every module, with what to do about it.
  edhealth.ps1            one line: OK ..., WARN ..., REBOOT <slots> ..., REPAIR ..., or STOP ...
  edhealth.ps1 -Json      the full picture as JSON
  edhealth.ps1 -Fix       on REBOOT, run Reboot/Repair (normal space, not in danger), then say the health again
Module health comes from the newest Loadout (written on docking, outfitting, repair, ship swap: not live in
flight), updated by later Repair, RepairAll, RebootRepair and AfmuRepairs events. The hull comes from later
HullDamage events. So damage to modules taken in flight since the last dock is not seen here.
  STOP    hull under 60%, or the power plant at 0% (Reboot/Repair cannot bring it back)
  REBOOT  a module a trip needs is at 0%: Reboot/Repair revives it (free, about 60 s, normal space)
  REPAIR  hull or any module under 95%: worth a station repair when docked (the bill needs the player's OK)
  WARN    a needed module under 50%
Rebuy is reported too: a self-destruct repair is only free when it is 0.
#>
param([switch]$Json, [switch]$Fix, [double]$RepairBelow = 0.95)
$ed = Join-Path $env:USERPROFILE 'Saved Games\Frontier Developments\Elite Dangerous'
$files = @(Get-ChildItem (Join-Path $ed 'Journal.*.log') | Sort-Object LastWriteTime | Select-Object -Last 20)
$lo = $null; $after = @()
for ($k = $files.Count - 1; $k -ge 0 -and -not $lo; $k--) {
  $lines = @(Get-Content $files[$k].FullName)
  for ($i = $lines.Count - 1; $i -ge 0; $i--) {
    if ($lines[$i] -match '"event":"Loadout"') { $lo = $lines[$i] | ConvertFrom-Json; $after = @($lines | Select-Object -Skip ($i + 1)) + $after; break }
  }
  if (-not $lo) { $after = $lines + $after }
}
if (-not $lo) { if ($Json) { '{"ok":false,"error":"no Loadout in the last 20 journals"}' } else { 'WARN no Loadout in the last 20 journals: health unknown' }; exit 0 }
$mods = @{}
foreach ($m in $lo.Modules) { $mods[$m.Slot] = @{ slot = $m.Slot; item = "$($m.Item)".ToLower(); health = $(if ($null -ne $m.Health) { [double]$m.Health } else { 1.0 }) } }
$hull = if ($null -ne $lo.HullHealth) { [double]$lo.HullHealth } else { 1.0 }
foreach ($l in $after) {
  if ($l -notmatch '"event":"(HullDamage|Repair|RepairAll|RebootRepair|AfmuRepairs)"') { continue }
  $e = $l | ConvertFrom-Json
  switch ($e.event) {
    'HullDamage'   { if (-not $e.Fighter) { $hull = [double]$e.Health } }
    'RepairAll'    { $hull = 1.0; foreach ($m in $mods.Values) { $m.health = 1.0 } }
    'Repair'       { $items = @($e.Items) + @($e.Item) | Where-Object { $_ } | ForEach-Object { "$_".ToLower() }
                     foreach ($m in $mods.Values) { if ($items -contains $m.item) { $m.health = 1.0 } }
                     if ($items -contains 'hull' -or $items -contains 'all') { $hull = 1.0 } }
    'RebootRepair' { foreach ($s in @($e.Modules)) { if ($mods.ContainsKey($s)) { $mods[$s].health = 0.01; $mods[$s].rebooted = $true } } }
    'AfmuRepairs'  { foreach ($m in $mods.Values) { if ($m.item -eq "$($e.Module)".ToLower()) { $m.health = [double]$e.Health } } }
  }
}
# what a trip needs, and what each is
$need = [ordered]@{ 'int_powerplant' = 'power plant'; 'int_hyperdrive' = 'frame shift drive'; 'int_engine' = 'thrusters'
  'int_lifesupport' = 'life support'; 'int_powerdistributor' = 'power distributor'; 'int_sensors' = 'sensors'
  'int_supercruiseassist' = 'supercruise assist'; 'int_dockingcomputer' = 'docking computer'; 'int_fuelscoop' = 'fuel scoop' }
function Name-Of($m) { foreach ($k in $need.Keys) { if ($m.item -like "$k*") { return $need[$k] } }; $m.item }
$needed = @($mods.Values | Where-Object { $i = $_.item; @($need.Keys | Where-Object { $i -like "$_*" }).Count })
$zero = @($needed | Where-Object { $_.health -le 0.0001 })
$weak = @($needed | Where-Object { $_.health -gt 0.0001 -and $_.health -lt 0.5 })
$worn = @($mods.Values | Where-Object { $_.health -lt $RepairBelow })
$out = [ordered]@{
  ok = $true; ship = "$($lo.Ship) $($lo.ShipIdent)"; hull = [math]::Round($hull, 2); rebuy = [int64]$lo.Rebuy
  loadout_time = $lo.timestamp
  zero = @($zero | ForEach-Object { [ordered]@{ slot = $_.slot; name = (Name-Of $_) } })
  weak = @($weak | ForEach-Object { [ordered]@{ slot = $_.slot; name = (Name-Of $_); health = [math]::Round($_.health, 2) } })
  worn = @($worn | Sort-Object { $_.health } | ForEach-Object { [ordered]@{ slot = $_.slot; name = (Name-Of $_); health = [math]::Round($_.health, 2) } })
}
$pp = $zero | Where-Object { $_.item -like 'int_powerplant*' }
$verdict =
  if ($hull -lt 0.6) { "STOP hull $([int]($hull * 100))%" }
  elseif ($pp) { 'STOP power plant at 0% (Reboot/Repair cannot revive it)' }
  elseif ($zero) { "REBOOT $(($zero | ForEach-Object { $_.slot }) -join ',') ($(($zero | ForEach-Object { Name-Of $_ }) -join ', ') at 0%)" }
  elseif ($weak) { "WARN $(($weak | ForEach-Object { "$(Name-Of $_) $([int]($_.health * 100))%" }) -join ', ')" }
  elseif ($hull -lt $RepairBelow -or $worn) { "REPAIR hull $([int]($hull * 100))%$(if ($worn) { ', ' + (($worn | Sort-Object { $_.health } | Select-Object -First 4 | ForEach-Object { "$(Name-Of $_) $([int]($_.health * 100))%" }) -join ', ') })" }
  else { "OK hull $([int]($hull * 100))%, all modules 95% or better" }
$out.verdict = $verdict
if ($Fix -and $verdict -like 'REBOOT*' -and -not $Json) {
  $script:FlyTag = 'health'
  . (Join-Path $PSScriptRoot 'edflylib.ps1')
  $ok = Invoke-EdRebootRepair ($verdict -replace '^REBOOT \S+ ', '')
  $again = "$(@(& (Join-Path $PSScriptRoot 'edhealth.ps1'))[-1])"
  if ($ok) { "$again (after Reboot/Repair)"; exit $(if ($again -like 'STOP*') { 2 } else { 0 }) }
  "STOP $verdict and Reboot/Repair did not run"; exit 2
}
$verdict += " (rebuy $([int64]$lo.Rebuy) cr; modules as of the Loadout at $($lo.timestamp))"
if ($Json) { $out | ConvertTo-Json -Depth 4 -Compress } else { $verdict }
exit $(if ($verdict -like 'STOP*') { 2 } else { 0 })
