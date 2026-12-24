<#
Screen text for the targeter (ed_territory_navread.py): the built-in Windows OCR engine, no packages.
Reads a saved image, or an Elite window's client area through PrintWindow (works while the window is behind
others, not while it is minimised). Read-only: presses nothing.

  ed_territory_ocr.ps1 -Image shot.png [-X 0 -Y 0 -W 0 -H 0] [-Scale 2]
  ed_territory_ocr.ps1 -Hwnd 123456   [-X 0 -Y 0 -W 0 -H 0] [-Scale 2]
  ed_territory_ocr.ps1 -Serve          one JSON request a line on stdin ({image|hwnd, x, y, w, h, scale}),
                                       one JSON answer a line on stdout, until stdin closes

Answer: {"w": client width, "h": client height, "lines": [{"text", "x", "y", "w", "h", "fill"}]}, boxes in the
client's own pixels. fill is the share of bright orange pixels inside the line's box: a highlighted (cursor) row
of a game list is a solid orange bar, so its fill is high; ordinary rows are orange text on dark, so low.
#>
param([string]$Image = '', [long]$Hwnd = 0, [int]$X = 0, [int]$Y = 0, [int]$W = 0, [int]$H = 0, [double]$Scale = 2,
      [switch]$Serve)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing, System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
$null = [Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]
if (-not ('EdOcrCap.W' -as [type])) {
  Add-Type -Namespace EdOcrCap -Name W -ReferencedAssemblies System.Drawing -MemberDefinition @'
[DllImport("user32.dll")] public static extern bool GetClientRect(System.IntPtr h, out RECT r);
[DllImport("user32.dll")] public static extern bool PrintWindow(System.IntPtr h, System.IntPtr dc, uint flags);
[DllImport("user32.dll")] public static extern bool IsIconic(System.IntPtr h);
public struct RECT { public int L, T, R, B; }
public static System.Drawing.Bitmap Grab(System.IntPtr h) {
  RECT r; if (IsIconic(h) || !GetClientRect(h, out r) || r.R < 64 || r.B < 64) return null;
  var b = new System.Drawing.Bitmap(r.R, r.B, System.Drawing.Imaging.PixelFormat.Format32bppArgb);
  using (var g = System.Drawing.Graphics.FromImage(b)) {
    var dc = g.GetHdc();
    bool ok = PrintWindow(h, dc, 3);   // PW_CLIENTONLY | PW_RENDERFULLCONTENT
    g.ReleaseHdc(dc);
    if (!ok) { b.Dispose(); return null; }
  }
  return b;
}
public static double Fill(System.Drawing.Bitmap b, int x, int y, int w, int h) {
  int n = 0, hit = 0;
  for (int yy = System.Math.Max(0, y); yy < System.Math.Min(b.Height, y + h); yy += 2)
    for (int xx = System.Math.Max(0, x); xx < System.Math.Min(b.Width, x + w); xx += 2) {
      var c = b.GetPixel(xx, yy); n++;
      if (c.R > 190 && c.G > 110 && c.B < 90) hit++;
    }
  return n == 0 ? 0 : (double)hit / n;
}
'@
}
$script:asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [type]$t) { $task = $script:asTask.MakeGenericMethod($t).Invoke($null, @($op)); $task.Wait(-1) | Out-Null; $task.Result }
$script:engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new('en-US'))
if (-not $script:engine) { $script:engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages() }

function Read-Text($req) {
  $src = $null
  if ($req.image) { $src = [System.Drawing.Bitmap]::new([string]$req.image) }
  elseif ($req.hwnd) { $src = [EdOcrCap.W]::Grab([System.IntPtr][long]$req.hwnd) }
  if (-not $src) { return @{ error = 'no image: the window is minimised or gone' } }
  try {
    $cw = $src.Width; $ch = $src.Height
    $rx = [int]$req.x; $ry = [int]$req.y; $rw = [int]$req.w; $rh = [int]$req.h
    if ($rw -le 0) { $rw = $cw - $rx }; if ($rh -le 0) { $rh = $ch - $ry }
    $rx = [math]::Max(0, [math]::Min($rx, $cw - 1)); $ry = [math]::Max(0, [math]::Min($ry, $ch - 1))
    $rw = [math]::Min($rw, $cw - $rx); $rh = [math]::Min($rh, $ch - $ry)
    $sc = if ($req.scale) { [double]$req.scale } else { 2.0 }
    $big = New-Object System.Drawing.Bitmap ([int]($rw * $sc)), ([int]($rh * $sc))
    $g = [System.Drawing.Graphics]::FromImage($big)
    $g.InterpolationMode = 'HighQualityBicubic'
    $g.DrawImage($src, [System.Drawing.Rectangle]::new(0, 0, $big.Width, $big.Height), [System.Drawing.Rectangle]::new($rx, $ry, $rw, $rh), [System.Drawing.GraphicsUnit]::Pixel)
    $g.Dispose()
    $ms = New-Object System.IO.MemoryStream; $big.Save($ms, [System.Drawing.Imaging.ImageFormat]::Bmp); $big.Dispose()
    $ras = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
    $wr = New-Object Windows.Storage.Streams.DataWriter($ras.GetOutputStreamAt(0))
    $wr.WriteBytes($ms.ToArray()); Await ($wr.StoreAsync()) ([uint32]) | Out-Null; Await ($wr.FlushAsync()) ([bool]) | Out-Null
    $dec = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($ras)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $sb = Await ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $r = Await ($script:engine.RecognizeAsync($sb)) ([Windows.Media.Ocr.OcrResult])
    $lines = foreach ($ln in $r.Lines) {
      $x0 = 1e9; $y0 = 1e9; $x1 = -1; $y1 = -1
      foreach ($wd in $ln.Words) { $b = $wd.BoundingRect
        $x0 = [math]::Min($x0, $b.X); $y0 = [math]::Min($y0, $b.Y); $x1 = [math]::Max($x1, $b.X + $b.Width); $y1 = [math]::Max($y1, $b.Y + $b.Height) }
      $lx = [int]($rx + $x0 / $sc); $ly = [int]($ry + $y0 / $sc); $lw = [int](($x1 - $x0) / $sc); $lh = [int](($y1 - $y0) / $sc)
      @{ text = $ln.Text; x = $lx; y = $ly; w = $lw; h = $lh; fill = [math]::Round([EdOcrCap.W]::Fill($src, $lx, $ly, $lw, $lh), 3) }
    }
    return @{ w = $cw; h = $ch; lines = @($lines) }
  } finally { $src.Dispose() }
}

if ($Serve) {
  [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
  while ($null -ne ($line = [Console]::In.ReadLine())) {
    try { $out = Read-Text ($line | ConvertFrom-Json) } catch { $out = @{ error = $_.Exception.Message } }
    [Console]::Out.WriteLine(($out | ConvertTo-Json -Depth 5 -Compress)); [Console]::Out.Flush()
  }
  exit 0
}
$req = @{ image = $Image; hwnd = $Hwnd; x = $X; y = $Y; w = $W; h = $H; scale = $Scale }
Read-Text $req | ConvertTo-Json -Depth 5 -Compress
