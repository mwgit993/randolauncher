param(
    [string]$RomPath = "",
    [string]$GameFilter = "All",
    [string]$PackKey = "auto",
    [string]$MsuPack = "none",
    [ValidateSet("snapped-60-40", "snapped-50-50", "poptracker-left")]
    [string]$Layout = "snapped-60-40",
    [switch]$NoTimer,
    [switch]$NoAutoTrack,
    [switch]$NoDS4,
    [switch]$NoHideTaskbar,
    [switch]$NoDialog
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

# --- Core Paths ---
$BaseDir        = "C:\Users\Work9\Documents\SNES Randomizers"
$EmuExe         = Join-Path $BaseDir "snes9x-1.63-nwa-win32-x64\snes9x-x64.exe"
$PopTrackerExe  = "C:\Users\Work9\Documents\My Games\emu\poptracker\poptracker.exe"
$PopTrackerCfg  = "C:\Users\Work9\AppData\Roaming\PopTracker\PopTracker.json"
$PopPacksDir    = "C:\Users\Work9\Documents\My Games\emu\poptracker\packs"
$EmoPacksDir    = "C:\Users\Work9\Documents\EmoTracker\packs"
$SniExe         = "C:\ProgramData\Archipelago\SNI\sni.exe"
$ApSniClientExe = "C:\ProgramData\Archipelago\ArchipelagoSNIClient.exe"
$ApGenerateExe  = "C:\ProgramData\Archipelago\ArchipelagoGenerate.exe"
$ApTemplatesDir = "C:\ProgramData\Archipelago\Players\Templates"
$ApRoomsOutDir  = Join-Path $BaseDir "AP Rooms"
$Ds4Exe         = "C:\Users\Work9\Documents\My Games\emu\DS4Windows\DS4Windows.exe"
$TimerScript    = Join-Path $BaseDir "SNES-Timer.ps1"
$RollerScript   = Join-Path $BaseDir "roll_alttpr.py"
$PresetsFile    = Join-Path $BaseDir "alttpr-presets.json"
$RunsFile       = Join-Path $BaseDir "runs.json"
$ApRoomsFile    = Join-Path $BaseDir "ap-rooms.json"
$MsuPacksDir    = Join-Path $BaseDir "MSU-1 Packs"
$IconPath       = Join-Path $BaseDir "snes-rando.ico"
$PrefsFile      = Join-Path $BaseDir "launcher-prefs.json"
$TaskbarMarker  = Join-Path $BaseDir ".taskbar-restore"
$TimerStateFile = Join-Path $BaseDir "timer-state.json"

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName System.IO.Compression.FileSystem

# --- Win32 Window Snapping + Dark Title Bar Helper ---
if (-not ("SnesWinSnap" -as [type])) {
    Add-Type @"
using System;
using System.Runtime.InteropServices;

public static class SnesWinSnap {
    [StructLayout(LayoutKind.Sequential)]
    public struct RECT { public int Left, Top, Right, Bottom; }

    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);

    [DllImport("dwmapi.dll")]
    public static extern int DwmGetWindowAttribute(IntPtr hwnd, int dwAttribute, out RECT pvAttribute, int cbAttribute);

    [DllImport("dwmapi.dll")]
    public static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int attrValue, int attrSize);

    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int X, int Y, int cx, int cy, uint uFlags);

    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool SetForegroundWindow(IntPtr hWnd);

    [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
    public static extern int SetCurrentProcessExplicitAppUserModelID(string AppID);

    [DllImport("user32.dll", CharSet = CharSet.Auto)]
    public static extern IntPtr SendMessage(IntPtr hWnd, int msg, IntPtr wParam, IntPtr lParam);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern IntPtr FindWindow(string lpClassName, string lpWindowName);

    [StructLayout(LayoutKind.Sequential)]
    public struct APPBARDATA {
        public int cbSize;
        public IntPtr hWnd;
        public uint uCallbackMessage;
        public uint uEdge;
        public RECT rc;
        public IntPtr lParam;
    }

    [DllImport("shell32.dll")]
    public static extern UIntPtr SHAppBarMessage(uint dwMessage, ref APPBARDATA pData);

    public static bool GetTaskbarAutoHide() {
        var abd = new APPBARDATA { cbSize = Marshal.SizeOf(typeof(APPBARDATA)) };
        uint state = SHAppBarMessage(0x00000004, ref abd).ToUInt32();
        return (state & 0x01) != 0;
    }

    public static void SetTaskbarAutoHide(bool autoHide) {
        IntPtr tray = FindWindow("Shell_TrayWnd", null);
        var abd = new APPBARDATA {
            cbSize = Marshal.SizeOf(typeof(APPBARDATA)),
            hWnd = tray,
            lParam = (IntPtr)(autoHide ? 1 : 0)
        };
        SHAppBarMessage(0x0000000A, ref abd);
    }

    public static void SetTaskbarIcon(IntPtr hWnd, IntPtr hIcon) {
        if (hWnd == IntPtr.Zero || hIcon == IntPtr.Zero) return;
        SendMessage(hWnd, 0x0080, (IntPtr)0, hIcon); // WM_SETICON ICON_SMALL
        SendMessage(hWnd, 0x0080, (IntPtr)1, hIcon); // WM_SETICON ICON_BIG
    }

    public static void EnableDarkTitleBar(IntPtr hWnd) {
        if (hWnd == IntPtr.Zero) return;
        int dark = 1;
        DwmSetWindowAttribute(hWnd, 20, ref dark, sizeof(int));
    }

    public static void SnapWindow(IntPtr hWnd, int x, int y, int width, int height) {
        if (hWnd == IntPtr.Zero) return;
        ShowWindow(hWnd, 9);
        RECT winRect, extRect;
        int padLeft = 0, padTop = 0, padRight = 0, padBottom = 0;
        if (GetWindowRect(hWnd, out winRect) &&
            DwmGetWindowAttribute(hWnd, 9, out extRect, Marshal.SizeOf(typeof(RECT))) == 0) {
            padLeft   = Math.Max(0, extRect.Left - winRect.Left);
            padTop    = Math.Max(0, extRect.Top - winRect.Top);
            padRight  = Math.Max(0, winRect.Right - extRect.Right);
            padBottom = Math.Max(0, winRect.Bottom - extRect.Bottom);
        }
        SetWindowPos(hWnd, IntPtr.Zero, x - padLeft, y - padTop, width + padLeft + padRight, height + padTop + padBottom, 0x0044);
    }
}
"@
}

# --- Strip // and /* */ JSONC comments safely so all manifests parse cleanly ---
function ConvertFrom-JsonC {
    param([string]$Raw)
    $cleaned = $Raw -replace '(?s)/\*.*?\*/', ''
    $cleaned = ($cleaned -split "`r?`n" | Where-Object { $_ -notmatch '^\s*//' }) -join "`n"
    $cleaned = $cleaned -replace ',(\s*[\}\]])', '$1'
    return ($cleaned | ConvertFrom-Json)
}

# --- Classify SNES game category from path / name ---
function Get-SnesGameCategory {
    param([string]$Text)
    if ($Text -match 'smz3|super\s*metroid.*alttp|combo')                       { return "SMZ3" }
    if ($Text -match 'super\s*metroid|sm_ap|sm-ap')                            { return "Super Metroid" }
    if ($Text -match 'alttp|lttp|link to the past|keysanity|triforce|zelda')   { return "A Link to the Past" }
    if ($Text -match 'soul\s*blazer|soulblazer')                               { return "Soul Blazer" }
    if ($Text -match 'mega\s*man\s*x|mmx')                                     { return "Mega Man X" }
    if ($Text -match 'mario\s*rpg|smrpg')                                      { return "Super Mario RPG" }
    if ($Text -match 'mario|smw')                                              { return "Super Mario World" }
    if ($Text -match 'donkey\s*kong|dkc')                                      { return "Donkey Kong Country" }
    if ($Text -match 'kirby|kss')                                              { return "Kirby Super Star" }
    if ($Text -match 'secret\s*of\s*mana|som[-_ ]')                            { return "Secret of Mana" }
    if ($Text -match 'illusion\s*of\s*gaia|iogr|gaia')                         { return "Illusion of Gaia" }
    return "Other SNES"
}

# --- Auto-discover all installed SNES PopTracker packs (PopTracker + EmoTracker) ---
function Get-InstalledSnesPacks {
    $list = New-Object System.Collections.ArrayList

    $addManifest = {
        param($manifest, [string]$packPath)
        if (-not $manifest -or -not $manifest.package_uid -or -not $manifest.variants) { return }

        $uid      = [string]$manifest.package_uid
        $gameName = if ($manifest.PSObject.Properties['game_name']) { [string]$manifest.game_name } else { [string]$manifest.name }
        $packName = [string]$manifest.name
        $platform = if ($manifest.PSObject.Properties['platform']) { [string]$manifest.platform } else { "" }
        $version  = if ($manifest.PSObject.Properties['package_version']) { [string]$manifest.package_version } else { "" }

        # Keep SNES games only (exclude KH2, OoT, SC2, MM1 NES, etc.)
        $combined = "$uid $gameName $packName $platform"
        if ($combined -match 'kingdom hearts|kh2|oot|ocarina|starcraft|sc2|mm1|pughud') { return }
        $isSnes = ($platform -match 'snes|super nintendo') -or ($combined -match 'alttp|lttp|link to the past|soul\s*blazer|mega\s*man\s*x|mmx|mario|smw|smrpg|gaia|iogr|metroid|smz3|sm_ap|kirby|kss|chrono|earthbound|final fantasy|ff4|ff6|secret of mana|som[-_ ]|dkc|donkey kong')
        if (-not $isSnes) { return }

        $cat = Get-SnesGameCategory -Text $combined
        foreach ($prop in $manifest.variants.PSObject.Properties) {
            $varId = $prop.Name
            $varDisp = if ($prop.Value.PSObject.Properties['display_name']) { [string]$prop.Value.display_name } else { $varId }
            $key = "${uid}::${varId}"
            $shortGame = if ($gameName) { $gameName } else { $packName }
            $label = "$shortGame  —  $varDisp"
            if ($uid -eq "alttpr_glitches_deserteagle417") { $label = "ALTTPR  —  $varDisp  [Auto-Track]" }
            elseif ($uid -eq "alttpr_entrance_ninban")     { $label = "ALTTPR Entrance  —  $varDisp" }
            elseif ($uid -eq "alttpr_codetracker_codemann8") { $label = "ALTTPR CodeTracker  —  $varDisp" }

            [void]$list.Add([PSCustomObject]@{
                Key      = $key
                Label    = $label
                Category = $cat
                Path     = $packPath
                Uid      = $uid
                Variant  = $varId
                Version  = $version
            })
        }
    }

    # 1. Scan PopTracker packs folder (directories & zips)
    if (Test-Path -LiteralPath $PopPacksDir) {
        foreach ($item in (Get-ChildItem -LiteralPath $PopPacksDir -ErrorAction SilentlyContinue)) {
            if ($item.Name -eq "old") { continue }
            if ($item.PSIsContainer) {
                $mf = Join-Path $item.FullName "manifest.json"
                if (Test-Path -LiteralPath $mf) {
                    try {
                        $m = ConvertFrom-JsonC (Get-Content -LiteralPath $mf -Raw)
                        & $addManifest $m $item.FullName
                    } catch { }
                }
            } elseif ($item.Extension -eq ".zip") {
                try {
                    $zip = [System.IO.Compression.ZipFile]::OpenRead($item.FullName)
                    $entry = $zip.Entries | Where-Object { $_.Name -eq "manifest.json" } | Select-Object -First 1
                    if ($entry) {
                        $sr = New-Object System.IO.StreamReader($entry.Open())
                        $m = ConvertFrom-JsonC ($sr.ReadToEnd())
                        $sr.Close()
                        & $addManifest $m $item.FullName
                    }
                    $zip.Dispose()
                } catch { }
            }
        }
    }

    # 2. Scan EmoTracker packs folder (zips)
    if (Test-Path -LiteralPath $EmoPacksDir) {
        foreach ($item in (Get-ChildItem -LiteralPath $EmoPacksDir -Filter "*.zip" -ErrorAction SilentlyContinue)) {
            try {
                $zip = [System.IO.Compression.ZipFile]::OpenRead($item.FullName)
                $entry = $zip.Entries | Where-Object { $_.Name -eq "manifest.json" } | Select-Object -First 1
                if ($entry) {
                    $sr = New-Object System.IO.StreamReader($entry.Open())
                    $m = ConvertFrom-JsonC ($sr.ReadToEnd())
                    $sr.Close()
                    & $addManifest $m $item.FullName
                }
                $zip.Dispose()
            } catch { }
        }
    }

    # Sort nicely: native PopTracker ALTTPR SNES pack first, then alphabetically by Category & Label
    $sorted = @($list | Sort-Object @{ Expression = {
        if ($_.Uid -eq 'ap_alltp' -and $_.Variant -eq 'Map Tracker - SNES') { 0 }
        elseif ($_.Uid -eq 'ap_alltp') { 1 }
        else { 2 }
    } }, Category, Label)
    return $sorted
}

# --- Scan all SNES ROMs across SNES Randomizers subfolders ---
function Get-SnesRoms {
    $roms = New-Object System.Collections.ArrayList
    $seen = @{}
    foreach ($root in @($BaseDir)) {
        if (-not (Test-Path -LiteralPath $root)) { continue }
        Get-ChildItem -LiteralPath $root -Recurse -File -ErrorAction SilentlyContinue |
            Where-Object { $_.Extension -in ".sfc", ".smc" } |
            ForEach-Object {
                if (-not $seen.ContainsKey($_.FullName)) {
                    $seen[$_.FullName] = $true
                    $cat = Get-SnesGameCategory -Text $_.FullName
                    [void]$roms.Add([PSCustomObject]@{
                        Name          = $_.Name
                        FullName      = $_.FullName
                        Category      = $cat
                        LastWriteTime = $_.LastWriteTime
                        Display       = "[$cat]  $($_.Name)"
                    })
                }
            }
    }
    return @($roms | Sort-Object LastWriteTime -Descending)
}

function Load-Prefs {
    if (Test-Path -LiteralPath $PrefsFile) {
        try { return (Get-Content -LiteralPath $PrefsFile -Raw | ConvertFrom-Json) } catch { }
    }
    return [PSCustomObject]@{ LastPackByGame = [PSCustomObject]@{} }
}

function Save-LastPackPref {
    param([string]$Category, [string]$Key)
    try {
        $prefs = Load-Prefs
        if (-not $prefs.PSObject.Properties['LastPackByGame']) {
            $prefs | Add-Member -MemberType NoteProperty -Name 'LastPackByGame' -Value ([PSCustomObject]@{})
        }
        $prefs.LastPackByGame | Add-Member -MemberType NoteProperty -Name $Category -Value $Key -Force
        [System.IO.File]::WriteAllText($PrefsFile, ($prefs | ConvertTo-Json -Depth 5), (New-Object System.Text.UTF8Encoding($false)))
    } catch { }
}

function Resolve-BestPack {
    param([string]$RomFullPath, [array]$AllPacks)
    $cat = Get-SnesGameCategory -Text $RomFullPath
    $prefs = Load-Prefs

    # Check remembered user preference for this game category (unless ALTTPR keysanity/standard mismatch)
    if ($cat -ne "A Link to the Past" -and $prefs.LastPackByGame.PSObject.Properties[$cat]) {
        $savedKey = $prefs.LastPackByGame.$cat
        $hit = $AllPacks | Where-Object { $_.Key -eq $savedKey } | Select-Object -First 1
        if ($hit) { return $hit }
    }

    switch ($cat) {
        "A Link to the Past" {
            $hit = $AllPacks | Where-Object { $_.Uid -eq "ap_alltp" -and $_.Variant -eq "Map Tracker - SNES" } | Select-Object -First 1
            if ($hit) { return $hit }
            $wantVar = if ($RomFullPath -match "keysanity") { "keysanity" } else { "standard" }
            $hit = $AllPacks | Where-Object { $_.Uid -eq "alttpr_glitches_deserteagle417" -and $_.Variant -eq $wantVar } | Select-Object -First 1
            if ($hit) { return $hit }
        }
        "Soul Blazer" {
            $hit = $AllPacks | Where-Object { $_.Uid -eq "soulblazer-wolfman" -and $_.Variant -eq "items_equipment-map_simple" } | Select-Object -First 1
            if ($hit) { return $hit }
        }
        "Mega Man X" {
            $hit = $AllPacks | Where-Object { $_.Category -eq "Mega Man X" } | Select-Object -First 1
            if ($hit) { return $hit }
        }
        "Super Mario World" {
            $hit = $AllPacks | Where-Object { $_.Category -eq "Super Mario World" } | Select-Object -First 1
            if ($hit) { return $hit }
        }
        "Illusion of Gaia" {
            $hit = $AllPacks | Where-Object { $_.Category -eq "Illusion of Gaia" -and $_.Variant -eq "tracker_map_world" } | Select-Object -First 1
            if ($hit) { return $hit }
        }
    }

    $catHit = $AllPacks | Where-Object { $_.Category -eq $cat } | Select-Object -First 1
    if ($catHit) { return $catHit }
    return ($AllPacks | Select-Object -First 1)
}

function New-DarkComboBox {
    param([int]$X, [int]$Y, [int]$W, [int]$H = 30)
    $cmb = New-Object System.Windows.Forms.ComboBox
    $cmb.Location = New-Object System.Drawing.Point($X, $Y)
    $cmb.Size = New-Object System.Drawing.Size($W, $H)
    $cmb.DropDownStyle = "DropDownList"
    $cmb.FlatStyle = "Flat"
    $cmb.DrawMode = "OwnerDrawFixed"
    $cmb.ItemHeight = 24
    $cmb.BackColor = [System.Drawing.Color]::FromArgb(20, 24, 34)
    $cmb.ForeColor = [System.Drawing.Color]::FromArgb(241, 245, 249)
    $cmb.Font = New-Object System.Drawing.Font("Segoe UI", 9.5)

    $cmb.Add_DrawItem({
        param($sender, $e)
        if ($e.Index -lt 0) { return }
        $isSelected = ($e.State -band [System.Windows.Forms.DrawItemState]::Selected) -ne 0
        $bgColor = if ($isSelected) { [System.Drawing.Color]::FromArgb(46, 54, 80) } else { [System.Drawing.Color]::FromArgb(20, 24, 34) }
        $fgColor = if ($isSelected) { [System.Drawing.Color]::FromArgb(167, 155, 255) } else { [System.Drawing.Color]::FromArgb(236, 240, 248) }
        $bgBrush = New-Object System.Drawing.SolidBrush($bgColor)
        $fgBrush = New-Object System.Drawing.SolidBrush($fgColor)
        $e.Graphics.FillRectangle($bgBrush, $e.Bounds)
        $textRect = New-Object System.Drawing.RectangleF(($e.Bounds.X + 6), ($e.Bounds.Y + 3), ($e.Bounds.Width - 10), $e.Bounds.Height)
        $sf = New-Object System.Drawing.StringFormat
        $sf.Trimming = [System.Drawing.StringTrimming]::EllipsisCharacter
        $sf.FormatFlags = [System.Drawing.StringFormatFlags]::NoWrap
        $e.Graphics.DrawString($sender.Items[$e.Index].ToString(), $e.Font, $fgBrush, $textRect, $sf)
        $bgBrush.Dispose(); $fgBrush.Dispose(); $sf.Dispose()
    })
    return $cmb
}

# --- Discover installed MSU-1 soundtrack packs (subfolders containing .pcm tracks) ---
function Get-InstalledMsuPacks {
    $packs = New-Object System.Collections.ArrayList
    if (-not (Test-Path -LiteralPath $MsuPacksDir)) { return @() }
    foreach ($dir in (Get-ChildItem -LiteralPath $MsuPacksDir -Directory -ErrorAction SilentlyContinue | Sort-Object Name)) {
        $pcms = @(Get-ChildItem -LiteralPath $dir.FullName -Filter "*.pcm" -File -ErrorAction SilentlyContinue)
        if ($pcms.Count -gt 0) {
            [void]$packs.Add([PSCustomObject]@{
                Name       = $dir.Name
                FullName   = $dir.FullName
                TrackCount = $pcms.Count
                Label      = "$($dir.Name)  ($($pcms.Count) tracks)"
            })
        }
    }
    return @($packs)
}

# --- Safely inject (via zero-space NTFS hardlinks) or clear MSU-1 tracks for a ROM ---
function Set-MsuForRom {
    param([string]$RomFullPath, [string]$SelectedMsuDir)
    $romDir  = Split-Path -LiteralPath $RomFullPath
    $romBase = [System.IO.Path]::GetFileNameWithoutExtension($RomFullPath)
    $marker  = Join-Path $romDir ".msu-active.json"

    # 1. Clean up any files we previously linked in this ROM folder
    if (Test-Path -LiteralPath $marker) {
        try {
            $prev = Get-Content -LiteralPath $marker -Raw | ConvertFrom-Json
            foreach ($f in @($prev.files)) {
                $fp = Join-Path $romDir $f
                if (Test-Path -LiteralPath $fp) { Remove-Item -LiteralPath $fp -Force -ErrorAction SilentlyContinue }
            }
        } catch { }
        Remove-Item -LiteralPath $marker -Force -ErrorAction SilentlyContinue
    }

    if (-not $SelectedMsuDir -or $SelectedMsuDir -eq "none" -or -not (Test-Path -LiteralPath $SelectedMsuDir)) {
        return
    }

    # 2. Create <RomBase>.msu and hardlink every *-<track>.pcm -> <RomBase>-<track>.pcm
    $created = New-Object System.Collections.ArrayList
    $msuDest = Join-Path $romDir "$romBase.msu"
    $srcMsu  = Get-ChildItem -LiteralPath $SelectedMsuDir -Filter "*.msu" -File -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($srcMsu) {
        try { New-Item -ItemType HardLink -Path $msuDest -Target $srcMsu.FullName -Force | Out-Null }
        catch { Copy-Item -LiteralPath $srcMsu.FullName -Destination $msuDest -Force }
    } else {
        [System.IO.File]::WriteAllBytes($msuDest, @())
    }
    [void]$created.Add("$romBase.msu")

    $pcms = Get-ChildItem -LiteralPath $SelectedMsuDir -Filter "*.pcm" -File -ErrorAction SilentlyContinue
    foreach ($pcm in $pcms) {
        if ($pcm.Name -match '-(\d+)\.pcm$') {
            $trackNum = $Matches[1]
            $destName = "$romBase-$trackNum.pcm"
            $destPath = Join-Path $romDir $destName
            if (Test-Path -LiteralPath $destPath) { Remove-Item -LiteralPath $destPath -Force -ErrorAction SilentlyContinue }
            try {
                New-Item -ItemType HardLink -Path $destPath -Target $pcm.FullName -Force | Out-Null
            } catch {
                Copy-Item -LiteralPath $pcm.FullName -Destination $destPath -Force
            }
            [void]$created.Add($destName)
        }
    }

    $state = [PSCustomObject]@{ pack = $SelectedMsuDir; rom = $romBase; files = @($created) }
    [System.IO.File]::WriteAllText($marker, ($state | ConvertTo-Json -Depth 5), (New-Object System.Text.UTF8Encoding($false)))
}

function Show-RollSeedDialog {
    param($OwnerForm, $CustomIcon)

    if (-not (Test-Path -LiteralPath $PresetsFile) -or -not (Test-Path -LiteralPath $RollerScript)) {
        [System.Windows.Forms.MessageBox]::Show("ALTTPR roller script or presets not found.", "Roll Seed", "OK", "Error") | Out-Null
        return $null
    }

    $cfg = Get-Content -LiteralPath $PresetsFile -Raw | ConvertFrom-Json
    $cBg      = [System.Drawing.Color]::FromArgb(16, 19, 27)
    $cCard    = [System.Drawing.Color]::FromArgb(25, 30, 42)
    $cBorder  = [System.Drawing.Color]::FromArgb(46, 55, 74)
    $cAccent  = [System.Drawing.Color]::FromArgb(139, 124, 246)
    $cText    = [System.Drawing.Color]::FromArgb(241, 245, 249)
    $cMuted   = [System.Drawing.Color]::FromArgb(148, 163, 184)
    $cBtnDark = [System.Drawing.Color]::FromArgb(34, 41, 56)

    $dlg = New-Object System.Windows.Forms.Form
    $dlg.Text = "Roll New ALTTPR Seed"
    $dlg.ClientSize = New-Object System.Drawing.Size(500, 245)
    $dlg.StartPosition = "CenterParent"
    $dlg.FormBorderStyle = "FixedDialog"
    $dlg.MaximizeBox = $false; $dlg.MinimizeBox = $false
    $dlg.BackColor = $cBg; $dlg.ForeColor = $cText
    $dlg.Font = New-Object System.Drawing.Font("Segoe UI", 9.5)
    if ($CustomIcon) { $dlg.Icon = $CustomIcon }
    $dlg.Add_HandleCreated({ [SnesWinSnap]::EnableDarkTitleBar($dlg.Handle) })

    $lblP = New-Object System.Windows.Forms.Label
    $lblP.Text = "SEED PRESET"
    $lblP.Location = New-Object System.Drawing.Point(20, 18); $lblP.AutoSize = $true
    $lblP.ForeColor = $cMuted; $lblP.Font = New-Object System.Drawing.Font("Segoe UI Semibold", 8.25)
    $dlg.Controls.Add($lblP)

    $cmbPreset = New-DarkComboBox -X 20 -Y 38 -W 460
    $presetKeys = New-Object System.Collections.ArrayList
    foreach ($prop in $cfg.presets.PSObject.Properties) {
        [void]$presetKeys.Add($prop.Name)
        [void]$cmbPreset.Items.Add($prop.Value.label)
    }
    if ($cmbPreset.Items.Count -gt 0) { $cmbPreset.SelectedIndex = 0 }
    $dlg.Controls.Add($cmbPreset)

    $lblS = New-Object System.Windows.Forms.Label
    $lblS.Text = "SPRITE  (Quickswap & MSU-1 Resume enabled)"
    $lblS.Location = New-Object System.Drawing.Point(20, 82); $lblS.AutoSize = $true
    $lblS.ForeColor = $cMuted; $lblS.Font = New-Object System.Drawing.Font("Segoe UI Semibold", 8.25)
    $dlg.Controls.Add($lblS)

    $txtSprite = New-Object System.Windows.Forms.TextBox
    $txtSprite.Text = if ($cfg.default_sprite) { $cfg.default_sprite } else { "Celes" }
    $txtSprite.Location = New-Object System.Drawing.Point(20, 102)
    $txtSprite.Size = New-Object System.Drawing.Size(460, 28)
    $txtSprite.BackColor = [System.Drawing.Color]::FromArgb(20, 24, 34)
    $txtSprite.ForeColor = $cText
    $txtSprite.BorderStyle = "FixedSingle"
    $dlg.Controls.Add($txtSprite)

    $lblStatus = New-Object System.Windows.Forms.Label
    $lblStatus.Text = "Ready — generates on alttpr.com and patches locally."
    $lblStatus.Location = New-Object System.Drawing.Point(20, 144)
    $lblStatus.Size = New-Object System.Drawing.Size(460, 24)
    $lblStatus.ForeColor = $cMuted
    $dlg.Controls.Add($lblStatus)

    $btnCancel = New-Object System.Windows.Forms.Button
    $btnCancel.Text = "Cancel"
    $btnCancel.Location = New-Object System.Drawing.Point(272, 186); $btnCancel.Size = New-Object System.Drawing.Size(84, 36)
    $btnCancel.FlatStyle = "Flat"; $btnCancel.BackColor = $cBtnDark; $btnCancel.ForeColor = $cText
    $btnCancel.FlatAppearance.BorderColor = $cBorder; $btnCancel.DialogResult = [System.Windows.Forms.DialogResult]::Cancel
    $dlg.CancelButton = $btnCancel; $dlg.Controls.Add($btnCancel)

    $btnRoll = New-Object System.Windows.Forms.Button
    $btnRoll.Text = "Roll Seed"
    $btnRoll.Location = New-Object System.Drawing.Point(364, 186); $btnRoll.Size = New-Object System.Drawing.Size(116, 36)
    $btnRoll.FlatStyle = "Flat"; $btnRoll.BackColor = $cAccent; $btnRoll.ForeColor = [System.Drawing.Color]::FromArgb(15, 17, 24)
    $btnRoll.Font = New-Object System.Drawing.Font("Segoe UI Semibold", 9.5); $btnRoll.FlatAppearance.BorderSize = 0
    $dlg.AcceptButton = $btnRoll; $dlg.Controls.Add($btnRoll)

    $script:rolledResult = $null
    $btnRoll.Add_Click({
        $key = $presetKeys[$cmbPreset.SelectedIndex]
        $spr = $txtSprite.Text.Trim()
        if (-not $spr) { $spr = "Celes" }
        $btnRoll.Enabled = $false; $btnCancel.Enabled = $false
        $lblStatus.ForeColor = [System.Drawing.Color]::FromArgb(167, 155, 255)
        $lblStatus.Text = "Rolling seed on alttpr.com and patching with $spr sprite..."
        $dlg.Refresh()
        try {
            $foundPy = Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\Python*\python.exe" -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -First 1
            $pyExe = if ($foundPy) { $foundPy.FullName } else { "python" }
            $psi = New-Object System.Diagnostics.ProcessStartInfo
            $psi.FileName = $pyExe
            $psi.Arguments = "`"$RollerScript`" --preset `"$key`" --sprite `"$spr`""
            $psi.RedirectStandardOutput = $true
            $psi.RedirectStandardError = $true
            $psi.UseShellExecute = $false
            $psi.CreateNoWindow = $true
            $p = [System.Diagnostics.Process]::Start($psi)
            $out = $p.StandardOutput.ReadToEnd()
            $err = $p.StandardError.ReadToEnd()
            $p.WaitForExit()
            if ($p.ExitCode -ne 0) {
                throw "Generator failed: $err"
            }
            $script:rolledResult = $out | ConvertFrom-Json
            $dlg.DialogResult = [System.Windows.Forms.DialogResult]::OK
            $dlg.Close()
        } catch {
            $lblStatus.ForeColor = [System.Drawing.Color]::FromArgb(248, 113, 113)
            $lblStatus.Text = "Error: $($_.Exception.Message)"
            $btnRoll.Enabled = $true; $btnCancel.Enabled = $true
        }
    })

    if ($dlg.ShowDialog($OwnerForm) -eq [System.Windows.Forms.DialogResult]::OK) {
        return $script:rolledResult
    }
    return $null
}

function Show-HistoryDialog {
    param($OwnerForm, $CustomIcon)

    $cBg      = [System.Drawing.Color]::FromArgb(16, 19, 27)
    $cCard    = [System.Drawing.Color]::FromArgb(25, 30, 42)
    $cBorder  = [System.Drawing.Color]::FromArgb(46, 55, 74)
    $cAccent  = [System.Drawing.Color]::FromArgb(139, 124, 246)
    $cText    = [System.Drawing.Color]::FromArgb(241, 245, 249)
    $cMuted   = [System.Drawing.Color]::FromArgb(148, 163, 184)
    $cBtnDark = [System.Drawing.Color]::FromArgb(34, 41, 56)

    $dlg = New-Object System.Windows.Forms.Form
    $dlg.Text = "Run History & Personal Bests"
    $dlg.ClientSize = New-Object System.Drawing.Size(700, 440)
    $dlg.StartPosition = "CenterParent"
    $dlg.FormBorderStyle = "FixedDialog"
    $dlg.MaximizeBox = $false; $dlg.MinimizeBox = $false
    $dlg.BackColor = $cBg; $dlg.ForeColor = $cText
    $dlg.Font = New-Object System.Drawing.Font("Segoe UI", 9.5)
    if ($CustomIcon) { $dlg.Icon = $CustomIcon }
    $dlg.Add_HandleCreated({ [SnesWinSnap]::EnableDarkTitleBar($dlg.Handle) })

    $runs = New-Object System.Collections.ArrayList
    if (Test-Path -LiteralPath $RunsFile) {
        try {
            $raw = Get-Content -LiteralPath $RunsFile -Raw
            if ($raw) {
                $parsed = @($raw | ConvertFrom-Json)
                foreach ($r in $parsed) { [void]$runs.Add($r) }
            }
        } catch { }
    }

    $lblStats = New-Object System.Windows.Forms.Label
    $lblStats.Location = New-Object System.Drawing.Point(18, 16)
    $lblStats.Size = New-Object System.Drawing.Size(664, 28)
    $lblStats.ForeColor = [System.Drawing.Color]::FromArgb(74, 222, 128)
    $lblStats.Font = New-Object System.Drawing.Font("Segoe UI Semibold", 10)
    $dlg.Controls.Add($lblStats)

    $grid = New-Object System.Windows.Forms.DataGridView
    $grid.Location = New-Object System.Drawing.Point(18, 52)
    $grid.Size = New-Object System.Drawing.Size(664, 322)
    $grid.BackgroundColor = $cCard
    $grid.BorderStyle = "FixedSingle"
    $grid.GridColor = $cBorder
    $grid.EnableHeadersVisualStyles = $false
    $grid.ColumnHeadersDefaultCellStyle.BackColor = [System.Drawing.Color]::FromArgb(30, 36, 52)
    $grid.ColumnHeadersDefaultCellStyle.ForeColor = $cText
    $grid.ColumnHeadersDefaultCellStyle.Font = New-Object System.Drawing.Font("Segoe UI Semibold", 9)
    $grid.DefaultCellStyle.BackColor = $cCard
    $grid.DefaultCellStyle.ForeColor = $cText
    $grid.DefaultCellStyle.SelectionBackColor = [System.Drawing.Color]::FromArgb(46, 54, 80)
    $grid.DefaultCellStyle.SelectionForeColor = [System.Drawing.Color]::FromArgb(167, 155, 255)
    $grid.RowHeadersVisible = $false
    $grid.AllowUserToAddRows = $false
    $grid.AllowUserToDeleteRows = $false
    $grid.ReadOnly = $true
    $grid.SelectionMode = "FullRowSelect"
    $grid.AutoSizeColumnsMode = "Fill"

    [void]$grid.Columns.Add("date", "Date")
    [void]$grid.Columns.Add("game", "Game")
    [void]$grid.Columns.Add("seed", "Seed / Mode")
    [void]$grid.Columns.Add("time", "Clear Time")
    $grid.Columns[0].FillWeight = 20
    $grid.Columns[1].FillWeight = 22
    $grid.Columns[2].FillWeight = 42
    $grid.Columns[3].FillWeight = 16
    $dlg.Controls.Add($grid)

    $refreshGrid = {
        $grid.Rows.Clear()
        $ordered = @($runs | Sort-Object date -Descending)
        foreach ($r in $ordered) {
            [void]$grid.Rows.Add($r.date, $r.game, $r.seed, $r.time)
        }
        if ($runs.Count -eq 0) {
            $lblStats.ForeColor = $cMuted
            $lblStats.Text = "No runs saved yet — press F8 (or right-click the timer -> Save Run) when you finish a seed!"
        } else {
            $pb = $runs | Sort-Object seconds | Select-Object -First 1
            $avgSec = [int][Math]::Round(($runs | Measure-Object -Property seconds -Average).Average)
            $avgTs = [TimeSpan]::FromSeconds($avgSec)
            $avgStr = if ($avgTs.Hours -gt 0) { "{0}:{1:D2}:{2:D2}" -f $avgTs.Hours, $avgTs.Minutes, $avgTs.Seconds } else { "{0:D2}:{1:D2}" -f $avgTs.Minutes, $avgTs.Seconds }
            $lblStats.ForeColor = [System.Drawing.Color]::FromArgb(74, 222, 128)
            $lblStats.Text = "Total Runs: $($runs.Count)   ·   Fastest PB: $($pb.time) ($($pb.game))   ·   Average: $avgStr"
        }
    }
    & $refreshGrid

    $btnDelete = New-Object System.Windows.Forms.Button
    $btnDelete.Text = "Delete Selected"
    $btnDelete.Location = New-Object System.Drawing.Point(18, 388); $btnDelete.Size = New-Object System.Drawing.Size(124, 34)
    $btnDelete.FlatStyle = "Flat"; $btnDelete.BackColor = [System.Drawing.Color]::FromArgb(48, 24, 30)
    $btnDelete.ForeColor = [System.Drawing.Color]::FromArgb(248, 113, 113); $btnDelete.FlatAppearance.BorderColor = [System.Drawing.Color]::FromArgb(127, 29, 29)
    $btnDelete.Add_Click({
        if ($grid.SelectedRows.Count -eq 0) { return }
        $selDate = $grid.SelectedRows[0].Cells[0].Value
        $selSeed = $grid.SelectedRows[0].Cells[2].Value
        $toRemove = $runs | Where-Object { $_.date -eq $selDate -and $_.seed -eq $selSeed } | Select-Object -First 1
        if ($toRemove) {
            $runs.Remove($toRemove)
            $json = if ($runs.Count -gt 0) { ConvertTo-Json -InputObject @($runs) -Depth 5 } else { "[]" }
            [System.IO.File]::WriteAllText($RunsFile, $json, (New-Object System.Text.UTF8Encoding($false)))
            & $refreshGrid
        }
    })
    $dlg.Controls.Add($btnDelete)

    $btnClose = New-Object System.Windows.Forms.Button
    $btnClose.Text = "Close"
    $btnClose.Location = New-Object System.Drawing.Point(592, 388); $btnClose.Size = New-Object System.Drawing.Size(90, 34)
    $btnClose.FlatStyle = "Flat"; $btnClose.BackColor = $cBtnDark; $btnClose.ForeColor = $cText
    $btnClose.FlatAppearance.BorderColor = $cBorder; $btnClose.DialogResult = [System.Windows.Forms.DialogResult]::OK
    $dlg.AcceptButton = $btnClose; $dlg.Controls.Add($btnClose)

    [void]$dlg.ShowDialog($OwnerForm)
}

function Show-NewApRoomDialog {
    param($OwnerForm, $CustomIcon, [string]$DefaultSlot = "MattX3")

    if (-not (Test-Path -LiteralPath $ApTemplatesDir)) {
        [System.Windows.Forms.MessageBox]::Show("Archipelago Templates folder not found at:`n$ApTemplatesDir", "New AP Room", "OK", "Error") | Out-Null
        return
    }

    $cBg      = [System.Drawing.Color]::FromArgb(16, 19, 27)
    $cCard    = [System.Drawing.Color]::FromArgb(25, 30, 42)
    $cBorder  = [System.Drawing.Color]::FromArgb(46, 55, 74)
    $cAccent  = [System.Drawing.Color]::FromArgb(139, 124, 246)
    $cText    = [System.Drawing.Color]::FromArgb(241, 245, 249)
    $cMuted   = [System.Drawing.Color]::FromArgb(148, 163, 184)
    $cBtnDark = [System.Drawing.Color]::FromArgb(34, 41, 56)

    $stageDir = Join-Path ([System.IO.Path]::GetTempPath()) ("APNewRoom_" + [Guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $stageDir -Force | Out-Null

    $dlg = New-Object System.Windows.Forms.Form
    $dlg.Text = "Create New Archipelago Multiworld Room"
    $dlg.ClientSize = New-Object System.Drawing.Size(620, 466)
    $dlg.StartPosition = "CenterParent"
    $dlg.FormBorderStyle = "FixedDialog"
    $dlg.MaximizeBox = $false; $dlg.MinimizeBox = $false
    $dlg.BackColor = $cBg; $dlg.ForeColor = $cText
    $dlg.Font = New-Object System.Drawing.Font("Segoe UI", 9.5)
    if ($CustomIcon) { $dlg.Icon = $CustomIcon }
    $dlg.Add_HandleCreated({ [SnesWinSnap]::EnableDarkTitleBar($dlg.Handle) })

    $mkL = {
        param([string]$t, [int]$x, [int]$y)
        $l = New-Object System.Windows.Forms.Label
        $l.Text = $t; $l.Location = New-Object System.Drawing.Point($x, $y); $l.AutoSize = $true
        $l.ForeColor = $cMuted; $l.Font = New-Object System.Drawing.Font("Segoe UI Semibold", 8.25)
        return $l
    }

    # Row 1: Slot Name + Game Template
    $dlg.Controls.Add((& $mkL "PLAYER SLOT NAME" 20 16))
    $txtPlayer = New-Object System.Windows.Forms.TextBox
    $txtPlayer.Text = $DefaultSlot; $txtPlayer.Location = New-Object System.Drawing.Point(20, 36); $txtPlayer.Size = New-Object System.Drawing.Size(170, 28)
    $txtPlayer.BackColor = [System.Drawing.Color]::FromArgb(20, 24, 34); $txtPlayer.ForeColor = $cText; $txtPlayer.BorderStyle = "FixedSingle"
    $dlg.Controls.Add($txtPlayer)

    $dlg.Controls.Add((& $mkL "GAME TEMPLATE (SNES games listed first)" 202 16))
    $cmbTpl = New-DarkComboBox -X 202 -Y 36 -W 296
    $allTpls = @(Get-ChildItem -LiteralPath $ApTemplatesDir -Filter "*.yaml" -File | Sort-Object Name)
    $snesRegex = 'Link to the Past|Super Metroid|SMZ3|Super Mario World|Yoshi|Donkey Kong Country|Kirby|EarthBound|Lufia|Evermore|Mystic Quest|Mega Man|Soul Blazer|Mana|Chrono'
    $orderedTpls = @($allTpls | Where-Object { $_.Name -match $snesRegex }) + @($allTpls | Where-Object { $_.Name -notmatch $snesRegex })
    $tplMap = @{}
    foreach ($tf in $orderedTpls) {
        $gName = [System.IO.Path]::GetFileNameWithoutExtension($tf.Name)
        [void]$cmbTpl.Items.Add($gName)
        $tplMap[$gName] = $tf.FullName
    }
    if ($cmbTpl.Items.Count -gt 0) { $cmbTpl.SelectedIndex = 0 }
    $dlg.Controls.Add($cmbTpl)

    $btnAdd = New-Object System.Windows.Forms.Button
    $btnAdd.Text = "+ Add"; $btnAdd.Location = New-Object System.Drawing.Point(506, 36); $btnAdd.Size = New-Object System.Drawing.Size(94, 30)
    $btnAdd.FlatStyle = "Flat"; $btnAdd.BackColor = $cAccent; $btnAdd.ForeColor = [System.Drawing.Color]::FromArgb(15, 17, 24)
    $btnAdd.Font = New-Object System.Drawing.Font("Segoe UI Semibold", 9.5); $btnAdd.FlatAppearance.BorderSize = 0
    $dlg.Controls.Add($btnAdd)

    # ALttP quick preset checkbox
    $chkAlttpPreset = New-Object System.Windows.Forms.CheckBox
    $chkAlttpPreset.Text = "Apply ALttP Keysanity + 3 Crystal GT + Starting Boots preset (for A Link to the Past)"
    $chkAlttpPreset.Location = New-Object System.Drawing.Point(20, 74); $chkAlttpPreset.AutoSize = $true
    $chkAlttpPreset.Checked = $true; $chkAlttpPreset.ForeColor = $cText
    $dlg.Controls.Add($chkAlttpPreset)

    # Roster ListBox
    $dlg.Controls.Add((& $mkL "PLAYERS IN THIS MULTIWORLD ROOM" 20 108))
    $lstPlayers = New-Object System.Windows.Forms.ListBox
    $lstPlayers.Location = New-Object System.Drawing.Point(20, 128); $lstPlayers.Size = New-Object System.Drawing.Size(478, 224)
    $lstPlayers.BackColor = $cCard; $lstPlayers.ForeColor = $cText; $lstPlayers.BorderStyle = "FixedSingle"
    $lstPlayers.Font = New-Object System.Drawing.Font("Segoe UI", 9.5)
    $dlg.Controls.Add($lstPlayers)

    $roster = New-Object System.Collections.ArrayList

    $btnEditYaml = New-Object System.Windows.Forms.Button
    $btnEditYaml.Text = "Edit YAML"; $btnEditYaml.Location = New-Object System.Drawing.Point(506, 128); $btnEditYaml.Size = New-Object System.Drawing.Size(94, 32)
    $btnEditYaml.FlatStyle = "Flat"; $btnEditYaml.BackColor = $cBtnDark; $btnEditYaml.ForeColor = $cText; $btnEditYaml.FlatAppearance.BorderColor = $cBorder
    $btnEditYaml.Add_Click({
        $idx = $lstPlayers.SelectedIndex
        if ($idx -ge 0 -and $idx -lt $roster.Count) {
            Start-Process notepad.exe -ArgumentList "`"$($roster[$idx].YamlPath)`""
        }
    })
    $dlg.Controls.Add($btnEditYaml)

    $btnRemove = New-Object System.Windows.Forms.Button
    $btnRemove.Text = "Remove"; $btnRemove.Location = New-Object System.Drawing.Point(506, 168); $btnRemove.Size = New-Object System.Drawing.Size(94, 32)
    $btnRemove.FlatStyle = "Flat"; $btnRemove.BackColor = [System.Drawing.Color]::FromArgb(48, 24, 30)
    $btnRemove.ForeColor = [System.Drawing.Color]::FromArgb(248, 113, 113); $btnRemove.FlatAppearance.BorderColor = [System.Drawing.Color]::FromArgb(127, 29, 29)
    $btnRemove.Add_Click({
        $idx = $lstPlayers.SelectedIndex
        if ($idx -ge 0 -and $idx -lt $roster.Count) {
            Remove-Item -LiteralPath $roster[$idx].YamlPath -Force -ErrorAction SilentlyContinue
            $roster.RemoveAt($idx)
            $lstPlayers.Items.RemoveAt($idx)
        }
    })
    $dlg.Controls.Add($btnRemove)

    $btnAdd.Add_Click({
        $pName = $txtPlayer.Text.Trim()
        if (-not $pName) { $pName = "Player$($roster.Count + 1)" }
        $gName = [string]$cmbTpl.SelectedItem
        if (-not $gName -or -not $tplMap.ContainsKey($gName)) { return }

        $safeFile = ($pName -replace '[^a-zA-Z0-9_-]', '_') + ".yaml"
        $destYaml = Join-Path $stageDir $safeFile
        $raw = Get-Content -LiteralPath $tplMap[$gName] -Raw
        $raw = $raw -replace '(?m)^name:\s*.*$', "name: $pName"

        if ($gName -eq "A Link to the Past" -and $chkAlttpPreset.Checked) {
            foreach ($k in @("smallkey_shuffle", "bigkey_shuffle", "map_shuffle", "compass_shuffle")) {
                $raw = $raw -replace "(?ms)(${k}:\r?\n(?:[ \t]+#[^\r\n]*\r?\n)*[ \t]+original_dungeon:\s*)50", '${1}0'
                $raw = $raw -replace "(?ms)(${k}:(?:(?!(?:\r?\n  [a-z_]+:)).)*?\r?\n[ \t]+any_world:\s*)0", '${1}50'
            }
            $raw = $raw -replace '(?ms)(crystals_needed_for_gt:(?:(?!(?:\r?\n  [a-z_]+:)).)*?\r?\n[ \t]+)7:\s*50', '${1}3: 50'
            $raw = $raw -replace '(?ms)(start_inventory_from_pool:\r?\n(?:[ \t]+#[^\r\n]*\r?\n)*[ \t]+)\{\}', '${1}Pegasus Boots: 1'
        }

        [System.IO.File]::WriteAllText($destYaml, $raw, (New-Object System.Text.UTF8Encoding($false)))
        $tag = if ($gName -eq "A Link to the Past" -and $chkAlttpPreset.Checked) { "  [Keysanity · 3 GT · Boots]" } else { "" }
        [void]$roster.Add([PSCustomObject]@{ Name = $pName; Game = $gName; YamlPath = $destYaml })
        [void]$lstPlayers.Items.Add("$pName  —  $gName$tag")
        $txtPlayer.Text = "Friend$($roster.Count)"
    })

    $lblHint = New-Object System.Windows.Forms.Label
    $lblHint.Text = "Packages all player YAMLs into a .zip and opens archipelago.gg so you can drop it in & start your room!"
    $lblHint.Location = New-Object System.Drawing.Point(20, 366); $lblHint.Size = New-Object System.Drawing.Size(580, 24)
    $lblHint.ForeColor = $cMuted; $lblHint.Font = New-Object System.Drawing.Font("Segoe UI", 8.5)
    $dlg.Controls.Add($lblHint)

    $btnGenLocal = New-Object System.Windows.Forms.Button
    $btnGenLocal.Text = "Generate Locally && Upload"
    $btnGenLocal.Location = New-Object System.Drawing.Point(20, 406); $btnGenLocal.Size = New-Object System.Drawing.Size(190, 38)
    $btnGenLocal.FlatStyle = "Flat"; $btnGenLocal.BackColor = [System.Drawing.Color]::FromArgb(24, 46, 48)
    $btnGenLocal.ForeColor = [System.Drawing.Color]::FromArgb(110, 231, 183); $btnGenLocal.FlatAppearance.BorderColor = [System.Drawing.Color]::FromArgb(45, 120, 108)
    $btnGenLocal.Add_Click({
        if ($roster.Count -eq 0) {
            [System.Windows.Forms.MessageBox]::Show("Add at least one player first!", "New AP Room", "OK", "Warning") | Out-Null; return
        }
        if (-not (Test-Path -LiteralPath $ApGenerateExe)) {
            [System.Windows.Forms.MessageBox]::Show("ArchipelagoGenerate.exe not found.", "New AP Room", "OK", "Error") | Out-Null; return
        }
        New-Item -ItemType Directory -Path $ApRoomsOutDir -Force | Out-Null
        $lblHint.ForeColor = [System.Drawing.Color]::FromArgb(167, 155, 255)
        $lblHint.Text = "Running ArchipelagoGenerate.exe locally... please wait."
        $dlg.Refresh()
        $p = Start-Process -FilePath $ApGenerateExe -ArgumentList "--player_files_path `"$stageDir`" --outputpath `"$ApRoomsOutDir`"" -WorkingDirectory (Split-Path $ApGenerateExe) -Wait -PassThru
        $latestZip = Get-ChildItem -LiteralPath $ApRoomsOutDir -Filter "AP_*.zip" -File | Sort-Object LastWriteTime -Descending | Select-Object -First 1
        if ($latestZip) {
            Start-Process explorer.exe -ArgumentList "/select,`"$($latestZip.FullName)`""
            Start-Process "https://archipelago.gg/uploads"
            $lblHint.ForeColor = [System.Drawing.Color]::FromArgb(74, 222, 128)
            $lblHint.Text = "Generated $($latestZip.Name)! Drop it on archipelago.gg/uploads -> Create New Room."
        } else {
            $lblHint.ForeColor = [System.Drawing.Color]::FromArgb(248, 113, 113)
            $lblHint.Text = "Local generation finished without output (check YAML options or try Web Generate)."
        }
    })
    $dlg.Controls.Add($btnGenLocal)

    $btnWebGen = New-Object System.Windows.Forms.Button
    $btnWebGen.Text = "Package YAMLs && Open Web"
    $btnWebGen.Location = New-Object System.Drawing.Point(220, 406); $btnWebGen.Size = New-Object System.Drawing.Size(210, 38)
    $btnWebGen.FlatStyle = "Flat"; $btnWebGen.BackColor = $cAccent; $btnWebGen.ForeColor = [System.Drawing.Color]::FromArgb(15, 17, 24)
    $btnWebGen.Font = New-Object System.Drawing.Font("Segoe UI Semibold", 9.5); $btnWebGen.FlatAppearance.BorderSize = 0
    $btnWebGen.Add_Click({
        if ($roster.Count -eq 0) {
            [System.Windows.Forms.MessageBox]::Show("Add at least one player first!", "New AP Room", "OK", "Warning") | Out-Null; return
        }
        New-Item -ItemType Directory -Path $ApRoomsOutDir -Force | Out-Null
        $stamp = Get-Date -Format "yyyy-MM-dd-HHmm"
        $outZip = Join-Path $ApRoomsOutDir "AP-YAMLs-$stamp.zip"
        if (Test-Path -LiteralPath $outZip) { Remove-Item -LiteralPath $outZip -Force }
        [System.IO.Compression.ZipFile]::CreateFromDirectory($stageDir, $outZip)
        Start-Process explorer.exe -ArgumentList "/select,`"$outZip`""
        Start-Process "https://archipelago.gg/generate"
        $lblHint.ForeColor = [System.Drawing.Color]::FromArgb(74, 222, 128)
        $lblHint.Text = "Packaged AP-YAMLs-$stamp.zip! Upload it on archipelago.gg/generate -> Create New Room."
    })
    $dlg.Controls.Add($btnWebGen)

    $btnDone = New-Object System.Windows.Forms.Button
    $btnDone.Text = "Close"; $btnDone.Location = New-Object System.Drawing.Point(516, 406); $btnDone.Size = New-Object System.Drawing.Size(84, 38)
    $btnDone.FlatStyle = "Flat"; $btnDone.BackColor = $cBtnDark; $btnDone.ForeColor = $cText
    $btnDone.FlatAppearance.BorderColor = $cBorder; $btnDone.DialogResult = [System.Windows.Forms.DialogResult]::OK
    $dlg.CancelButton = $btnDone; $dlg.Controls.Add($btnDone)

    [void]$dlg.ShowDialog($OwnerForm)
    Remove-Item -LiteralPath $stageDir -Recurse -Force -ErrorAction SilentlyContinue
}

function Export-ArchipelagoFriendKit {
    param(
        [string]$RoomName,
        [string]$ApUri,
        [string]$ApSlot,
        [string]$ApPass,
        [string]$RoomUrl,
        $PackInfo,
        [string]$OutZipPath
    )

    $stage = Join-Path ([System.IO.Path]::GetTempPath()) ("APFriendKit_" + [Guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path (Join-Path $stage "ROM") -Force | Out-Null
    New-Item -ItemType Directory -Path (Join-Path $stage "packs") -Force | Out-Null

    # Copy the selected open-source PopTracker pack (.zip) if available so friend has it ready offline
    $bundledPackFile = ""
    if ($PackInfo -and $PackInfo.Path -and (Test-Path -LiteralPath $PackInfo.Path)) {
        if ($PackInfo.Path -like "*.zip") {
            $bundledPackFile = [System.IO.Path]::GetFileName($PackInfo.Path)
            Copy-Item -LiteralPath $PackInfo.Path -Destination (Join-Path $stage "packs\$bundledPackFile") -Force
        }
    }

    # 1. room-config.json
    $cfg = [PSCustomObject]@{
        room_name        = if ($RoomName) { $RoomName } else { "Archipelago Multiworld" }
        ap_uri           = $ApUri
        ap_slot          = $ApSlot
        ap_password      = $ApPass
        room_url         = $RoomUrl
        pack_uid         = if ($PackInfo) { $PackInfo.Uid } else { "" }
        pack_variant     = if ($PackInfo) { $PackInfo.Variant } else { "" }
        pack_version     = if ($PackInfo) { $PackInfo.Version } else { "" }
        bundled_pack_zip = $bundledPackFile
    }
    [System.IO.File]::WriteAllText((Join-Path $stage "room-config.json"), ($cfg | ConvertTo-Json -Depth 5), (New-Object System.Text.UTF8Encoding($false)))

    # 2. ROM placeholder
    [System.IO.File]::WriteAllText((Join-Path $stage "ROM\PUT_YOUR_ROM_HERE.txt"), "Drop your patched .sfc or .smc ROM file into this folder, then double-click Play-Archipelago.bat!", (New-Object System.Text.UTF8Encoding($false)))

    # 3. Play-Archipelago.bat
    $bat = "@echo off`r`npowershell -NoProfile -ExecutionPolicy Bypass -File `"%~dp0Play-Archipelago.ps1`"`r`nif errorlevel 1 pause`r`n"
    [System.IO.File]::WriteAllText((Join-Path $stage "Play-Archipelago.bat"), $bat, (New-Object System.Text.UTF8Encoding($false)))

    # 4. Play-Archipelago.ps1 (portable zero-setup bootstrapper for Windows friends)
    $ps1 = @'
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$KitDir   = Split-Path -Parent $MyInvocation.MyCommand.Path
$ToolsDir = Join-Path $KitDir "tools"
$RomDir   = Join-Path $KitDir "ROM"
$PacksDir = Join-Path $KitDir "packs"
$Cfg      = Get-Content -LiteralPath (Join-Path $KitDir "room-config.json") -Raw | ConvertFrom-Json
New-Item -ItemType Directory -Path $ToolsDir -Force | Out-Null

function Get-GitHubAssetZip {
    param([string]$Repo, [string]$Pattern, [string]$DestDir, [string]$Label)
    Write-Host "Downloading $Label from github.com/$Repo ..." -ForegroundColor Cyan
    $rel = Invoke-RestMethod -Uri "https://api.github.com/repos/$Repo/releases/latest" -Headers @{ "User-Agent" = "PowerShell" }
    $asset = $rel.assets | Where-Object { $_.name -like $Pattern } | Select-Object -First 1
    if (-not $asset) { throw "Could not find asset matching $Pattern in $Repo" }
    $tmp = Join-Path $env:TEMP $asset.name
    Invoke-WebRequest -Uri $asset.browser_download_url -OutFile $tmp -UseBasicParsing
    New-Item -ItemType Directory -Path $DestDir -Force | Out-Null
    Expand-Archive -LiteralPath $tmp -DestinationPath $DestDir -Force
    Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
}

# 1. Auto-download Snes9x-nwa if missing
$snesExe = Get-ChildItem -Path $ToolsDir -Recurse -Filter "snes9x-x64.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $snesExe) {
    Get-GitHubAssetZip -Repo "Skarsnik/snes9x-emunwa" -Pattern "*win32-x64*.zip" -DestDir (Join-Path $ToolsDir "snes9x-nwa") -Label "Snes9x-nwa"
    $snesExe = Get-ChildItem -Path $ToolsDir -Recurse -Filter "snes9x-x64.exe" | Select-Object -First 1
}

# Ensure [EmuNetworkAccess] Enabled = ON in snes9x.conf
$snesDir  = Split-Path $snesExe.FullName
$snesConf = Join-Path $snesDir "snes9x.conf"
if (Test-Path -LiteralPath $snesConf) {
    $c = Get-Content -LiteralPath $snesConf -Raw
    if ($c -match '(?ms)\[EmuNetworkAccess\]\r?\nEnabled\s*=\s*OFF') {
        $c = $c -replace '(?ms)(\[EmuNetworkAccess\]\r?\nEnabled\s*=\s*)OFF', '${1}ON'
        [System.IO.File]::WriteAllText($snesConf, $c, (New-Object System.Text.UTF8Encoding($false)))
    }
} else {
    [System.IO.File]::WriteAllText($snesConf, "[EmuNetworkAccess]`r`nEnabled = ON`r`n", (New-Object System.Text.UTF8Encoding($false)))
}

# 2. Auto-download SNI if missing
$sniExe = Get-ChildItem -Path $ToolsDir -Recurse -Filter "sni.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $sniExe) {
    Get-GitHubAssetZip -Repo "alttpo/sni" -Pattern "*windows-amd64*.zip" -DestDir (Join-Path $ToolsDir "sni") -Label "SNI"
    $sniExe = Get-ChildItem -Path $ToolsDir -Recurse -Filter "sni.exe" | Select-Object -First 1
}

# 3. Auto-download PopTracker if missing
$popExe = Get-ChildItem -Path $ToolsDir -Recurse -Filter "poptracker.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $popExe) {
    Get-GitHubAssetZip -Repo "black-sliver/PopTracker" -Pattern "*win64.zip" -DestDir (Join-Path $ToolsDir "poptracker") -Label "PopTracker"
    $popExe = Get-ChildItem -Path $ToolsDir -Recurse -Filter "poptracker.exe" | Select-Object -First 1
}

# Copy bundled PopTracker pack into PopTracker's packs folder
$popPacks = Join-Path (Split-Path $popExe.FullName) "packs"
New-Item -ItemType Directory -Path $popPacks -Force | Out-Null
$packInstalledPath = ""
if ($Cfg.bundled_pack_zip) {
    $srcPack = Join-Path $PacksDir $Cfg.bundled_pack_zip
    if (Test-Path -LiteralPath $srcPack) {
        $packInstalledPath = Join-Path $popPacks $Cfg.bundled_pack_zip
        Copy-Item -LiteralPath $srcPack -Destination $packInstalledPath -Force
    }
}

# 4. Find ROM in ROM\ folder (or prompt friend to browse)
$romFile = Get-ChildItem -LiteralPath $RomDir -File -ErrorAction SilentlyContinue | Where-Object { $_.Extension -in ".sfc", ".smc" } | Select-Object -First 1
$romPath = if ($romFile) { $romFile.FullName } else { "" }
if (-not $romPath) {
    $ofd = New-Object System.Windows.Forms.OpenFileDialog
    $ofd.Title = "Select your patched SNES ROM (.sfc / .smc)"
    $ofd.InitialDirectory = $RomDir
    $ofd.Filter = "SNES ROMs (*.sfc;*.smc)|*.sfc;*.smc|All files (*.*)|*.*"
    if ($ofd.ShowDialog() -ne "OK") { exit 0 }
    $romPath = $ofd.FileName
}

# 5. Pre-fill PopTracker.json with room address, slot name, and pack
$ptCfgDir = Join-Path $env:APPDATA "PopTracker"
New-Item -ItemType Directory -Path $ptCfgDir -Force | Out-Null
$ptCfgPath = Join-Path $ptCfgDir "PopTracker.json"
$ptJson = if (Test-Path -LiteralPath $ptCfgPath) { Get-Content -LiteralPath $ptCfgPath -Raw | ConvertFrom-Json } else { [PSCustomObject]@{ format_version = 1 } }
if ($Cfg.ap_uri)  { $ptJson | Add-Member -MemberType NoteProperty -Name "at_uri"  -Value $Cfg.ap_uri  -Force }
if ($Cfg.ap_slot) { $ptJson | Add-Member -MemberType NoteProperty -Name "at_slot" -Value $Cfg.ap_slot -Force }
if ($packInstalledPath -and $Cfg.pack_uid) {
    $ptJson | Add-Member -MemberType NoteProperty -Name "pack" -Value ([PSCustomObject]@{
        path    = $packInstalledPath
        uid     = $Cfg.pack_uid
        variant = $Cfg.pack_variant
        version = $Cfg.pack_version
    }) -Force
}
[System.IO.File]::WriteAllText($ptCfgPath, ($ptJson | ConvertTo-Json -Depth 10), (New-Object System.Text.UTF8Encoding($false)))

# 6. Launch Snes9x-nwa -> fresh SNI -> ArchipelagoSNIClient (if installed) -> PopTracker -> Web Room
Write-Host "Launching Snes9x-nwa, SNI, and PopTracker..." -ForegroundColor Green
$emuProc = Start-Process -FilePath $snesExe.FullName -ArgumentList "`"$romPath`"" -WorkingDirectory $snesDir -PassThru
Start-Sleep -Seconds 2

Get-Process -Name "sni" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 300
Start-Process -FilePath $sniExe.FullName -WorkingDirectory (Split-Path $sniExe.FullName) -WindowStyle Hidden
Start-Sleep -Milliseconds 700

$apClient = "C:\ProgramData\Archipelago\ArchipelagoSNIClient.exe"
if ((Test-Path -LiteralPath $apClient) -and $Cfg.ap_uri) {
    $apArgs = "--connect `"$($Cfg.ap_uri)`""
    if ($Cfg.ap_password) { $apArgs += " --password `"$($Cfg.ap_password)`"" }
    Start-Process -FilePath $apClient -ArgumentList $apArgs -WorkingDirectory (Split-Path $apClient)
}
if ($Cfg.room_url -and $Cfg.room_url -match '^https?://') {
    Start-Process $Cfg.room_url
}

$popProc = Start-Process -FilePath $popExe.FullName -WorkingDirectory (Split-Path $popExe.FullName) -PassThru
Start-Sleep -Seconds 2

# 7. Snap Snes9x-nwa (61% left) and PopTracker (39% right) to friend's primary monitor
Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class KitSnap {
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);
    [DllImport("dwmapi.dll")] public static extern int DwmGetWindowAttribute(IntPtr hwnd, int dwAttribute, out RECT pvAttribute, int cbAttribute);
    [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int X, int Y, int cx, int cy, uint uFlags);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
    public static void Snap(IntPtr hWnd, int x, int y, int w, int h) {
        if (hWnd == IntPtr.Zero) return;
        ShowWindow(hWnd, 9);
        RECT wr, er; int pl=0, pt=0, pr=0, pb=0;
        if (GetWindowRect(hWnd, out wr) && DwmGetWindowAttribute(hWnd, 9, out er, Marshal.SizeOf(typeof(RECT))) == 0) {
            pl = Math.Max(0, er.Left - wr.Left); pt = Math.Max(0, er.Top - wr.Top);
            pr = Math.Max(0, wr.Right - er.Right); pb = Math.Max(0, wr.Bottom - er.Bottom);
        }
        SetWindowPos(hWnd, IntPtr.Zero, x - pl, y - pt, w + pl + pr, h + pt + pb, 0x0044);
    }
}
"@

$wa = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea
$emuW = [int][Math]::Round($wa.Width * 0.61)
$popW = $wa.Width - $emuW
$emuProc.Refresh(); $popProc.Refresh()
if ($emuProc.MainWindowHandle -ne [IntPtr]::Zero) { [KitSnap]::Snap($emuProc.MainWindowHandle, $wa.X, $wa.Y, $emuW, $wa.Height) }
if ($popProc.MainWindowHandle -ne [IntPtr]::Zero) { [KitSnap]::Snap($popProc.MainWindowHandle, $wa.X + $emuW, $wa.Y, $popW, $wa.Height) }
'@
    [System.IO.File]::WriteAllText((Join-Path $stage "Play-Archipelago.ps1"), $ps1, (New-Object System.Text.UTF8Encoding($false)))

    # 5. Friendly README.txt (Windows + macOS instructions)
    $readme = @"
============================================================
  ARCHIPELAGO MULTIWORLD FRIEND KIT
  Room: $($cfg.room_name)
  Server: $($cfg.ap_uri)
  Slot Name: $($cfg.ap_slot)
  Web Room: $(if ($cfg.room_url) { $cfg.room_url } else { "(none provided)" })
============================================================

WINDOWS QUICK START (3 STEPS):
  1. Unzip this folder anywhere (e.g. your Desktop).
  2. Drop your patched SNES ROM (.sfc / .smc) into the "ROM" folder.
     (If you haven't installed Archipelago yet, install it once from:
      https://github.com/ArchipelagoMW/Archipelago/releases)
  3. Double-click "Play-Archipelago.bat"!
     - First launch automatically downloads Snes9x-nwa, SNI, and PopTracker
       into the local "tools" folder (no installer wizards needed).
     - Both windows snap side-by-side automatically!
     - In PopTracker, click the "AP" icon in the top toolbar to connect.

MACOS QUICK START:
  Archipelago works natively on macOS too!
  1. Install Archipelago (macOS): https://github.com/ArchipelagoMW/Archipelago/releases
  2. Install RetroArch (macOS):   https://www.retroarch.com
     - Download the "Nintendo - SNES / SFC (bsnes-mercury Balanced)" or "Snes9x" core.
     - Enable: Settings -> Network -> Network Commands = ON.
  3. Install PopTracker (macOS):  https://github.com/black-sliver/PopTracker/releases
     - Drag the pack from this kit's "packs" folder onto PopTracker.
  4. Connect Archipelago SNI Client & PopTracker using:
     - Server: $($cfg.ap_uri)
     - Slot:   $($cfg.ap_slot)
"@
    [System.IO.File]::WriteAllText((Join-Path $stage "README.txt"), $readme, (New-Object System.Text.UTF8Encoding($false)))

    if (Test-Path -LiteralPath $OutZipPath) { Remove-Item -LiteralPath $OutZipPath -Force }
    [System.IO.Compression.ZipFile]::CreateFromDirectory($stage, $OutZipPath)
    Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
}

function Show-ArchipelagoDialog {
    param($OwnerForm, $CustomIcon, [array]$AllRoms, [array]$AllPacks, [array]$AllMsuPacks)

    $cBg      = [System.Drawing.Color]::FromArgb(16, 19, 27)
    $cCard    = [System.Drawing.Color]::FromArgb(25, 30, 42)
    $cBorder  = [System.Drawing.Color]::FromArgb(46, 55, 74)
    $cAccent  = [System.Drawing.Color]::FromArgb(139, 124, 246)
    $cText    = [System.Drawing.Color]::FromArgb(241, 245, 249)
    $cMuted   = [System.Drawing.Color]::FromArgb(148, 163, 184)
    $cBtnDark = [System.Drawing.Color]::FromArgb(34, 41, 56)

    # Read default AP URI & slot from PopTracker.json
    $defaultUri  = "archipelago.gg:38281"
    $defaultSlot = "MattX3"
    if (Test-Path -LiteralPath $PopTrackerCfg) {
        try {
            $ptCfg = Get-Content -LiteralPath $PopTrackerCfg -Raw | ConvertFrom-Json
            if ($ptCfg.at_uri)  { $defaultUri  = [string]$ptCfg.at_uri }
            if ($ptCfg.at_slot) { $defaultSlot = [string]$ptCfg.at_slot }
        } catch { }
    }

    $rooms = New-Object System.Collections.ArrayList
    if (Test-Path -LiteralPath $ApRoomsFile) {
        try {
            $raw = Get-Content -LiteralPath $ApRoomsFile -Raw
            if ($raw) {
                foreach ($rm in @($raw | ConvertFrom-Json)) { [void]$rooms.Add($rm) }
            }
        } catch { }
    }

    $dlg = New-Object System.Windows.Forms.Form
    $dlg.Text = "Archipelago Multiworld Launcher"
    $dlg.ClientSize = New-Object System.Drawing.Size(580, 504)
    $dlg.StartPosition = "CenterParent"
    $dlg.FormBorderStyle = "FixedDialog"
    $dlg.MaximizeBox = $false; $dlg.MinimizeBox = $false
    $dlg.BackColor = $cBg; $dlg.ForeColor = $cText
    $dlg.Font = New-Object System.Drawing.Font("Segoe UI", 9.5)
    if ($CustomIcon) { $dlg.Icon = $CustomIcon }
    $dlg.Add_HandleCreated({ [SnesWinSnap]::EnableDarkTitleBar($dlg.Handle) })

    $mkLabel = {
        param([string]$text, [int]$x, [int]$y)
        $l = New-Object System.Windows.Forms.Label
        $l.Text = $text; $l.Location = New-Object System.Drawing.Point($x, $y); $l.AutoSize = $true
        $l.ForeColor = $cMuted; $l.Font = New-Object System.Drawing.Font("Segoe UI Semibold", 8.25)
        return $l
    }
    $mkText = {
        param([string]$val, [int]$x, [int]$y, [int]$w)
        $t = New-Object System.Windows.Forms.TextBox
        $t.Text = $val; $t.Location = New-Object System.Drawing.Point($x, $y); $t.Size = New-Object System.Drawing.Size($w, 28)
        $t.BackColor = [System.Drawing.Color]::FromArgb(20, 24, 34); $t.ForeColor = $cText; $t.BorderStyle = "FixedSingle"
        return $t
    }

    # Saved rooms row
    $dlg.Controls.Add((& $mkLabel "SAVED AP ROOMS" 20 14))
    $cmbRooms = New-DarkComboBox -X 20 -Y 34 -W 370
    $dlg.Controls.Add($cmbRooms)

    $btnSaveRoom = New-Object System.Windows.Forms.Button
    $btnSaveRoom.Text = "Save"; $btnSaveRoom.Location = New-Object System.Drawing.Point(398, 34); $btnSaveRoom.Size = New-Object System.Drawing.Size(76, 30)
    $btnSaveRoom.FlatStyle = "Flat"; $btnSaveRoom.BackColor = $cBtnDark; $btnSaveRoom.ForeColor = $cText; $btnSaveRoom.FlatAppearance.BorderColor = $cBorder
    $dlg.Controls.Add($btnSaveRoom)

    $btnDelRoom = New-Object System.Windows.Forms.Button
    $btnDelRoom.Text = "Delete"; $btnDelRoom.Location = New-Object System.Drawing.Point(482, 34); $btnDelRoom.Size = New-Object System.Drawing.Size(78, 30)
    $btnDelRoom.FlatStyle = "Flat"; $btnDelRoom.BackColor = [System.Drawing.Color]::FromArgb(48, 24, 30)
    $btnDelRoom.ForeColor = [System.Drawing.Color]::FromArgb(248, 113, 113); $btnDelRoom.FlatAppearance.BorderColor = [System.Drawing.Color]::FromArgb(127, 29, 29)
    $dlg.Controls.Add($btnDelRoom)

    # Profile Name + Server Address
    $dlg.Controls.Add((& $mkLabel "ROOM / PROFILE NAME" 20 76))
    $txtName = & $mkText "My Archipelago Room" 20 96 260
    $dlg.Controls.Add($txtName)

    $dlg.Controls.Add((& $mkLabel "SERVER ADDRESS (host:port)" 294 76))
    $txtUri = & $mkText $defaultUri 294 96 266
    $dlg.Controls.Add($txtUri)

    # Slot + Password
    $dlg.Controls.Add((& $mkLabel "SLOT NAME" 20 136))
    $txtSlot = & $mkText $defaultSlot 20 156 260
    $dlg.Controls.Add($txtSlot)

    $dlg.Controls.Add((& $mkLabel "PASSWORD (optional)" 294 136))
    $txtPass = & $mkText "" 294 156 266
    $dlg.Controls.Add($txtPass)

    # ROM File
    $dlg.Controls.Add((& $mkLabel "PATCHED AP ROM (.sfc / .smc)" 20 198))
    $cmbApRom = New-DarkComboBox -X 20 -Y 218 -W 448
    $apRomMap = @{}
    foreach ($r in $AllRoms) { [void]$cmbApRom.Items.Add($r.Display); $apRomMap[$r.Display] = $r.FullName }
    if ($cmbApRom.Items.Count -gt 0) { $cmbApRom.SelectedIndex = 0 }
    $dlg.Controls.Add($cmbApRom)

    $btnApBrowse = New-Object System.Windows.Forms.Button
    $btnApBrowse.Text = "Browse..."; $btnApBrowse.Location = New-Object System.Drawing.Point(476, 218); $btnApBrowse.Size = New-Object System.Drawing.Size(84, 30)
    $btnApBrowse.FlatStyle = "Flat"; $btnApBrowse.BackColor = $cBtnDark; $btnApBrowse.ForeColor = $cText; $btnApBrowse.FlatAppearance.BorderColor = $cBorder
    $btnApBrowse.Add_Click({
        $ofd = New-Object System.Windows.Forms.OpenFileDialog
        $ofd.InitialDirectory = $BaseDir
        $ofd.Filter = "SNES ROMs (*.sfc;*.smc)|*.sfc;*.smc|All files (*.*)|*.*"
        if ($ofd.ShowDialog() -eq "OK") {
            $disp = "[$(Get-SnesGameCategory -Text $ofd.FileName)]  $([System.IO.Path]::GetFileName($ofd.FileName))"
            $apRomMap[$disp] = $ofd.FileName
            if (-not $cmbApRom.Items.Contains($disp)) { [void]$cmbApRom.Items.Insert(0, $disp) }
            $cmbApRom.SelectedItem = $disp
        }
    })
    $dlg.Controls.Add($btnApBrowse)

    # PopTracker Pack
    $dlg.Controls.Add((& $mkLabel "POPTRACKER AP PACK" 20 260))
    $cmbApPack = New-DarkComboBox -X 20 -Y 280 -W 540
    foreach ($pk in $AllPacks) { [void]$cmbApPack.Items.Add($pk.Label) }
    $apDefaultIdx = 0
    for ($i = 0; $i -lt $AllPacks.Count; $i++) {
        if ($AllPacks[$i].Uid -eq "ap_alltp" -and $AllPacks[$i].Variant -eq "Map Tracker - AP") { $apDefaultIdx = $i; break }
    }
    if ($cmbApPack.Items.Count -gt 0) { $cmbApPack.SelectedIndex = $apDefaultIdx }
    $dlg.Controls.Add($cmbApPack)

    # MSU-1 Soundtrack
    $dlg.Controls.Add((& $mkLabel "MSU-1 SOUNDTRACK (optional)" 20 322))
    $cmbApMsu = New-DarkComboBox -X 20 -Y 342 -W 540
    $apMsuVals = New-Object System.Collections.ArrayList
    [void]$cmbApMsu.Items.Add("None  (Original SNES Music)"); [void]$apMsuVals.Add("none")
    foreach ($mp in $AllMsuPacks) { [void]$cmbApMsu.Items.Add($mp.Label); [void]$apMsuVals.Add($mp.FullName) }
    $cmbApMsu.SelectedIndex = 0
    $dlg.Controls.Add($cmbApMsu)

    # Optional Archipelago Web Room / Tracker URL
    $dlg.Controls.Add((& $mkLabel "WEB ROOM / TRACKER URL (optional — opens in browser on launch)" 20 384))
    $txtRoomUrl = & $mkText "" 20 404 540
    $dlg.Controls.Add($txtRoomUrl)

    $refreshRooms = {
        $cmbRooms.Items.Clear()
        [void]$cmbRooms.Items.Add("-- New / Unsaved Room --")
        foreach ($rm in $rooms) { [void]$cmbRooms.Items.Add("$($rm.name)  ($($rm.uri) · $($rm.slot))") }
        $cmbRooms.SelectedIndex = 0
    }
    & $refreshRooms

    $cmbRooms.Add_SelectedIndexChanged({
        $idx = $cmbRooms.SelectedIndex - 1
        if ($idx -lt 0 -or $idx -ge $rooms.Count) { return }
        $rm = $rooms[$idx]
        $txtName.Text = $rm.name; $txtUri.Text = $rm.uri; $txtSlot.Text = $rm.slot; $txtPass.Text = $rm.password
        $txtRoomUrl.Text = if ($rm.PSObject.Properties['room_url']) { [string]$rm.room_url } else { "" }
        if ($rm.rom -and (Test-Path -LiteralPath $rm.rom)) {
            $disp = "[$(Get-SnesGameCategory -Text $rm.rom)]  $([System.IO.Path]::GetFileName($rm.rom))"
            $apRomMap[$disp] = $rm.rom
            if (-not $cmbApRom.Items.Contains($disp)) { [void]$cmbApRom.Items.Insert(0, $disp) }
            $cmbApRom.SelectedItem = $disp
        }
        if ($rm.pack_key) {
            for ($i = 0; $i -lt $AllPacks.Count; $i++) {
                if ($AllPacks[$i].Key -eq $rm.pack_key) { $cmbApPack.SelectedIndex = $i; break }
            }
        }
    })

    $saveCurrentRoom = {
        $entry = [PSCustomObject]@{
            name     = if ($txtName.Text.Trim()) { $txtName.Text.Trim() } else { "AP Room" }
            uri      = $txtUri.Text.Trim()
            slot     = $txtSlot.Text.Trim()
            password = $txtPass.Text
            rom      = if ($cmbApRom.SelectedItem) { $apRomMap[$cmbApRom.SelectedItem] } else { "" }
            pack_key = if ($cmbApPack.SelectedIndex -ge 0) { $AllPacks[$cmbApPack.SelectedIndex].Key } else { "" }
            room_url = $txtRoomUrl.Text.Trim()
        }
        $existing = $rooms | Where-Object { $_.name -eq $entry.name } | Select-Object -First 1
        if ($existing) { $rooms.Remove($existing) }
        [void]$rooms.Insert(0, $entry)
        $json = ConvertTo-Json -InputObject @($rooms) -Depth 5
        [System.IO.File]::WriteAllText($ApRoomsFile, $json, (New-Object System.Text.UTF8Encoding($false)))
        & $refreshRooms
        if ($cmbRooms.Items.Count -gt 1) { $cmbRooms.SelectedIndex = 1 }
    }

    $btnSaveRoom.Add_Click({ & $saveCurrentRoom })
    $btnDelRoom.Add_Click({
        $idx = $cmbRooms.SelectedIndex - 1
        if ($idx -lt 0 -or $idx -ge $rooms.Count) { return }
        $rooms.RemoveAt($idx)
        $json = if ($rooms.Count -gt 0) { ConvertTo-Json -InputObject @($rooms) -Depth 5 } else { "[]" }
        [System.IO.File]::WriteAllText($ApRoomsFile, $json, (New-Object System.Text.UTF8Encoding($false)))
        & $refreshRooms
    })

    $btnNewRoom = New-Object System.Windows.Forms.Button
    $btnNewRoom.Text = "New AP Room..."; $btnNewRoom.Location = New-Object System.Drawing.Point(20, 450); $btnNewRoom.Size = New-Object System.Drawing.Size(126, 36)
    $btnNewRoom.FlatStyle = "Flat"; $btnNewRoom.BackColor = [System.Drawing.Color]::FromArgb(40, 36, 68)
    $btnNewRoom.ForeColor = [System.Drawing.Color]::FromArgb(196, 187, 255); $btnNewRoom.FlatAppearance.BorderColor = $cAccent
    $btnNewRoom.Cursor = [System.Windows.Forms.Cursors]::Hand
    $btnNewRoom.Add_Click({ Show-NewApRoomDialog -OwnerForm $dlg -CustomIcon $CustomIcon -DefaultSlot $txtSlot.Text.Trim() })
    $dlg.Controls.Add($btnNewRoom)

    $btnExportKit = New-Object System.Windows.Forms.Button
    $btnExportKit.Text = "Export Friend Kit..."; $btnExportKit.Location = New-Object System.Drawing.Point(154, 450); $btnExportKit.Size = New-Object System.Drawing.Size(148, 36)
    $btnExportKit.FlatStyle = "Flat"; $btnExportKit.BackColor = [System.Drawing.Color]::FromArgb(24, 46, 48)
    $btnExportKit.ForeColor = [System.Drawing.Color]::FromArgb(110, 231, 183); $btnExportKit.FlatAppearance.BorderColor = [System.Drawing.Color]::FromArgb(45, 120, 108)
    $btnExportKit.Cursor = [System.Windows.Forms.Cursors]::Hand
    $btnExportKit.Add_Click({
        $safeSlot = ($txtSlot.Text.Trim() -replace '[^a-zA-Z0-9_-]', '')
        if (-not $safeSlot) { $safeSlot = "Friend" }
        $sfd = New-Object System.Windows.Forms.SaveFileDialog
        $sfd.Title = "Save Archipelago Friend Kit (.zip)"
        $sfd.InitialDirectory = $BaseDir
        $sfd.FileName = "Friend-Kit-$safeSlot.zip"
        $sfd.Filter = "ZIP Archive (*.zip)|*.zip"
        if ($sfd.ShowDialog($dlg) -eq "OK") {
            try {
                $selPack = if ($cmbApPack.SelectedIndex -ge 0) { $AllPacks[$cmbApPack.SelectedIndex] } else { $null }
                Export-ArchipelagoFriendKit -RoomName $txtName.Text.Trim() -ApUri $txtUri.Text.Trim() -ApSlot $txtSlot.Text.Trim() -ApPass $txtPass.Text -RoomUrl $txtRoomUrl.Text.Trim() -PackInfo $selPack -OutZipPath $sfd.FileName
                [System.Windows.Forms.MessageBox]::Show("Friend Kit exported cleanly!`n`n$($sfd.FileName)`n`nSend this .zip to your friend—they just unzip, drop their ROM into ROM\, and double-click Play-Archipelago.bat.", "Friend Kit Ready", "OK", "Information") | Out-Null
            } catch {
                [System.Windows.Forms.MessageBox]::Show("Export failed: $($_.Exception.Message)", "Export Friend Kit", "OK", "Error") | Out-Null
            }
        }
    })
    $dlg.Controls.Add($btnExportKit)

    $btnApCancel = New-Object System.Windows.Forms.Button
    $btnApCancel.Text = "Cancel"; $btnApCancel.Location = New-Object System.Drawing.Point(312, 450); $btnApCancel.Size = New-Object System.Drawing.Size(84, 36)
    $btnApCancel.FlatStyle = "Flat"; $btnApCancel.BackColor = $cBtnDark; $btnApCancel.ForeColor = $cText
    $btnApCancel.FlatAppearance.BorderColor = $cBorder; $btnApCancel.DialogResult = [System.Windows.Forms.DialogResult]::Cancel
    $dlg.CancelButton = $btnApCancel; $dlg.Controls.Add($btnApCancel)

    $btnApLaunch = New-Object System.Windows.Forms.Button
    $btnApLaunch.Text = "Launch AP Session"; $btnApLaunch.Location = New-Object System.Drawing.Point(404, 450); $btnApLaunch.Size = New-Object System.Drawing.Size(156, 36)
    $btnApLaunch.FlatStyle = "Flat"; $btnApLaunch.BackColor = $cAccent; $btnApLaunch.ForeColor = [System.Drawing.Color]::FromArgb(15, 17, 24)
    $btnApLaunch.Font = New-Object System.Drawing.Font("Segoe UI Semibold", 9.5); $btnApLaunch.FlatAppearance.BorderSize = 0
    $btnApLaunch.DialogResult = [System.Windows.Forms.DialogResult]::OK
    $dlg.AcceptButton = $btnApLaunch; $dlg.Controls.Add($btnApLaunch)

    if ($dlg.ShowDialog($OwnerForm) -ne [System.Windows.Forms.DialogResult]::OK -or -not $cmbApRom.SelectedItem) {
        return $null
    }

    & $saveCurrentRoom
    return [PSCustomObject]@{
        RomPath  = $apRomMap[$cmbApRom.SelectedItem]
        Pack     = if ($cmbApPack.SelectedIndex -ge 0) { $AllPacks[$cmbApPack.SelectedIndex] } else { $null }
        MsuDir   = if ($cmbApMsu.SelectedIndex -ge 0) { $apMsuVals[$cmbApMsu.SelectedIndex] } else { "none" }
        ApUri    = $txtUri.Text.Trim()
        ApSlot   = $txtSlot.Text.Trim()
        ApPass   = $txtPass.Text
        RoomUrl  = $txtRoomUrl.Text.Trim()
    }
}

function Show-LauncherDialog {
    param([array]$AllRoms, [array]$AllPacks, [array]$AllMsuPacks, [string]$InitialRom, [string]$InitialFilter, [string]$InitialLayout, [bool]$InitialTimer, [bool]$InitialAutoTrack, [bool]$InitialDS4, [bool]$InitialHideTaskbar)

    # Palette: Deep Midnight Obsidian + Retro-Modern SNES Indigo/Lavender/Emerald
    $cBg          = [System.Drawing.Color]::FromArgb(13, 16, 24)
    $cCard        = [System.Drawing.Color]::FromArgb(22, 27, 40)
    $cBorder      = [System.Drawing.Color]::FromArgb(46, 56, 80)
    $cAccent      = [System.Drawing.Color]::FromArgb(139, 124, 246)
    $cAccentHover = [System.Drawing.Color]::FromArgb(164, 152, 255)
    $cAccentText  = [System.Drawing.Color]::FromArgb(15, 17, 24)
    $cText        = [System.Drawing.Color]::FromArgb(241, 245, 249)
    $cMuted       = [System.Drawing.Color]::FromArgb(148, 163, 184)
    $cBtnDark     = [System.Drawing.Color]::FromArgb(30, 37, 54)
    $cBtnDarkHov  = [System.Drawing.Color]::FromArgb(44, 54, 78)

    # Gather live status stats for the status pills bar
    $sniRunning = ($null -ne (Get-Process -Name "sni" -ErrorAction SilentlyContinue))
    $pbText = "No Runs Yet"
    if (Test-Path -LiteralPath $RunsFile) {
        try {
            $rList = @(Get-Content -LiteralPath $RunsFile -Raw | ConvertFrom-Json)
            if ($rList.Count -gt 0) {
                $best = $rList | Sort-Object seconds | Select-Object -First 1
                $pbText = "PB $($best.time)"
            }
        } catch { }
    }

    try { [SnesWinSnap]::SetCurrentProcessExplicitAppUserModelID("SNES.Randomizer.Launcher") | Out-Null } catch { }

    $form = New-Object System.Windows.Forms.Form
    $form.Text = "SNES Randomizer Launcher"
    $form.ClientSize = New-Object System.Drawing.Size(660, 671)
    $form.StartPosition = "CenterScreen"
    $form.FormBorderStyle = "FixedSingle"
    $form.MaximizeBox = $false
    $form.BackColor = $cBg
    $form.ForeColor = $cText
    $form.Font = New-Object System.Drawing.Font("Segoe UI", 9.5)
    $customIcon = $null
    if (Test-Path -LiteralPath $IconPath) {
        try {
            $customIcon = New-Object System.Drawing.Icon($IconPath)
            $form.Icon = $customIcon
        } catch { }
    }
    $form.Add_HandleCreated({
        [SnesWinSnap]::EnableDarkTitleBar($form.Handle)
        if ($customIcon) { [SnesWinSnap]::SetTaskbarIcon($form.Handle, $customIcon.Handle) }
    })

    # --- Hero Header Banner (custom-painted gradient + subtle SNES diagonal stripes + glowing emblem) ---
    $header = New-Object System.Windows.Forms.Panel
    $header.Location = New-Object System.Drawing.Point(0, 0)
    $header.Size = New-Object System.Drawing.Size(660, 88)
    $header.Add_Paint({
        param($s, $e)
        $g = $e.Graphics
        $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias

        # Deep diagonal midnight-indigo gradient
        $grad = New-Object System.Drawing.Drawing2D.LinearGradientBrush(
            (New-Object System.Drawing.Point(0, 0)),
            (New-Object System.Drawing.Point($s.Width, $s.Height)),
            [System.Drawing.Color]::FromArgb(26, 32, 54),
            [System.Drawing.Color]::FromArgb(14, 17, 27)
        )
        $g.FillRectangle($grad, 0, 0, $s.Width, $s.Height)
        $grad.Dispose()

        # Subtle SNES controller-inspired diagonal racing stripes on right side
        $stripeBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(14, 167, 155, 255))
        foreach ($ox in @(350, 376, 402)) {
            $pts = [System.Drawing.Point[]]@(
                (New-Object System.Drawing.Point($ox, 0)),
                (New-Object System.Drawing.Point(($ox + 14), 0)),
                (New-Object System.Drawing.Point(($ox - 34), $s.Height)),
                (New-Object System.Drawing.Point(($ox - 48), $s.Height))
            )
            $g.FillPolygon($stripeBrush, $pts)
        }
        $stripeBrush.Dispose()

        # 4-color retro SNES / Super Famicom top accent gradient bar (4px)
        $topGrad = New-Object System.Drawing.Drawing2D.LinearGradientBrush(
            (New-Object System.Drawing.Point(0, 0)),
            (New-Object System.Drawing.Point($s.Width, 0)),
            [System.Drawing.Color]::FromArgb(139, 124, 246),
            [System.Drawing.Color]::FromArgb(52, 211, 153)
        )
        $g.FillRectangle($topGrad, 0, 0, $s.Width, 4)
        $topGrad.Dispose()

        # Soft violet glow halo behind SNES emblem
        $glowPath = New-Object System.Drawing.Drawing2D.GraphicsPath
        $glowPath.AddEllipse(8, 12, 66, 66)
        $glowBrush = New-Object System.Drawing.Drawing2D.PathGradientBrush($glowPath)
        $glowBrush.CenterColor = [System.Drawing.Color]::FromArgb(64, 139, 124, 246)
        $glowBrush.SurroundColors = @([System.Drawing.Color]::FromArgb(0, 139, 124, 246))
        $g.FillPath($glowBrush, $glowPath)
        $glowBrush.Dispose(); $glowPath.Dispose()

        # Crisp SNES 4-button diamond emblem
        $bLight = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(212, 204, 255))
        $bDeep  = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(132, 114, 246))
        $g.FillEllipse($bLight, 34, 24, 12, 12)  # X
        $g.FillEllipse($bLight, 21, 37, 12, 12)  # Y
        $g.FillEllipse($bDeep,  47, 37, 12, 12)  # A
        $g.FillEllipse($bDeep,  34, 50, 12, 12)  # B
        $bLight.Dispose(); $bDeep.Dispose()

        # Subtle bottom divider line
        $divPen = New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb(40, 50, 74), 1)
        $g.DrawLine($divPen, 0, $s.Height - 1, $s.Width, $s.Height - 1)
        $divPen.Dispose()
    })
    $form.Controls.Add($header)

    $lblTitle = New-Object System.Windows.Forms.Label
    $lblTitle.Text = "SNES RANDO"
    $lblTitle.Location = New-Object System.Drawing.Point(72, 20)
    $lblTitle.AutoSize = $true
    $lblTitle.BackColor = [System.Drawing.Color]::Transparent
    $lblTitle.ForeColor = $cText
    $lblTitle.Font = New-Object System.Drawing.Font("Segoe UI", 15, [System.Drawing.FontStyle]::Bold)
    $header.Controls.Add($lblTitle)

    $lblBadge = New-Object System.Windows.Forms.Label
    $lblBadge.Text = "16-BIT"
    $lblBadge.Location = New-Object System.Drawing.Point(214, 25)
    $lblBadge.Size = New-Object System.Drawing.Size(48, 20)
    $lblBadge.TextAlign = "MiddleCenter"
    $lblBadge.BackColor = [System.Drawing.Color]::FromArgb(42, 38, 76)
    $lblBadge.ForeColor = [System.Drawing.Color]::FromArgb(196, 187, 255)
    $lblBadge.Font = New-Object System.Drawing.Font("Segoe UI Semibold", 7.5)
    $header.Controls.Add($lblBadge)

    $lblSub = New-Object System.Windows.Forms.Label
    $lblSub.Text = "Snes9x-nwa · PopTracker · SNI · MSU-1 · Timer"
    $lblSub.Location = New-Object System.Drawing.Point(74, 52)
    $lblSub.AutoSize = $true
    $lblSub.BackColor = [System.Drawing.Color]::Transparent
    $lblSub.ForeColor = $cMuted
    $lblSub.Font = New-Object System.Drawing.Font("Segoe UI", 8.75)
    $header.Controls.Add($lblSub)

    $btnRollSeed = New-Object System.Windows.Forms.Button
    $btnRollSeed.Text = "Roll Seed"
    $btnRollSeed.Location = New-Object System.Drawing.Point(366, 28)
    $btnRollSeed.Size = New-Object System.Drawing.Size(86, 32)
    $btnRollSeed.FlatStyle = "Flat"
    $btnRollSeed.BackColor = [System.Drawing.Color]::FromArgb(40, 36, 72)
    $btnRollSeed.ForeColor = [System.Drawing.Color]::FromArgb(204, 196, 255)
    $btnRollSeed.FlatAppearance.BorderColor = $cAccent
    $btnRollSeed.FlatAppearance.MouseOverBackColor = [System.Drawing.Color]::FromArgb(58, 50, 102)
    $btnRollSeed.Cursor = [System.Windows.Forms.Cursors]::Hand
    $header.Controls.Add($btnRollSeed)

    $btnArchipelago = New-Object System.Windows.Forms.Button
    $btnArchipelago.Text = "Archipelago"
    $btnArchipelago.Location = New-Object System.Drawing.Point(458, 28)
    $btnArchipelago.Size = New-Object System.Drawing.Size(96, 32)
    $btnArchipelago.FlatStyle = "Flat"
    $btnArchipelago.BackColor = [System.Drawing.Color]::FromArgb(20, 48, 50)
    $btnArchipelago.ForeColor = [System.Drawing.Color]::FromArgb(110, 231, 183)
    $btnArchipelago.FlatAppearance.BorderColor = [System.Drawing.Color]::FromArgb(45, 134, 118)
    $btnArchipelago.FlatAppearance.MouseOverBackColor = [System.Drawing.Color]::FromArgb(28, 68, 70)
    $btnArchipelago.Cursor = [System.Windows.Forms.Cursors]::Hand
    $header.Controls.Add($btnArchipelago)

    $btnHistory = New-Object System.Windows.Forms.Button
    $btnHistory.Text = "History"
    $btnHistory.Location = New-Object System.Drawing.Point(560, 28)
    $btnHistory.Size = New-Object System.Drawing.Size(78, 32)
    $btnHistory.FlatStyle = "Flat"
    $btnHistory.BackColor = $cBtnDark
    $btnHistory.ForeColor = $cText
    $btnHistory.FlatAppearance.BorderColor = $cBorder
    $btnHistory.FlatAppearance.MouseOverBackColor = $cBtnDarkHov
    $btnHistory.Cursor = [System.Windows.Forms.Cursors]::Hand
    $btnHistory.Add_Click({ Show-HistoryDialog -OwnerForm $form -CustomIcon $customIcon })
    $header.Controls.Add($btnHistory)

    # --- Live Status Pills Strip ---
    $statusBar = New-Object System.Windows.Forms.Panel
    $statusBar.Location = New-Object System.Drawing.Point(22, 98)
    $statusBar.Size = New-Object System.Drawing.Size(616, 28)
    $statusBar.BackColor = $cBg
    $packCount = $AllPacks.Count
    $msuCount  = $AllMsuPacks.Count
    $statusBar.Add_Paint({
        param($s, $e)
        $g = $e.Graphics
        $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
        $pills = @(
            @{ Text = "$packCount Tracker Packs"; Dot = [System.Drawing.Color]::FromArgb(139, 124, 246) },
            @{ Text = "$msuCount MSU-1 Packs";    Dot = [System.Drawing.Color]::FromArgb(56, 189, 248) },
            @{ Text = $(if ($sniRunning) { "SNI Connected" } else { "SNI Ready" }); Dot = [System.Drawing.Color]::FromArgb(52, 211, 153) },
            @{ Text = $pbText;                    Dot = [System.Drawing.Color]::FromArgb(245, 197, 66) }
        )
        $font = New-Object System.Drawing.Font("Segoe UI Semibold", 8.25)
        $pillBg = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(22, 27, 40))
        $pillBorder = New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb(42, 52, 74), 1)
        $txtBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(203, 213, 225))
        $x = 0
        foreach ($pl in $pills) {
            $sz = $g.MeasureString($pl.Text, $font)
            $w = [int][Math]::Ceiling($sz.Width) + 28
            $h = 24
            $gp = New-Object System.Drawing.Drawing2D.GraphicsPath
            $r = 11
            $gp.AddArc($x, 2, $r, $r, 180, 90)
            $gp.AddArc($x + $w - $r, 2, $r, $r, 270, 90)
            $gp.AddArc($x + $w - $r, 2 + $h - $r, $r, $r, 0, 90)
            $gp.AddArc($x, 2 + $h - $r, $r, $r, 90, 90)
            $gp.CloseFigure()
            $g.FillPath($pillBg, $gp)
            $g.DrawPath($pillBorder, $gp)
            $dotBrush = New-Object System.Drawing.SolidBrush($pl.Dot)
            $g.FillEllipse($dotBrush, $x + 9, 10, 7, 7)
            $dotBrush.Dispose()
            $g.DrawString($pl.Text, $font, $txtBrush, ($x + 20), 6)
            $gp.Dispose()
            $x += $w + 8
        }
        $font.Dispose(); $pillBg.Dispose(); $pillBorder.Dispose(); $txtBrush.Dispose()
    })
    $form.Controls.Add($statusBar)

    # --- Main Rounded Settings Card (with subtle top glass highlight) ---
    $card = New-Object System.Windows.Forms.Panel
    $card.Location = New-Object System.Drawing.Point(22, 134)
    $card.Size = New-Object System.Drawing.Size(616, 467)
    $card.BackColor = $cCard
    $card.Add_Paint({
        param($s, $e)
        $g = $e.Graphics
        $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
        $pen = New-Object System.Drawing.Pen($cBorder, 1)
        $g.DrawRectangle($pen, 0, 0, $s.Width - 1, $s.Height - 1)
        $hiPen = New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb(30, 255, 255, 255), 1)
        $g.DrawLine($hiPen, 1, 1, $s.Width - 2, 1)
        $pen.Dispose(); $hiPen.Dispose()
    })
    $form.Controls.Add($card)

    # --- 1. Game Filter ---
    $lblGame = New-Object System.Windows.Forms.Label
    $lblGame.Text = "GAME"
    $lblGame.Location = New-Object System.Drawing.Point(18, 16)
    $lblGame.AutoSize = $true
    $lblGame.ForeColor = $cMuted
    $lblGame.Font = New-Object System.Drawing.Font("Segoe UI Semibold", 8.25)
    $card.Controls.Add($lblGame)

    $categories = @(
        "All SNES Games",
        "A Link to the Past",
        "Super Metroid",
        "SMZ3",
        "Super Mario World",
        "Super Mario RPG",
        "Donkey Kong Country",
        "Mega Man X",
        "Kirby Super Star",
        "Soul Blazer",
        "Illusion of Gaia",
        "Secret of Mana"
    )
    $cmbGame = New-DarkComboBox -X 18 -Y 36 -W 474
    foreach ($cat in $categories) { [void]$cmbGame.Items.Add($cat) }
    $initIdx = [Array]::IndexOf($categories, $InitialFilter)
    $cmbGame.SelectedIndex = if ($initIdx -ge 0) { $initIdx } else { 0 }
    $card.Controls.Add($cmbGame)

    $btnOpenFolder = New-Object System.Windows.Forms.Button
    $btnOpenFolder.Text = "ROM Folder"
    $btnOpenFolder.Location = New-Object System.Drawing.Point(500, 36)
    $btnOpenFolder.Size = New-Object System.Drawing.Size(98, 30)
    $btnOpenFolder.FlatStyle = "Flat"
    $btnOpenFolder.BackColor = $cBtnDark
    $btnOpenFolder.ForeColor = $cText
    $btnOpenFolder.FlatAppearance.BorderColor = $cBorder
    $btnOpenFolder.FlatAppearance.MouseOverBackColor = $cBtnDarkHov
    $btnOpenFolder.Cursor = [System.Windows.Forms.Cursors]::Hand
    $btnOpenFolder.Add_Click({ Start-Process explorer.exe -ArgumentList "`"$BaseDir`"" })
    $card.Controls.Add($btnOpenFolder)

    # --- 2. ROM File ---
    $lblRom = New-Object System.Windows.Forms.Label
    $lblRom.Text = "ROM FILE  (.sfc / .smc)"
    $lblRom.Location = New-Object System.Drawing.Point(18, 78)
    $lblRom.AutoSize = $true
    $lblRom.ForeColor = $cMuted
    $lblRom.Font = New-Object System.Drawing.Font("Segoe UI Semibold", 8.25)
    $card.Controls.Add($lblRom)

    $cmbRom = New-DarkComboBox -X 18 -Y 98 -W 474
    $card.Controls.Add($cmbRom)

    $romMap = @{}
    $populateRoms = {
        $cmbRom.Items.Clear()
        $romMap.Clear()
        $selCat = [string]$cmbGame.SelectedItem
        $filtered = if ($selCat -eq "All SNES Games") { $AllRoms } else { @($AllRoms | Where-Object { $_.Category -eq $selCat }) }
        foreach ($r in $filtered) {
            [void]$cmbRom.Items.Add($r.Display)
            $romMap[$r.Display] = $r.FullName
        }
        if ($InitialRom -and (Test-Path -LiteralPath $InitialRom)) {
            $disp = "[$(Get-SnesGameCategory -Text $InitialRom)]  $([System.IO.Path]::GetFileName($InitialRom))"
            if (-not $romMap.ContainsKey($disp)) {
                [void]$cmbRom.Items.Insert(0, $disp)
                $romMap[$disp] = $InitialRom
            }
            $cmbRom.SelectedItem = $disp
        } elseif ($cmbRom.Items.Count -gt 0) {
            $cmbRom.SelectedIndex = 0
        }
    }

    $btnBrowse = New-Object System.Windows.Forms.Button
    $btnBrowse.Text = "Browse..."
    $btnBrowse.Location = New-Object System.Drawing.Point(500, 98)
    $btnBrowse.Size = New-Object System.Drawing.Size(98, 30)
    $btnBrowse.FlatStyle = "Flat"
    $btnBrowse.BackColor = $cBtnDark
    $btnBrowse.ForeColor = $cText
    $btnBrowse.FlatAppearance.BorderColor = $cBorder
    $btnBrowse.FlatAppearance.MouseOverBackColor = $cBtnDarkHov
    $btnBrowse.Cursor = [System.Windows.Forms.Cursors]::Hand
    $card.Controls.Add($btnBrowse)

    # --- 3. PopTracker Pack ---
    $lblPack = New-Object System.Windows.Forms.Label
    $lblPack.Text = "POPTRACKER PACK  (auto-discovered)"
    $lblPack.Location = New-Object System.Drawing.Point(18, 140)
    $lblPack.AutoSize = $true
    $lblPack.ForeColor = $cMuted
    $lblPack.Font = New-Object System.Drawing.Font("Segoe UI Semibold", 8.25)
    $card.Controls.Add($lblPack)

    $cmbPack = New-DarkComboBox -X 18 -Y 160 -W 580
    $packByIndex = New-Object System.Collections.ArrayList
    foreach ($pk in $AllPacks) {
        [void]$cmbPack.Items.Add($pk.Label)
        [void]$packByIndex.Add($pk)
    }
    $card.Controls.Add($cmbPack)

    $syncPackToRom = {
        $romFile = if ($cmbRom.SelectedItem -and $romMap.ContainsKey($cmbRom.SelectedItem)) { $romMap[$cmbRom.SelectedItem] } else { [string]$cmbGame.SelectedItem }
        $best = Resolve-BestPack -RomFullPath $romFile -AllPacks $AllPacks
        if ($best) {
            for ($i = 0; $i -lt $packByIndex.Count; $i++) {
                if ($packByIndex[$i].Key -eq $best.Key) { $cmbPack.SelectedIndex = $i; break }
            }
        }
    }

    & $populateRoms
    & $syncPackToRom

    $cmbGame.Add_SelectedIndexChanged({ & $populateRoms; & $syncPackToRom })
    $cmbRom.Add_SelectedIndexChanged({ & $syncPackToRom })

    $btnBrowse.Add_Click({
        $ofd = New-Object System.Windows.Forms.OpenFileDialog
        $ofd.InitialDirectory = $BaseDir
        $ofd.Filter = "SNES ROMs (*.sfc;*.smc)|*.sfc;*.smc|All files (*.*)|*.*"
        if ($ofd.ShowDialog() -eq "OK") {
            $disp = "[$(Get-SnesGameCategory -Text $ofd.FileName)]  $([System.IO.Path]::GetFileName($ofd.FileName))"
            $romMap[$disp] = $ofd.FileName
            if (-not $cmbRom.Items.Contains($disp)) { [void]$cmbRom.Items.Insert(0, $disp) }
            $cmbRom.SelectedItem = $disp
            & $syncPackToRom
        }
    })

    $script:apLaunchChoice = $null
    $btnArchipelago.Add_Click({
        $ap = Show-ArchipelagoDialog -OwnerForm $form -CustomIcon $customIcon -AllRoms $AllRoms -AllPacks $AllPacks -AllMsuPacks $AllMsuPacks
        if ($ap) {
            $script:apLaunchChoice = $ap
            $form.DialogResult = [System.Windows.Forms.DialogResult]::OK
            $form.Close()
        }
    })

    $btnRollSeed.Add_Click({
        $rolled = Show-RollSeedDialog -OwnerForm $form -CustomIcon $customIcon
        if ($rolled -and $rolled.rom_path -and (Test-Path -LiteralPath $rolled.rom_path)) {
            $disp = "[A Link to the Past]  $($rolled.filename)"
            $romMap[$disp] = $rolled.rom_path
            if (-not $cmbRom.Items.Contains($disp)) { [void]$cmbRom.Items.Insert(0, $disp) }
            $cmbRom.SelectedItem = $disp
            & $syncPackToRom
            [System.Windows.Forms.MessageBox]::Show("Seed rolled and patched with $($rolled.sprite) sprite!`n`nFile: $($rolled.filename)`nPermalink: $($rolled.url)", "ALTTPR Seed Ready", "OK", "Information") | Out-Null
        }
    })

    # --- 4. Window Layout ---
    $lblLayout = New-Object System.Windows.Forms.Label
    $lblLayout.Text = "WINDOW LAYOUT"
    $lblLayout.Location = New-Object System.Drawing.Point(18, 202)
    $lblLayout.AutoSize = $true
    $lblLayout.ForeColor = $cMuted
    $lblLayout.Font = New-Object System.Drawing.Font("Segoe UI Semibold", 8.25)
    $card.Controls.Add($lblLayout)

    $layoutOptions = [ordered]@{
        "snapped-60-40"   = "Snes9x Left (1569px)  +  PopTracker Right (991px)   [Recommended]"
        "snapped-50-50"   = "Snes9x Left (50%)  +  PopTracker Right (50%)"
        "poptracker-left" = "PopTracker Left (991px)  +  Snes9x Right (1569px)"
    }
    $layoutKeys = @($layoutOptions.Keys)
    $cmbLayout = New-DarkComboBox -X 18 -Y 222 -W 580
    foreach ($lk in $layoutKeys) { [void]$cmbLayout.Items.Add($layoutOptions[$lk]) }
    $cmbLayout.SelectedIndex = [Math]::Max(0, [Array]::IndexOf($layoutKeys, $InitialLayout))
    $card.Controls.Add($cmbLayout)

    # --- 4b. MSU-1 Soundtrack Selector ---
    $lblMsu = New-Object System.Windows.Forms.Label
    $lblMsu.Text = "MSU-1 SOUNDTRACK  (optional custom music)"
    $lblMsu.Location = New-Object System.Drawing.Point(18, 264)
    $lblMsu.AutoSize = $true
    $lblMsu.ForeColor = $cMuted
    $lblMsu.Font = New-Object System.Drawing.Font("Segoe UI Semibold", 8.25)
    $card.Controls.Add($lblMsu)

    $cmbMsu = New-DarkComboBox -X 18 -Y 284 -W 474
    $msuValues = New-Object System.Collections.ArrayList
    [void]$cmbMsu.Items.Add("None  (Original SNES Music)")
    [void]$msuValues.Add("none")
    if ($AllMsuPacks.Count -ge 2) {
        [void]$cmbMsu.Items.Add("Random Installed Pack  (Surprise Soundtrack!)")
        [void]$msuValues.Add("random")
    }
    foreach ($mp in $AllMsuPacks) {
        [void]$cmbMsu.Items.Add($mp.Label)
        [void]$msuValues.Add($mp.FullName)
    }
    $cmbMsu.SelectedIndex = 0
    $card.Controls.Add($cmbMsu)

    $btnMsuFolder = New-Object System.Windows.Forms.Button
    $btnMsuFolder.Text = "MSU Folder"
    $btnMsuFolder.Location = New-Object System.Drawing.Point(500, 284)
    $btnMsuFolder.Size = New-Object System.Drawing.Size(98, 30)
    $btnMsuFolder.FlatStyle = "Flat"
    $btnMsuFolder.BackColor = $cBtnDark
    $btnMsuFolder.ForeColor = $cText
    $btnMsuFolder.FlatAppearance.BorderColor = $cBorder
    $btnMsuFolder.FlatAppearance.MouseOverBackColor = $cBtnDarkHov
    $btnMsuFolder.Cursor = [System.Windows.Forms.Cursors]::Hand
    $btnMsuFolder.Add_Click({
        if (-not (Test-Path -LiteralPath $MsuPacksDir)) { New-Item -ItemType Directory -Path $MsuPacksDir -Force | Out-Null }
        Start-Process explorer.exe -ArgumentList "`"$MsuPacksDir`""
    })
    $card.Controls.Add($btnMsuFolder)

    $lnkMsuSheet = New-Object System.Windows.Forms.LinkLabel
    $lnkMsuSheet.Text = "Browse ALTTPR MSU-1 Soundtrack Packs (Google Sheet)"
    $lnkMsuSheet.Location = New-Object System.Drawing.Point(18, 319)
    $lnkMsuSheet.AutoSize = $true
    $lnkMsuSheet.LinkColor = [System.Drawing.Color]::FromArgb(164, 152, 255)
    $lnkMsuSheet.ActiveLinkColor = [System.Drawing.Color]::White
    $lnkMsuSheet.VisitedLinkColor = [System.Drawing.Color]::FromArgb(164, 152, 255)
    $lnkMsuSheet.LinkBehavior = "HoverUnderline"
    $lnkMsuSheet.Font = New-Object System.Drawing.Font("Segoe UI", 8.5)
    $lnkMsuSheet.Add_LinkClicked({
        Start-Process "https://docs.google.com/spreadsheets/d/1XRkR4Xy6S24UzYkYBAOv-VYWPKZIoUKgX04RbjF128Q/edit"
    })
    $card.Controls.Add($lnkMsuSheet)

    # --- 5. Toggles ---
    $chkTimer = New-Object System.Windows.Forms.CheckBox
    $chkTimer.Text = "Launch transparent timer   (F6 Start/Pause · F7 Reset · F8 Save Run)"
    $chkTimer.Location = New-Object System.Drawing.Point(19, 348)
    $chkTimer.AutoSize = $true
    $chkTimer.Checked = $InitialTimer
    $chkTimer.ForeColor = $cText
    $card.Controls.Add($chkTimer)

    $chkAutoTrack = New-Object System.Windows.Forms.CheckBox
    $chkAutoTrack.Text = "Enable SNES Auto-Tracking   (SNI + Snes9x-nwa)"
    $chkAutoTrack.Location = New-Object System.Drawing.Point(19, 375)
    $chkAutoTrack.AutoSize = $true
    $chkAutoTrack.Checked = $InitialAutoTrack
    $chkAutoTrack.ForeColor = $cText
    $card.Controls.Add($chkAutoTrack)

    $chkDS4 = New-Object System.Windows.Forms.CheckBox
    $chkDS4.Text = "Start DS4Windows in background   (PS4 Bluetooth Controller)"
    $chkDS4.Location = New-Object System.Drawing.Point(19, 402)
    $chkDS4.AutoSize = $true
    $chkDS4.Checked = $InitialDS4
    $chkDS4.ForeColor = $cText
    $card.Controls.Add($chkDS4)

    $chkHideTaskbar = New-Object System.Windows.Forms.CheckBox
    $chkHideTaskbar.Text = "Auto-hide taskbar while playing   (full screen height, restores on exit)"
    $chkHideTaskbar.Location = New-Object System.Drawing.Point(19, 429)
    $chkHideTaskbar.AutoSize = $true
    $chkHideTaskbar.Checked = $InitialHideTaskbar
    $chkHideTaskbar.ForeColor = $cText
    $card.Controls.Add($chkHideTaskbar)

    # --- Bottom Action Bar ---
    $btnCloseAll = New-Object System.Windows.Forms.Button
    $btnCloseAll.Text = "Close All"
    $btnCloseAll.Location = New-Object System.Drawing.Point(22, 615)
    $btnCloseAll.Size = New-Object System.Drawing.Size(96, 38)
    $btnCloseAll.FlatStyle = "Flat"
    $btnCloseAll.BackColor = [System.Drawing.Color]::FromArgb(48, 24, 30)
    $btnCloseAll.ForeColor = [System.Drawing.Color]::FromArgb(248, 113, 113)
    $btnCloseAll.FlatAppearance.BorderColor = [System.Drawing.Color]::FromArgb(127, 29, 29)
    $btnCloseAll.FlatAppearance.MouseOverBackColor = [System.Drawing.Color]::FromArgb(153, 27, 27)
    $btnCloseAll.Cursor = [System.Windows.Forms.Cursors]::Hand
    $btnCloseAll.Add_Click({
        foreach ($pname in @("snes9x-x64", "EmuHawk", "poptracker", "ArchipelagoSNIClient", "sni", "DS4Windows")) {
            Get-Process -Name $pname -ErrorAction SilentlyContinue | ForEach-Object {
                if (-not $_.CloseMainWindow()) { Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue }
            }
        }
        Start-Sleep -Milliseconds 250
        foreach ($trayProc in @("sni", "DS4Windows")) {
            Get-Process -Name $trayProc -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
        }
        Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction SilentlyContinue |
            Where-Object { $_.CommandLine -match '-File\s+"?[^"]*(ALTTPR-Timer|SNES-Timer)\.ps1' } |
            ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
        if (Test-Path -LiteralPath $TaskbarMarker) {
            try { [SnesWinSnap]::SetTaskbarAutoHide($false) } catch { }
            Remove-Item -LiteralPath $TaskbarMarker -Force -ErrorAction SilentlyContinue
        }
        $form.DialogResult = [System.Windows.Forms.DialogResult]::Cancel
        $form.Close()
    })
    $form.Controls.Add($btnCloseAll)

    $lblFooter = New-Object System.Windows.Forms.Label
    $lblFooter.Text = "Drop any .sfc/.smc on the .exe to quick-launch"
    $lblFooter.Location = New-Object System.Drawing.Point(130, 627)
    $lblFooter.AutoSize = $true
    $lblFooter.ForeColor = $cMuted
    $lblFooter.Font = New-Object System.Drawing.Font("Segoe UI", 8.5)
    $form.Controls.Add($lblFooter)

    $btnCancel = New-Object System.Windows.Forms.Button
    $btnCancel.Text = "Cancel"
    $btnCancel.Location = New-Object System.Drawing.Point(406, 615)
    $btnCancel.Size = New-Object System.Drawing.Size(84, 38)
    $btnCancel.FlatStyle = "Flat"
    $btnCancel.BackColor = $cBtnDark
    $btnCancel.ForeColor = $cText
    $btnCancel.FlatAppearance.BorderColor = $cBorder
    $btnCancel.FlatAppearance.MouseOverBackColor = $cBtnDarkHov
    $btnCancel.Cursor = [System.Windows.Forms.Cursors]::Hand
    $btnCancel.DialogResult = [System.Windows.Forms.DialogResult]::Cancel
    $form.CancelButton = $btnCancel
    $form.Controls.Add($btnCancel)

    $btnLaunch = New-Object System.Windows.Forms.Button
    $btnLaunch.Text = "Launch && Snap"
    $btnLaunch.Location = New-Object System.Drawing.Point(498, 615)
    $btnLaunch.Size = New-Object System.Drawing.Size(140, 38)
    $btnLaunch.FlatStyle = "Flat"
    $btnLaunch.BackColor = [System.Drawing.Color]::FromArgb(118, 100, 240)
    $btnLaunch.ForeColor = [System.Drawing.Color]::White
    $btnLaunch.Font = New-Object System.Drawing.Font("Segoe UI Semibold", 10)
    $btnLaunch.FlatAppearance.BorderColor = [System.Drawing.Color]::FromArgb(164, 152, 255)
    $btnLaunch.FlatAppearance.BorderSize = 1
    $btnLaunch.FlatAppearance.MouseOverBackColor = [System.Drawing.Color]::FromArgb(139, 124, 246)
    $btnLaunch.Cursor = [System.Windows.Forms.Cursors]::Hand
    $btnLaunch.DialogResult = [System.Windows.Forms.DialogResult]::OK
    $form.AcceptButton = $btnLaunch
    $form.Controls.Add($btnLaunch)

    $result = $form.ShowDialog()
    if ($result -ne [System.Windows.Forms.DialogResult]::OK) { return $null }

    if ($script:apLaunchChoice) {
        return [PSCustomObject]@{
            RomPath      = $script:apLaunchChoice.RomPath
            Pack         = $script:apLaunchChoice.Pack
            MsuDir       = $script:apLaunchChoice.MsuDir
            Layout       = $layoutKeys[$cmbLayout.SelectedIndex]
            UseTimer     = $chkTimer.Checked
            UseAutoTrack = $true
            UseDS4         = $chkDS4.Checked
            UseHideTaskbar = $chkHideTaskbar.Checked
            ApUri          = $script:apLaunchChoice.ApUri
            ApSlot       = $script:apLaunchChoice.ApSlot
            ApPass       = $script:apLaunchChoice.ApPass
            ApRoomUrl    = $script:apLaunchChoice.RoomUrl
        }
    }

    if (-not $cmbRom.SelectedItem) { return $null }

    return [PSCustomObject]@{
        RomPath      = $romMap[$cmbRom.SelectedItem]
        Pack         = if ($cmbPack.SelectedIndex -ge 0) { $packByIndex[$cmbPack.SelectedIndex] } else { $null }
        MsuDir       = if ($cmbMsu.SelectedIndex -ge 0) { $msuValues[$cmbMsu.SelectedIndex] } else { "none" }
        Layout       = $layoutKeys[$cmbLayout.SelectedIndex]
        UseTimer     = $chkTimer.Checked
        UseAutoTrack = $chkAutoTrack.Checked
        UseDS4         = $chkDS4.Checked
        UseHideTaskbar = $chkHideTaskbar.Checked
        ApUri          = ""
        ApSlot       = ""
        ApPass       = ""
        ApRoomUrl    = ""
    }
}

function Set-PopTrackerPackConfig {
    param($PackInfo, [string]$ApUri = "", [string]$ApSlot = "")
    if (-not $PackInfo) { return }

    $existing = Get-Process -Name "poptracker" -ErrorAction SilentlyContinue
    if ($existing) {
        $existing | ForEach-Object { $_.CloseMainWindow() | Out-Null }
        Start-Sleep -Milliseconds 600
        Get-Process -Name "poptracker" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 300
    }

    $cfgDir = Split-Path -LiteralPath $PopTrackerCfg
    if (-not (Test-Path -LiteralPath $cfgDir)) {
        New-Item -ItemType Directory -Path $cfgDir -Force | Out-Null
    }
    if (Test-Path -LiteralPath $PopTrackerCfg) {
        $json = Get-Content -LiteralPath $PopTrackerCfg -Raw | ConvertFrom-Json
    } else {
        $json = [PSCustomObject]@{}
    }
    $packObj = [PSCustomObject]@{
        path    = $PackInfo.Path
        uid     = $PackInfo.Uid
        variant = $PackInfo.Variant
        version = $PackInfo.Version
    }
    $json | Add-Member -MemberType NoteProperty -Name "pack" -Value $packObj -Force
    if ($ApUri)  { $json | Add-Member -MemberType NoteProperty -Name "at_uri"  -Value $ApUri  -Force }
    if ($ApSlot) { $json | Add-Member -MemberType NoteProperty -Name "at_slot" -Value $ApSlot -Force }
    [System.IO.File]::WriteAllText($PopTrackerCfg, ($json | ConvertTo-Json -Depth 10), (New-Object System.Text.UTF8Encoding($false)))
}

function Wait-ForMainWindow {
    param([System.Diagnostics.Process]$Process, [int]$TimeoutSeconds = 20)
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $Process.Refresh()
            if ($Process.HasExited) { return [IntPtr]::Zero }
            if ($Process.MainWindowHandle -ne [IntPtr]::Zero) { return $Process.MainWindowHandle }
        } catch { return [IntPtr]::Zero }
        Start-Sleep -Milliseconds 200
    }
    return [IntPtr]::Zero
}

function Resolve-TimerResumeSeconds {
    param([string]$SeedLabel)
    if (-not $SeedLabel -or -not (Test-Path -LiteralPath $TimerStateFile)) { return 0 }
    try {
        $raw = Get-Content -LiteralPath $TimerStateFile -Raw
        if (-not $raw) { return 0 }
        $map = $raw | ConvertFrom-Json
        if (-not $map -or -not $map.PSObject.Properties[$SeedLabel]) { return 0 }
        $entry = $map.$SeedLabel
        $secs = [double]$entry.seconds
        if ($secs -lt 1) { return 0 }
        $fmt = if ($entry.PSObject.Properties['formatted']) { [string]$entry.formatted } else {
            $ts = [TimeSpan]::FromSeconds($secs)
            if ([int]$ts.TotalHours -gt 0) { "{0}:{1:D2}:{2:D2}" -f [int]$ts.TotalHours, $ts.Minutes, $ts.Seconds } else { "{0:D2}:{1:D2}" -f $ts.Minutes, $ts.Seconds }
        }
        $upd = if ($entry.PSObject.Properties['updated']) { "  (saved $($entry.updated))" } else { "" }

        $cBg      = [System.Drawing.Color]::FromArgb(16, 19, 27)
        $cBorder  = [System.Drawing.Color]::FromArgb(46, 55, 74)
        $cAccent  = [System.Drawing.Color]::FromArgb(118, 100, 240)
        $cText    = [System.Drawing.Color]::FromArgb(241, 245, 249)
        $cMuted   = [System.Drawing.Color]::FromArgb(148, 163, 184)
        $cBtnDark = [System.Drawing.Color]::FromArgb(34, 41, 56)

        $dlg = New-Object System.Windows.Forms.Form
        $dlg.Text = "Resume Saved Timer?"
        $dlg.ClientSize = New-Object System.Drawing.Size(440, 178)
        $dlg.StartPosition = "CenterScreen"
        $dlg.FormBorderStyle = "FixedDialog"
        $dlg.MaximizeBox = $false; $dlg.MinimizeBox = $false
        $dlg.TopMost = $true
        $dlg.BackColor = $cBg; $dlg.ForeColor = $cText
        $dlg.Font = New-Object System.Drawing.Font("Segoe UI", 9.5)
        if (Test-Path -LiteralPath $IconPath) {
            try { $dlg.Icon = New-Object System.Drawing.Icon($IconPath) } catch { }
        }
        $dlg.Add_HandleCreated({ [SnesWinSnap]::EnableDarkTitleBar($dlg.Handle) })

        $lblTitle = New-Object System.Windows.Forms.Label
        $lblTitle.Text = "Saved timer found:  $fmt"
        $lblTitle.Location = New-Object System.Drawing.Point(20, 18)
        $lblTitle.Size = New-Object System.Drawing.Size(400, 28)
        $lblTitle.ForeColor = [System.Drawing.Color]::FromArgb(251, 191, 36)
        $lblTitle.Font = New-Object System.Drawing.Font("Segoe UI Semibold", 12)
        $dlg.Controls.Add($lblTitle)

        $lblSub = New-Object System.Windows.Forms.Label
        $lblSub.Text = "$SeedLabel$upd`nResume paused at $fmt (press F6 to continue), or start fresh?"
        $lblSub.Location = New-Object System.Drawing.Point(20, 54)
        $lblSub.Size = New-Object System.Drawing.Size(400, 52)
        $lblSub.ForeColor = $cMuted
        $dlg.Controls.Add($lblSub)

        $btnFresh = New-Object System.Windows.Forms.Button
        $btnFresh.Text = "Start Fresh (00:00)"
        $btnFresh.Location = New-Object System.Drawing.Point(108, 122); $btnFresh.Size = New-Object System.Drawing.Size(146, 36)
        $btnFresh.FlatStyle = "Flat"; $btnFresh.BackColor = $cBtnDark; $btnFresh.ForeColor = $cText
        $btnFresh.FlatAppearance.BorderColor = $cBorder; $btnFresh.DialogResult = [System.Windows.Forms.DialogResult]::No
        $dlg.CancelButton = $btnFresh; $dlg.Controls.Add($btnFresh)

        $btnResume = New-Object System.Windows.Forms.Button
        $btnResume.Text = "Resume ($fmt)"
        $btnResume.Location = New-Object System.Drawing.Point(262, 122); $btnResume.Size = New-Object System.Drawing.Size(158, 36)
        $btnResume.FlatStyle = "Flat"; $btnResume.BackColor = $cAccent; $btnResume.ForeColor = [System.Drawing.Color]::White
        $btnResume.Font = New-Object System.Drawing.Font("Segoe UI Semibold", 9.5); $btnResume.FlatAppearance.BorderSize = 0
        $btnResume.DialogResult = [System.Windows.Forms.DialogResult]::Yes
        $dlg.AcceptButton = $btnResume; $dlg.Controls.Add($btnResume)

        $ans = $dlg.ShowDialog()
        if ($ans -eq [System.Windows.Forms.DialogResult]::Yes) {
            return $secs
        } else {
            $map.PSObject.Properties.Remove($SeedLabel)
            [System.IO.File]::WriteAllText($TimerStateFile, ($map | ConvertTo-Json -Depth 5), (New-Object System.Text.UTF8Encoding($false)))
            return 0
        }
    } catch {
        return 0
    }
}

# --- Validate core tools ---
if (-not (Test-Path -LiteralPath $EmuExe)) {
    [System.Windows.Forms.MessageBox]::Show("Snes9x-nwa not found at:`n$EmuExe", "SNES Randomizer Launcher", "OK", "Error") | Out-Null
    exit 1
}
if (-not (Test-Path -LiteralPath $PopTrackerExe)) {
    [System.Windows.Forms.MessageBox]::Show("PopTracker not found at:`n$PopTrackerExe", "SNES Randomizer Launcher", "OK", "Error") | Out-Null
    exit 1
}

$allPacks    = @(Get-InstalledSnesPacks)
$allRoms     = @(Get-SnesRoms)
$allMsuPacks = @(Get-InstalledMsuPacks)

$selectedRom    = $RomPath
$selectedPack   = $null
$selectedMsu    = $MsuPack
$selectedLayout = $Layout
$useTimer       = (-not $NoTimer)
$useAutoTrack   = (-not $NoAutoTrack)
$useDS4         = (-not $NoDS4)
$useHideTaskbar = (-not $NoHideTaskbar)
$apUri          = ""
$apSlot         = ""
$apPass         = ""
$apRoomUrl      = ""

if (-not $NoDialog -and -not ($RomPath -and (Test-Path -LiteralPath $RomPath))) {
    $initFilter = if ($GameFilter -eq "All") { "All SNES Games" } else { $GameFilter }
    $choice = Show-LauncherDialog -AllRoms $allRoms -AllPacks $allPacks -AllMsuPacks $allMsuPacks -InitialRom $selectedRom -InitialFilter $initFilter -InitialLayout $selectedLayout -InitialTimer $useTimer -InitialAutoTrack $useAutoTrack -InitialDS4 $useDS4 -InitialHideTaskbar $useHideTaskbar
    if (-not $choice) { exit 0 }
    $selectedRom    = $choice.RomPath
    $selectedPack   = $choice.Pack
    $selectedMsu    = $choice.MsuDir
    $selectedLayout = $choice.Layout
    $useTimer       = $choice.UseTimer
    $useAutoTrack   = $choice.UseAutoTrack
    $useDS4         = $choice.UseDS4
    $useHideTaskbar = $choice.UseHideTaskbar
    $apUri          = $choice.ApUri
    $apSlot         = $choice.ApSlot
    $apPass         = $choice.ApPass
    $apRoomUrl      = $choice.ApRoomUrl
} else {
    if (-not $selectedRom) {
        if ($allRoms.Count -eq 0) {
            [System.Windows.Forms.MessageBox]::Show("No .sfc or .smc ROM found.", "SNES Randomizer Launcher", "OK", "Error") | Out-Null
            exit 1
        }
        $selectedRom = $allRoms[0].FullName
    }
    $selectedPack = if ($PackKey -ne "auto") {
        $allPacks | Where-Object { $_.Key -eq $PackKey } | Select-Object -First 1
    } else {
        Resolve-BestPack -RomFullPath $selectedRom -AllPacks $allPacks
    }
}

$startTimerSec = 0
if ($useTimer) {
    $seedLabelCheck = [System.IO.Path]::GetFileNameWithoutExtension($selectedRom)
    $startTimerSec = Resolve-TimerResumeSeconds -SeedLabel $seedLabelCheck
}

if ($selectedMsu -eq "random" -and $allMsuPacks.Count -gt 0) {
    $selectedMsu = ($allMsuPacks | Get-Random).FullName
}
Set-MsuForRom -RomFullPath $selectedRom -SelectedMsuDir $selectedMsu

if ($selectedPack) {
    Save-LastPackPref -Category (Get-SnesGameCategory -Text $selectedRom) -Key $selectedPack.Key
    Set-PopTrackerPackConfig -PackInfo $selectedPack -ApUri $apUri -ApSlot $apSlot
}

# --- 1. Start DS4Windows (minimized) before Snes9x so virtual XInput gamepad is ready ---
if ($useDS4 -and (Test-Path -LiteralPath $Ds4Exe)) {
    if (-not (Get-Process -Name "DS4Windows" -ErrorAction SilentlyContinue)) {
        Start-Process -FilePath $Ds4Exe -ArgumentList "-m" -WorkingDirectory (Split-Path $Ds4Exe)
        Start-Sleep -Milliseconds 1500
    }
}

# --- 2. Launch Snes9x-nwa first so EmuNWA (port 48879) is open before SNI & PopTracker ---
$emuProc = Start-Process -FilePath $EmuExe -ArgumentList "`"$selectedRom`"" -WorkingDirectory (Split-Path $EmuExe) -PassThru
$emuHwnd = Wait-ForMainWindow -Process $emuProc -TimeoutSeconds 25
Start-Sleep -Milliseconds 1500

# --- 3. Start (or refresh) SNI after Snes9x-nwa so it detects EmuNWA cleanly ---
if ($useAutoTrack -and (Test-Path -LiteralPath $SniExe)) {
    Get-Process -Name "sni" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Milliseconds 300
    Start-Process -FilePath $SniExe -WorkingDirectory (Split-Path $SniExe) -WindowStyle Hidden
    Start-Sleep -Milliseconds 600
}

# --- 3b. Launch Archipelago SNI Client & optional Web Room URL if launching an AP Multiworld session ---
if ($apUri -and (Test-Path -LiteralPath $ApSniClientExe)) {
    $apArgs = "--connect `"$apUri`""
    if ($apPass) { $apArgs += " --password `"$apPass`"" }
    Start-Process -FilePath $ApSniClientExe -ArgumentList $apArgs -WorkingDirectory (Split-Path $ApSniClientExe)
    Start-Sleep -Milliseconds 500
}
if ($apRoomUrl -and $apRoomUrl -match '^https?://') {
    Start-Process $apRoomUrl
}

# --- 4. Launch PopTracker ---
$popProc = Start-Process -FilePath $PopTrackerExe -WorkingDirectory (Split-Path $PopTrackerExe) -PassThru
$popHwnd = Wait-ForMainWindow -Process $popProc -TimeoutSeconds 25
Start-Sleep -Milliseconds 1000

# --- 5. Auto-Hide Taskbar (optional) & Snap Windows ---
if ($useHideTaskbar) {
    try {
        if (-not [SnesWinSnap]::GetTaskbarAutoHide()) {
            [System.IO.File]::WriteAllText($TaskbarMarker, "restore", (New-Object System.Text.UTF8Encoding($false)))
            [SnesWinSnap]::SetTaskbarAutoHide($true)
            Start-Sleep -Milliseconds 350
        }
    } catch { }
    $wa = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
} else {
    $wa = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea
}
switch ($selectedLayout) {
    "snapped-50-50" {
        $emuW = [int][Math]::Round($wa.Width * 0.50); $popW = $wa.Width - $emuW
        $emuX = $wa.X; $popX = $wa.X + $emuW
    }
    "poptracker-left" {
        $emuW = [Math]::Min(1569, $wa.Width - 600); $popW = $wa.Width - $emuW
        $popX = $wa.X; $emuX = $wa.X + $popW
    }
    default {
        $emuW = [Math]::Min(1569, $wa.Width - 600); $popW = $wa.Width - $emuW
        $emuX = $wa.X; $popX = $wa.X + $emuW
    }
}

if ($emuHwnd -ne [IntPtr]::Zero) { [SnesWinSnap]::SnapWindow($emuHwnd, $emuX, $wa.Y, $emuW, $wa.Height) }
if ($popHwnd -ne [IntPtr]::Zero) { [SnesWinSnap]::SnapWindow($popHwnd, $popX, $wa.Y, $popW, $wa.Height) }

Start-Sleep -Milliseconds 900
if ($emuHwnd -ne [IntPtr]::Zero) {
    [SnesWinSnap]::SnapWindow($emuHwnd, $emuX, $wa.Y, $emuW, $wa.Height)
    [SnesWinSnap]::SetForegroundWindow($emuHwnd) | Out-Null
}
if ($popHwnd -ne [IntPtr]::Zero) { [SnesWinSnap]::SnapWindow($popHwnd, $popX, $wa.Y, $popW, $wa.Height) }

# --- 6. Launch Transparent Floating Timer (with Game & Seed metadata for F8 Save Run) ---
if ($useTimer -and (Test-Path -LiteralPath $TimerScript)) {
    $gameCat = Get-SnesGameCategory -Text $selectedRom
    $seedLabel = [System.IO.Path]::GetFileNameWithoutExtension($selectedRom)
    Start-Process -FilePath "powershell.exe" -ArgumentList "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$TimerScript`" -AnchorRight $($emuX + $emuW) -AnchorBottom $($wa.Y + $wa.Height) -GameName `"$gameCat`" -SeedName `"$seedLabel`" -TaskbarMarker `"$TaskbarMarker`" -StartSeconds $startTimerSec -StateFile `"$TimerStateFile`"" -WindowStyle Hidden
} elseif ($useHideTaskbar -and (Test-Path -LiteralPath $TaskbarMarker) -and $emuProc) {
    try { $emuProc.WaitForExit() } catch { }
    if (Test-Path -LiteralPath $TaskbarMarker) {
        try { [SnesWinSnap]::SetTaskbarAutoHide($false) } catch { }
        Remove-Item -LiteralPath $TaskbarMarker -Force -ErrorAction SilentlyContinue
    }
}
