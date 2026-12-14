param(
    [int]$AnchorRight = 1569,
    [int]$AnchorBottom = 1400
)

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

Add-Type -ReferencedAssemblies System.Windows.Forms, System.Drawing @"
using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Runtime.InteropServices;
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

    private const int WM_HOTKEY = 0x0312;
    private const int WM_NCLBUTTONDOWN = 0xA1;
    private const int HT_CAPTION = 0x2;
    private const int HK_START_PAUSE = 1;
    private const int HK_RESET = 2;
    private const uint VK_F6 = 0x75;
    private const uint VK_F7 = 0x76;

    private Stopwatch sw = new Stopwatch();
    private Timer uiTimer = new Timer();
    private bool hasStarted = false;
    private bool sawBizHawk = false;
    private bool hoverClose = false;
    private Rectangle closeRect = new Rectangle(246, 18, 22, 22);
    private ToolTip tip = new ToolTip();
    private int defaultRight;
    private int defaultBottom;

    public FloatingTimerForm(int anchorRight, int anchorBottom) {
        defaultRight = anchorRight;
        defaultBottom = anchorBottom;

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
        menu.Items.Add("Snap to Emulator Bottom-Right", null, (s, e) => SnapToBizHawk());
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add("Close All", null, (s, e) => CloseAllApps());
        menu.Items.Add("Close Timer Only", null, (s, e) => this.Close());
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

        // Check if Snes9x-nwa (or BizHawk) is currently running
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
            this.Invalidate();
        };
        uiTimer.Start();

        SnapToBizHawk();
    }

    protected override void OnHandleCreated(EventArgs e) {
        base.OnHandleCreated(e);
        RegisterHotKey(this.Handle, HK_START_PAUSE, 0, VK_F6);
        RegisterHotKey(this.Handle, HK_RESET, 0, VK_F7);
    }

    protected override void OnHandleDestroyed(EventArgs e) {
        UnregisterHotKey(this.Handle, HK_START_PAUSE);
        UnregisterHotKey(this.Handle, HK_RESET);
        base.OnHandleDestroyed(e);
    }

    protected override void WndProc(ref Message m) {
        if (m.Msg == WM_HOTKEY) {
            int id = m.WParam.ToInt32();
            if (id == HK_START_PAUSE) ToggleStartPause();
            else if (id == HK_RESET) ResetTimer();
        }
        base.WndProc(ref m);
    }

    private void ToggleStartPause() {
        if (sw.IsRunning) {
            sw.Stop();
        } else {
            hasStarted = true;
            sw.Start();
        }
        this.Invalidate();
    }

    private void ResetTimer() {
        sw.Reset();
        hasStarted = false;
        this.Invalidate();
    }

    private void CloseAllApps() {
        foreach (string procName in new[] { "snes9x-x64", "EmuHawk", "poptracker", "sni", "DS4Windows" }) {
            try {
                foreach (var p in Process.GetProcessesByName(procName)) {
                    try {
                        if (!p.CloseMainWindow()) p.Kill();
                    } catch { }
                }
            } catch { }
        }
        // Ensure tray-only processes (SNI / DS4Windows) exit cleanly if CloseMainWindow only minimized them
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
        TimeSpan ts = sw.Elapsed;
        string text = ts.Hours > 0
            ? string.Format("{0}:{1:D2}:{2:D2}", ts.Hours, ts.Minutes, ts.Seconds)
            : string.Format("{0:D2}:{1:D2}", ts.Minutes, ts.Seconds);

        Color fillColor = sw.IsRunning
            ? Color.FromArgb(74, 222, 128)   // Green when running
            : (hasStarted ? Color.FromArgb(251, 191, 36) : Color.White); // Amber when paused, white at 00:00

        var g = e.Graphics;
        g.SmoothingMode = SmoothingMode.None;
        g.PixelOffsetMode = PixelOffsetMode.HighQuality;

        // Draw outlined timer text to the left of the close button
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

        // Draw retro SNES beveled square button (classic SNES purple/lavender or crimson on hover)
        Color btnFace      = hoverClose ? Color.FromArgb(196, 48, 56)   : Color.FromArgb(98, 86, 178);
        Color btnHighlight = hoverClose ? Color.FromArgb(245, 132, 138) : Color.FromArgb(168, 158, 232);
        Color btnShadow    = hoverClose ? Color.FromArgb(118, 22, 28)   : Color.FromArgb(52, 44, 106);

        using (var faceBrush = new SolidBrush(btnFace))
        using (var hiPen     = new Pen(btnHighlight, 2f))
        using (var shPen     = new Pen(btnShadow, 2f))
        using (var outPen    = new Pen(Color.Black, 2f))
        using (var xPen      = new Pen(Color.FromArgb(242, 240, 250), 2f)) {
            g.FillRectangle(faceBrush, closeRect);
            // Retro 16-bit top-left highlight & bottom-right bevel shadow
            g.DrawLine(hiPen, closeRect.Left + 2, closeRect.Top + 2, closeRect.Right - 2, closeRect.Top + 2);
            g.DrawLine(hiPen, closeRect.Left + 2, closeRect.Top + 2, closeRect.Left + 2, closeRect.Bottom - 2);
            g.DrawLine(shPen, closeRect.Left + 2, closeRect.Bottom - 2, closeRect.Right - 2, closeRect.Bottom - 2);
            g.DrawLine(shPen, closeRect.Right - 2, closeRect.Top + 2, closeRect.Right - 2, closeRect.Bottom - 2);
            // Crisp black pixel outer border
            g.DrawRectangle(outPen, closeRect);
            // Centered crisp X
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
$form = New-Object FloatingTimerForm($AnchorRight, $AnchorBottom)
[System.Windows.Forms.Application]::Run($form)
