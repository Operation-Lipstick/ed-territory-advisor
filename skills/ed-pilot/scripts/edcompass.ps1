<#
Read the HUD compass (the small ring left of the radar) from the screen. The ring is orange, or blue while the FSD charges.
Finds the orange ring wherever the cockpit shake puts it, then the blue dot inside it.
  edcompass.ps1            one reading: found, dx, dy (-1..1, + is right / down), front (filled dot) or behind (hollow)
  edcompass.ps1 -Save      also save the crop next to the log for debugging
Dot-source it (. edcompass.ps1 -Load) to get Get-EdCompass without a reading.
#>
param([switch]$Save, [switch]$Load)
. (Join-Path $PSScriptRoot 'edloglib.ps1')

if (-not ('EdCompass14' -as [type])) {
Add-Type -ReferencedAssemblies System.Drawing @"
using System; using System.Drawing; using System.Drawing.Imaging; using System.Runtime.InteropServices;
public static class EdCompass14 {
  [DllImport("user32.dll")] static extern bool GetClientRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] static extern bool ClientToScreen(IntPtr h, ref POINT p);
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
  struct RECT { public int L,T,R,B; } struct POINT { public int X,Y; }
  public static Bitmap Grab(IntPtr h, out int cw, out int ch) {
    RECT r; GetClientRect(h, out r); POINT p = new POINT(); ClientToScreen(h, ref p);
    cw = r.R; ch = r.B;
    // compass region in a 1280x720 client, scaled to the real size
    int x0 = (int)(cw * 400 / 1280.0), y0 = (int)(ch * 440 / 720.0), w = (int)(cw * 200 / 1280.0), hh = (int)(ch * 180 / 720.0);
    var bmp = new Bitmap(w, hh, PixelFormat.Format24bppRgb);
    using (var g = Graphics.FromImage(bmp)) g.CopyFromScreen(p.X + x0, p.Y + y0, 0, 0, bmp.Size);
    return bmp;
  }
  static bool Orange(byte r, byte g, byte b) { return r > 130 && g > 40 && b < 110 && r > g + 35; }
  static bool Blue(byte r, byte g, byte b) { return g > 100 && g > r + 10 && b + 25 > r && b > 90; }
  static bool Dot(byte r, byte g, byte b) { return g > 195 && b > 185 && g > r + 40; }
  // a dim dot: the hollow dot of a target behind is about G 120-185, B 115-180 (12-07). Cyan, so blue clearly
  // above red; the green cockpit hull (B below R) and the orange HUD fail this.
  static bool Dim(byte r, byte g, byte b) { return g > 110 && b > 100 && g > r + 25 && b > r + 15 && Math.Abs(g - b) < 35; }
  // the four static ticks of the compass cross, about 0.25 to 0.5 of the radius out on each axis
  static bool Tick(int ox, int oy, int r) { int a = Math.Abs(ox), b = Math.Abs(oy); double lo = r*0.22, hi = r*0.55, w = r*0.16;
    return (a <= w && b >= lo && b <= hi) || (b <= w && a >= lo && a <= hi); }
  // returns cx, cy, radius, ringScore, dotX, dotY, dotCount, dotFill
  public static double[] Analyze(Bitmap bmp, double scale) {
    int w = bmp.Width, h = bmp.Height;
    var d = bmp.LockBits(new Rectangle(0,0,w,h), ImageLockMode.ReadOnly, PixelFormat.Format24bppRgb);
    byte[] px = new byte[d.Stride * h]; Marshal.Copy(d.Scan0, px, 0, px.Length); bmp.UnlockBits(d);
    bool[,] or = new bool[w,h], bl = new bool[w,h], dt = new bool[w,h], dm = new bool[w,h];
    for (int y = 0; y < h; y++) for (int x = 0; x < w; x++) { int i = y*d.Stride + x*3; byte B = px[i], G = px[i+1], R = px[i+2]; or[x,y] = Orange(R,G,B); bl[x,y] = Blue(R,G,B); dt[x,y] = Dot(R,G,B); dm[x,y] = Dim(R,G,B); }
    double best = -1, bestComb = -1; int bx = 0, by = 0, br = 0;
    int rmin = (int)(14*scale), rmax = (int)(22*scale);
    for (int r = rmin; r <= rmax; r++) {
      int n = (int)(2*Math.PI*r);
      for (int cy = Math.Max(r, (int)(25*scale)); cy < Math.Min(h - r, (int)(140*scale)); cy++) for (int cx = Math.Max(r, (int)(40*scale)); cx < Math.Min(w - r, (int)(135*scale)); cx++) {
        int hit = 0;
        for (int k = 0; k < n; k += 2) { double a = 2*Math.PI*k/n; int x = cx + (int)Math.Round(r*Math.Cos(a)), y = cy + (int)Math.Round(r*Math.Sin(a)); if (or[x,y] || bl[x,y]) hit++; }
        double s = hit / (n/2.0);
        // the compass has a cross in the middle: count orange/teal pixels on the four axes, 0.25 to 0.5 r out
        int th = 0, tt = 0;
        for (int q = (int)(r*0.25); q <= (int)(r*0.5); q++) { tt += 4; if (or[cx+q,cy]||bl[cx+q,cy]) th++; if (or[cx-q,cy]||bl[cx-q,cy]) th++; if (or[cx,cy+q]||bl[cx,cy+q]) th++; if (or[cx,cy-q]||bl[cx,cy-q]) th++; }
        double comb = s * (0.4 + (tt > 0 ? (double)th/tt : 0));
        if (comb > bestComb) { bestComb = comb; best = s; bx = cx; by = cy; br = r; }
      }
    }
    int nb = 0, nn = (int)(2*Math.PI*br); for (int k = 0; k < nn; k++) { double a = 2*Math.PI*k/nn; int x = bx + (int)Math.Round(br*Math.Cos(a)), y = by + (int)Math.Round(br*Math.Sin(a)); if (x>=0&&y>=0&&x<w&&y<h&&bl[x,y]) nb++; }
    bool tealRing = nb > nn * 0.35;
    double sx = 0, sy = 0; int c = 0; int lim = br + 4;
    for (int y = Math.Max(0,by-lim); y < Math.Min(h,by+lim); y++) for (int x = Math.Max(0,bx-lim); x < Math.Min(w,bx+lim); x++)
      if (dt[x,y] && (x-bx)*(x-bx)+(y-by)*(y-by) <= lim*lim) { sx += x; sy += y; c++; }
    double dx = 0, dy = 0, fill = 0;
    if (c > 0) {
      dx = sx/c; dy = sy/c;
      // filled vs hollow from the 3x3 at the dot's centre (12-07: a 7x7 box called a small 4 px filled dot hollow,
      // fill 0.18, and edface pitched it away every time it neared the centre)
      int mx = (int)Math.Round(dx), my = (int)Math.Round(dy), dc = 0, inside = 0;
      for (int y = my-1; y <= my+1; y++) for (int x = mx-1; x <= mx+1; x++) if (x>=0&&y>=0&&x<w&&y<h) { inside++; if (dt[x,y] || dm[x,y]) dc++; }
      fill = inside > 0 ? (double)dc/inside : 0;
    }
    double mode = 0;
    if (c < 2) {
      // no bright dot: look for a dim one inside the ring, skipping the ring band itself and, while the
      // compass is teal (FSD charging), the cross ticks. Filled vs hollow from the 3x3 at its centre.
      double sx2 = 0, sy2 = 0; int c2 = 0; int lim2 = br - 1;
      for (int y = Math.Max(0,by-lim2); y <= Math.Min(h-1,by+lim2); y++) for (int x = Math.Max(0,bx-lim2); x <= Math.Min(w-1,bx+lim2); x++) {
        int ox = x-bx, oy = y-by; double dist = Math.Sqrt(ox*ox+oy*oy);
        if (!dm[x,y] || dist > lim2 || Math.Abs(dist-br) < 2.5) continue;
        if (tealRing && Tick(ox, oy, br)) continue;
        sx2 += x; sy2 += y; c2++;
      }
      if (c2 >= 2) {
        c = c2; dx = sx2/c2; dy = sy2/c2; mode = 1;
        int mx = (int)Math.Round(dx), my = (int)Math.Round(dy), dc = 0, inside = 0;
        for (int y = my-1; y <= my+1; y++) for (int x = mx-1; x <= mx+1; x++) if (x>=0&&y>=0&&x<w&&y<h) { inside++; if (dm[x,y] || dt[x,y]) dc++; }
        fill = inside > 0 ? (double)dc/inside : 0;
      }
    }
    return new double[] { bx, by, br, best, dx, dy, c, fill, mode };
  }
}
"@
}
[EdCompass14]::SetProcessDPIAware() | Out-Null

function Get-EdCompass([switch]$Save) {
  $p = Get-Process EliteDangerous64 -ErrorAction SilentlyContinue | Where-Object MainWindowHandle -ne 0 | Select-Object -First 1
  if (-not $p) { throw 'Elite is not running' }
  $cw = 0; $ch = 0
  $bmp = [EdCompass14]::Grab($p.MainWindowHandle, [ref]$cw, [ref]$ch)
  $a = [EdCompass14]::Analyze($bmp, $cw / 1280.0)
  $o = [ordered]@{ ring = [math]::Round($a[3], 2); found = ($a[6] -ge 2 -and $a[3] -ge 0.6) }
  if ($o.found) {
    $o.dx = [math]::Round(($a[4] - $a[0]) / $a[2], 2); $o.dy = [math]::Round(($a[5] - $a[1]) / $a[2], 2)
    $o.front = $a[7] -ge 0.45
  }
  $o.dot_px = $a[6]; $o.fill = [math]::Round($a[7], 2); $o.dim = ($a[8] -eq 1)
  if ($Save) {
    $dir = Get-EdShotDir
    $o.file = Join-Path $dir ("compass-" + (Get-Date -Format 'HHmmss-fff') + '.png'); $bmp.Save($o.file)
  }
  $bmp.Dispose()
  [pscustomobject]$o
}

# Get-EdDot: the dot as steering input. dx, dy in ring radii (+ right, + down); front = filled dot (target or
# escape vector ahead), behind = hollow dot. Uses the bright dot colour first, then a looser cyan that skips the
# static cross ticks. Filled vs hollow: a filled dot is cyan at its own centre, a hollow one is dark there.
function Get-EdDot([switch]$Save) {
  $p = Get-Process EliteDangerous64 -ErrorAction SilentlyContinue | Where-Object MainWindowHandle -ne 0 | Select-Object -First 1
  if (-not $p) { throw 'Elite is not running' }
  $cw = 0; $ch = 0
  $bmp = [EdCompass14]::Grab($p.MainWindowHandle, [ref]$cw, [ref]$ch)
  $a = [EdCompass14]::Analyze($bmp, $cw / 1280.0)
  $cx = [int]$a[0]; $cy = [int]$a[1]; $r = [int]$a[2]; $lim = $r + 3
  $strict = New-Object System.Collections.Generic.List[int[]]; $loose = New-Object System.Collections.Generic.List[int[]]
  for ($y = [math]::Max(0, $cy - $lim); $y -lt [math]::Min($bmp.Height, $cy + $lim); $y++) {
    for ($x = [math]::Max(0, $cx - $lim); $x -lt [math]::Min($bmp.Width, $cx + $lim); $x++) {
      $ox = $x - $cx; $oy = $y - $cy
      if ($ox * $ox + $oy * $oy -gt $lim * $lim) { continue }
      $c = $bmp.GetPixel($x, $y)
      $cyan = $c.G -gt 150 -and $c.B -gt 150 -and $c.R -lt 150 -and [math]::Abs($c.G - $c.B) -lt 70
      if (-not $cyan) { continue }
      # skip the ring itself (teal while charging) and the static cross ticks
      $dist = [math]::Sqrt($ox * $ox + $oy * $oy)
      $onRing = [math]::Abs($dist - $r) -lt 2.2
      $tick = ([math]::Abs($ox) -le 2 -or [math]::Abs($oy) -le 2) -and $dist -ge $r * 0.2 -and $dist -le $r * 0.6
      if ($c.G -gt 195 -and $c.B -gt 185 -and $c.G -gt $c.R + 40 -and -not $onRing) { $strict.Add(@($x, $y)) }
      elseif (-not $onRing -and -not $tick) { $loose.Add(@($x, $y)) }
    }
  }
  $pts = $strict; if ($strict.Count -lt 2) { $pts = $loose }   # no if-expression: it would unroll the list
  $o = [ordered]@{ found = $false; ring = [math]::Round($a[3], 2); n = $pts.Count }
  if ($pts.Count -ge 2 -and $a[3] -ge 0.6) {
    $sx = 0; $sy = 0; foreach ($q in $pts) { $sx += $q[0]; $sy += $q[1] }
    $mx = [int]($sx / $pts.Count); $my = [int]($sy / $pts.Count)
    # regather every cyan pixel of the dot (bright or dim) around the first estimate; a hollow dot centres in its hole
    $ax = 0; $ay = 0; $an = 0
    for ($y = $my - 5; $y -le $my + 5; $y++) { for ($x = $mx - 5; $x -le $mx + 5; $x++) {
      if ($x -lt 0 -or $y -lt 0 -or $x -ge $bmp.Width -or $y -ge $bmp.Height) { continue }
      $c = $bmp.GetPixel($x, $y); if ($c.G -gt 140 -and $c.B -gt 140 -and $c.R -lt 160 -and $c.G -gt $c.R + 25) { $ax += $x; $ay += $y; $an++ } } }
    if ($an -gt 0) { $mx = [int]($ax / $an); $my = [int]($ay / $an) }
    $fillN = 0; for ($y = $my - 1; $y -le $my + 1; $y++) { for ($x = $mx - 1; $x -le $mx + 1; $x++) { $c = $bmp.GetPixel($x, $y); if ($c.G -gt 140 -and $c.B -gt 140 -and $c.R -lt 160 -and $c.G -gt $c.R + 25) { $fillN++ } } }
    $o.found = $true; $o.fill = $fillN
    $o.dx = [math]::Round(($mx - $cx) / $r, 2); $o.dy = [math]::Round(($my - $cy) / $r, 2)
    $o.front = $fillN -ge 5
  }
  if ($Save) {
    $dir = Get-EdShotDir
    $o.file = Join-Path $dir ('dot-' + (Get-Date -Format 'HHmmss-fff') + '.png'); $bmp.Save($o.file)
  }
  $bmp.Dispose()
  [pscustomobject]$o
}

if (-not $Load) { Get-EdCompass -Save:$Save }




