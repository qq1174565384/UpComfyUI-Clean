using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;

// UpComfyUI 启动器：隐藏运行 launcher.py。
// launcher.py 负责启动 8010、ComfyUI 和全部端口，并打开浏览器。
// 业务代码不打包，改完代码照常调试。
//
// 若 8010 已被另一个目录的 UpComfyUI 实例占用，启动器会显示与控制台同风格的
// 「实例冲突」窗口，可直接打开旧实例，或终止旧实例后在当前目录重新启动。
class Program
{
    const int AdminPort = 8010;
    internal const string AdminUrl = "http://127.0.0.1:8010/";
    internal const string AdminApi = "http://127.0.0.1:8010/api/v2";
    const string HealthUrl = "http://127.0.0.1:8010/api/v2/health";

    internal static string AppRoot = "";
    static Mutex _instanceMutex;

    [STAThread]
    static void Main(string[] args)
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);

        string root = FindRoot();
        AppRoot = root;
        string script = Path.Combine(root, "launcher.py");

        if (!File.Exists(script))
        {
            StyledMessageDialog.Show("启动器", "未找到 launcher.py",
                "请把 UpComfyUI.exe 放在项目根目录再运行。", true);
            return;
        }

        bool noBrowser = HasArg(args, "--no-browser")
            || !string.IsNullOrEmpty(Environment.GetEnvironmentVariable("UPDREAM_NO_BROWSER"));
        if (!AcquireInstance(root))
        {
            // 同一目录已在运行：直接打开已有控制台（启动中则稍等）
            if (!noBrowser) OpenWhenReady(8000);
            return;
        }

        string health = HttpGet(HealthUrl, 2500);
        if (health != null)
        {
            // 8010 已被占用：确认它是否属于当前目录，避免打开另一个实例的配置
            string runningRoot = JsonString(health, "base_dir");
            if (runningRoot == "")
            {
                string configPath = JsonString(health, "config_path");
                if (configPath != "") runningRoot = Path.GetDirectoryName(configPath);
            }
            if (runningRoot != "" && !SamePath(runningRoot, root))
            {
                string action;
                using (InstanceConflictDialog dialog = new InstanceConflictDialog(runningRoot, root))
                {
                    Application.Run(dialog);
                    action = dialog.Action;
                }
                if (action == "open")
                {
                    OpenUrl(AdminUrl);
                    return;
                }
                if (action != "restart") return;
            }
        }
        else if (PortOpen(AdminPort))
        {
            StyledMessageDialog.Show("启动器", "无法启动控制台",
                "端口 8010 已被其他程序占用，无法启动 UpComfyUI 控制台。\r\n请关闭占用该端口的程序后重试。", true);
            return;
        }

        // 由启动器统一打开浏览器；launcher.py 只负责服务
        Process launcher = StartLauncher(root, script, args);
        if (launcher == null) return;

        StartupSplashDialog splash = new StartupSplashDialog(launcher);
        using (splash)
        {
            Application.Run(splash);
        }
        if (splash.Failure != "")
        {
            StyledMessageDialog.Show("启动器", "启动失败", splash.Failure, true);
            return;
        }
        if (splash.Ready && !noBrowser) OpenUrl(AdminUrl);

        // 常驻托盘：左键打开控制台，右键菜单可退出
        try
        {
            Application.Run(new TrayApplicationContext());
        }
        catch (Exception ex)
        {
            StyledMessageDialog.Show("启动器", "托盘图标启动失败",
                "无法创建托盘图标：" + ex.Message +
                "\r\n\r\n后台服务仍在运行，可手动打开 " + AdminUrl, true);
        }
    }

    static bool AcquireInstance(string root)
    {
        string name = InstanceMutexName(root);
        _instanceMutex = new Mutex(false, name);
        try
        {
            return _instanceMutex.WaitOne(0, false);
        }
        catch (AbandonedMutexException)
        {
            return true;
        }
    }

    static string InstanceMutexName(string root)
    {
        // FNV-1a：跨进程稳定，避免 .NET 字符串哈希随机化
        uint hash = 2166136261;
        foreach (char c in root.TrimEnd('\\').ToLowerInvariant())
        {
            hash ^= c;
            hash *= 16777619;
        }
        return @"Local\UpComfyUI_" + hash.ToString("x8");
    }

    static void OpenWhenReady(int timeoutMs)
    {
        int waited = 0;
        while (waited < timeoutMs)
        {
            if (AdminHealthy(600))
            {
                OpenUrl(AdminUrl);
                return;
            }
            Thread.Sleep(250);
            waited += 250;
        }
        StyledMessageDialog.Show("启动器", "UpComfyUI 正在启动",
            "已有一个 UpComfyUI 实例正在运行。\r\n请稍候从托盘图标打开控制台。", false);
    }

    static bool HasArg(string[] args, string name)
    {
        if (args == null) return false;
        foreach (string arg in args)
        {
            if (string.Equals(arg, name, StringComparison.OrdinalIgnoreCase)) return true;
        }
        return false;
    }

    static string QuoteArg(string arg)
    {
        if (string.IsNullOrEmpty(arg)) return "\"\"";
        if (arg.IndexOfAny(new char[] { ' ', '\t', '"' }) < 0) return arg;
        return "\"" + arg.Replace("\\", "\\\\").Replace("\"", "\\\"") + "\"";
    }

    static Process StartLauncher(string root, string script, string[] args)
    {
        try
        {
            ProcessStartInfo psi = new ProcessStartInfo();
            psi.FileName = FindPython(root);
            StringBuilder command = new StringBuilder();
            command.Append("\"").Append(script).Append("\"");
            if (args != null)
            {
                foreach (string a in args)
                {
                    if (string.Equals(a, "--no-browser", StringComparison.OrdinalIgnoreCase)) continue;
                    command.Append(" ").Append(QuoteArg(a));
                }
            }
            // 浏览器由本进程在控制台就绪后打开，避免 launcher.py 延迟到最后才打开
            command.Append(" --no-browser");
            psi.Arguments = command.ToString();
            psi.WorkingDirectory = root;
            psi.UseShellExecute = false;
            psi.CreateNoWindow = true;
            return Process.Start(psi);
        }
        catch (Exception ex)
        {
            StyledMessageDialog.Show("启动器", "启动失败",
                "无法启动 UpComfyUI：" + ex.Message +
                "\r\n\r\n请确认已安装 Python，或项目内存在 ComfyUI_windows_portable\\python_embeded。", true);
            return null;
        }
    }

    static string FindPython(string root)
    {
        string runtime = Path.Combine(root, @"runtime\python\python.exe");
        if (File.Exists(runtime)) return runtime;
        string embedded = Path.Combine(root, @"ComfyUI_windows_portable\python_embeded\python.exe");
        if (File.Exists(embedded)) return embedded;
        string local = Path.Combine(root, @"python_embeded\python.exe");
        if (File.Exists(local)) return local;
        return "python";
    }

    static bool IsRoot(string dir)
    {
        return File.Exists(Path.Combine(dir, "launcher.py"))
            || File.Exists(Path.Combine(dir, "admin_server.py"));
    }

    static string FindRoot()
    {
        string dir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
        if (IsRoot(dir)) return dir;
        string parent = Path.GetDirectoryName(dir);
        if (parent != null && IsRoot(parent)) return parent;
        return dir;
    }

    static bool SamePath(string a, string b)
    {
        try
        {
            return string.Equals(
                Path.GetFullPath(a).TrimEnd('\\'),
                Path.GetFullPath(b).TrimEnd('\\'),
                StringComparison.OrdinalIgnoreCase);
        }
        catch
        {
            return string.Equals(a.TrimEnd('\\'), b.TrimEnd('\\'),
                StringComparison.OrdinalIgnoreCase);
        }
    }

    internal static void OpenUrl(string url)
    {
        try
        {
            ProcessStartInfo psi = new ProcessStartInfo(url);
            psi.UseShellExecute = true;
            Process.Start(psi);
        }
        catch
        {
            try { Process.Start(url); }
            catch { }
        }
    }

    internal static void ScheduleRelaunch()
    {
        try
        {
            string exe = Application.ExecutablePath;
            int pid = Process.GetCurrentProcess().Id;
            string command = string.Format(
                "while (Get-Process -Id {0} -ErrorAction SilentlyContinue) {{ Start-Sleep -Milliseconds 300 }}; "
                + "Start-Sleep -Milliseconds 800; "
                + "Start-Process -FilePath '{1}' -WorkingDirectory '{2}'",
                pid, exe.Replace("'", "''"), AppRoot.Replace("'", "''"));
            ProcessStartInfo psi = new ProcessStartInfo(
                "powershell.exe",
                "-NoProfile -NonInteractive -WindowStyle Hidden -Command \"" + command + "\"");
            psi.WorkingDirectory = AppRoot;
            psi.UseShellExecute = false;
            psi.CreateNoWindow = true;
            Process.Start(psi);
        }
        catch { }
    }

    internal static bool AdminHealthy(int timeoutMs)
    {
        return HttpGet(HealthUrl, timeoutMs) != null;
    }

    internal static string HttpGet(string url, int timeoutMs)
    {
        try
        {
            HttpWebRequest req = (HttpWebRequest)WebRequest.Create(url);
            req.Proxy = null;
            req.Timeout = timeoutMs;
            req.ReadWriteTimeout = timeoutMs;
            req.KeepAlive = false;
            using (HttpWebResponse resp = (HttpWebResponse)req.GetResponse())
            using (StreamReader reader = new StreamReader(resp.GetResponseStream(), Encoding.UTF8))
            {
                return reader.ReadToEnd();
            }
        }
        catch
        {
            return null;
        }
    }

    internal static string HttpPost(string url, string body, int timeoutMs)
    {
        HttpWebRequest req = (HttpWebRequest)WebRequest.Create(url);
        req.Method = "POST";
        req.Proxy = null;
        req.Timeout = timeoutMs;
        req.ReadWriteTimeout = timeoutMs;
        req.KeepAlive = false;
        req.ContentType = "application/json";
        byte[] bytes = Encoding.UTF8.GetBytes(body);
        req.ContentLength = bytes.Length;
        using (Stream stream = req.GetRequestStream())
        {
            stream.Write(bytes, 0, bytes.Length);
        }
        using (HttpWebResponse resp = (HttpWebResponse)req.GetResponse())
        using (StreamReader reader = new StreamReader(resp.GetResponseStream(), Encoding.UTF8))
        {
            return reader.ReadToEnd();
        }
    }

    internal static bool WaitAdminDown(int timeoutMs)
    {
        int waited = 0;
        while (waited < timeoutMs)
        {
            Thread.Sleep(400);
            waited += 400;
            if (HttpGet(HealthUrl, 900) == null && !PortOpen(AdminPort)) return true;
        }
        return false;
    }

    static bool PortOpen(int port)
    {
        try
        {
            using (TcpClient client = new TcpClient())
            {
                IAsyncResult ar = client.BeginConnect("127.0.0.1", port, null, null);
                if (!ar.AsyncWaitHandle.WaitOne(700)) return false;
                client.EndConnect(ar);
                return true;
            }
        }
        catch
        {
            return false;
        }
    }

    internal static bool JsonBool(string json, string key)
    {
        if (string.IsNullOrEmpty(json)) return false;
        Match m = Regex.Match(json,
            "\"" + Regex.Escape(key) + "\"\\s*:\\s*(true|false)",
            RegexOptions.IgnoreCase);
        return m.Success && string.Equals(m.Groups[1].Value, "true",
            StringComparison.OrdinalIgnoreCase);
    }

    internal static string JsonString(string json, string key)
    {
        if (string.IsNullOrEmpty(json)) return "";
        Match m = Regex.Match(json,
            "\"" + Regex.Escape(key) + "\"\\s*:\\s*\"((?:[^\"\\\\]|\\\\.)*)\"");
        if (!m.Success) return "";
        try { return Regex.Unescape(m.Groups[1].Value); }
        catch { return m.Groups[1].Value; }
    }
}

static class Theme
{
    public static readonly Color Surface = Color.FromArgb(255, 255, 255);
    public static readonly Color Card = Color.FromArgb(248, 249, 250);
    public static readonly Color Text = Color.FromArgb(24, 25, 28);
    public static readonly Color Muted = Color.FromArgb(97, 102, 109);
    public static readonly Color Faint = Color.FromArgb(148, 153, 160);
    public static readonly Color Line = Color.FromArgb(227, 229, 231);
    public static readonly Color LineSoft = Color.FromArgb(234, 235, 236);
    public static readonly Color Accent = Color.FromArgb(251, 114, 153);
    public static readonly Color AccentLight = Color.FromArgb(252, 139, 171);
    public static readonly Color AccentDim = Color.FromArgb(253, 240, 244);
    public static readonly Color Amber = Color.FromArgb(255, 159, 46);
    public static readonly Color Red = Color.FromArgb(244, 91, 105);
    public static readonly Color RedText = Color.FromArgb(217, 58, 74);
    public static readonly Color Green = Color.FromArgb(47, 191, 113);

    public static readonly Font Brand = new Font("Microsoft YaHei UI", 12F, FontStyle.Bold);
    public static readonly Font BrandLarge = new Font("Microsoft YaHei UI", 14F, FontStyle.Bold);
    public static readonly Font H1 = new Font("Microsoft YaHei UI", 13.5F, FontStyle.Bold);
    public static readonly Font Body = new Font("Microsoft YaHei UI", 9F, FontStyle.Regular);
    public static readonly Font Small = new Font("Microsoft YaHei UI", 8.5F, FontStyle.Regular);
    public static readonly Font Path = new Font("Consolas", 9.5F, FontStyle.Regular);
    public static readonly Font Button = new Font("Microsoft YaHei UI", 9.5F, FontStyle.Regular);
    public static readonly Font ButtonStrong = new Font("Microsoft YaHei UI", 9.5F, FontStyle.Bold);
    public static readonly Font Glyph = new Font("Segoe UI", 16F, FontStyle.Bold);

    public static GraphicsPath Rounded(Rectangle rect, int radius)
    {
        GraphicsPath path = new GraphicsPath();
        if (radius <= 0)
        {
            path.AddRectangle(rect);
            return path;
        }
        int d = radius * 2;
        path.AddArc(rect.X, rect.Y, d, d, 180, 90);
        path.AddArc(rect.Right - d, rect.Y, d, d, 270, 90);
        path.AddArc(rect.Right - d, rect.Bottom - d, d, d, 0, 90);
        path.AddArc(rect.X, rect.Bottom - d, d, d, 90, 90);
        path.CloseFigure();
        return path;
    }
}

static class Native
{
    [DllImport("user32.dll")]
    public static extern bool ReleaseCapture();

    [DllImport("user32.dll")]
    public static extern IntPtr SendMessage(IntPtr hWnd, int msg, IntPtr wParam, IntPtr lParam);
}

class StyledDialog : Form
{
    protected Label HeaderTitle;
    protected Label HeaderSub;
    protected BrandMark Brand;
    protected CloseGlyphButton CloseGlyph;

    public StyledDialog(string subtitle)
    {
        FormBorderStyle = FormBorderStyle.None;
        StartPosition = FormStartPosition.CenterScreen;
        BackColor = Theme.Surface;
        Font = Theme.Body;
        AutoScaleMode = AutoScaleMode.None;
        ShowInTaskbar = true;
        KeyPreview = true;
        DoubleBuffered = true;
        SetStyle(ControlStyles.AllPaintingInWmPaint
            | ControlStyles.OptimizedDoubleBuffer
            | ControlStyles.ResizeRedraw, true);

        Brand = new BrandMark();
        Brand.Size = new Size(34, 34);
        Brand.Location = new Point(24, 17);
        Brand.MouseDown += DragMove;
        Controls.Add(Brand);

        HeaderTitle = MakeLabel("UpComfyUI", Theme.Brand, Theme.Accent,
            new Rectangle(68, 13, 260, 22));
        HeaderTitle.MouseDown += DragMove;
        Controls.Add(HeaderTitle);

        HeaderSub = MakeLabel(subtitle, Theme.Small, Theme.Faint,
            new Rectangle(68, 35, 400, 18));
        HeaderSub.MouseDown += DragMove;
        Controls.Add(HeaderSub);

        CloseGlyph = new CloseGlyphButton();
        CloseGlyph.Size = new Size(30, 30);
        CloseGlyph.Click += delegate { Close(); };
        Controls.Add(CloseGlyph);

        Resize += delegate { LayoutHeader(); };
        MouseDown += DragMove;
        LayoutHeader();
    }

    protected static Label MakeLabel(string text, Font font, Color color, Rectangle rect)
    {
        Label label = new Label();
        label.AutoSize = false;
        label.BackColor = Color.Transparent;
        label.Font = font;
        label.ForeColor = color;
        label.Text = text;
        label.Bounds = rect;
        return label;
    }

    protected void LayoutHeader()
    {
        if (CloseGlyph != null && ClientSize.Width > 0)
        {
            CloseGlyph.Location = new Point(ClientSize.Width - 24 - CloseGlyph.Width, 18);
        }
    }

    protected override void OnShown(EventArgs e)
    {
        base.OnShown(e);
        ApplyRegion();
        try
        {
            Rectangle wa = Screen.PrimaryScreen.WorkingArea;
            Location = new Point(
                wa.Left + (wa.Width - Width) / 2,
                wa.Top + (wa.Height - Height) / 2 - 24);
        }
        catch { }
    }

    protected override void OnResize(EventArgs e)
    {
        base.OnResize(e);
        ApplyRegion();
        LayoutHeader();
    }

    void ApplyRegion()
    {
        if (Width <= 0 || Height <= 0) return;
        using (GraphicsPath path = Theme.Rounded(new Rectangle(0, 0, Width, Height), 14))
        {
            Region old = Region;
            Region = new Region(path);
            if (old != null) old.Dispose();
        }
    }

    protected override CreateParams CreateParams
    {
        get
        {
            CreateParams cp = base.CreateParams;
            cp.ClassStyle |= 0x20000; // CS_DROPSHADOW
            return cp;
        }
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
        Rectangle rect = new Rectangle(0, 0, Width - 1, Height - 1);
        using (GraphicsPath path = Theme.Rounded(rect, 14))
        {
            using (SolidBrush brush = new SolidBrush(Theme.Surface))
            {
                e.Graphics.FillPath(brush, path);
            }
            GraphicsState state = e.Graphics.Save();
            e.Graphics.SetClip(path);
            using (LinearGradientBrush gradient = new LinearGradientBrush(
                new Rectangle(0, 0, Math.Max(Width, 1), 4),
                Theme.Accent, Theme.AccentLight, 0f))
            {
                e.Graphics.FillRectangle(gradient, 0, 0, Width, 3);
            }
            e.Graphics.Restore(state);
            using (Pen pen = new Pen(Theme.Line))
            {
                e.Graphics.DrawPath(pen, path);
            }
        }
        using (Pen pen = new Pen(Theme.LineSoft))
        {
            e.Graphics.DrawLine(pen, 0, 68, Width, 68);
        }
    }

    void DragMove(object sender, MouseEventArgs e)
    {
        if (e.Button != MouseButtons.Left) return;
        Native.ReleaseCapture();
        Native.SendMessage(Handle, 0xA1, (IntPtr)0x2, IntPtr.Zero);
    }
}

class BrandMark : Control
{
    static Image _icon;
    static bool _iconTried;

    public int Radius = 10;

    public BrandMark()
    {
        SetStyle(ControlStyles.UserPaint
            | ControlStyles.AllPaintingInWmPaint
            | ControlStyles.OptimizedDoubleBuffer
            | ControlStyles.ResizeRedraw, true);
        BackColor = Theme.Surface;
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
        Rectangle rect = new Rectangle(0, 0, Width - 1, Height - 1);
        if (!_iconTried)
        {
            _iconTried = true;
            try
            {
                string path = Path.Combine(Program.AppRoot, @"updream_admin\static\updream-icon-portal.png");
                if (File.Exists(path)) _icon = Image.FromFile(path);
            }
            catch { _icon = null; }
        }
        using (GraphicsPath path = Theme.Rounded(rect, Radius))
        {
            if (_icon != null)
            {
                GraphicsState state = e.Graphics.Save();
                e.Graphics.SetClip(path);
                e.Graphics.InterpolationMode = InterpolationMode.HighQualityBicubic;
                e.Graphics.DrawImage(_icon, rect);
                e.Graphics.Restore(state);
            }
            else
            {
                using (LinearGradientBrush brush = new LinearGradientBrush(
                    rect, Theme.Accent, Theme.AccentLight, 45f))
                {
                    e.Graphics.FillRectangle(brush, rect);
                }
                TextRenderer.DrawText(e.Graphics, "U", Theme.BrandLarge, rect, Color.White,
                    TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);
            }
        }
    }
}

class CloseGlyphButton : Control
{
    bool _hover;

    public CloseGlyphButton()
    {
        SetStyle(ControlStyles.UserPaint
            | ControlStyles.AllPaintingInWmPaint
            | ControlStyles.OptimizedDoubleBuffer
            | ControlStyles.ResizeRedraw, true);
        BackColor = Theme.Surface;
        Cursor = Cursors.Hand;
        TabStop = false;
    }

    protected override void OnMouseEnter(EventArgs e)
    {
        _hover = true;
        Invalidate();
        base.OnMouseEnter(e);
    }

    protected override void OnMouseLeave(EventArgs e)
    {
        _hover = false;
        Invalidate();
        base.OnMouseLeave(e);
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
        if (_hover)
        {
            using (GraphicsPath path = Theme.Rounded(new Rectangle(0, 0, Width, Height), 8))
            using (SolidBrush brush = new SolidBrush(Color.FromArgb(241, 242, 243)))
            {
                e.Graphics.FillPath(brush, path);
            }
        }
        TextRenderer.DrawText(e.Graphics, "×", Theme.Body, ClientRectangle,
            _hover ? Theme.Text : Theme.Faint,
            TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);
    }
}

class RoundButton : Button
{
    public enum Kind { Primary, Soft, Ghost }

    public Kind StyleKind = Kind.Ghost;

    bool _hover;
    bool _down;

    public RoundButton()
    {
        SetStyle(ControlStyles.UserPaint
            | ControlStyles.AllPaintingInWmPaint
            | ControlStyles.OptimizedDoubleBuffer
            | ControlStyles.ResizeRedraw, true);
        FlatStyle = FlatStyle.Flat;
        FlatAppearance.BorderSize = 0;
        BackColor = Theme.Surface;
        UseVisualStyleBackColor = false;
        Cursor = Cursors.Hand;
        Font = Theme.Button;
        Size = new Size(100, 36);
    }

    protected override void OnMouseEnter(EventArgs e)
    {
        _hover = true;
        Invalidate();
        base.OnMouseEnter(e);
    }

    protected override void OnMouseLeave(EventArgs e)
    {
        _hover = false;
        _down = false;
        Invalidate();
        base.OnMouseLeave(e);
    }

    protected override void OnMouseDown(MouseEventArgs e)
    {
        _down = true;
        Invalidate();
        base.OnMouseDown(e);
    }

    protected override void OnMouseUp(MouseEventArgs e)
    {
        _down = false;
        Invalidate();
        base.OnMouseUp(e);
    }

    protected override void OnEnabledChanged(EventArgs e)
    {
        Invalidate();
        base.OnEnabledChanged(e);
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
        using (SolidBrush bg = new SolidBrush(Theme.Surface))
        {
            e.Graphics.FillRectangle(bg, ClientRectangle);
        }
        Rectangle rect = new Rectangle(0, 0, Width - 1, Height - 1);
        using (GraphicsPath path = Theme.Rounded(rect, 9))
        {
            if (!Enabled)
            {
                using (SolidBrush brush = new SolidBrush(Color.FromArgb(241, 242, 243)))
                    e.Graphics.FillPath(brush, path);
                using (Pen pen = new Pen(Theme.Line))
                    e.Graphics.DrawPath(pen, path);
            }
            else if (StyleKind == Kind.Primary)
            {
                Color from = Theme.Accent;
                Color to = Theme.AccentLight;
                if (_down)
                {
                    from = Color.FromArgb(240, 100, 139);
                    to = Color.FromArgb(245, 120, 155);
                }
                else if (_hover)
                {
                    from = Color.FromArgb(252, 127, 163);
                    to = Color.FromArgb(253, 155, 187);
                }
                using (LinearGradientBrush brush = new LinearGradientBrush(rect, from, to, 0f))
                    e.Graphics.FillPath(brush, path);
            }
            else if (StyleKind == Kind.Soft)
            {
                Color fill = _down ? Color.FromArgb(252, 227, 235)
                    : (_hover ? Color.FromArgb(252, 231, 238) : Theme.AccentDim);
                using (SolidBrush brush = new SolidBrush(fill))
                    e.Graphics.FillPath(brush, path);
                using (Pen pen = new Pen(Color.FromArgb(110, Theme.Accent)))
                    e.Graphics.DrawPath(pen, path);
            }
            else
            {
                Color fill = _down ? Color.FromArgb(234, 235, 236)
                    : (_hover ? Color.FromArgb(241, 242, 243) : Theme.Surface);
                using (SolidBrush brush = new SolidBrush(fill))
                    e.Graphics.FillPath(brush, path);
                using (Pen pen = new Pen(Theme.Line))
                    e.Graphics.DrawPath(pen, path);
            }
        }

        Color textColor;
        if (!Enabled) textColor = Theme.Faint;
        else if (StyleKind == Kind.Primary) textColor = Color.White;
        else if (StyleKind == Kind.Soft) textColor = Color.FromArgb(232, 92, 134);
        else textColor = Theme.Text;

        TextRenderer.DrawText(e.Graphics, Text, Font, ClientRectangle, textColor,
            TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter
            | TextFormatFlags.NoPrefix);
    }
}

class SplashProgress : Control
{
    public float Phase;
    public bool Done;

    public SplashProgress()
    {
        SetStyle(ControlStyles.UserPaint
            | ControlStyles.AllPaintingInWmPaint
            | ControlStyles.OptimizedDoubleBuffer
            | ControlStyles.ResizeRedraw, true);
        BackColor = Theme.Surface;
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
        Rectangle track = new Rectangle(0, Math.Max(0, (Height - 6) / 2), Width, 6);
        if (track.Width <= 0 || track.Height <= 0) return;
        using (GraphicsPath path = Theme.Rounded(track, 3))
        {
            using (SolidBrush brush = new SolidBrush(Color.FromArgb(238, 239, 241)))
                e.Graphics.FillPath(brush, path);

            if (Done)
            {
                using (LinearGradientBrush brush = new LinearGradientBrush(
                    track, Theme.Accent, Theme.AccentLight, 0f))
                    e.Graphics.FillPath(brush, path);
                return;
            }

            int segWidth = Math.Max(72, Width / 3);
            float x = -segWidth + (Width + segWidth) * Phase;
            Rectangle segment = new Rectangle((int)x, track.Y, segWidth, track.Height);
            if (segment.Right <= 0 || segment.Left >= Width) return;

            GraphicsState state = e.Graphics.Save();
            e.Graphics.SetClip(path);
            using (LinearGradientBrush brush = new LinearGradientBrush(
                segment, Theme.Accent, Theme.AccentLight, 0f))
            {
                ColorBlend blend = new ColorBlend(3);
                blend.Colors = new Color[]
                {
                    Color.FromArgb(0, Theme.Accent),
                    Theme.Accent,
                    Color.FromArgb(0, Theme.AccentLight)
                };
                blend.Positions = new float[] { 0f, 0.5f, 1f };
                brush.InterpolationColors = blend;
                e.Graphics.FillRectangle(brush, segment);
            }
            e.Graphics.Restore(state);
        }
    }
}

class StartupSplashDialog : Form
{
    readonly Process _launcher;
    readonly Label _status;
    readonly SplashProgress _progress;
    readonly System.Windows.Forms.Timer _animTimer;
    readonly System.Windows.Forms.Timer _dotsTimer;
    readonly DateTime _started = DateTime.Now;

    volatile bool _closing;
    volatile bool _ready;
    volatile string _failure = "";
    volatile string _statusBase = "正在启动服务";
    bool _allowClose;
    int _dotCount;

    public bool Ready { get { return _ready; } }
    public string Failure { get { return _failure; } }

    public StartupSplashDialog(Process launcher)
    {
        _launcher = launcher;
        FormBorderStyle = FormBorderStyle.None;
        StartPosition = FormStartPosition.CenterScreen;
        ClientSize = new Size(520, 320);
        BackColor = Theme.Surface;
        Font = Theme.Body;
        AutoScaleMode = AutoScaleMode.None;
        ShowInTaskbar = false;
        TopMost = true;
        KeyPreview = true;
        DoubleBuffered = true;
        SetStyle(ControlStyles.AllPaintingInWmPaint
            | ControlStyles.OptimizedDoubleBuffer
            | ControlStyles.ResizeRedraw, true);
        Text = "UpComfyUI";

        BrandMark brand = new BrandMark();
        brand.Radius = 18;
        brand.Size = new Size(76, 76);
        brand.Location = new Point((ClientSize.Width - brand.Width) / 2, 40);
        Controls.Add(brand);

        Label title = MakeLabel("UpComfyUI",
            new Font("Microsoft YaHei UI", 18F, FontStyle.Bold), Theme.Text,
            new Rectangle(0, 128, ClientSize.Width, 32));
        title.TextAlign = ContentAlignment.MiddleCenter;
        Controls.Add(title);

        _status = MakeLabel(_statusBase,
            new Font("Microsoft YaHei UI", 10F, FontStyle.Regular), Theme.Muted,
            new Rectangle(0, 163, ClientSize.Width, 22));
        _status.TextAlign = ContentAlignment.MiddleCenter;
        Controls.Add(_status);

        _progress = new SplashProgress();
        _progress.Bounds = new Rectangle(90, 204, 340, 8);
        Controls.Add(_progress);

        Label hint = MakeLabel("正在准备 ComfyUI、端口与 Updream 客户端",
            new Font("Microsoft YaHei UI", 8.5F, FontStyle.Regular), Theme.Faint,
            new Rectangle(0, 224, ClientSize.Width, 18));
        hint.TextAlign = ContentAlignment.MiddleCenter;
        Controls.Add(hint);

        Label footer = MakeLabel("启动完成后可从托盘图标打开或退出",
            new Font("Microsoft YaHei UI", 8F, FontStyle.Regular), Theme.Faint,
            new Rectangle(0, 280, ClientSize.Width, 18));
        footer.TextAlign = ContentAlignment.MiddleCenter;
        Controls.Add(footer);

        _animTimer = new System.Windows.Forms.Timer();
        _animTimer.Interval = 30;
        _animTimer.Tick += delegate
        {
            _progress.Phase += 0.012f;
            if (_progress.Phase > 1f) _progress.Phase = 0f;
            _progress.Invalidate();
        };

        _dotsTimer = new System.Windows.Forms.Timer();
        _dotsTimer.Interval = 420;
        _dotsTimer.Tick += delegate
        {
            if (_closing) return;
            _dotCount = (_dotCount + 1) % 4;
            _status.Text = _statusBase + new string('.', _dotCount);
        };
    }

    static Label MakeLabel(string text, Font font, Color color, Rectangle bounds)
    {
        Label label = new Label();
        label.AutoSize = false;
        label.BackColor = Color.Transparent;
        label.Font = font;
        label.ForeColor = color;
        label.Text = text;
        label.Bounds = bounds;
        return label;
    }

    protected override void OnShown(EventArgs e)
    {
        base.OnShown(e);
        TryCenter();
        Activate();
        _animTimer.Start();
        _dotsTimer.Start();
        Thread watcher = new Thread(Watch);
        watcher.IsBackground = true;
        watcher.Start();
    }

    void TryCenter()
    {
        try
        {
            Rectangle wa = Screen.PrimaryScreen.WorkingArea;
            Location = new Point(
                wa.Left + (wa.Width - Width) / 2,
                wa.Top + (wa.Height - Height) / 2 - 30);
        }
        catch { }
    }

    void Watch()
    {
        DateTime started = DateTime.Now;
        while (!_closing)
        {
            if (Program.AdminHealthy(900))
            {
                FinishReady();
                return;
            }
            if (_launcher != null && _launcher.HasExited)
            {
                Thread.Sleep(500);
                if (Program.AdminHealthy(900))
                {
                    FinishReady();
                    return;
                }
                Fail("启动进程已退出（代码 " + _launcher.ExitCode + "），控制台没有就绪。\r\n"
                    + "请查看 data\\logs\\console-8010.log。");
                return;
            }
            if ((DateTime.Now - started).TotalSeconds > 180)
            {
                Fail("控制台启动超时。\r\n请查看 data\\logs\\console-8010.log。");
                return;
            }
            Thread.Sleep(300);
        }
    }

    void FinishReady()
    {
        if (_closing) return;
        // 至少完整展示一次启动动画，避免一闪而过
        int elapsed = (int)(DateTime.Now - _started).TotalMilliseconds;
        if (elapsed < 1500) Thread.Sleep(1500 - elapsed);
        SetStatus("控制台已就绪，正在打开界面");
        Post(delegate
        {
            _progress.Done = true;
            _progress.Invalidate();
        });
        Thread.Sleep(400);
        _ready = true;
        CloseSafe();
    }

    void Fail(string message)
    {
        if (_closing) return;
        _failure = message;
        SetStatus("启动失败");
        Post(delegate
        {
            _status.ForeColor = Theme.RedText;
            _progress.Visible = false;
        });
        Thread.Sleep(900);
        CloseSafe();
    }

    void SetStatus(string text)
    {
        _statusBase = text;
        Post(delegate
        {
            _status.Text = text;
            _dotCount = 0;
        });
    }

    void Post(MethodInvoker action)
    {
        if (_closing || IsDisposed) return;
        try { BeginInvoke(action); }
        catch { }
    }

    void CloseSafe()
    {
        if (_closing) return;
        try
        {
            BeginInvoke(new MethodInvoker(delegate
            {
                _allowClose = true;
                Close();
            }));
        }
        catch { }
    }

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        if (!_allowClose && e.CloseReason == CloseReason.UserClosing)
        {
            e.Cancel = true;
            return;
        }
        _closing = true;
        _animTimer.Stop();
        _dotsTimer.Stop();
        base.OnFormClosing(e);
    }

    protected override void OnResize(EventArgs e)
    {
        base.OnResize(e);
        if (Width <= 0 || Height <= 0) return;
        using (GraphicsPath path = Theme.Rounded(new Rectangle(0, 0, Width, Height), 18))
        {
            Region old = Region;
            Region = new Region(path);
            if (old != null) old.Dispose();
        }
    }

    protected override CreateParams CreateParams
    {
        get
        {
            CreateParams cp = base.CreateParams;
            cp.ClassStyle |= 0x20000; // CS_DROPSHADOW
            return cp;
        }
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
        Rectangle rect = new Rectangle(0, 0, Width - 1, Height - 1);
        using (GraphicsPath path = Theme.Rounded(rect, 18))
        {
            using (SolidBrush brush = new SolidBrush(Theme.Surface))
                e.Graphics.FillPath(brush, path);

            // 图标背后的淡粉光晕
            using (SolidBrush glow = new SolidBrush(Color.FromArgb(12, Theme.Accent)))
            {
                e.Graphics.FillEllipse(glow, Width / 2 - 88, 22, 176, 176);
            }

            GraphicsState state = e.Graphics.Save();
            e.Graphics.SetClip(path);
            using (LinearGradientBrush gradient = new LinearGradientBrush(
                new Rectangle(0, 0, Math.Max(Width, 1), 4),
                Theme.Accent, Theme.AccentLight, 0f))
            {
                e.Graphics.FillRectangle(gradient, 0, 0, Width, 3);
            }
            e.Graphics.Restore(state);

            using (Pen pen = new Pen(Theme.Line))
                e.Graphics.DrawPath(pen, path);
        }
    }
}

class TrayMenuColors : ProfessionalColorTable
{
    public override Color ToolStripDropDownBackground { get { return Theme.Surface; } }
    public override Color MenuItemSelected { get { return Color.FromArgb(247, 248, 250); } }
    public override Color MenuItemBorder { get { return Color.Transparent; } }
    public override Color MenuBorder { get { return Theme.Line; } }
    public override Color SeparatorDark { get { return Theme.LineSoft; } }
    public override Color SeparatorLight { get { return Theme.Surface; } }
    public override Color ImageMarginGradientBegin { get { return Theme.Surface; } }
    public override Color ImageMarginGradientMiddle { get { return Theme.Surface; } }
    public override Color ImageMarginGradientEnd { get { return Theme.Surface; } }
    public override Color MenuItemSelectedGradientBegin { get { return Color.FromArgb(247, 248, 250); } }
    public override Color MenuItemSelectedGradientEnd { get { return Color.FromArgb(247, 248, 250); } }
}

class TrayMenuRenderer : ToolStripProfessionalRenderer
{
    public TrayMenuRenderer() : base(new TrayMenuColors())
    {
        RoundedEdges = false;
    }

    protected override void OnRenderToolStripBackground(ToolStripRenderEventArgs e)
    {
        using (SolidBrush brush = new SolidBrush(Theme.Surface))
            e.Graphics.FillRectangle(brush, e.AffectedBounds);
    }

    protected override void OnRenderImageMargin(ToolStripRenderEventArgs e)
    {
        using (SolidBrush brush = new SolidBrush(Theme.Surface))
            e.Graphics.FillRectangle(brush, e.AffectedBounds);
    }

    protected override void OnRenderMenuItemBackground(ToolStripItemRenderEventArgs e)
    {
        if (!e.Item.Selected || !e.Item.Enabled) return;
        e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
        bool danger = string.Equals(e.Item.Name, "exit", StringComparison.Ordinal);
        Rectangle bounds = new Rectangle(4, 2, Math.Max(0, e.Item.Width - 8),
            Math.Max(0, e.Item.Height - 4));
        using (GraphicsPath path = Theme.Rounded(bounds, 6))
        using (SolidBrush brush = new SolidBrush(danger
            ? Color.FromArgb(255, 240, 243)
            : Color.FromArgb(247, 248, 250)))
        {
            e.Graphics.FillPath(brush, path);
        }
    }

    protected override void OnRenderItemText(ToolStripItemTextRenderEventArgs e)
    {
        e.TextColor = e.Item.Enabled ? e.Item.ForeColor : Theme.Faint;
        base.OnRenderItemText(e);
    }

    protected override void OnRenderSeparator(ToolStripSeparatorRenderEventArgs e)
    {
        int y = e.Item.Height / 2;
        using (Pen pen = new Pen(Theme.LineSoft))
            e.Graphics.DrawLine(pen, 14, y, e.Item.Width - 14, y);
    }

    protected override void OnRenderToolStripBorder(ToolStripRenderEventArgs e)
    {
        e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
        Rectangle bounds = new Rectangle(1, 1,
            Math.Max(0, e.ToolStrip.Width - 3), Math.Max(0, e.ToolStrip.Height - 3));
        using (GraphicsPath path = Theme.Rounded(bounds, 8))
        using (Pen pen = new Pen(Theme.Line))
        {
            e.Graphics.DrawPath(pen, path);
        }
    }
}

class MenuHeaderHost : ToolStripControlHost
{
    public MenuHeaderHost(Control control) : base(control)
    {
        AutoSize = false;
        Margin = Padding.Empty;
        Padding = Padding.Empty;
    }

    public override bool CanSelect { get { return false; } }

    public override Size GetPreferredSize(Size constrainingSize)
    {
        return Size;
    }
}

class MenuHeaderPanel : Panel
{
    public MenuHeaderPanel(int width, Font titleFont)
    {
        BackColor = Theme.Surface;
        DoubleBuffered = true;
        AutoSize = false;
        Size = new Size(width, 40);

        BrandMark mark = new BrandMark();
        mark.Radius = 7;
        mark.Size = new Size(28, 28);
        mark.Location = new Point(8, 6);
        Controls.Add(mark);

        Label title = new Label();
        title.AutoSize = false;
        title.BackColor = Color.Transparent;
        title.Font = titleFont;
        title.ForeColor = Theme.Text;
        title.Text = "UpComfyUI";
        title.TextAlign = ContentAlignment.MiddleLeft;
        title.Bounds = new Rectangle(42, 0, Math.Max(40, width - 50), 40);
        Controls.Add(title);
    }
}

static class TrayGlyph
{
    public static Image Window(Color color)
    {
        Bitmap bitmap = new Bitmap(16, 16);
        using (Graphics g = Graphics.FromImage(bitmap))
        {
            g.SmoothingMode = SmoothingMode.AntiAlias;
            using (Pen pen = new Pen(color, 1.4f))
            {
                pen.LineJoin = LineJoin.Round;
                using (GraphicsPath path = Theme.Rounded(new Rectangle(2, 3, 12, 10), 3))
                    g.DrawPath(pen, path);
                g.DrawLine(pen, 3, 7, 13, 7);
            }
        }
        return bitmap;
    }

    public static Image Power(Color color)
    {
        Bitmap bitmap = new Bitmap(16, 16);
        using (Graphics graphics = Graphics.FromImage(bitmap))
        {
            graphics.SmoothingMode = SmoothingMode.AntiAlias;
            using (Pen pen = new Pen(color, 1.5f))
            {
                pen.StartCap = LineCap.Round;
                pen.EndCap = LineCap.Round;
                graphics.DrawArc(pen, 3, 3, 10, 10, 300, 300);
                graphics.DrawLine(pen, 8, 2, 8, 7);
            }
        }
        return bitmap;
    }

    // 打开 ComfyUI：外链箭头
    public static Image OpenExternal(Color color)
    {
        Bitmap bitmap = new Bitmap(16, 16);
        using (Graphics g = Graphics.FromImage(bitmap))
        {
            g.SmoothingMode = SmoothingMode.AntiAlias;
            using (Pen pen = new Pen(color, 1.4f))
            {
                pen.LineJoin = LineJoin.Round;
                pen.StartCap = LineCap.Round;
                pen.EndCap = LineCap.Round;
                g.DrawLines(pen, new Point[] {
                    new Point(9, 13), new Point(3, 13), new Point(3, 5), new Point(6, 5) });
                g.DrawLine(pen, 8, 8, 13, 3);
                g.DrawLines(pen, new Point[] {
                    new Point(9, 3), new Point(13, 3), new Point(13, 7) });
            }
        }
        return bitmap;
    }

    // 打开 updream：地球
    public static Image Globe(Color color)
    {
        Bitmap bitmap = new Bitmap(16, 16);
        using (Graphics g = Graphics.FromImage(bitmap))
        {
            g.SmoothingMode = SmoothingMode.AntiAlias;
            using (Pen pen = new Pen(color, 1.3f))
            {
                g.DrawEllipse(pen, 2, 2, 12, 12);
                g.DrawEllipse(pen, 6, 2, 4, 12);
                g.DrawLine(pen, 2, 8, 14, 8);
            }
        }
        return bitmap;
    }

    // 清理显存：星光
    public static Image Sparkle(Color color)
    {
        Bitmap bitmap = new Bitmap(16, 16);
        using (Graphics g = Graphics.FromImage(bitmap))
        {
            g.SmoothingMode = SmoothingMode.AntiAlias;
            using (Pen pen = new Pen(color, 1.3f))
            {
                pen.LineJoin = LineJoin.Round;
                pen.StartCap = LineCap.Round;
                pen.EndCap = LineCap.Round;
                g.DrawLines(pen, new Point[] {
                    new Point(6, 2), new Point(7, 5), new Point(10, 6), new Point(7, 7),
                    new Point(6, 10), new Point(5, 7), new Point(2, 6), new Point(5, 5),
                    new Point(6, 2) });
                g.DrawLine(pen, 12, 9, 12, 13);
                g.DrawLine(pen, 10, 11, 14, 11);
            }
        }
        return bitmap;
    }

    // 本地 LLM：芯片
    public static Image Chip(Color color)
    {
        Bitmap bitmap = new Bitmap(16, 16);
        using (Graphics g = Graphics.FromImage(bitmap))
        {
            g.SmoothingMode = SmoothingMode.AntiAlias;
            using (Pen pen = new Pen(color, 1.3f))
            {
                pen.LineJoin = LineJoin.Round;
                using (GraphicsPath path = Theme.Rounded(new Rectangle(4, 4, 8, 8), 2))
                    g.DrawPath(pen, path);
                g.DrawRectangle(pen, 6, 6, 4, 4);
                g.DrawLine(pen, 6, 2, 6, 4);
                g.DrawLine(pen, 10, 2, 10, 4);
                g.DrawLine(pen, 6, 12, 6, 14);
                g.DrawLine(pen, 10, 12, 10, 14);
                g.DrawLine(pen, 2, 6, 4, 6);
                g.DrawLine(pen, 2, 10, 4, 10);
                g.DrawLine(pen, 12, 6, 14, 6);
                g.DrawLine(pen, 12, 10, 14, 10);
            }
        }
        return bitmap;
    }
}

class TrayMenuItem : ToolStripItem
{
    readonly Image _glyph;
    readonly Action _action;
    readonly bool _danger;

    public TrayMenuItem(string text, Image glyph, Color color, bool danger, Action action)
    {
        Text = text;
        _glyph = glyph;
        _action = action;
        _danger = danger;
        ForeColor = color;
        Font = Theme.Button;
        AutoSize = false;
        Size = new Size(180, 32);
        Margin = Padding.Empty;
    }

    public override bool CanSelect { get { return true; } }

    public override Size GetPreferredSize(Size constrainingSize)
    {
        return new Size(Width, Height);
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
        if (Selected)
        {
            Rectangle bounds = new Rectangle(4, 2, Math.Max(0, Width - 8), Math.Max(0, Height - 4));
            using (GraphicsPath path = Theme.Rounded(bounds, 6))
            using (SolidBrush brush = new SolidBrush(_danger
                ? Color.FromArgb(255, 240, 243)
                : Color.FromArgb(247, 248, 250)))
            {
                e.Graphics.FillPath(brush, path);
            }
        }

        if (_glyph != null)
        {
            int iconY = (Height - 16) / 2;
            e.Graphics.InterpolationMode = InterpolationMode.HighQualityBicubic;
            e.Graphics.DrawImage(_glyph, 10, iconY, 16, 16);
        }

        Color color = Enabled ? ForeColor : Theme.Faint;
        Rectangle textBounds = new Rectangle(34, 0, Math.Max(0, Width - 42), Height);
        TextRenderer.DrawText(e.Graphics, Text, Font, textBounds, color,
            TextFormatFlags.Left | TextFormatFlags.VerticalCenter
            | TextFormatFlags.NoPrefix | TextFormatFlags.EndEllipsis);
    }

    protected override void OnClick(EventArgs e)
    {
        base.OnClick(e);
        if (_action != null) _action();
    }
}

class TrayMenu
{
    public readonly ContextMenuStrip Strip;
    public readonly TrayMenuItem OpenUpdreamItem;
    public readonly TrayMenuItem OpenComfyItem;
    public readonly TrayMenuItem FreeComfyItem;
    public readonly TrayMenuItem FreeLlmItem;
    public readonly TrayMenuItem OpenItem;
    public readonly TrayMenuItem ShareItem;
    public readonly TrayMenuItem RestartItem;
    public readonly TrayMenuItem ExitItem;

    public TrayMenu(Action openUpdream, Action openConsole, Action toggleShare, Action restart,
        Action openComfyUi, Action freeComfy, Action freeLlm, Action exit)
    {
        Strip = new ContextMenuStrip();
        Strip.Font = Theme.Button;
        Strip.BackColor = Theme.Surface;
        Strip.ForeColor = Theme.Text;
        Strip.ShowImageMargin = false;
        Strip.ShowCheckMargin = false;
        Strip.Renderer = new TrayMenuRenderer();
        Strip.DropShadowEnabled = true;

        string[] labels = {
            "打开updream", "打开ComfyUI", "清理ComfyUI显存占用",
            "清理本地LLM显存占用", "打开控制台", "开启共享算力", "重新启动", "退出 UpComfyUI"
        };
        Font headerFont = new Font(Theme.Button, FontStyle.Bold);
        int longest = 0;
        foreach (string label in labels)
        {
            int measured = TextRenderer.MeasureText(label, Theme.Button).Width;
            if (measured > longest) longest = measured;
        }
        int titleWidth = TextRenderer.MeasureText("UpComfyUI", headerFont).Width;
        int width = Math.Max(34 + longest + 8, 42 + titleWidth + 8);

        MenuHeaderHost header = new MenuHeaderHost(new MenuHeaderPanel(width, headerFont));
        header.Size = new Size(width, 40);
        Strip.Items.Add(header);
        Strip.Items.Add(new ToolStripSeparator());

        OpenUpdreamItem = AddItem("打开updream", TrayGlyph.Globe(Theme.Muted),
            Theme.Text, false, openUpdream, width);
        OpenComfyItem = AddItem("打开ComfyUI", TrayGlyph.OpenExternal(Theme.Muted),
            Theme.Text, false, openComfyUi, width);
        FreeComfyItem = AddItem("清理ComfyUI显存占用", TrayGlyph.Sparkle(Theme.Muted),
            Theme.Text, false, freeComfy, width);
        FreeLlmItem = AddItem("清理本地LLM显存占用", TrayGlyph.Chip(Theme.Muted),
            Theme.Text, false, freeLlm, width);
        Strip.Items.Add(new ToolStripSeparator());

        OpenItem = AddItem("打开控制台", TrayGlyph.Window(Theme.Muted),
            Theme.Text, false, openConsole, width);
        ShareItem = AddItem("开启共享算力", TrayGlyph.Chip(Theme.Muted),
            Theme.Text, false, toggleShare, width);
        RestartItem = AddItem("重新启动", TrayGlyph.Power(Theme.Muted),
            Theme.Text, false, restart, width);
        ExitItem = AddItem("退出 UpComfyUI", TrayGlyph.Power(Theme.RedText),
            Theme.RedText, true, exit, width);

        // ContextMenuStrip 内部固定保留 8px 左、1px 右内边距和 27px 箭头槽，
        // Padding 无法覆盖；固定外框尺寸，让悬停块左右留白对称。
        int contentHeight = 0;
        foreach (ToolStripItem item in Strip.Items) contentHeight += item.Height;
        Strip.AutoSize = false;
        Strip.MinimumSize = new Size(width + 16, contentHeight + 4);
        Strip.MaximumSize = new Size(width + 16, contentHeight + 4);
        Strip.Size = new Size(width + 16, contentHeight + 4);

        Strip.Opened += delegate { ApplyRoundedRegion(); };
        Strip.SizeChanged += delegate
        {
            if (Strip.Visible) ApplyRoundedRegion();
        };
    }

    TrayMenuItem AddItem(string text, Image glyph, Color color, bool danger,
        Action action, int width)
    {
        TrayMenuItem item = new TrayMenuItem(text, glyph, color, danger, action);
        item.Size = new Size(width, 32);
        Strip.Items.Add(item);
        return item;
    }

    void ApplyRoundedRegion()
    {
        if (Strip.Width <= 0 || Strip.Height <= 0) return;
        using (GraphicsPath path = Theme.Rounded(
            new Rectangle(0, 0, Strip.Width, Strip.Height), 8))
        {
            Region old = Strip.Region;
            Strip.Region = new Region(path);
            if (old != null) old.Dispose();
        }
    }
}

class TrayApplicationContext : ApplicationContext
{
    readonly NotifyIcon _tray;
    readonly Icon _icon;
    readonly System.Windows.Forms.Timer _exitTimer;
    readonly System.Windows.Forms.Timer _uiTimer;
    readonly TrayMenuItem _openUpdreamItem;
    readonly TrayMenuItem _openComfyItem;
    readonly TrayMenuItem _freeComfyItem;
    readonly TrayMenuItem _freeLlmItem;
    readonly TrayMenuItem _openItem;
    readonly TrayMenuItem _shareItem;
    readonly TrayMenuItem _restartItem;
    readonly TrayMenuItem _exitItem;
    readonly System.Collections.Concurrent.ConcurrentQueue<Action> _uiQueue =
        new System.Collections.Concurrent.ConcurrentQueue<Action>();

    volatile bool _stopped;
    volatile bool _shareBusy;
    bool _exiting;
    bool _trayDisposed;

    public TrayApplicationContext()
    {
        _icon = LoadTrayIcon();

        TrayMenu menu = new TrayMenu(OpenUpdream, OpenConsole, ToggleShare, Restart,
            OpenComfyUi, FreeComfyMemory, FreeLlmMemory, BeginExit);
        _openUpdreamItem = menu.OpenUpdreamItem;
        _openComfyItem = menu.OpenComfyItem;
        _freeComfyItem = menu.FreeComfyItem;
        _freeLlmItem = menu.FreeLlmItem;
        _openItem = menu.OpenItem;
        _shareItem = menu.ShareItem;
        _restartItem = menu.RestartItem;
        _exitItem = menu.ExitItem;

        _tray = new NotifyIcon();
        _tray.Icon = _icon;
        _tray.Text = "UpComfyUI · 创作控制台";
        _tray.ContextMenuStrip = menu.Strip;
        _tray.Visible = true;
        menu.Strip.Opened += delegate { RefreshShareState(); };
        RefreshShareState();
        _tray.MouseClick += delegate(object sender, MouseEventArgs e)
        {
            if (e.Button == MouseButtons.Left && e.Clicks == 1) OpenConsole();
        };

        // 后台线程的结果先入队，由 UI 定时器统一显示气泡
        _uiTimer = new System.Windows.Forms.Timer();
        _uiTimer.Interval = 150;
        _uiTimer.Tick += delegate
        {
            Action action;
            while (_uiQueue.TryDequeue(out action))
            {
                try { action(); }
                catch { }
            }
        };
        _uiTimer.Start();

        _exitTimer = new System.Windows.Forms.Timer();
        _exitTimer.Interval = 250;
        _exitTimer.Tick += delegate
        {
            if (!_stopped) return;
            _exitTimer.Stop();
            DisposeTray();
            ExitThread();
        };
        _exitTimer.Start();
    }

    static Icon LoadTrayIcon()
    {
        try
        {
            string path = Path.Combine(Program.AppRoot,
                @"updream_admin\static\favicon-portal.ico");
            if (File.Exists(path)) return new Icon(path);
        }
        catch { }
        return (Icon)SystemIcons.Application.Clone();
    }

    void Post(Action action)
    {
        if (action != null) _uiQueue.Enqueue(action);
    }

    void ShowTip(string title, string text, ToolTipIcon icon)
    {
        if (_trayDisposed) return;
        _tray.BalloonTipTitle = title;
        _tray.BalloonTipText = text;
        _tray.BalloonTipIcon = icon;
        _tray.ShowBalloonTip(3000);
    }

    void ShowTipLater(string title, string text, ToolTipIcon icon)
    {
        Post(delegate { ShowTip(title, text, icon); });
    }

    void OpenUpdream()
    {
        if (_exiting) return;
        Program.OpenUrl("https://www.updream.cn/projects");
    }

    void OpenConsole()
    {
        if (_exiting) return;
        if (!Program.AdminHealthy(1200))
        {
            ShowTipLater("控制台未运行", "请重新运行 UpComfyUI.exe。", ToolTipIcon.Warning);
            return;
        }
        Program.OpenUrl(Program.AdminUrl);
    }

    void RefreshShareState()
    {
        if (_exiting || _shareBusy) return;
        ThreadPool.QueueUserWorkItem(delegate
        {
            string json = Program.HttpGet(Program.AdminApi + "/p2p/status", 2500);
            if (json == null) return;
            bool on = Program.JsonBool(json, "running") && Program.JsonBool(json, "share_compute");
            Post(delegate
            {
                if (_exiting || _shareBusy) return;
                _shareItem.Text = on ? "关闭共享算力" : "开启共享算力";
            });
        });
    }

    void ToggleShare()
    {
        if (_exiting || _shareBusy) return;
        _shareBusy = true;
        string fallback = _shareItem.Text;
        _shareItem.Enabled = false;
        _shareItem.Text = "正在切换共享算力…";
        ThreadPool.QueueUserWorkItem(delegate
        {
            string json = Program.HttpGet(Program.AdminApi + "/p2p/status", 4000);
            if (json == null)
            {
                Post(delegate
                {
                    _shareBusy = false;
                    _shareItem.Enabled = true;
                    _shareItem.Text = fallback;
                    ShowTip("控制台未运行", "请重新运行 UpComfyUI.exe。", ToolTipIcon.Warning);
                });
                return;
            }
            bool running = Program.JsonBool(json, "running");
            bool sharing = Program.JsonBool(json, "share_compute");
            bool turnOff = running && sharing;
            string result = null;
            string error = "";
            try
            {
                result = Program.HttpPost(Program.AdminApi
                    + (turnOff ? "/p2p/quick-stop" : "/p2p/quick-start"), "{}", 30000);
            }
            catch (Exception ex)
            {
                error = ex.Message;
            }
            Post(delegate
            {
                _shareBusy = false;
                _shareItem.Enabled = true;
                if (string.IsNullOrEmpty(result))
                {
                    _shareItem.Text = fallback;
                    ShowTip("共享算力切换失败",
                        string.IsNullOrEmpty(error) ? "控制台未响应，请稍后重试。" : error,
                        ToolTipIcon.Error);
                    return;
                }
                bool on = Program.JsonBool(result, "running")
                    && Program.JsonBool(result, "share_compute");
                _shareItem.Text = on ? "关闭共享算力" : "开启共享算力";
                ShowTip("共享算力",
                    on ? "已开启，同房间的伙伴可以发现并使用本机算力。"
                       : "已关闭，本机不再接收共享任务。",
                    ToolTipIcon.Info);
            });
        });
    }

    void Restart()
    {
        if (_exiting) return;
        _exiting = true;
        _openUpdreamItem.Enabled = false;
        _openComfyItem.Enabled = false;
        _freeComfyItem.Enabled = false;
        _freeLlmItem.Enabled = false;
        _openItem.Enabled = false;
        _shareItem.Enabled = false;
        _restartItem.Enabled = false;
        _restartItem.Text = "正在重新启动…";
        _exitItem.Enabled = false;
        _tray.Text = "UpComfyUI · 正在重新启动";
        ShowTipLater("重新启动", "正在关闭全部服务，随后将自动重新启动 UpComfyUI…", ToolTipIcon.Info);
        Thread worker = new Thread(delegate()
        {
            // 先挂一个等待脚本：当前进程退出后再拉起新实例，避免单实例锁冲突
            Program.ScheduleRelaunch();
            try
            {
                Program.HttpPost(Program.AdminApi + "/process/stop-all", "{}", 120000);
            }
            catch { }
            try { Program.WaitAdminDown(12000); }
            catch { }
            _stopped = true;
        });
        worker.IsBackground = true;
        worker.Start();
    }

    void OpenComfyUi()
    {
        if (_exiting) return;
        ThreadPool.QueueUserWorkItem(delegate
        {
            string json = Program.HttpGet(Program.AdminApi + "/system/comfyui", 3000);
            if (json == null)
            {
                ShowTipLater("控制台未运行", "请重新运行 UpComfyUI.exe。", ToolTipIcon.Warning);
                return;
            }
            string url = Program.JsonString(json, "url");
            if (url == "")
            {
                string error = Program.JsonString(json, "error");
                if (error == "") error = "未配置 ComfyUI 地址，请在控制台设置。";
                ShowTipLater("无法打开 ComfyUI", error, ToolTipIcon.Warning);
                return;
            }
            Program.OpenUrl(url);
            string running = Program.JsonString(json, "running");
            if (string.Equals(running, "true", StringComparison.OrdinalIgnoreCase))
                ShowTipLater("ComfyUI", "已在浏览器中打开。", ToolTipIcon.Info);
            else
                ShowTipLater("ComfyUI 未运行", "已打开地址，启动完成后刷新页面即可。",
                    ToolTipIcon.Info);
        });
    }

    void FreeComfyMemory()
    {
        if (_exiting) return;
        ThreadPool.QueueUserWorkItem(delegate
        {
            try
            {
                string json = Program.HttpPost(
                    Program.AdminApi + "/system/comfyui/free-memory", "{}", 20000);
                string error = Program.JsonString(json, "error");
                if (json != null && error == "")
                {
                    string message = Program.JsonString(json, "message");
                    if (message == "") message = "ComfyUI 显存已清理";
                    ShowTipLater("清理ComfyUI显存占用", message, ToolTipIcon.Info);
                }
                else
                {
                    if (error == "") error = "控制台未运行";
                    ShowTipLater("清理ComfyUI显存占用", error, ToolTipIcon.Warning);
                }
            }
            catch
            {
                ShowTipLater("清理ComfyUI显存占用", "控制台未运行", ToolTipIcon.Warning);
            }
        });
    }

    void FreeLlmMemory()
    {
        if (_exiting) return;
        ThreadPool.QueueUserWorkItem(delegate
        {
            try
            {
                string json = Program.HttpPost(
                    Program.AdminApi + "/system/llm/free-memory", "{}", 90000);
                string error = Program.JsonString(json, "error");
                if (json != null && error == "")
                {
                    string message = Program.JsonString(json, "message");
                    if (message == "") message = "本地 LLM 显存已清理";
                    ShowTipLater("清理本地LLM显存占用", message, ToolTipIcon.Info);
                }
                else
                {
                    if (error == "") error = "控制台未运行";
                    ShowTipLater("清理本地LLM显存占用", error, ToolTipIcon.Warning);
                }
            }
            catch
            {
                ShowTipLater("清理本地LLM显存占用", "控制台未运行", ToolTipIcon.Warning);
            }
        });
    }

    void BeginExit()
    {
        if (_exiting) return;
        _exiting = true;
        _openUpdreamItem.Enabled = false;
        _openComfyItem.Enabled = false;
        _freeComfyItem.Enabled = false;
        _freeLlmItem.Enabled = false;
        _openItem.Enabled = false;
        _shareItem.Enabled = false;
        _restartItem.Enabled = false;
        _exitItem.Enabled = false;
        _exitItem.Text = "正在退出…";
        _tray.Text = "UpComfyUI · 正在退出";
        Thread worker = new Thread(delegate()
        {
            try
            {
                Program.HttpPost(Program.AdminApi + "/process/stop-all", "{}", 120000);
            }
            catch { }
            try { Program.WaitAdminDown(12000); }
            catch { }
            _stopped = true;
        });
        worker.IsBackground = true;
        worker.Start();
    }

    void DisposeTray()
    {
        if (_trayDisposed) return;
        _trayDisposed = true;
        try { _uiTimer.Stop(); }
        catch { }
        try { _exitTimer.Stop(); }
        catch { }
        try
        {
            _tray.Visible = false;
            _tray.Dispose();
        }
        catch { }
        try { _icon.Dispose(); }
        catch { }
    }

    protected override void ExitThreadCore()
    {
        try { _exitTimer.Stop(); }
        catch { }
        DisposeTray();
        base.ExitThreadCore();
    }
}

class PathCard : Control
{
    public string Caption = "";
    public string Value = "";
    public Color DotColor = Theme.Green;

    public PathCard()
    {
        SetStyle(ControlStyles.UserPaint
            | ControlStyles.AllPaintingInWmPaint
            | ControlStyles.OptimizedDoubleBuffer
            | ControlStyles.ResizeRedraw, true);
        BackColor = Theme.Surface;
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
        Rectangle rect = new Rectangle(0, 0, Width - 1, Height - 1);
        using (GraphicsPath path = Theme.Rounded(rect, 10))
        {
            using (SolidBrush brush = new SolidBrush(Theme.Card))
                e.Graphics.FillPath(brush, path);
            using (Pen pen = new Pen(Theme.LineSoft))
                e.Graphics.DrawPath(pen, path);
        }
        using (SolidBrush brush = new SolidBrush(DotColor))
        {
            e.Graphics.FillEllipse(brush, 14, 15, 8, 8);
        }
        TextRenderer.DrawText(e.Graphics, Caption, Theme.Small,
            new Rectangle(30, 8, Width - 44, 18), Theme.Faint,
            TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPrefix);
        TextRenderer.DrawText(e.Graphics, Value, Theme.Path,
            new Rectangle(14, 27, Width - 28, 26), Theme.Text,
            TextFormatFlags.Left | TextFormatFlags.VerticalCenter
            | TextFormatFlags.EndEllipsis | TextFormatFlags.NoPrefix);
    }
}

class InfoNote : Control
{
    public string NoteText = "";

    public InfoNote()
    {
        SetStyle(ControlStyles.UserPaint
            | ControlStyles.AllPaintingInWmPaint
            | ControlStyles.OptimizedDoubleBuffer
            | ControlStyles.ResizeRedraw, true);
        BackColor = Theme.Surface;
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
        Rectangle rect = new Rectangle(0, 0, Width - 1, Height - 1);
        using (GraphicsPath path = Theme.Rounded(rect, 10))
        {
            using (SolidBrush brush = new SolidBrush(Color.FromArgb(20, Theme.Amber)))
                e.Graphics.FillPath(brush, path);
            using (Pen pen = new Pen(Color.FromArgb(80, Theme.Amber)))
                e.Graphics.DrawPath(pen, path);
        }
        using (SolidBrush brush = new SolidBrush(Color.FromArgb(32, Theme.Amber)))
        {
            e.Graphics.FillEllipse(brush, 14, 16, 16, 16);
        }
        TextRenderer.DrawText(e.Graphics, "!", new Font("Segoe UI", 8.5F, FontStyle.Bold),
            new Rectangle(14, 16, 16, 16), Theme.Amber,
            TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);
        TextRenderer.DrawText(e.Graphics, NoteText, Theme.Small,
            new Rectangle(40, 8, Width - 54, Height - 16), Theme.Muted,
            TextFormatFlags.Left | TextFormatFlags.VerticalCenter
            | TextFormatFlags.WordBreak | TextFormatFlags.NoPrefix);
    }
}

class WarningBadge : Control
{
    readonly Color _fore;
    readonly Color _back;

    public WarningBadge(Color fore, Color back)
    {
        _fore = fore;
        _back = back;
        SetStyle(ControlStyles.UserPaint
            | ControlStyles.AllPaintingInWmPaint
            | ControlStyles.OptimizedDoubleBuffer, true);
        BackColor = Theme.Surface;
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
        Rectangle rect = new Rectangle(0, 0, Width - 1, Height - 1);
        using (SolidBrush brush = new SolidBrush(_back))
            e.Graphics.FillEllipse(brush, rect);
        TextRenderer.DrawText(e.Graphics, "!", Theme.Glyph, rect, _fore,
            TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);
    }
}

class InstanceConflictDialog : StyledDialog
{
    public string Action = "cancel";

    readonly PathCard _runningCard;
    readonly PathCard _currentCard;
    readonly Label _status;
    readonly RoundButton _cancelBtn;
    readonly RoundButton _openBtn;
    readonly RoundButton _restartBtn;
    readonly System.Windows.Forms.Timer _dotsTimer;

    bool _busy;
    bool _allowClose;
    string _busyText = "";
    int _dots;

    public InstanceConflictDialog(string runningRoot, string currentRoot)
        : base("本地网关控制台 · 实例管理")
    {
        ClientSize = new Size(640, 454);
        Text = "UpComfyUI";

        WarningBadge badge = new WarningBadge(Theme.Amber, Color.FromArgb(255, 244, 230));
        badge.Bounds = new Rectangle(24, 90, 40, 40);
        Controls.Add(badge);

        Controls.Add(MakeLabel("检测到另一个实例正在运行", Theme.H1, Theme.Text,
            new Rectangle(74, 88, 540, 26)));
        Controls.Add(MakeLabel(
            "端口 8010 已被占用。可直接打开该实例，或终止它并在当前目录重新启动。",
            Theme.Body, Theme.Muted, new Rectangle(74, 115, 540, 20)));

        _runningCard = new PathCard();
        _runningCard.Caption = "正在运行的实例";
        _runningCard.Value = runningRoot;
        _runningCard.DotColor = Theme.Green;
        _runningCard.Bounds = new Rectangle(24, 146, 592, 62);
        Controls.Add(_runningCard);

        _currentCard = new PathCard();
        _currentCard.Caption = "当前程序目录";
        _currentCard.Value = currentRoot;
        _currentCard.DotColor = Theme.Accent;
        _currentCard.Bounds = new Rectangle(24, 216, 592, 62);
        Controls.Add(_currentCard);

        InfoNote note = new InfoNote();
        note.NoteText = "终止实例会先停止该目录下所有业务端口与 ComfyUI，然后由当前目录重新启动；正在运行的任务会被中断。";
        note.Bounds = new Rectangle(24, 290, 592, 48);
        Controls.Add(note);

        _status = MakeLabel("", Theme.Small, Theme.Muted,
            new Rectangle(24, 344, 592, 40));
        Controls.Add(_status);

        _restartBtn = new RoundButton();
        _restartBtn.StyleKind = RoundButton.Kind.Primary;
        _restartBtn.Font = Theme.ButtonStrong;
        _restartBtn.Text = "终止实例重新运行";
        _restartBtn.Size = new Size(160, 36);
        _restartBtn.Location = new Point(ClientSize.Width - 24 - 160, 392);
        _restartBtn.Click += delegate { StartRestart(); };
        Controls.Add(_restartBtn);

        _openBtn = new RoundButton();
        _openBtn.StyleKind = RoundButton.Kind.Soft;
        _openBtn.Text = "打开已启动实例";
        _openBtn.Size = new Size(132, 36);
        _openBtn.Location = new Point(_restartBtn.Left - 12 - 132, 392);
        _openBtn.Click += delegate
        {
            Action = "open";
            Close();
        };
        Controls.Add(_openBtn);

        _cancelBtn = new RoundButton();
        _cancelBtn.StyleKind = RoundButton.Kind.Ghost;
        _cancelBtn.Text = "取消";
        _cancelBtn.Size = new Size(72, 36);
        _cancelBtn.Location = new Point(_openBtn.Left - 10 - 72, 392);
        _cancelBtn.Click += delegate
        {
            Action = "cancel";
            Close();
        };
        Controls.Add(_cancelBtn);

        AcceptButton = _openBtn;
        CancelButton = _cancelBtn;
        ActiveControl = _openBtn;

        _dotsTimer = new System.Windows.Forms.Timer();
        _dotsTimer.Interval = 420;
        _dotsTimer.Tick += delegate
        {
            _dots = (_dots + 1) % 4;
            _status.Text = _busyText + new string('.', _dots);
        };

        KeyDown += delegate(object sender, KeyEventArgs e)
        {
            if (e.KeyCode == Keys.Escape && !_busy)
            {
                Action = "cancel";
                Close();
            }
        };
    }

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        if (_busy && !_allowClose && e.CloseReason == CloseReason.UserClosing)
        {
            e.Cancel = true;
            return;
        }
        base.OnFormClosing(e);
    }

    void StartRestart()
    {
        _restartBtn.Enabled = false;
        _restartBtn.Text = "正在终止…";
        SetBusy(true, "正在停止旧实例的端口与 ComfyUI");
        Thread worker = new Thread(delegate()
        {
            try
            {
                try
                {
                    Program.HttpPost(
                        "http://127.0.0.1:8010/api/v2/process/stop-all", "{}", 180000);
                }
                catch
                {
                    // 旧实例可能在写响应前就关闭连接，以 8010 是否退出为准
                }
                SetStatus("旧实例正在关闭，等待 8010 释放");
                if (!Program.WaitAdminDown(30000))
                {
                    throw new TimeoutException(
                        "旧实例未在预期时间内退出。请打开旧实例，在「运行状态」点击「终止服务」后重试。");
                }
                SetStatus("旧实例已停止，正在启动当前目录");
                Thread.Sleep(600);
                BeginInvoke(new MethodInvoker(delegate
                {
                    _allowClose = true;
                    _busy = false;
                    Action = "restart";
                    Close();
                }));
            }
            catch (Exception ex)
            {
                BeginInvoke(new MethodInvoker(delegate
                {
                    SetBusy(false, "操作失败：" + ex.Message, true);
                    _restartBtn.Text = "重试终止并运行";
                }));
            }
        });
        worker.IsBackground = true;
        worker.Start();
    }

    void SetStatus(string text)
    {
        if (InvokeRequired)
        {
            BeginInvoke(new MethodInvoker(delegate { SetStatus(text); }));
            return;
        }
        _busyText = text;
        _dots = 0;
        _status.Text = text;
    }

    void SetBusy(bool busy, string message)
    {
        SetBusy(busy, message, false);
    }

    void SetBusy(bool busy, string message, bool error)
    {
        _busy = busy;
        _openBtn.Enabled = !busy;
        _restartBtn.Enabled = !busy;
        _cancelBtn.Enabled = !busy;
        CloseGlyph.Enabled = !busy;
        _status.ForeColor = error ? Theme.RedText : Theme.Muted;
        _busyText = message;
        _dots = 0;
        _status.Text = message;
        if (busy) _dotsTimer.Start();
        else _dotsTimer.Stop();
    }
}

class StyledMessageDialog : StyledDialog
{
    public StyledMessageDialog(string subtitle, string heading, string message, bool error)
        : base(subtitle)
    {
        ClientSize = new Size(500, 252);
        Text = "UpComfyUI";

        WarningBadge badge = new WarningBadge(
            error ? Theme.RedText : Theme.Amber,
            error ? Color.FromArgb(254, 241, 242) : Color.FromArgb(255, 244, 230));
        badge.Bounds = new Rectangle(24, 92, 40, 40);
        Controls.Add(badge);

        Controls.Add(MakeLabel(heading, Theme.H1, Theme.Text,
            new Rectangle(74, 90, 402, 26)));
        Controls.Add(MakeLabel(message, Theme.Body, Theme.Muted,
            new Rectangle(74, 117, 402, 74)));

        RoundButton ok = new RoundButton();
        ok.StyleKind = RoundButton.Kind.Primary;
        ok.Font = Theme.ButtonStrong;
        ok.Text = "确定";
        ok.Size = new Size(92, 36);
        ok.Location = new Point(ClientSize.Width - 24 - 92, 188);
        ok.Click += delegate { Close(); };
        Controls.Add(ok);

        AcceptButton = ok;
        ActiveControl = ok;

        KeyDown += delegate(object sender, KeyEventArgs e)
        {
            if (e.KeyCode == Keys.Escape) Close();
        };
    }

    public static void Show(string subtitle, string heading, string message, bool error)
    {
        using (StyledMessageDialog dialog = new StyledMessageDialog(subtitle, heading, message, error))
        {
            Application.Run(dialog);
        }
    }
}
