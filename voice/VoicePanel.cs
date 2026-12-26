using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Drawing.Text;
using System.Globalization;

namespace GanyuChat {
    // The panel is a cached transparent bitmap on the avatar's existing layer.
    // No extra window, timer, browser render or hit target.
    internal sealed class VoicePanel : IDisposable {
        public Bitmap Image {get; private set;}
        VoiceMeter.Snapshot last;
        string lastState;
        int lastWidth,lastDelay;
        double lastScale;
        public bool Update(int avatarWidth,double dpi,VoiceMeter.Snapshot sample,string state,int ms){
            if(Image!=null && sample==last && state==lastState && ms==lastDelay &&
                lastWidth==avatarWidth && lastScale==dpi)return false;
            int width=(int)Math.Round(Math.Min(248, Math.Max(166,avatarWidth/dpi*.975))*dpi);
            Bitmap rendered=Draw(width,(float)dpi,sample,state,ms);
            Dispose();
            Image=rendered;
            last=sample;lastState=state;lastDelay=ms;lastWidth=avatarWidth;lastScale=dpi;
            return true;
        }
        public void Dispose(){
            if(Image!=null) Image.Dispose();
            Image=null;
            last=null;
        }
        static readonly Color Main=Color.FromArgb(250,252,255), Secondary=Color.FromArgb(196,213,238);
        static readonly Color Muted=Color.FromArgb(169,190,221);
        static readonly CultureInfo Inv=CultureInfo.InvariantCulture;
        static string Memory(long? n,bool small){
            if(!n.HasValue)return "—";
            double gib=n.Value/1073741824d;
            if(gib>0 && gib<.1)return "<0.1";
            return gib.ToString(small||gib>=10?"0.0":"0.00",Inv);
        }
        static string Load(double? v){
            if(!v.HasValue || double.IsNaN(v.Value))return "—";
            if(v.Value>0 && v.Value<.1)return "<0.1";
            return Math.Max(0,Math.Min(100,v.Value)).ToString(v.Value<10?"0.#":"0",Inv);
        }
        static string Label(string state){
            switch(state){
                case "starting":return "语音预热";
                case "loading":return "正在合成";
                case "playing":return "正在朗读";
                case "draining":return "语音切换";
                case "muted":return "已静音";
                case "paused":return "游戏中";
                case "error":return "语音异常";
                case "idle":return "未启动";
                default:return "语音待机";
            }
        }
        static GraphicsPath Rounded(float x,float y,float w,float h,float r){
            float d=r*2;
            var p=new GraphicsPath();
            p.AddArc(x,y,d,d,180,90);p.AddArc(x+w-d,y,d,d,270,90);
            p.AddArc(x+w-d,y+h-d,d,d,0,90);p.AddArc(x,y+h-d,d,d,90,90);
            p.CloseFigure();return p;
        }

        sealed class Ink : IDisposable {
            readonly Graphics g;
            readonly float s;
            readonly StringFormat format=(StringFormat)StringFormat.GenericTypographic.Clone();
            readonly Font small,main,number,unit,delay;
            public Ink(Graphics canvas,float scale,bool compact){
                g=canvas;s=scale;
                format.FormatFlags|=StringFormatFlags.NoWrap;
                format.LineAlignment=StringAlignment.Center;
                small=new Font("Microsoft YaHei UI",(compact?11f:11.2f)*s,FontStyle.Regular,GraphicsUnit.Pixel);
                main=new Font("Microsoft YaHei UI",(compact?11.2f:12f)*s,FontStyle.Bold,GraphicsUnit.Pixel);
                number=new Font("Segoe UI Semibold",(compact?13.1f:15.7f)*s,FontStyle.Regular,GraphicsUnit.Pixel);
                unit=new Font("Segoe UI",(compact?9.4f:10.1f)*s,FontStyle.Regular,GraphicsUnit.Pixel);
                delay=new Font("Segoe UI Semibold",(compact?12.1f:13f)*s,FontStyle.Regular,GraphicsUnit.Pixel);
            }
            float Width(string t,Font f){
                return t.Length==0 ? 0 : g.MeasureString(t,f,1000,format).Width/s;
            }
            void Text(string t,Font font,Color c,float x,float y){
                using(var brush=new SolidBrush(c))
                    g.DrawString(t,font,brush,(float)Math.Round(x*s),y*s,format);
            }
            public void Header(string state,int ms,float w,bool compact){
                var color=state=="error"?Color.FromArgb(255,153,151):
                  state=="muted"||state=="idle"||state=="paused"?Muted:
                  state=="starting"||state=="loading"?Color.FromArgb(255,212,140):
                  state=="playing"?Color.FromArgb(119,247,211):Color.FromArgb(151,214,255);
                float y=compact?14f:15f;
                float x=compact?10.5f:14f;
                using(var pen=new Pen(color,1.95f*s)){
                    pen.StartCap=pen.EndCap=LineCap.Round;
                    float[] bars=state=="playing"?new float[]{3,10,6,12,3}:new float[]{2,6,11,6,2};
                    for(int i=0;i<bars.Length;i++)
                        g.DrawLine(pen,(x+i*3.25f)*s,(y-bars[i]/2)*s,(x+i*3.25f)*s,(y+bars[i]/2)*s);
                }
                Text(Label(state),main,Main,x+20,y);
                string time=ms<=0?"—":ms>=10000?(ms/1000d).ToString("0.#",Inv):ms.ToString(Inv);
                string suffix=ms<=0?"":ms>=10000?"s":"ms";
                float right=w-(compact?10:14);
                float ux=right-Width(suffix,unit);
                float vx=ux-Width(time,delay)-(suffix.Length>0?2:0);
                Text("首段",small,Secondary,vx-Width("首段",small)-4,y);
                Text(time,delay,Main,vx,y-.3f);
                Text(suffix,unit,Secondary,ux,y+.7f);
            }
            public void Value(string label,string value,string suffix,float x,float y,float width,bool compact){
                if(value=="—")suffix="";
                var f=label=="GPU"||label=="CPU"?delay:small;
                float textWidth=Width(value,number);
                float unitWidth=Width(suffix,unit);
                float gap=suffix=="%"?.8f:suffix==""?0:2;
                float left;
                if(compact){
                    Text(label,small,Secondary,x,y);
                    left=x+width-textWidth-unitWidth-gap;
                }else{
                    Text(label,f,Secondary,x+(width-Width(label,f))/2,y-18.4f);
                    left=x+(width-textWidth-unitWidth-gap)/2;
                }
                Text(value,number,Main,left,y);
                Text(suffix,unit,Secondary,left+textWidth+gap,y+1.5f);
            }
            public void Dispose(){
                small.Dispose();main.Dispose();number.Dispose();unit.Dispose();delay.Dispose();format.Dispose();
            }
        }
        static Bitmap Draw(int width,float scale,VoiceMeter.Snapshot sample,string state,int ms){
            float w=width/scale;
            bool compact=w<221;
            int height=(int)Math.Round((compact?73:78)*scale);
            var b=new Bitmap(width,height,PixelFormat.Format32bppPArgb);
            using(var g=Graphics.FromImage(b)){
                g.SmoothingMode=SmoothingMode.AntiAlias;
                g.TextRenderingHint=TextRenderingHint.AntiAliasGridFit;
                g.CompositingMode=CompositingMode.SourceOver;
                using(var path=Rounded(.8f*scale,.8f*scale,width-1.6f*scale,height-1.6f*scale,12*scale))
                using(var fill=new LinearGradientBrush(new PointF(0,0),new PointF(width,height),
                    Color.FromArgb(240,36,49,76),Color.FromArgb(239,24,30,52)))
                using(var rim=new Pen(Color.FromArgb(145,151,181,225),Math.Max(1,.8f*scale))){
                    g.FillPath(fill,path);
                    g.DrawPath(rim,path);
                }
                using(var line=new Pen(Color.FromArgb(56,167,196,236),Math.Max(1,.7f*scale)))
                using(var ink=new Ink(g,scale,compact)){
                    ink.Header(state,ms,w,compact);
                    float y=(compact?26:29)*scale;
                    g.DrawLine(line,10*scale,y,width-10*scale,y);
                    long? vram=sample==null?null:sample.Vram, ram=sample==null?null:sample.Ram;
                    double? cpu=sample==null?null:sample.Cpu, gpu=sample==null?null:sample.Gpu;
                    if(compact){
                        float middle=w*.535f;
                        g.DrawLine(line,middle*scale,32*scale,middle*scale,65*scale);
                        ink.Value("显存",Memory(vram,true),"GiB",10,38,middle-17,true);
                        ink.Value("内存",Memory(ram,true),"GiB",10,57,middle-17,true);
                        ink.Value("GPU",Load(gpu),"%",middle+7,38,w-middle-17,true);
                        ink.Value("CPU",Load(cpu),"%",middle+7,57,w-middle-17,true);
                    }else{
                        float step=(w-8)/4;
                        for(int i=1;i<4;i++)g.DrawLine(line,(4+step*i)*scale,39*scale,(4+step*i)*scale,67*scale);
                        ink.Value("显存",Memory(vram,false),"GiB",4,61,step,false);
                        ink.Value("内存",Memory(ram,false),"GiB",4+step,61,step,false);
                        ink.Value("GPU",Load(gpu),"%",4+2*step,61,step,false);
                        ink.Value("CPU",Load(cpu),"%",4+3*step,61,step,false);
                    }
                }
            }
            return b;
        }
    }
}
