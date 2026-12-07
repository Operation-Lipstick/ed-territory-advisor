<#
Check the active Elite Dangerous binds file for the actions flying needs.
  edbinds.ps1                    table of needed actions, their keyboard binds, and what else shares each key
  edbinds.ps1 -Suggest           also list keys no action uses at all (safe picks for a missing bind)
  edbinds.ps1 -Set PitchUpButton=Key_I,HeadLookReset=Key_SemiColon
                                 write keyboard Primary binds (backs the file up first, refuses keys already in use;
                                 add -Force to allow a shared key). Elite reads the file only at startup.
Modifiers in -Set: Key_LeftControl+Key_S
#>
param([switch]$Suggest, [string]$Set, [switch]$Force)

$needed = 'UI_Up', 'UI_Down', 'UI_Left', 'UI_Right', 'UI_Select', 'UI_Back', 'UIFocus', 'FocusLeftPanel', 'CycleNextPanel', 'CyclePreviousPanel',
  'GalaxyMapOpen', 'SystemMapOpen', 'TargetNextRouteSystem', 'HyperSuperCombination', 'Hyperspace', 'Supercruise',
  'SetSpeedZero', 'SetSpeed50', 'SetSpeed75', 'SetSpeed100', 'ForwardKey', 'BackwardKey',
  'PitchUpButton', 'PitchDownButton', 'YawLeftButton', 'YawRightButton', 'RollLeftButton', 'RollRightButton',
  'LandingGearToggle', 'ToggleCargoScoop', 'HeadLookReset', 'ToggleFlightAssist', 'DeployHardpointToggle', 'OrderRequestDock'

$bindsDir = Join-Path $env:LOCALAPPDATA 'Frontier Developments\Elite Dangerous\Options\Bindings'
$preset = (Get-Content (Get-ChildItem $bindsDir -Filter 'StartPreset*.start' | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName -TotalCount 1).Trim()
$file = Get-ChildItem $bindsDir -Filter "$preset.*.binds" | Sort-Object Name -Descending | Select-Object -First 1
if (-not $file) { throw "binds file for preset '$preset' not found" }
"binds file: $($file.FullName) (modified $($file.LastWriteTime))"

$x = New-Object xml; $x.PreserveWhitespace = $true; $x.Load($file.FullName)

function Get-Combo($b) {
  if (-not $b -or $b.GetAttribute('Device') -ne 'Keyboard' -or -not $b.GetAttribute('Key')) { return $null }
  $mods = @($b.SelectNodes('Modifier') | ForEach-Object { $_.GetAttribute('Key') })
  (($mods + $b.GetAttribute('Key')) -join '+')
}
$all = foreach ($n in $x.DocumentElement.ChildNodes) {
  if ($n.NodeType -ne 'Element') { continue }
  foreach ($slot in 'Primary', 'Secondary') { $c = Get-Combo ($n.SelectSingleNode($slot)); if ($c) { [pscustomobject]@{ Action = $n.Name; Slot = $slot; Combo = $c } } }
}
$byCombo = $all | Group-Object Combo -AsHashTable -AsString

if ($Set) {
  $backup = "$($file.FullName).bak-$(Get-Date -Format yyyyMMdd-HHmmss)"
  Copy-Item $file.FullName $backup
  foreach ($pair in $Set -split ',') {
    $action, $combo = $pair.Trim() -split '=', 2
    $node = $x.DocumentElement.SelectSingleNode($action)
    if (-not $node) { "SKIP $action : no such action"; continue }
    $users = @($byCombo[$combo] | Where-Object { $_.Action -ne $action } | ForEach-Object Action)
    if ($users -and -not $Force) { "SKIP $action : $combo already used by $($users -join ', ') (use -Force to share)"; continue }
    $p = $node.SelectSingleNode('Primary')
    foreach ($c in @($p.ChildNodes)) { [void]$p.RemoveChild($c) }
    $keys = $combo -split '\+'
    $p.SetAttribute('Device', 'Keyboard'); $p.SetAttribute('Key', $keys[-1])
    foreach ($m in ($keys | Select-Object -SkipLast 1)) { $e = $x.CreateElement('Modifier'); $e.SetAttribute('Device', 'Keyboard'); $e.SetAttribute('Key', $m); [void]$p.AppendChild($e) }
    "SET  $action = $combo"
  }
  $ws = New-Object System.Xml.XmlWriterSettings; $ws.Encoding = New-Object System.Text.UTF8Encoding($false)
  $w = [System.Xml.XmlWriter]::Create($file.FullName, $ws); $x.Save($w); $w.Close()
  "backup: $backup"
  "Restart Elite for the change to load."
  return
}

''
'{0,-24} {1,-34} {2}' -f 'ACTION', 'KEYBOARD BIND', 'ALSO ON THIS KEY'
foreach ($a in $needed) {
  $rows = @($all | Where-Object Action -eq $a)
  if (-not $rows) { '{0,-24} {1,-34} {2}' -f $a, '(none, MISSING)', ''; continue }
  foreach ($r in $rows) {
    $others = @($byCombo[$r.Combo] | Where-Object Action -ne $a | ForEach-Object Action)
    '{0,-24} {1,-34} {2}' -f $a, "$($r.Combo) [$($r.Slot)]", ($others -join ', ')
  }
}
''
'Shared keys are normal when the actions live in different contexts (on foot, SRV, camera, menus).'
'A problem is two flight actions on one key, or a menu key that is also a flight key without a modifier.'

if ($Suggest) {
  $used = @($all | Where-Object { $_.Combo -notmatch '\+' } | ForEach-Object Combo)
  $candidates = @([char[]]'ABCDEFGHIJKLMNOPQRSTUVWXYZ' | ForEach-Object { "Key_$_" }) + @(0..9 | ForEach-Object { "Key_$_" }) +
    @(1..12 | ForEach-Object { "Key_F$_" }) + 'Key_Comma', 'Key_Period', 'Key_SemiColon', 'Key_Apostrophe', 'Key_Slash', 'Key_BackSlash',
    'Key_LeftBracket', 'Key_RightBracket', 'Key_Grave', 'Key_Minus', 'Key_Equals', 'Key_Home', 'Key_End', 'Key_Insert', 'Key_Delete', 'Key_PageUp', 'Key_PageDown'
  ''
  'Unused keys (no action at all, no modifier): ' + (($candidates | Where-Object { $used -notcontains $_ }) -join ' ')
}
