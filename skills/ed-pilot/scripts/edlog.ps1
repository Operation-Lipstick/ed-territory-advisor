<#
Session log for flying Elite: one line per event in %LOCALAPPDATA%\EDPilot\logs\YYYY-MM-DD.log.
Every line has the local time, the kind, the ship snapshot (system, flags, fuel, gui) and the text.

From the command line (for notes, cua-driver actions, screenshots and voice requests):
  edlog.ps1 note "Heat 349%, align with escape vector shown"
  edlog.ps1 cua "get_window_state Elite" -Path C:\...\shot.png
  edlog.ps1 voice "player: plot route to Shinrarta Dezhra"
  edlog.ps1 -Tail 40          show the end of today's log
edkey.ps1, edstate.ps1 and edcovas.ps1 log by themselves through edloglib.ps1.
#>
param([Parameter(Position = 0)][string]$Kind, [Parameter(Position = 1)][string]$Text, [string]$Path, [int]$Tail)

. (Join-Path $PSScriptRoot 'edloglib.ps1')

& {
  if ($Tail) { Get-Content (Join-Path $script:EdLogDir ((Get-Date -Format 'yyyy-MM-dd') + '.log')) -Tail $Tail; return }
  if (-not $Kind) { throw 'usage: edlog.ps1 <kind> "<text>" [-Path file] | -Tail N' }
  Write-EdLog $Kind $Text $Path
  "logged: $Kind"
}

