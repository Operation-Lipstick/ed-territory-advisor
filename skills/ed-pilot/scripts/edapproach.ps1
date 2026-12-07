<#
Automatic supercruise approach.
Steering: finds HUD label text as the densest patch of orange pixels (no OCR: at 1280x720 the labels are ~6 px tall
and OCR cannot read them). The target ring sits about 25 px left of its label and 10 px lower.
On the first reading pass -StartX/-StartY (client px of the label) to pick the right label; after that it tracks
the patch nearest the last one. Drop: OCR of the centre band for "DISENGAGE" (bigger text), then Supercruise.
  edapproach.ps1 -StartX 675 -StartY 290 -Seconds 600 -Throttle 75
Exits: DROPPED (left supercruise), LOST, PASSED (label jumped away: throttle zero), TIMEOUT. Logs as 'approach'.
#>
param([int]$StartX = 640, [int]$StartY = 330, [int]$Seconds = 600, [int]$Tol = 12, [int]$Throttle = 75, [switch]$NoKeys)
$d = $PSScriptRoot
. (Join-Path $d 'edloglib.ps1')
. (Join-Path $d 'edocr.ps1') -Load
$k = Join-Path $d 'edkey.ps1'
$statusFile = Join-Path $env:USERPROFILE 'Saved Games\Frontier Developments\Elite Dangerous\Status.json'
$cx = 640; $cy = 360
Add-Type -Namespace EdApp -Name Txt -MemberDefinition @'
// Orange text finder: returns up to 6 windows (x,y,count) of size ww x wh with the most orange pixels, non-overlapping.
public static int[] Find(System.IntPtr p, int stride, int w, int h, int ww, int wh) {
  byte[] a = new byte[stride * h]; System.Runtime.InteropServices.Marshal.Copy(p, a, 0, a.Length);
  int[] I = new int[(w + 1) * (h + 1)];
  for (int y = 0; y < h; y++) { int row = 0; for (int x = 0; x < w; x++) {
    int o = y * stride + x * 4; int b = a[o], g = a[o+1], r = a[o+2];
    if (r > 150 && g > 60 && r - b > 90) row++;
    I[(y + 1) * (w + 1) + x + 1] = I[y * (w + 1) + x + 1] + row; } }
  var res = new System.Collections.Generic.List<int>();
  bool[] used = new bool[w * h];
  for (int k = 0; k < 6; k++) {
    int best = 0, bx = -1, by = -1;
    for (int y = 0; y + wh <= h; y += 2) for (int x = 0; x + ww <= w; x += 2) {
      if (used[y * w + x]) continue;
      int c = I[(y + wh) * (w + 1) + x + ww] - I[y * (w + 1) + x + ww] - I[(y + wh) * (w + 1) + x] + I[y * (w + 1) + x];
      if (c > best) { best = c; bx = x; by = y; } }
    if (bx < 0 || best < 60) break;
    res.Add(bx); res.Add(by); res.Add(best);
    for (int y = System.Math.Max(0, by - 2 * wh); y < System.Math.Min(h, by + 2 * wh); y++)
      for (int x = System.Math.Max(0, bx - ww); x < System.Math.Min(w, bx + ww); x++) used[y * w + x] = true;
  }
  return res.ToArray();
}
'@ -ErrorAction SilentlyContinue

function Get-Labels {
  $p = Get-Process EliteDangerous64 | Where-Object MainWindowHandle -ne 0 | Select-Object -First 1
  $pt = New-Object EdOcr.W+POINT; [EdOcr.W]::ClientToScreen($p.MainWindowHandle, [ref]$pt) | Out-Null
  $X0 = 150; $Y0 = 50; $b = New-Object System.Drawing.Bitmap 980, 430
  $g = [System.Drawing.Graphics]::FromImage($b); $g.CopyFromScreen($pt.X + $X0, $pt.Y + $Y0, 0, 0, $b.Size); $g.Dispose()
  $bd = $b.LockBits((New-Object System.Drawing.Rectangle 0, 0, $b.Width, $b.Height), 'ReadOnly', [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
  $r = [EdApp.Txt]::Find($bd.Scan0, $bd.Stride, $b.Width, $b.Height, 70, 9); $b.UnlockBits($bd); $b.Dispose()
  for ($i = 0; $i -lt $r.Count; $i += 3) { [pscustomobject]@{ x = $r[$i] + $X0; y = $r[$i + 1] + $Y0; n = $r[$i + 2] } }
}

function Send-Keys([string[]]$keys) {
  if ($NoKeys) { return $true }
  try { & $k -GapMs 30 @keys | Out-Null; $true } catch { Write-EdLog 'approach' "keys failed: $_"; $false }
}

$t0 = Get-Date; $lost = 0; $px = $StartX; $py = $StartY; $throttleSet = $false; $n = 0
while (((Get-Date) - $t0).TotalSeconds -lt $Seconds) {
  try { $st = Get-Content $statusFile -Raw | ConvertFrom-Json } catch { continue }
  if ($st.Flags -ne $null -and -not ([int64]$st.Flags -band 16)) { Write-EdLog 'approach' 'left supercruise'; 'DROPPED'; return }
  $n++
  if ($n % 3 -eq 0) {
    $txt = Read-EdText 340 140 600 380 1.5
    if ($txt -match 'DISENG|SAFE DIS') {
      Write-EdLog 'approach' "DISENGAGE seen: $txt"; Send-Keys @('action:Supercruise') | Out-Null
      'DISENGAGE -> Supercruise pressed'; Start-Sleep -Milliseconds 1500; continue
    }
  }
  $labs = @(Get-Labels)
  $lab = $labs | Sort-Object { [math]::Pow($_.x - $px, 2) + [math]::Pow($_.y - $py, 2) } | Select-Object -First 1
  $jump = if ($lab) { [math]::Sqrt([math]::Pow($lab.x - $px, 2) + [math]::Pow($lab.y - $py, 2)) } else { 9999 }
  if (-not $lab -or $jump -gt 160) {
    $lost++; Write-EdLog 'approach' "label not near ($lost) last=($px,$py) seen=$(($labs | ForEach-Object { "($($_.x),$($_.y),$($_.n))" }) -join ' ')"
    if ($lost -ge 6) {
      if ($throttleSet) { Send-Keys @('action:SetSpeedZero') | Out-Null }
      'LOST'; return }
    Start-Sleep -Milliseconds 200; continue
  }
  $lost = 0; $px = $lab.x; $py = $lab.y
  $mx = $lab.x - 25; $my = $lab.y + 10
  $dx = $mx - $cx; $dy = $my - $cy; $keys = @()
  if ([math]::Abs($dy) -gt $Tol) { $ms = [int][math]::Min(700, [math]::Max(40, [math]::Abs($dy) / 157 * 1000 * 0.6)); $keys += $(if ($dy -lt 0) { "action:PitchUpButton@$ms" } else { "action:PitchDownButton@$ms" }) }
  if ([math]::Abs($dx) -gt $Tol) { $ms = [int][math]::Min(700, [math]::Max(40, [math]::Abs($dx) / 97 * 1000 * 0.6)); $keys += $(if ($dx -gt 0) { "action:YawRightButton@$ms" } else { "action:YawLeftButton@$ms" }) }
  if (-not $throttleSet -and -not $keys -and $Throttle -ge 0) { $keys += "action:SetSpeed$Throttle"; $throttleSet = $true }
  $line = "label=($($lab.x),$($lab.y),$($lab.n)) dx=$dx dy=$dy -> " + $(if ($keys) { $keys -join ' ' } else { 'hold' })
  Write-EdLog 'approach' $line; $line
  if ($keys) { Send-Keys $keys | Out-Null }
  Start-Sleep -Milliseconds 150
}
'TIMEOUT'
