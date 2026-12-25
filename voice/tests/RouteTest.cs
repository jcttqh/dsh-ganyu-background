using System;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
using System.Diagnostics;
using System.Web.Script.Serialization;
namespace GanyuChat {
    // Interactive silent fixture driven from DshBridge/route-test.mjs.
    class RouteTest {
        public static int Main(string[] args) {
            if(args.Length<1 || !args[0].StartsWith("GanyuVoice-Test-"))return 2;
            var sample=args.Length==2 && args[1]=="--sample";
            Directory.SetCurrentDirectory(AppDomain.CurrentDomain.BaseDirectory);
            var clock=Stopwatch.StartNew();
            var stats=new{enabled=true,state="standby",ramBytes=865600000,firstMs=550};
            var json=new JavaScriptSerializer();
            using(var pipe=new HarnessLink(args[0]))
            using(var a=new Actor(true,null,new Speech(true,Path.GetFullPath(sample?@"tests\MockSample.ps1":@"tests\MockVoice.ps1"),Path.GetFullPath(@"tests\MockStandard.ps1")))) {
                bool codex=false, harness=true;
                var read=Task.Run(()=>Console.ReadLine());
                while(clock.ElapsedMilliseconds<50000){
                    string cmd=null;
                    if(read.IsCompleted){
                        cmd=read.Result;
                        if(cmd==null||cmd=="quit")return 0;
                        if(cmd=="codex" || cmd=="harness" || cmd=="other") {
                            codex=cmd=="codex";harness=cmd=="harness";
                        }
                        if(cmd.StartsWith("reply") || cmd.StartsWith("start/") || cmd.StartsWith("stop/")){
                            int slash=cmd.IndexOf('/');
                            a.Input.Events.Enqueue(new MessageEvent{
                                type=cmd.StartsWith("start/")?"UserPromptSubmit":cmd.StartsWith("stop/")?"Interrupt":"Stop",
                                turn=slash<0?cmd:cmd.Substring(slash+1),source="session",text="你好，今天辛苦啦。"});
                        }
                        if(cmd=="mute"||cmd=="unmute")a.Muted=cmd=="mute";
                        read=Task.Run(()=>Console.ReadLine());
                    }
                    a.Route(codex,harness,pipe,stats,false);
                    using(var pic=a.Render.Frame()){}
                    if(cmd!=null)Console.WriteLine(json.Serialize(new{owner=a.Owner,mode=a.Mode,worker=a.Voice.WorkerId,
                        count=pipe.Count,busy=a.Voice.Busy,played=a.Voice.Played,frames=pipe.Frames,render=a.Render.Status,
                        ready=pipe.Connected,focused=pipe.Focus>0,firstMs=a.Voice.FirstAudioMs,mouth=a.MouthFrames}));
                    Thread.Sleep(15);
                }
                return 3;
            }
        }
    }
}
