using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;
using System.Windows.Forms;

namespace GanyuChat {
    internal sealed class Layer : Form {
        [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
        [DllImport("user32.dll")] static extern IntPtr GetAncestor(IntPtr w, int level);
        [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr w,out int pid);
        [DllImport("user32.dll")] static extern bool GetClientRect(IntPtr w, out Rect rect);
        [DllImport("user32.dll")] static extern bool ClientToScreen(IntPtr w, ref Point pt);
        [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr w);
        [DllImport("user32.dll")] static extern int GetWindowLong(IntPtr w,int key);
        [DllImport("user32.dll")] static extern IntPtr GetWindow(IntPtr w,int cmd);
        [DllImport("user32.dll")] static extern bool IsIconic(IntPtr w);
        [DllImport("user32.dll")] static extern uint GetDpiForWindow(IntPtr w);
        [DllImport("user32.dll")] static extern IntPtr WindowFromPoint(Point pt);
        [DllImport("user32.dll")] static extern bool SetProcessDpiAwarenessContext(IntPtr ctx);
        [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
        [DllImport("user32.dll",SetLastError=true)] static extern bool SetWindowPos(IntPtr w,IntPtr after,int x,int y,int cx,int cy,int flags);
        [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr w,int command);
        [DllImport("user32.dll")] static extern IntPtr GetDC(IntPtr w);
        [DllImport("user32.dll")] static extern int ReleaseDC(IntPtr w,IntPtr dc);
        [DllImport("gdi32.dll")] static extern IntPtr CreateCompatibleDC(IntPtr dc);
        [DllImport("gdi32.dll")] static extern IntPtr SelectObject(IntPtr dc,IntPtr h);
        [DllImport("gdi32.dll")] static extern bool DeleteObject(IntPtr h);
        [DllImport("gdi32.dll")] static extern bool DeleteDC(IntPtr dc);
        [DllImport("user32.dll")] static extern bool DestroyIcon(IntPtr icon);
        [DllImport("user32.dll", SetLastError=true)] static extern bool UpdateLayeredWindow(IntPtr hwnd,IntPtr screen,
            ref Point pos,ref Size size,IntPtr source,ref Point origin,int key,ref Blend blend,int flags);
        [StructLayout(LayoutKind.Sequential)] struct Rect { public int Left,Top,Right,Bottom; }
        [StructLayout(LayoutKind.Sequential,Pack=1)] struct Blend { public byte op,flags,opacity,alpha; }
        public static void SetupDpi() {
            try { SetProcessDpiAwarenessContext(new IntPtr(-4)); } catch(EntryPointNotFoundException) { SetProcessDPIAware(); }
        }
        public Layer() {
            FormBorderStyle=FormBorderStyle.None;
            TopMost=true;
            ShowInTaskbar=false;
            StartPosition=FormStartPosition.Manual;
            Text="甘雨 · Codex";
            SetStyle(ControlStyles.Selectable,false);
            CreateHandle();
        }
        protected override bool ShowWithoutActivation {get{return true;}}
        protected override CreateParams CreateParams {
            get {
                var p=base.CreateParams;
                p.ExStyle |= 0x80000 | 0x20 | 0x08000000 | 0x80 | 0x8; // layered, mouse transparent, no activate, tool window, topmost
                return p;
            }
        }
        protected override void WndProc(ref Message m) {
            if(m.Msg==0x84) {m.Result=new IntPtr(-1); return;}
            if(m.Msg==0x21) {m.Result=new IntPtr(3); return;}
            if(m.Msg==0x2e0) {m.Result=IntPtr.Zero; return;} // Always fit according to the host DPI.
            base.WndProc(ref m);
        }
        public bool ShownNow;
        public bool AboveHost, Pinned;
        public int LayerRepairs, PositionError;
        long nextCheck;
        public string Target="none";
        public string ClickThrough="pending";
        public int OpacityPct=76, DesiredWidth=245;
        public bool High,AutoFit=true;
        public Rectangle Placement;
        public double DpiScale = 1;
        public Bitmap Panel;
        public string PanelHit="off";
        public Rectangle PanelBounds {
            get {
                if(Panel==null) return Rectangle.Empty;
                // Keep the original avatar anchor, including on small windows.
                // Its upper 3% is empty even at the extremes of the head tilt.
                int x=Placement.Left+(Placement.Width-Panel.Width)/2;
                x=Math.Min(x,Placement.Right+(int)(3*DpiScale)-Panel.Width);
                return new Rectangle(x,Placement.Top+Placement.Width*3/100-Panel.Height,Panel.Width,Panel.Height);
            }
        }
        public Rectangle WindowBounds { get {return Panel==null?Placement:Rectangle.Union(Placement,PanelBounds);} }
        public int ActualOpacity;
        IntPtr host, checkedWindow;
        bool matches, harness;
        public bool HarnessForeground {get; private set;}
        int failedFrame;
        public int Failed {get{return failedFrame;}}
        public bool Locate() {
            HarnessForeground=false;
            IntPtr w=GetAncestor(GetForegroundWindow(),2);
            if(w==IntPtr.Zero || w==Handle || !IsWindowVisible(w) || IsIconic(w)) return false;
            if(checkedWindow!=w) {
                checkedWindow=w;
                matches=false;
                harness=false;
                Target="other";
                int pid;
                GetWindowThreadProcessId(w,out pid);
                try {
                    using(var p=Process.GetProcessById(pid)) {
                        string name=p.ProcessName.ToLowerInvariant();
                        matches=name=="chatgpt" || name=="codex";
                        harness=name=="deepseek harness" &&
                            String.Equals(Path.GetFileName(p.MainModule.FileName),"DeepSeek Harness.exe",StringComparison.OrdinalIgnoreCase);
                        if(harness)Target="harness";
                        if(matches) Target=name;
                    }
                } catch {return false;}
            }
            if(harness){HarnessForeground=true;return false;}
            if(!matches) return false;
            Rect rect;
            var start=Point.Empty;
            if(!GetClientRect(w,out rect)||!ClientToScreen(w,ref start))return false;
            double dpi=GetDpiForWindow(w)/96.0;
            if(dpi<.75 || dpi>6)dpi=1;
            DpiScale=dpi;
            double width=rect.Right/dpi, height=rect.Bottom/dpi;
            if(width<390 || height<370) return false;
            int gutter=(int)((width-1030)/2)-12;
            int dip=(int)Math.Min(AutoFit?Math.Min(Math.Max(146,gutter),DesiredWidth):DesiredWidth,height*.45);
            int d=(int)Math.Round(dip*dpi);
            int margin=(int)Math.Max(5, Math.Min(22, (gutter-dip)*.36));
            int y=High ? (int)(91*dpi) : (int)(rect.Bottom-Math.Min(height*.31,177)*dpi)-d;
            Placement=new Rectangle(start.X+rect.Right-d-(int)(margin*dpi),start.Y+y,d,d);
            ActualOpacity=AutoFit?Math.Min(OpacityPct, gutter<70 ? 44 : gutter<dip-12 ? 59 : 100):OpacityPct;
            if(host!=w) {host=w;nextCheck=0;AboveHost=false;}
            return true;
        }
        public void Conceal() {
            if(ShownNow || IsWindowVisible(Handle)) ShowWindow(Handle,0);
            ShownNow=false; AboveHost=false; Pinned=false; nextCheck=0;
        }
        // WS_VISIBLE and WindowFromPoint alone both give false positives if
        // the click-through actor is underneath the chat window.
        bool InFrontOfChat(){
            IntPtr w=host;
            for(int i=0;i<768 && w!=IntPtr.Zero;i++){
                w=GetWindow(w,3); // GW_HWNDPREV, towards the top
                if(w==Handle)return true;
            }
            return false;
        }
        public void Maintain(long now){
            if(now<nextCheck && ShownNow)return;
            if(host==IntPtr.Zero || GetAncestor(GetForegroundWindow(),2)!=host){
                Conceal();return;
            }
            nextCheck=now+400;
            ShownNow=IsWindowVisible(Handle);
            Pinned=(GetWindowLong(Handle,-20)&8)!=0;
            AboveHost=ShownNow && InFrontOfChat();
            if(!ShownNow || !AboveHost || !Pinned){
                // No activation, no movement, no resize. Only while this chat is foreground.
                // Leave WinForms' hidden owner in its own band (SWP_NOOWNERZORDER).
                // Moving the owner as well can leave this window below the host on success.
                int flags=0x200|0x10|0x2|0x1;
                if(!ShownNow)flags|=0x40;
                bool ok=SetWindowPos(Handle,new IntPtr(-1),0,0,0,0,flags);
                PositionError=ok?0:Marshal.GetLastWin32Error();
                LayerRepairs++;
                ShownNow=IsWindowVisible(Handle);
                Pinned=(GetWindowLong(Handle,-20)&8)!=0;
                AboveHost=ShownNow && InFrontOfChat();
            }
            var center=new Point(Placement.Left+Placement.Width/2,Placement.Top+Placement.Height/2);
            var under=GetAncestor(WindowFromPoint(center),2);
            ClickThrough=under==host?"host":under==Handle?"blocked":"other";
            if(Panel!=null){
                Rectangle r=PanelBounds;
                var at=GetAncestor(WindowFromPoint(new Point(r.Left+r.Width/2,r.Top+r.Height/2)),2);
                PanelHit=at==host?"host":at==Handle?"blocked":"other";
            }else PanelHit="off";
        }
        public Icon MakeIcon(Bitmap frame) {
            using(var image=new Bitmap(frame,64,64)) {
                IntPtr h=image.GetHicon();
                try {using(var icon=Icon.FromHandle(h)) return (Icon)icon.Clone();}
                finally { DestroyIcon(h); }
            }
        }
        internal Bitmap Compose(Bitmap image){
            var bounds=WindowBounds;
            var bitmap=new Bitmap(bounds.Width,bounds.Height,PixelFormat.Format32bppPArgb);
            using(Graphics g=Graphics.FromImage(bitmap)) {
                g.CompositingMode=CompositingMode.SourceCopy;
                g.InterpolationMode=InterpolationMode.HighQualityBilinear;
                Rectangle dst=Placement;
                dst.Offset(-bounds.Left,-bounds.Top);
                using(var attrs=new ImageAttributes()){
                    attrs.SetColorMatrix(new ColorMatrix { Matrix33=ActualOpacity/100f });
                    g.DrawImage(image,dst,0,0,image.Width,image.Height,GraphicsUnit.Pixel,attrs);
                }
                if(Panel!=null){
                    g.CompositingMode=CompositingMode.SourceOver;
                    var p=PanelBounds;
                    g.DrawImageUnscaled(Panel,p.Left-bounds.Left,p.Top-bounds.Top);
                }
            }
            return bitmap;
        }
        public void PaintFrame(Bitmap image) {
            Rectangle bounds=WindowBounds;
            Point pt=bounds.Location, origin=Point.Empty;
            var size=bounds.Size;
            using(var bitmap=Compose(image)) {
                var screen=GetDC(IntPtr.Zero);
                var dc=CreateCompatibleDC(screen);
                var hb=bitmap.GetHbitmap(Color.FromArgb(0));
                var old=SelectObject(dc,hb);
                try {
                    var blend=new Blend{alpha=1,opacity=255};
                    if(!UpdateLayeredWindow(Handle,screen,ref pt,ref size,dc,ref origin,0,ref blend,2)){
                        failedFrame=Marshal.GetLastWin32Error();
                        return;
                    }
                    failedFrame=0;
                } finally {
                    SelectObject(dc,old);
                    DeleteObject(hb);
                    DeleteDC(dc);
                    ReleaseDC(IntPtr.Zero,screen);
                }
            }
            if(GetAncestor(GetForegroundWindow(),2)!=host){Conceal();return;}
        }
    }
}
