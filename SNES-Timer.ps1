param(
    [int]$AnchorRight = 1569,
    [int]$AnchorBottom = 1400,
    [string]$GameName = "SNES Randomizer",
    [string]$SeedName = "Manual Run",
    [string]$RunsFile = "C:\Users\Work9\Documents\SNES Randomizers\runs.json",
    [string]$TaskbarMarker = "C:\Users\Work9\Documents\SNES Randomizers\.taskbar-restore",
    [double]$StartSeconds = 0,
    [string]$StateFile = "C:\Users\Work9\Documents\SNES Randomizers\timer-state.json"
)

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName System.Web.Extensions

Add-Type -ReferencedAssemblies System.Windows.Forms, System.Drawing, System.Web.Extensions @"
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows.Forms;

public class FloatingTimerForm : Form {
    [DllImport("user32.dll")]
    private static extern bool RegisterHotKey(IntPtr hWnd, int id, uint fsModifiers, uint vk);

    [DllImport("user32.dll")]
    private static extern bool UnregisterHotKey(IntPtr hWnd, int id);

    [DllImport("user32.dll")]
    private static extern bool ReleaseCapture();

    [DllImport("user32.dll")]
    private static extern IntPtr SendMessage(IntPtr hWnd, int msg, int wParam, int lParam);

    [StructLayout(LayoutKind.Sequential)]
    public struct RECT { public int Left, Top, Right, Bottom; }

    [DllImport("user32.dll")]
    private static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);

    [DllImport("dwmapi.dll")]
    private static extern int DwmGetWindowAttribute(IntPtr hwnd, int dwAttribute, out RECT pvAttribute, int cbAttribute);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern IntPtr FindWindow(string lpClassName, string lpWindowName);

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
    private static extern UIntPtr SHAppBarMessage(uint dwMessage, ref APPBARDATA pData);

    private const int WM_HOTKEY = 0x0312;
    private const int WM_NCLBUTTONDOWN = 0xA1;
    private const int HT_CAPTION = 0x2;
    private const int HK_START_PAUSE = 1;
    private const int HK_RESET = 2;
    private const int HK_SAVE = 3;
    private const uint VK_F6 = 0x75;
    private const uint VK_F7 = 0x76;
    private const uint VK_F8 = 0x77;

    private Stopwatch sw = new Stopwatch();
    private TimeSpan baseOffset = TimeSpan.Zero;
    private Timer uiTimer = new Timer();
    private bool hasStarted = false;
    private bool runCompleted = false;
    private bool sawBizHawk = false;
    private bool hoverClose = false;
    private DateTime savedFlashUntil = DateTime.MinValue;
    private DateTime lastPersist = DateTime.MinValue;
    private Rectangle closeRect = new Rectangle(246, 18, 22, 22);
    private ToolTip tip = new ToolTip();
    private int defaultRight;
    private int defaultBottom;
    private string gameName;
    private string seedName;
    private string runsFile;
    private string taskbarMarker;
    private string stateFile;
    private bool closeTimerOnly = false;

    public FloatingTimerForm(int anchorRight, int anchorBottom, string game, string seed, string runsPath, string tbMarker, double startSeconds, string timerStatePath) {
        defaultRight = anchorRight;
        defaultBottom = anchorBottom;
        gameName = string.IsNullOrWhiteSpace(game) ? "SNES Randomizer" : game;
        seedName = string.IsNullOrWhiteSpace(seed) ? "Manual Run" : seed;
        runsFile = runsPath;
        taskbarMarker = tbMarker;
        stateFile = timerStatePath;
        if (startSeconds >= 1.0) {
            baseOffset = TimeSpan.FromSeconds(startSeconds);
            hasStarted = true;
        }

        this.FormBorderStyle = FormBorderStyle.None;
        this.TopMost = true;
        this.ShowInTaskbar = false;
        this.StartPosition = FormStartPosition.Manual;
        this.DoubleBuffered = true;
        this.Size = new Size(276, 58);

        Color keyColor = Color.FromArgb(1, 2, 3);
        this.BackColor = keyColor;
        this.TransparencyKey = keyColor;

        var menu = new ContextMenuStrip();
        menu.Items.Add("Start / Pause (F6)", null, (s, e) => ToggleStartPause());
        menu.Items.Add("Reset (F7)", null, (s, e) => ResetTimer());
        menu.Items.Add("Save Run to History (F8)", null, (s, e) => SaveRun());
        menu.Items.Add("Snap to Emulator Bottom-Right", null, (s, e) => SnapToBizHawk());
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add("Close All", null, (s, e) => CloseAllApps());
        menu.Items.Add("Close Timer Only", null, (s, e) => { closeTimerOnly = true; this.Close(); });
        this.ContextMenuStrip = menu;

        this.MouseMove += (s, e) => {
            bool over = closeRect.Contains(e.Location);
            if (over != hoverClose) {
                hoverClose = over;
                this.Cursor = over ? Cursors.Hand : Cursors.Default;
                if (over) {
                    tip.Show("Close All", this, closeRect.Left - 36, closeRect.Top - 26, 2000);
                } else {
                    tip.Hide(this);
                }
                this.Invalidate();
            }
        };

        this.MouseLeave += (s, e) => {
            if (hoverClose) {
                hoverClose = false;
                this.Cursor = Cursors.Default;
                tip.Hide(this);
                this.Invalidate();
            }
        };

        this.MouseDown += (s, e) => {
            if (e.Button == MouseButtons.Left) {
                if (closeRect.Contains(e.Location)) {
                    CloseAllApps();
                    return;
                }
                ReleaseCapture();
                SendMessage(this.Handle, WM_NCLBUTTONDOWN, HT_CAPTION, 0);
            }
        };

        sawBizHawk = (Process.GetProcessesByName("snes9x-x64").Length > 0) || (Process.GetProcessesByName("EmuHawk").Length > 0);

        uiTimer.Interval = 250;
        uiTimer.Tick += (s, e) => {
            bool emuRunning = (Process.GetProcessesByName("snes9x-x64").Length > 0) || (Process.GetProcessesByName("EmuHawk").Length > 0);
            if (emuRunning) {
                sawBizHawk = true;
            } else if (sawBizHawk) {
                this.Close();
                return;
            }
            if (sw.IsRunning && (DateTime.Now - lastPersist).TotalSeconds >= 5.0) {
                PersistTimerState(false);
                lastPersist = DateTime.Now;
            }
            this.Invalidate();
        };
        uiTimer.Start();

        SnapToBizHawk();
    }

    protected override void OnHandleCreated(EventArgs e) {
        base.OnHandleCreated(e);
        RegisterHotKey(this.Handle, HK_START_PAUSE, 0, VK_F6);
        RegisterHotKey(this.Handle, HK_RESET, 0, VK_F7);
        RegisterHotKey(this.Handle, HK_SAVE, 0, VK_F8);
    }

    protected override void OnHandleDestroyed(EventArgs e) {
        UnregisterHotKey(this.Handle, HK_START_PAUSE);
        UnregisterHotKey(this.Handle, HK_RESET);
        UnregisterHotKey(this.Handle, HK_SAVE);
        base.OnHandleDestroyed(e);
    }

    protected override void WndProc(ref Message m) {
        if (m.Msg == WM_HOTKEY) {
            int id = m.WParam.ToInt32();
            if (id == HK_START_PAUSE) ToggleStartPause();
            else if (id == HK_RESET) ResetTimer();
            else if (id == HK_SAVE) SaveRun();
        }
        base.WndProc(ref m);
    }

    private TimeSpan GetTotalElapsed() {
        return baseOffset + sw.Elapsed;
    }

    private void PersistTimerState(bool clear) {
        if (string.IsNullOrWhiteSpace(stateFile) || string.IsNullOrWhiteSpace(seedName)) return;
        try {
            var ser = new JavaScriptSerializer();
            var map = new Dictionary<string, object>();
            if (File.Exists(stateFile)) {
                string raw = File.ReadAllText(stateFile, Encoding.UTF8);
                if (!string.IsNullOrWhiteSpace(raw)) {
                    var parsed = ser.Deserialize<Dictionary<string, object>>(raw);
                    if (parsed != null) map = parsed;
                }
            }
            TimeSpan ts = GetTotalElapsed();
            if (clear || ts.TotalSeconds < 1.0) {
                if (map.ContainsKey(seedName)) map.Remove(seedName);
            } else {
                map[seedName] = new Dictionary<string, object> {
                    { "seconds", Math.Round(ts.TotalSeconds, 1) },
                    { "formatted", FormatElapsed(ts) },
                    { "game", gameName },
                    { "updated", DateTime.Now.ToString("yyyy-MM-dd HH:mm") }
                };
            }
            File.WriteAllText(stateFile, ser.Serialize(map), new UTF8Encoding(false));
        } catch { }
    }

    private void ToggleStartPause() {
        if (sw.IsRunning) {
            sw.Stop();
            PersistTimerState(false);
        } else {
            hasStarted = true;
            runCompleted = false;
            sw.Start();
            lastPersist = DateTime.Now;
        }
        this.Invalidate();
    }

    private void ResetTimer() {
        sw.Reset();
        baseOffset = TimeSpan.Zero;
        hasStarted = false;
        runCompleted = false;
        PersistTimerState(true);
        this.Invalidate();
    }

    private string FormatElapsed(TimeSpan ts) {
        int totalHours = (int)ts.TotalHours;
        return totalHours > 0
            ? string.Format("{0}:{1:D2}:{2:D2}", totalHours, ts.Minutes, ts.Seconds)
            : string.Format("{0:D2}:{1:D2}", ts.Minutes, ts.Seconds);
    }

    private void SaveRun() {
        TimeSpan ts = GetTotalElapsed();
        if (ts.TotalSeconds < 1.0) return;
        sw.Stop();
        try {
            var ser = new JavaScriptSerializer();
            var list = new List<Dictionary<string, object>>();
            if (File.Exists(runsFile)) {
                string raw = File.ReadAllText(runsFile, Encoding.UTF8);
                if (!string.IsNullOrWhiteSpace(raw)) {
                    var parsed = ser.Deserialize<List<Dictionary<string, object>>>(raw);
                    if (parsed != null) list = parsed;
                }
            }
            var entry = new Dictionary<string, object> {
                { "date", DateTime.Now.ToString("yyyy-MM-dd HH:mm") },
                { "game", gameName },
                { "seed", seedName },
                { "seconds", (int)Math.Round(ts.TotalSeconds) },
                { "time", FormatElapsed(ts) }
            };
            list.Add(entry);
            File.WriteAllText(runsFile, ser.Serialize(list), new UTF8Encoding(false));
            runCompleted = true;
            PersistTimerState(true);
            savedFlashUntil = DateTime.Now.AddSeconds(2.0);
            tip.Show("Run saved: " + FormatElapsed(ts), this, 60, -24, 2000);
        } catch { }
        this.Invalidate();
    }

    private void RestoreTaskbarIfNeeded() {
        if (string.IsNullOrWhiteSpace(taskbarMarker) || !File.Exists(taskbarMarker)) return;
        try {
            IntPtr tray = FindWindow("Shell_TrayWnd", null);
            var abd = new APPBARDATA {
                cbSize = Marshal.SizeOf(typeof(APPBARDATA)),
                hWnd = tray,
                lParam = IntPtr.Zero
            };
            SHAppBarMessage(0x0000000A, ref abd);
        } catch { }
        try { File.Delete(taskbarMarker); } catch { }
    }

    protected override void OnFormClosed(FormClosedEventArgs e) {
        if (!runCompleted && GetTotalElapsed().TotalSeconds >= 1.0) {
            sw.Stop();
            PersistTimerState(false);
        }
        if (!closeTimerOnly) {
            RestoreTaskbarIfNeeded();
        }
        base.OnFormClosed(e);
    }

    private void CloseAllApps() {
        if (!runCompleted && GetTotalElapsed().TotalSeconds >= 1.0) {
            sw.Stop();
            PersistTimerState(false);
        }
        foreach (string procName in new[] { "snes9x-x64", "EmuHawk", "poptracker", "ArchipelagoSNIClient", "sni", "DS4Windows" }) {
            try {
                foreach (var p in Process.GetProcessesByName(procName)) {
                    try {
                        if (!p.CloseMainWindow()) p.Kill();
                    } catch { }
                }
            } catch { }
        }
        System.Threading.Thread.Sleep(250);
        foreach (string trayProc in new[] { "sni", "DS4Windows" }) {
            try {
                foreach (var p in Process.GetProcessesByName(trayProc)) {
                    try { p.Kill(); } catch { }
                }
            } catch { }
        }
        this.Close();
    }

    public void SnapToBizHawk() {
        int right = defaultRight;
        int bottom = defaultBottom;
        try {
            var procs = Process.GetProcessesByName("snes9x-x64");
            if (procs.Length == 0) procs = Process.GetProcessesByName("EmuHawk");
            if (procs.Length > 0 && procs[0].MainWindowHandle != IntPtr.Zero) {
                RECT r;
                if (DwmGetWindowAttribute(procs[0].MainWindowHandle, 9, out r, Marshal.SizeOf(typeof(RECT))) == 0) {
                    right = r.Right;
                    bottom = r.Bottom;
                } else if (GetWindowRect(procs[0].MainWindowHandle, out r)) {
                    right = r.Right;
                    bottom = r.Bottom;
                }
            }
        } catch { }

        this.Location = new Point(right - this.Width - 14, bottom - this.Height - 30);
    }

    protected override void OnPaint(PaintEventArgs e) {
        base.OnPaint(e);
        string text = FormatElapsed(GetTotalElapsed());

        Color fillColor = (DateTime.Now < savedFlashUntil)
            ? Color.FromArgb(229, 184, 75)   // Gold flash when run saved!
            : (sw.IsRunning
                ? Color.FromArgb(74, 222, 128)   // Green when running
                : (hasStarted ? Color.FromArgb(251, 191, 36) : Color.White));

        var g = e.Graphics;
        g.SmoothingMode = SmoothingMode.None;
        g.PixelOffsetMode = PixelOffsetMode.HighQuality;

        using (var path = new GraphicsPath())
        using (var ff = new FontFamily("Consolas"))
        using (var pen = new Pen(Color.Black, 6f) { LineJoin = LineJoin.Round })
        using (var brush = new SolidBrush(fillColor)) {
            var sf = new StringFormat {
                Alignment = StringAlignment.Far,
                LineAlignment = StringAlignment.Center
            };
            path.AddString(text, ff, (int)FontStyle.Bold, 42f, new RectangleF(0, 0, closeRect.Left - 8, this.Height), sf);
            g.DrawPath(pen, path);
            g.FillPath(brush, path);
        }

        // Retro 16-bit SNES purple beveled Close All button
        Color btnFace      = hoverClose ? Color.FromArgb(196, 48, 56)   : Color.FromArgb(98, 86, 178);
        Color btnHighlight = hoverClose ? Color.FromArgb(245, 132, 138) : Color.FromArgb(168, 158, 232);
        Color btnShadow    = hoverClose ? Color.FromArgb(118, 22, 28)   : Color.FromArgb(52, 44, 106);

        using (var faceBrush = new SolidBrush(btnFace))
        using (var hiPen     = new Pen(btnHighlight, 2f))
        using (var shPen     = new Pen(btnShadow, 2f))
        using (var outPen    = new Pen(Color.Black, 2f))
        using (var xPen      = new Pen(Color.FromArgb(242, 240, 250), 2f)) {
            g.FillRectangle(faceBrush, closeRect);
            g.DrawLine(hiPen, closeRect.Left + 2, closeRect.Top + 2, closeRect.Right - 2, closeRect.Top + 2);
            g.DrawLine(hiPen, closeRect.Left + 2, closeRect.Top + 2, closeRect.Left + 2, closeRect.Bottom - 2);
            g.DrawLine(shPen, closeRect.Left + 2, closeRect.Bottom - 2, closeRect.Right - 2, closeRect.Bottom - 2);
            g.DrawLine(shPen, closeRect.Right - 2, closeRect.Top + 2, closeRect.Right - 2, closeRect.Bottom - 2);
            g.DrawRectangle(outPen, closeRect);
            int pad = 6;
            g.DrawLine(xPen, closeRect.Left + pad, closeRect.Top + pad, closeRect.Right - pad, closeRect.Bottom - pad);
            g.DrawLine(xPen, closeRect.Right - pad, closeRect.Top + pad, closeRect.Left + pad, closeRect.Bottom - pad);
        }
    }
}
"@

# Ensure only one timer instance runs at a time
$myPid = $PID
Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.ProcessId -ne $myPid -and $_.CommandLine -match '-File\s+"?[^"]*SNES-Timer\.ps1' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

[System.Windows.Forms.Application]::EnableVisualStyles()
$form = New-Object FloatingTimerForm($AnchorRight, $AnchorBottom, $GameName, $SeedName, $RunsFile, $TaskbarMarker, $StartSeconds, $StateFile)
[System.Windows.Forms.Application]::Run($form)
