<#
Read text from a region of the Elite client with the built-in Windows OCR engine.
  edocr.ps1 -X 0 -Y 380 -W 1280 -H 140      prints the recognised text (client coords, 1280x720)
Dot-source with -Load to get Read-EdText for use inside loops.
#>
param([int]$X = 0, [int]$Y = 0, [int]$W = 1280, [int]$H = 720, [double]$Scale = 2, [switch]$Load)
Add-Type -AssemblyName System.Drawing, System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
$null = [Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime]
Add-Type -Namespace EdOcr -Name W -MemberDefinition '[DllImport("user32.dll")] public static extern bool ClientToScreen(System.IntPtr h, ref POINT p); public struct POINT { public int X,Y; }' -ErrorAction SilentlyContinue
$script:asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [type]$t) { $task = $script:asTask.MakeGenericMethod($t).Invoke($null, @($op)); $task.Wait(-1) | Out-Null; $task.Result }
$script:engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()

function Read-EdText([int]$X, [int]$Y, [int]$W, [int]$H, [double]$Scale = 2) {
  $p = Get-Process EliteDangerous64 | Where-Object MainWindowHandle -ne 0 | Select-Object -First 1
  $pt = New-Object EdOcr.W+POINT; [EdOcr.W]::ClientToScreen($p.MainWindowHandle, [ref]$pt) | Out-Null
  $b = New-Object System.Drawing.Bitmap $W, $H; $g = [System.Drawing.Graphics]::FromImage($b); $g.CopyFromScreen($pt.X + $X, $pt.Y + $Y, 0, 0, $b.Size); $g.Dispose()
  $big = New-Object System.Drawing.Bitmap ([int]($W * $Scale)), ([int]($H * $Scale)); $g2 = [System.Drawing.Graphics]::FromImage($big)
  $g2.InterpolationMode = 'HighQualityBicubic'; $g2.DrawImage($b, 0, 0, $big.Width, $big.Height); $g2.Dispose(); $b.Dispose()
  $ms = New-Object System.IO.MemoryStream; $big.Save($ms, [System.Drawing.Imaging.ImageFormat]::Bmp); $big.Dispose()
  $ras = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
  $out = $ras.GetOutputStreamAt(0); $wr = New-Object Windows.Storage.Streams.DataWriter($out)
  $wr.WriteBytes($ms.ToArray()); Await ($wr.StoreAsync()) ([uint32]) | Out-Null; Await ($wr.FlushAsync()) ([bool]) | Out-Null
  $dec = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($ras)) ([Windows.Graphics.Imaging.BitmapDecoder])
  $sb = Await ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
  $r = Await ($script:engine.RecognizeAsync($sb)) ([Windows.Media.Ocr.OcrResult])
  ($r.Lines | ForEach-Object { $_.Text }) -join ' | '
}

# Find-EdWord: first OCR word matching a regex in a client region; returns its box in client coords (1280x720), or $null.
function Find-EdWord([string]$Pattern, [int]$X = 0, [int]$Y = 40, [int]$W = 1280, [int]$H = 440, [double]$Scale = 1.5) {
  $p = Get-Process EliteDangerous64 | Where-Object MainWindowHandle -ne 0 | Select-Object -First 1
  $pt = New-Object EdOcr.W+POINT; [EdOcr.W]::ClientToScreen($p.MainWindowHandle, [ref]$pt) | Out-Null
  $b = New-Object System.Drawing.Bitmap $W, $H; $g = [System.Drawing.Graphics]::FromImage($b); $g.CopyFromScreen($pt.X + $X, $pt.Y + $Y, 0, 0, $b.Size); $g.Dispose()
  $big = New-Object System.Drawing.Bitmap ([int]($W * $Scale)), ([int]($H * $Scale)); $g2 = [System.Drawing.Graphics]::FromImage($big)
  $g2.InterpolationMode = 'HighQualityBicubic'; $g2.DrawImage($b, 0, 0, $big.Width, $big.Height); $g2.Dispose(); $b.Dispose()
  $ms = New-Object System.IO.MemoryStream; $big.Save($ms, [System.Drawing.Imaging.ImageFormat]::Bmp); $big.Dispose()
  $ras = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
  $out = $ras.GetOutputStreamAt(0); $wr = New-Object Windows.Storage.Streams.DataWriter($out)
  $wr.WriteBytes($ms.ToArray()); Await ($wr.StoreAsync()) ([uint32]) | Out-Null; Await ($wr.FlushAsync()) ([bool]) | Out-Null
  $dec = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($ras)) ([Windows.Graphics.Imaging.BitmapDecoder])
  $sb = Await ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
  $r = Await ($script:engine.RecognizeAsync($sb)) ([Windows.Media.Ocr.OcrResult])
  foreach ($ln in $r.Lines) { foreach ($wd in $ln.Words) { if ($wd.Text -match $Pattern) {
    $bx = $wd.BoundingRect
    return [pscustomobject]@{ text = $wd.Text; x = [int]($X + $bx.X / $Scale); y = [int]($Y + $bx.Y / $Scale); w = [int]($bx.Width / $Scale); h = [int]($bx.Height / $Scale) }
  } } }
  $null
}
# Test-EdDisengage: the "PRESS [J] TO DISENGAGE" prompt is small blue text just above the compass
# (about y 505 of 720, seen in a recording of the player on 2026-12-06). A wide box at 1.5x missed it,
# so read that narrow band at 3x first, then the wide centre box. Returns the text when it matches, else $null.
function Test-EdDisengage {
  $t = Read-EdText 440 486 400 40 3
  if ($t -match 'DISENG|DlSENG|ENGAGE') { return $t }
  $t = Read-EdText 340 140 600 380 1.5
  if ($t -match 'DISENG') { return $t }
  $null
}
if (-not $Load) { Read-EdText $X $Y $W $H $Scale }
