<#
The pilot's own memory: every attempt with the game conditions it happened under, and the lessons drawn from them.
Run `advise` before a manoeuvre and `record` after one the scripts did not record themselves.

  edlearn.ps1 advise escape                      rank the methods for an action under the current conditions
  edlearn.ps1 advise escape -Cond "star=G;place=normal"   advise for other conditions than now
  edlearn.ps1 record escape -Method "edalign Supercruise no boost" -Result ok -Note "1 charge, heat 95%"
  edlearn.ps1 record dock -Method "ADC after Reboot/Repair" -Result fail -Note "ADC at 0%" -Cond "station_type=Coriolis"
  edlearn.ps1 lesson escape "Retract hardpoints before every charge: deployed hardpoints give FSD disrupted"
  edlearn.ps1 lessons [action]                   the lessons, all or for one action
  edlearn.ps1 review                             methods that keep failing, and conditions where one method wins
  edlearn.ps1 summary                            counts per action and method

Actions used so far: escape (leave a star's exclusion zone), jump (charge and jump to the route target),
arrive (what happens in the first seconds after a jump), scoop, approach (supercruise to a station or body),
drop (leave supercruise at the target), interdiction (fight the pull, flee), dock, launch, plot (set a route), target, repair, menu, mission.
Results: ok, fail, partial. Conditions are read automatically (place, star class, hardpoints, heat, fuel, hull,
mass lock, seconds since the jump, last drop body); -Cond adds or overrides them.
Data: %LOCALAPPDATA%\EDPilot\memory (outcomes.jsonl, lessons.md). Nothing here sends anything anywhere.
#>
[CmdletBinding(PositionalBinding = $false)]
param(
  [Parameter(Position = 0)][ValidateSet('advise', 'record', 'lesson', 'lessons', 'review', 'summary')][string]$Command = 'summary',
  [Parameter(Position = 1)][string]$Action,
  [Parameter(Position = 2)][string]$Text,
  [string]$Method, [ValidateSet('ok', 'fail', 'partial')][string]$Result, [string]$Note, [string]$Cond, [int]$Top = 6
)
. (Join-Path $PSScriptRoot 'edloglib.ps1')
$outFile = Join-Path $script:EdMemDir 'outcomes.jsonl'
$lessonFile = Join-Path $script:EdMemDir 'lessons.md'
if (-not (Test-Path $script:EdMemDir)) { New-Item -ItemType Directory -Force $script:EdMemDir | Out-Null }

function Parse-Cond([string]$s) {
  $h = @{}
  if ($s) { foreach ($p in $s -split ';') { if ($p -match '^\s*([^=]+?)\s*=\s*(.*)$') {
    $v = $Matches[2].Trim(); if ($v -in 'true', 'false') { $v = $v -eq 'true' }; $h[$Matches[1]] = $v } } }
  $h
}
function Load-Outcomes {
  if (-not (Test-Path $outFile)) { return @() }
  @(Get-Content $outFile -Encoding utf8 | Where-Object { $_.Trim() } | ForEach-Object { try { $_ | ConvertFrom-Json } catch { } })
}
# The conditions that change which method works. Star class is compared by its first letter (G, K, M ...).
$keys = 'place', 'star', 'hardpoints', 'overheating', 'in_danger', 'mass_locked', 'last_drop_body', 'damaged', 'obstructed', 'body', 'station_type', 'sca'
function Norm($k, $v) { if ($v -eq $null) { return $null }; if ($k -eq 'star') { return ([string]$v).Substring(0, 1).ToUpper() }; [string]$v }
function Similarity($a, $b) {
  $n = 0; $m = 0
  foreach ($k in $keys) {
    $va = Norm $k $a.$k; $vb = Norm $k $b[$k]
    if ($va -eq $null -or $vb -eq $null) { continue }
    $n++; if ($va -eq $vb) { $m++ }
  }
  if ($n -eq 0) { return 0.5 }; $m / $n
}
function Cond-Text($c) { (@($keys | Where-Object { $c.$_ -ne $null } | ForEach-Object { "$_=$($c.$_)" }) -join ' ') }

switch ($Command) {
  'record' {
    if (-not $Action -or -not $Method -or -not $Result) { throw 'record needs an action, -Method and -Result' }
    Write-EdOutcome $Action $Method $Result $Note (Parse-Cond $Cond) 'manual'
    "recorded: $Action / $Method -> $Result"
  }
  'lesson' {
    if (-not $Action -or -not $Text) { throw 'lesson needs an action and the lesson text' }
    if (-not (Test-Path $lessonFile)) { Set-Content $lessonFile "# Pilot lessons`n`nOne line per lesson: [action] the rule (date). Newest last. Read before flying.`n" -Encoding utf8 }
    Add-Content $lessonFile "- [$Action] $Text ($(Get-Date -Format 'yyyy-MM-dd'))" -Encoding utf8
    Write-EdLog 'lesson' "[$Action] $Text"
    "lesson saved"
  }
  'lessons' {
    if (-not (Test-Path $lessonFile)) { 'no lessons yet'; return }
    $l = Get-Content $lessonFile -Encoding utf8 | Where-Object { $_ -match '^- \[' }
    if ($Action) { $l = $l | Where-Object { $_ -match "^- \[($Action|all)\]" } }
    $l
  }
  'advise' {
    if (-not $Action) { throw 'advise needs an action, for example: advise escape' }
    $now = Get-EdConditions; foreach ($kv in (Parse-Cond $Cond).GetEnumerator()) { $now[$kv.Key] = $kv.Value }
    "now: $(($keys | Where-Object { $now[$_] -ne $null } | ForEach-Object { "$_=$($now[$_])" }) -join ' ')"
    $all = @(Load-Outcomes | Where-Object { $_.action -eq $Action })
    if (-not $all) { "no outcomes recorded for '$Action' yet. Use procedures.md, then record what happened." }
    else {
      $rows = $all | Group-Object method | ForEach-Object {
        $ok = 0.0; $bad = 0.0; $simFails = @(); $simOks = 0
        foreach ($o in $_.Group) {
          $s = Similarity $o.cond $now; $w = 0.25 + $s
          if ($o.result -eq 'ok') { $ok += $w; if ($s -ge 0.6) { $simOks++ } } elseif ($o.result -eq 'partial') { $ok += $w / 2; $bad += $w / 2 } else { $bad += $w; if ($s -ge 0.6) { $simFails += $o } }
        }
        $last = $_.Group | Sort-Object time | Select-Object -Last 1
        [pscustomobject]@{ method = $_.Name; score = [math]::Round(($ok + 1) / ($ok + $bad + 2), 2)
          ok = @($_.Group | Where-Object result -eq 'ok').Count; fail = @($_.Group | Where-Object result -eq 'fail').Count
          similar_ok = $simOks; similar_fail = $simFails.Count; last = "$($last.result) $($last.time)"; fails = $simFails }
      } | Sort-Object score -Descending | Select-Object -First $Top
      foreach ($r in $rows) {
        "{0,5}  {1}  (ok {2}, fail {3}; under conditions like now: ok {4}, fail {5}; last {6})" -f $r.score, $r.method, $r.ok, $r.fail, $r.similar_ok, $r.similar_fail, $r.last
        foreach ($f in ($r.fails | Select-Object -Last 2)) { "         failed when $(Cond-Text $f.cond): $($f.note)" }
      }
      "best now: $($rows[0].method)"
    }
    $les = if (Test-Path $lessonFile) { Get-Content $lessonFile -Encoding utf8 | Where-Object { $_ -match "^- \[($Action|all)\]" } }
    if ($les) { 'lessons:'; $les }
    Write-EdLog 'advise' "$Action -> $(if ($rows) { $rows[0].method } else { 'none' })"
  }
  'review' {
    $all = @(Load-Outcomes)
    foreach ($g in ($all | Group-Object action, method)) {
      $recent = @($g.Group | Sort-Object time | Select-Object -Last 3)
      if ($recent.Count -ge 2 -and -not ($recent | Where-Object result -eq 'ok')) {
        "KEEPS FAILING: $($g.Name) (last $($recent.Count) all failed). Common conditions: " +
          (($keys | Where-Object { $k = $_; $vals = @($recent | ForEach-Object { Norm $k $_.cond.$k } | Select-Object -Unique); $vals.Count -eq 1 -and $vals[0] -ne $null } | ForEach-Object { "$_=$(Norm $_ $recent[0].cond.$_)" }) -join ' ')
      }
    }
    # per action and star class: which method has the best record
    foreach ($a in ($all | Group-Object action)) {
      foreach ($cls in ($a.Group | Group-Object { Norm 'star' $_.cond.star })) {
        if (-not $cls.Name) { continue }
        $best = $cls.Group | Group-Object method | ForEach-Object { [pscustomobject]@{ m = $_.Name; ok = @($_.Group | Where-Object result -eq 'ok').Count; n = $_.Count } } |
          Where-Object ok -gt 0 | Sort-Object { $_.ok / $_.n } -Descending | Select-Object -First 1
        if ($best) { "$($a.Name) at $($cls.Name) stars: best record '$($best.m)' ($($best.ok) of $($best.n) ok)" }
      }
    }
    'Write a lesson (edlearn.ps1 lesson <action> "...") for anything above that is not in the lessons yet.'
  }
  'summary' {
    $all = @(Load-Outcomes)
    "$($all.Count) outcomes in $outFile"
    $all | Group-Object action, method | Sort-Object Name | ForEach-Object {
      "{0,-60} ok {1,2}  partial {2,2}  fail {3,2}" -f $_.Name, @($_.Group | Where-Object result -eq 'ok').Count, @($_.Group | Where-Object result -eq 'partial').Count, @($_.Group | Where-Object result -eq 'fail').Count }
  }
}
