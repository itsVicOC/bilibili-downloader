// BiliFlow pixel-mascot startup splash (V2).
// A tiny standalone Win32 layered window so the animation never shares a
// message loop or GIL with the Python/Qt main window.  Built with the
// .NET Framework csc.exe (C# 5 compatible) and System.Drawing only.

using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Drawing.Text;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

static class BiliFlowSplash
{
    const int WM_DESTROY = 0x0002;
    const int WM_CLOSE = 0x0010;
    const int WM_TIMER = 0x0113;
    const int WM_APP_CLOSE = 0x8001;
    const int SW_SHOWNOACTIVATE = 4;
    const int ULW_ALPHA = 2;
    const int SPI_GETANIMATION = 0x0048;
    const int FADE_MS = 125;
    const int ANIM_MS = 30;

    static IntPtr _hwnd;
    static Renderer _renderer;
    static IntPtr _screenDc;
    static IntPtr _memDc;
    static IntPtr _dibBits;
    static IntPtr _dibBitmap;
    static IntPtr _oldBitmap;
    static int _width;
    static int _height;
    static int _x;
    static int _y;
    static bool _animations;
    static bool _closing;
    static bool _destroyed;
    static Stopwatch _clock;
    static Stopwatch _fadeClock;
    static WndProcDelegate _wndProc;

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct WNDCLASSEX
    {
        public uint cbSize;
        public uint style;
        public WndProcDelegate lpfnWndProc;
        public int cbClsExtra;
        public int cbWndExtra;
        public IntPtr hInstance;
        public IntPtr hIcon;
        public IntPtr hCursor;
        public IntPtr hbrBackground;
        public string lpszMenuName;
        public string lpszClassName;
        public IntPtr hIconSm;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct POINT
    {
        public int x;
        public int y;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct SIZE
    {
        public int cx;
        public int cy;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct BLENDFUNCTION
    {
        public byte BlendOp;
        public byte BlendFlags;
        public byte SourceConstantAlpha;
        public byte AlphaFormat;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct BITMAPINFOHEADER
    {
        public uint biSize;
        public int biWidth;
        public int biHeight;
        public ushort biPlanes;
        public ushort biBitCount;
        public uint biCompression;
        public uint biSizeImage;
        public int biXPelsPerMeter;
        public int biYPelsPerMeter;
        public uint biClrUsed;
        public uint biClrImportant;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct MSG
    {
        public IntPtr hwnd;
        public uint message;
        public IntPtr wParam;
        public IntPtr lParam;
        public uint time;
        public POINT pt;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct ANIMATIONINFO
    {
        public uint cbSize;
        public int iMinAnimate;
    }

    delegate IntPtr WndProcDelegate(IntPtr hwnd, uint msg, IntPtr wParam, IntPtr lParam);

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern ushort RegisterClassEx(ref WNDCLASSEX value);

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern IntPtr CreateWindowEx(int exStyle, string className, string windowName,
        int style, int x, int y, int w, int h, IntPtr parent, IntPtr menu, IntPtr instance, IntPtr param);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern IntPtr DefWindowProc(IntPtr hwnd, uint msg, IntPtr wParam, IntPtr lParam);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern bool GetMessage(out MSG msg, IntPtr hwnd, uint min, uint max);

    [DllImport("user32.dll")]
    static extern bool TranslateMessage(ref MSG msg);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern IntPtr DispatchMessage(ref MSG msg);

    [DllImport("user32.dll")]
    static extern void PostQuitMessage(int code);

    [DllImport("user32.dll")]
    static extern bool ShowWindow(IntPtr hwnd, int command);

    [DllImport("user32.dll")]
    static extern bool DestroyWindow(IntPtr hwnd);

    [DllImport("user32.dll", SetLastError = true)]
    static extern IntPtr SetTimer(IntPtr hwnd, UIntPtr id, uint elapse, IntPtr callback);

    [DllImport("user32.dll")]
    static extern bool KillTimer(IntPtr hwnd, UIntPtr id);

    [DllImport("user32.dll")]
    static extern bool PostMessage(IntPtr hwnd, uint msg, IntPtr wParam, IntPtr lParam);

    [DllImport("user32.dll")]
    static extern IntPtr GetDC(IntPtr hwnd);

    [DllImport("user32.dll")]
    static extern int ReleaseDC(IntPtr hwnd, IntPtr dc);

    [DllImport("user32.dll", SetLastError = true)]
    static extern bool UpdateLayeredWindow(IntPtr hwnd, IntPtr hdcDst, ref POINT pptDst,
        ref SIZE size, IntPtr hdcSrc, ref POINT pptSrc, int colorKey,
        ref BLENDFUNCTION blend, int flags);

    [DllImport("user32.dll")]
    static extern bool SystemParametersInfo(uint action, uint param, ref ANIMATIONINFO info, uint winIni);

    [DllImport("user32.dll", SetLastError = true)]
    static extern bool SetProcessDpiAwarenessContext(IntPtr value);

    [DllImport("user32.dll")]
    static extern bool SetProcessDPIAware();

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern IntPtr GetModuleHandle(string name);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern IntPtr OpenEvent(uint access, bool inherit, string name);

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern IntPtr OpenProcess(uint access, bool inherit, int pid);

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern uint WaitForMultipleObjects(uint count, IntPtr[] handles, bool waitAll, uint milliseconds);

    [DllImport("kernel32.dll")]
    static extern bool CloseHandle(IntPtr handle);

    [DllImport("kernel32.dll", EntryPoint = "RtlMoveMemory")]
    static extern void CopyMemory(IntPtr destination, IntPtr source, UIntPtr length);

    [DllImport("gdi32.dll")]
    static extern IntPtr CreateCompatibleDC(IntPtr dc);

    [DllImport("gdi32.dll")]
    static extern bool DeleteDC(IntPtr dc);

    [DllImport("gdi32.dll")]
    static extern IntPtr CreateDIBSection(IntPtr dc, ref BITMAPINFOHEADER header, uint usage,
        out IntPtr bits, IntPtr section, uint offset);

    [DllImport("gdi32.dll")]
    static extern IntPtr SelectObject(IntPtr dc, IntPtr obj);

    [DllImport("gdi32.dll")]
    static extern bool DeleteObject(IntPtr obj);

    static string Arg(string[] args, string name, string fallback)
    {
        for (int i = 0; i + 1 < args.Length; i++)
        {
            if (args[i] == name) return args[i + 1];
        }
        return fallback;
    }

    static void EnableDpiAwareness()
    {
        try
        {
            if (SetProcessDpiAwarenessContext(new IntPtr(-4))) return;
        }
        catch (EntryPointNotFoundException)
        {
        }
        try
        {
            SetProcessDPIAware();
        }
        catch (Exception)
        {
        }
    }

    static bool AnimationsEnabled()
    {
        try
        {
            ANIMATIONINFO info = new ANIMATIONINFO();
            info.cbSize = (uint)Marshal.SizeOf(typeof(ANIMATIONINFO));
            if (SystemParametersInfo(SPI_GETANIMATION, info.cbSize, ref info, 0))
            {
                return info.iMinAnimate != 0;
            }
        }
        catch (Exception)
        {
        }
        return true;
    }

    static void Present(byte alpha)
    {
        BLENDFUNCTION blend = new BLENDFUNCTION();
        blend.BlendOp = 0;
        blend.BlendFlags = 0;
        blend.SourceConstantAlpha = alpha;
        blend.AlphaFormat = 1;
        POINT dst = new POINT();
        dst.x = _x;
        dst.y = _y;
        SIZE size = new SIZE();
        size.cx = _width;
        size.cy = _height;
        POINT src = new POINT();
        src.x = 0;
        src.y = 0;
        UpdateLayeredWindow(_hwnd, _screenDc, ref dst, ref size, _memDc, ref src, 0, ref blend, ULW_ALPHA);
    }

    static void CopyFrame(Bitmap frame)
    {
        BitmapData data = frame.LockBits(new Rectangle(0, 0, _width, _height), ImageLockMode.ReadOnly, PixelFormat.Format32bppPArgb);
        try
        {
            for (int y = 0; y < _height; y++)
            {
                IntPtr source = new IntPtr(data.Scan0.ToInt64() + (long)y * data.Stride);
                IntPtr target = new IntPtr(_dibBits.ToInt64() + (long)y * _width * 4);
                CopyMemory(target, source, (UIntPtr)(_width * 4));
            }
        }
        finally
        {
            frame.UnlockBits(data);
        }
    }

    static void AnimationTick()
    {
        if (_renderer == null || _closing || _destroyed) return;
        double nowMs = _clock.Elapsed.TotalMilliseconds;
        Bitmap frame = _renderer.Compose(nowMs / 1000.0);
        CopyFrame(frame);
        Present(255);
    }

    static void StartFade()
    {
        if (_closing) return;
        if (!_animations)
        {
            DestroyWindow(_hwnd);
            return;
        }
        _closing = true;
        KillTimer(_hwnd, new UIntPtr(1));
        _fadeClock = Stopwatch.StartNew();
        if (SetTimer(_hwnd, new UIntPtr(2), 15, IntPtr.Zero) == IntPtr.Zero) DestroyWindow(_hwnd);
    }

    static void FadeTick()
    {
        if (_fadeClock == null) return;
        double elapsed = _fadeClock.Elapsed.TotalMilliseconds;
        if (elapsed >= FADE_MS)
        {
            DestroyWindow(_hwnd);
            return;
        }
        int alpha = (int)Math.Round(255.0 * (1.0 - elapsed / FADE_MS));
        if (alpha < 0) alpha = 0;
        if (alpha > 255) alpha = 255;
        Present((byte)alpha);
    }

    static IntPtr WndProc(IntPtr hwnd, uint msg, IntPtr wParam, IntPtr lParam)
    {
        try
        {
            if (msg == WM_TIMER)
            {
                ulong id = (ulong)wParam.ToInt64();
                if (id == 1) AnimationTick();
                else if (id == 2) FadeTick();
                return IntPtr.Zero;
            }
            if (msg == WM_APP_CLOSE)
            {
                StartFade();
                return IntPtr.Zero;
            }
            if (msg == WM_CLOSE)
            {
                DestroyWindow(hwnd);
                return IntPtr.Zero;
            }
            if (msg == WM_DESTROY)
            {
                _destroyed = true;
                KillTimer(hwnd, new UIntPtr(1));
                KillTimer(hwnd, new UIntPtr(2));
                PostQuitMessage(0);
                return IntPtr.Zero;
            }
        }
        catch (Exception)
        {
        }
        return DefWindowProc(hwnd, msg, wParam, lParam);
    }

    static void WaitForClose(string eventName, int parentPid)
    {
        IntPtr eventHandle = OpenEvent(0x00100000, false, eventName);
        IntPtr parentHandle = OpenProcess(0x00100000, false, parentPid);
        if (eventHandle == IntPtr.Zero || parentHandle == IntPtr.Zero)
        {
            if (eventHandle != IntPtr.Zero) CloseHandle(eventHandle);
            if (parentHandle != IntPtr.Zero) CloseHandle(parentHandle);
            PostMessage(_hwnd, WM_APP_CLOSE, IntPtr.Zero, IntPtr.Zero);
            return;
        }
        IntPtr[] handles = new IntPtr[] { eventHandle, parentHandle };
        WaitForMultipleObjects(2, handles, false, 15000);
        CloseHandle(eventHandle);
        CloseHandle(parentHandle);
        PostMessage(_hwnd, WM_APP_CLOSE, IntPtr.Zero, IntPtr.Zero);
    }

    [STAThread]
    static int Main(string[] args)
    {
        int width = int.Parse(Arg(args, "--width", "360"), CultureInfo.InvariantCulture);
        int height = int.Parse(Arg(args, "--height", "276"), CultureInfo.InvariantCulture);
        float scale = float.Parse(Arg(args, "--scale", "1"), CultureInfo.InvariantCulture);
        int theme = int.Parse(Arg(args, "--theme", "0"), CultureInfo.InvariantCulture);
        string assets = Arg(args, "--assets", "");
        string skinOut = Arg(args, "--skin", "");
        if (width < 120 || height < 100 || width > 2400 || height > 1800 || scale <= 0.25f || scale > 4.0f) return 2;

        Stream skinStream = null;
        if (String.IsNullOrEmpty(skinOut))
        {
            string resourceName = "BiliFlowSplash.skins.skin_" + theme + "_" + ((int)Math.Round(scale * 100.0)) + ".png";
            try
            {
                skinStream = Assembly.GetExecutingAssembly().GetManifestResourceStream(resourceName);
            }
            catch (Exception)
            {
                skinStream = null;
            }
        }
        Renderer renderer = new Renderer(width, height, scale, theme, assets, skinStream);
        if (!String.IsNullOrEmpty(skinOut))
        {
            using (Bitmap skin = renderer.StaticBitmap)
            {
                skin.Save(skinOut, ImageFormat.Png);
            }
            renderer.Dispose();
            return 0;
        }
        _renderer = renderer;
        _width = width;
        _height = height;
        _x = int.Parse(Arg(args, "--x", "0"), CultureInfo.InvariantCulture);
        _y = int.Parse(Arg(args, "--y", "0"), CultureInfo.InvariantCulture);
        string eventName = Arg(args, "--event", "");
        int parentPid = int.Parse(Arg(args, "--parent", "0"), CultureInfo.InvariantCulture);
        if (String.IsNullOrEmpty(eventName) || parentPid <= 0) return 3;

        EnableDpiAwareness();
        _animations = AnimationsEnabled();
        _clock = Stopwatch.StartNew();

        _wndProc = new WndProcDelegate(WndProc);
        WNDCLASSEX cls = new WNDCLASSEX();
        cls.cbSize = (uint)Marshal.SizeOf(typeof(WNDCLASSEX));
        cls.lpfnWndProc = _wndProc;
        cls.hInstance = GetModuleHandle(null);
        cls.lpszClassName = "BiliFlowSplashNativeV2";
        if (RegisterClassEx(ref cls) == 0) return 4;
        int exStyle = 0x00080000 | 0x00000080 | 0x08000000 | 0x00000008;
        _hwnd = CreateWindowEx(exStyle, "BiliFlowSplashNativeV2", "BiliFlow", unchecked((int)0x80000000),
            _x, _y, _width, _height, IntPtr.Zero, IntPtr.Zero, cls.hInstance, IntPtr.Zero);
        if (_hwnd == IntPtr.Zero) return 5;

        _screenDc = GetDC(IntPtr.Zero);
        _memDc = CreateCompatibleDC(_screenDc);
        BITMAPINFOHEADER info = new BITMAPINFOHEADER();
        info.biSize = (uint)Marshal.SizeOf(typeof(BITMAPINFOHEADER));
        info.biWidth = _width;
        info.biHeight = -_height;
        info.biPlanes = 1;
        info.biBitCount = 32;
        info.biCompression = 0;
        _dibBitmap = CreateDIBSection(_memDc, ref info, 0, out _dibBits, IntPtr.Zero, 0);
        if (_dibBitmap == IntPtr.Zero) return 6;
        _oldBitmap = SelectObject(_memDc, _dibBitmap);

        Bitmap first = renderer.Compose(0.0);
        CopyFrame(first);
        Present(255);
        ShowWindow(_hwnd, SW_SHOWNOACTIVATE);

        Thread watcher = new Thread(delegate()
        {
            try
            {
                WaitForClose(eventName, parentPid);
            }
            catch (Exception)
            {
                PostMessage(_hwnd, WM_APP_CLOSE, IntPtr.Zero, IntPtr.Zero);
            }
        });
        watcher.IsBackground = true;
        watcher.Start();

        if (_animations) SetTimer(_hwnd, new UIntPtr(1), ANIM_MS, IntPtr.Zero);

        MSG message;
        while (GetMessage(out message, IntPtr.Zero, 0, 0))
        {
            TranslateMessage(ref message);
            DispatchMessage(ref message);
        }
        try
        {
            SelectObject(_memDc, _oldBitmap);
            DeleteObject(_dibBitmap);
            DeleteDC(_memDc);
            ReleaseDC(IntPtr.Zero, _screenDc);
            if (_renderer != null) _renderer.Dispose();
        }
        catch (Exception)
        {
        }
        return 0;
    }

    sealed class Renderer : IDisposable
    {
        readonly int _width;
        readonly int _height;
        readonly float _scale;
        readonly Color _card;
        readonly Color _border;
        readonly Color _text;
        readonly Color _accent;
        Bitmap _staticBackground;
        readonly Bitmap _frame;
        readonly Graphics _graphics;
        readonly Bitmap _spriteSheet;
        Font _font;
        SolidBrush _textBrush;
        readonly int _margin;
        readonly float _radius;
        readonly int _mascotScale;
        readonly int _mascotX;
        readonly int _mascotY;
        readonly float _floatAmplitude;
        readonly int _dotRadius;
        readonly int _dotSpacing;
        readonly float _dotCenterY;
        static readonly double[] FrameDurations = new double[] { 1.6, 0.65, 0.08, 0.12, 0.08, 1.47 };
        const double FrameTotal = 4.0;

        public Renderer(int width, int height, float scale, int theme, string assets, Stream skinStream)
        {
            _width = width;
            _height = height;
            _scale = scale;
            Color[] cards = new Color[] {
                Color.FromArgb(255, 32, 30, 42), Color.FromArgb(255, 255, 255, 255),
                Color.FromArgb(255, 23, 24, 26), Color.FromArgb(255, 255, 255, 255) };
            Color[] borders = new Color[] {
                Color.FromArgb(255, 84, 77, 100), Color.FromArgb(255, 207, 200, 219),
                Color.FromArgb(255, 58, 61, 64), Color.FromArgb(255, 207, 211, 215) };
            Color[] texts = new Color[] {
                Color.FromArgb(255, 244, 241, 247), Color.FromArgb(255, 41, 36, 48),
                Color.FromArgb(255, 231, 233, 235), Color.FromArgb(255, 24, 25, 28) };
            Color[] accents = new Color[] {
                Color.FromArgb(255, 255, 121, 179), Color.FromArgb(255, 239, 95, 157),
                Color.FromArgb(255, 0, 174, 236), Color.FromArgb(255, 0, 174, 236) };
            int index = Math.Max(0, Math.Min(3, theme));
            _card = cards[index];
            _border = borders[index];
            _text = texts[index];
            _accent = accents[index];
            _margin = (int)Math.Round(20f * scale);
            _radius = 18f * scale;

            Bitmap providedSkin = null;
            if (skinStream != null)
            {
                try
                {
                    using (skinStream)
                    {
                        providedSkin = new Bitmap(skinStream);
                    }
                    if (providedSkin.Width != width || providedSkin.Height != height)
                    {
                        providedSkin.Dispose();
                        providedSkin = null;
                    }
                }
                catch (Exception)
                {
                    providedSkin = null;
                }
            }
            if (providedSkin != null)
            {
                _staticBackground = providedSkin;
            }
            else
            {
                _staticBackground = new Bitmap(width, height, PixelFormat.Format32bppPArgb);
                using (Graphics graphics = Graphics.FromImage(_staticBackground))
                {
                    graphics.SmoothingMode = SmoothingMode.AntiAlias;
                    graphics.InterpolationMode = InterpolationMode.HighQualityBicubic;
                    graphics.PixelOffsetMode = PixelOffsetMode.HighQuality;
                    graphics.TextRenderingHint = TextRenderingHint.AntiAliasGridFit;
                    graphics.Clear(Color.FromArgb(0, 0, 0, 0));
                    RectangleF card = new RectangleF(_margin, _margin, width - 2f * _margin, height - 2f * _margin);
                    using (GraphicsPath cardPath = RoundRect(card, _radius))
                    using (SolidBrush cardBrush = new SolidBrush(_card))
                    {
                        graphics.FillPath(cardBrush, cardPath);
                        using (Pen borderPen = new Pen(_border, Math.Max(1f, 1.2f * scale)))
                        {
                            borderPen.LineJoin = LineJoin.Round;
                            graphics.DrawPath(borderPen, cardPath);
                        }
                    }
                    int fontPixels = Math.Max(11, (int)Math.Round(31f * scale));
                    try
                    {
                        _font = new Font("Segoe UI", fontPixels, FontStyle.Bold, GraphicsUnit.Pixel);
                    }
                    catch (Exception)
                    {
                        _font = new Font(FontFamily.GenericSansSerif, fontPixels, FontStyle.Bold, GraphicsUnit.Pixel);
                    }
                    _textBrush = new SolidBrush(_text);
                    SizeF measured = graphics.MeasureString("BiliFlow", _font);
                    float textX = (width - measured.Width) / 2f;
                    float textY = _margin + 150f * scale - measured.Height * 0.10f;
                    graphics.DrawString("BiliFlow", _font, _textBrush, textX, textY);
                }
            }

            _mascotScale = Math.Max(1, (int)Math.Round(3f * scale));
            int mascotSize = 40 * _mascotScale;
            _mascotX = (width - mascotSize) / 2;
            _mascotY = _margin + (int)Math.Round(18f * scale);
            _floatAmplitude = 3f * scale;
            _dotRadius = Math.Max(2, (int)Math.Round(3f * scale));
            _dotSpacing = Math.Max(6, (int)Math.Round(16f * scale));
            _dotCenterY = _margin + 207f * scale;

            try
            {
                if (File.Exists(assets))
                {
                    _spriteSheet = new Bitmap(assets);
                    if (_spriteSheet.Width != 240 || _spriteSheet.Height != 40)
                    {
                        _spriteSheet.Dispose();
                        _spriteSheet = null;
                    }
                }
            }
            catch (Exception)
            {
                _spriteSheet = null;
            }
            _frame = new Bitmap(width, height, PixelFormat.Format32bppPArgb);
            _graphics = Graphics.FromImage(_frame);
            _graphics.SmoothingMode = SmoothingMode.AntiAlias;
            _graphics.InterpolationMode = InterpolationMode.NearestNeighbor;
            _graphics.PixelOffsetMode = PixelOffsetMode.Half;
            _graphics.TextRenderingHint = TextRenderingHint.AntiAliasGridFit;
        }

        static GraphicsPath RoundRect(RectangleF rect, float radius)
        {
            GraphicsPath path = new GraphicsPath();
            float diameter = radius * 2f;
            if (diameter > rect.Width) diameter = rect.Width;
            if (diameter > rect.Height) diameter = rect.Height;
            path.AddArc(rect.X, rect.Y, diameter, diameter, 180f, 90f);
            path.AddArc(rect.Right - diameter, rect.Y, diameter, diameter, 270f, 90f);
            path.AddArc(rect.Right - diameter, rect.Bottom - diameter, diameter, diameter, 0f, 90f);
            path.AddArc(rect.X, rect.Bottom - diameter, diameter, diameter, 90f, 90f);
            path.CloseFigure();
            return path;
        }

        public Bitmap StaticBitmap
        {
            get { return _staticBackground; }
        }

        public Bitmap Compose(double seconds)
        {
            _graphics.Clear(Color.FromArgb(0, 0, 0, 0));
            _graphics.DrawImageUnscaled(_staticBackground, 0, 0);
            int mascotSize = 40 * _mascotScale;
            if (_spriteSheet != null)
            {
                double timeMs = (seconds * 1000.0) % (FrameTotal * 1000.0);
                double position = timeMs;
                int frameIndex = 0;
                for (frameIndex = 0; frameIndex < FrameDurations.Length; frameIndex++)
                {
                    double duration = FrameDurations[frameIndex] * 1000.0;
                    if (position < duration) break;
                    position -= duration;
                }
                if (frameIndex >= FrameDurations.Length) frameIndex = FrameDurations.Length - 1;
                int offset = 0;
                if (_animations)
                {
                    offset = (int)Math.Round(Math.Sin(seconds * 2.0 * Math.PI / 2.6) * _floatAmplitude);
                }
                Rectangle source = new Rectangle(frameIndex * 40, 0, 40, 40);
                Rectangle destination = new Rectangle(_mascotX, _mascotY + offset, mascotSize, mascotSize);
                _graphics.DrawImage(_spriteSheet, destination, source, GraphicsUnit.Pixel);
            }
            for (int i = 0; i < 3; i++)
            {
                int alpha;
                if (_animations)
                {
                    double phase = (seconds % 1.35) / 1.35;
                    double value = Math.Sin(2.0 * Math.PI * (phase - i / 3.0));
                    if (value < 0.0) value = 0.0;
                    int level = (int)Math.Round(4 + 11 * value);
                    alpha = (int)Math.Round(45 + 210 * level / 15.0);
                }
                else
                {
                    alpha = 171;
                }
                float centerX = _width / 2f + (i - 1) * _dotSpacing;
                float x = centerX - _dotRadius;
                float y = _dotCenterY - _dotRadius;
                using (SolidBrush dotBrush = new SolidBrush(Color.FromArgb(alpha, _accent)))
                {
                    _graphics.FillEllipse(dotBrush, x, y, _dotRadius * 2, _dotRadius * 2);
                }
            }
            return _frame;
        }

        public void Dispose()
        {
            try { _graphics.Dispose(); } catch (Exception) { }
            try { _frame.Dispose(); } catch (Exception) { }
            try { _staticBackground.Dispose(); } catch (Exception) { }
            try { if (_textBrush != null) _textBrush.Dispose(); } catch (Exception) { }
            try { if (_font != null) _font.Dispose(); } catch (Exception) { }
            try { if (_spriteSheet != null) _spriteSheet.Dispose(); } catch (Exception) { }
        }
    }
}
