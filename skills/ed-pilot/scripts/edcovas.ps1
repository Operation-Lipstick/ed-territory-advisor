<#
Send plain text to COVAS:NEXT through the local Territory Command dashboard (same as its comms box),
or read the newest comms lines. Local only (127.0.0.1), using the dashboard's own key file.
  edcovas.ps1 "Claude is flying now, hands off the controls"
  edcovas.ps1 -Read 8        last 8 comms lines
  edcovas.ps1 -Plot "Shinrarta Dezhra"   plot a route through the dashboard's map plotter (name check, then COVAS plotToTarget)
#>
param([Parameter(Position = 0)][string]$Text, [int]$Read, [string]$Plot, [int]$Port = 47715)
. (Join-Path $PSScriptRoot 'edloglib.ps1')
$key = (Get-Content (Join-Path $env:APPDATA 'com.covas-next.ui\plugin_data\EDTerritory\dash_token.txt') -Raw).Trim()
$h = @{ 'X-ED-Key' = $key }
$base = "http://127.0.0.1:$Port"
if ($Text) {
  $r = Invoke-RestMethod -Method Post -Uri "$base/api/command" -Headers $h -ContentType 'application/json' -Body (@{ text = $Text } | ConvertTo-Json)
  Write-EdLog 'covas-send' "$Text -> $($r | ConvertTo-Json -Compress)"
  "sent: $($r | ConvertTo-Json -Compress)"
}
if ($Plot) {
  $r = Invoke-RestMethod -Method Post -Uri "$base/api/map/plot" -Headers $h -ContentType 'application/json' -Body (@{ system = $Plot } | ConvertTo-Json)
  Write-EdLog 'covas-plot' "$Plot -> $($r | ConvertTo-Json -Compress)"
  "plot: $($r | ConvertTo-Json -Compress)"
}
if ($Read) {
  $c = Invoke-RestMethod -Uri "$base/api/comms?after=0" -Headers $h
  $items = @($c.items) + @($c.lines) + @($c.messages) | Where-Object { $_ } | Select-Object -Last $Read
  $items | ForEach-Object { "$($_.time) $($_.who) $($_.text)" }
}
