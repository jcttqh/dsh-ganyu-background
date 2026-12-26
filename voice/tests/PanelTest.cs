using System;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;

namespace GanyuChat {
    // Render controlled sizes and states without showing a window or playing audio.
    static class PanelTest {
        static void Assert(bool value) { if(!value)throw new Exception("panel assertion"); }
        [STAThread] static void Main(string[] args){
            Layer.SetupDpi();
            using(var panel = new VoicePanel())
            using(var layer = new Layer())
            using(var image = args.Length==0 ? new Bitmap(336,336) : new Bitmap(args[0])){
                if(args.Length==0)image.SetPixel(168,168,Color.White);
                var sample=new VoiceMeter.Snapshot{Pid=1,Ram=3627470848L,Vram=7360692224L,Cpu=0,Gpu=0};
                int i=0;
                foreach(var item in new[]{245,145,195,315,245,145,146,245,195}){
                    double scale=new[]{1.5,1.5,1.0,1.25,1.0,1.0,1.75,2.0,1.5}[i];
                    string state=new[]{"standby","playing","loading","starting","muted","playing","error","playing","paused"}[i];
                    int d=(int)Math.Round(item*scale);
                    int ms=i==0?646:i==1?431:i==5?1236:i==7?499:0;
                    var data=state=="paused"?null:i==3?new VoiceMeter.Snapshot():i==0?sample:
                        new VoiceMeter.Snapshot{Vram=7360692224L,Ram=3627470848L,Gpu=53.61,Cpu=4.12};
                    var area=new Rectangle(1200-d,(int)(91*scale),d,d);
                    layer.Placement=area;
                    layer.ActualOpacity=d/scale<155?44:76;
                    layer.DpiScale=scale;
                    Assert(panel.Update(d,scale,data,state,ms));
                    Assert(!panel.Update(d,scale,data,state,ms));
                    layer.Panel=panel.Image;
                    Rectangle box=layer.WindowBounds,info=layer.PanelBounds;
                    Assert(box.Contains(area)&&box.Contains(info)&&box.Top>=0&&box.Right<=1200+5*scale);
                    using(var frame=layer.Compose(image)){
                        Assert(frame.Size==box.Size && frame.GetPixel(frame.Width/2,frame.Height/2).A<=195);
                        Assert(frame.GetPixel(info.Left-box.Left+info.Width/2,info.Height/2).A>210);
                        if(args.Length>1)frame.Save(Path.Combine(args[1],"stats-"+i+".png"),ImageFormat.Png);
                    }
                    layer.Panel=null;
                    Assert(layer.WindowBounds==area);
                    i++;
                }
                Console.WriteLine("PASS panel bounds, alpha, caching and disable across "+i+" layouts");
            }
        }
    }
}
