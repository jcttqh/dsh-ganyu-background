using System;
using System.Text;
using System.Threading;
using System.Diagnostics;
using System.IO;
using System.Web.Script.Serialization;

namespace GanyuChat {
    class Integration {
        static void Check(bool ok,string what){if(!ok)throw new Exception(what);}
        static Actor actor;
        static bool open,spoke,nod;
        static int animated;
        static Stopwatch time=Stopwatch.StartNew();
        static void Pump(int ms, bool visible=true){
            var until=time.ElapsedMilliseconds+ms;
            do{
                actor.Step(visible);
                using(var pic=actor.Render.Frame())if(pic!=null){
                    Check(pic.GetPixel(0,0).A==0 && pic.GetPixel(167,167).A>180,"alpha");
                    animated++;
                }
                if(actor.Voice.Mouth>.25)open=true;
                if(actor.Mode=="speaking")spoke=true;
                if(actor.Mode=="done")nod=true;
                Thread.Sleep(20);
            }while(time.ElapsedMilliseconds<until);
        }
        static void Send(string kind,string turn,string text="",bool foreign=false,bool visible=true){
            string thread=Bridge.Name.Substring(10);
            var input=new{session_id=foreign?"unrelated":thread,cwd=Path.GetFullPath("..").TrimEnd('\\'),
                hook_event_name=kind,turn_id=turn,prompt="never read this",last_assistant_message=text};
            var p=new ProcessStartInfo(Environment.GetEnvironmentVariable("GANYU_NODE") ?? "node.exe","hook.cjs --test"){
                UseShellExecute=false,RedirectStandardInput=true,RedirectStandardOutput=true,CreateNoWindow=true
            };
            int count=actor.Input.Count;
            using(var child=Process.Start(p)){
                var bytes=Encoding.UTF8.GetBytes(new JavaScriptSerializer().Serialize(input));
                child.StandardInput.BaseStream.Write(bytes,0,bytes.Length);
                child.StandardInput.Close();
                Check(child.WaitForExit(2800)&&child.ExitCode==0&&child.StandardOutput.ReadToEnd().Trim()==(kind=="Stop"?"{}":""),"relay");
            }
            Pump(125,visible);
            Check(actor.Input.Count==count+(foreign?0:1),"received "+kind+" "+actor.Input.Status+" "+actor.Input.Count);
        }
        static string Event(string kind,string turn,string root,string text=""){
            var json=new JavaScriptSerializer();
            return json.Serialize(new{timestamp="2026-12-25T15:28:22.396Z",ordinal=8318,type="event_msg",
                payload=new{type=kind,root_turn_id=root,turn_id=turn,last_agent_message=text}})+"\n";
        }
        public static int Main(string[] args){
            Directory.SetCurrentDirectory(AppDomain.CurrentDomain.BaseDirectory);
            string fixture=Path.Combine("tests",Guid.NewGuid().ToString("N")+".test.jsonl");
            File.WriteAllText(fixture,Event("task_complete","past","past","past"));
            try{
                // --gpu drives the real engine with synthetic events. Playback stays muted.
                bool gpu=Array.IndexOf(args,"--gpu")>=0;
                using(actor=new Actor(true,fixture,gpu?new Speech(true):new Speech(true,
                    Path.GetFullPath(@"tests\MockVoice.ps1"),Path.GetFullPath(@"tests\MockStandard.ps1")))){
                    for(int i=0;i<100&&actor.Input.Status!="ready";i++)Pump(25);
                    Check(actor.Input.Status=="ready","pipe "+actor.Input.Status);
                    for(int i=0;i<180 && animated<2;i++)Pump(80);
                    Check(animated>=2,"render "+actor.Render.Status+" "+actor.Render.Reason);
                    if(args.Length>0 && args[0]=="--render"){Console.WriteLine("PASS renderer");return 0;}
                    Check(actor.Input.Local.Status=="ready" && actor.Input.Count==0,"skip backlog");
                    File.AppendAllText(fixture,Event("task_complete","child","other","ignore")+
                        Event("user_message","a","a","ignore")+Event("task_started","a","a"));
                    Pump(370);
                    Check(actor.Mode=="thinking","thinking");
                    Check(actor.Input.Local.Count==1,"local start");
                    Send("UserPromptSubmit","a");
                    Send("Stop","a","");
                    string final=Event("task_complete","a","a","你好，今天辛苦啦。");
                    File.AppendAllText(fixture,final.TrimEnd());
                    Pump(300);
                    Check(actor.Input.Local.Count==1,"torn line");
                    File.AppendAllText(fixture,"\n");
                    Pump(350);
                    Check(actor.Input.Local.Count==2 && actor.Origin=="session","auto final");
                    Check(actor.Mood=="warm","mood");
                    for(int i=0;i<(gpu?1750:340)&&!nod;i++)Pump(80);
                    if(gpu){
                        Check(!actor.Voice.Fallback && actor.Voice.Actual=="hq","unexpected fallback "+actor.Voice.Reason);
                        Check(spoke && open && nod && actor.Voice.Played==1,"first sentence "+actor.Voice.Status);
                        int id=actor.Voice.WorkerId;
                        var turnStart=time.ElapsedMilliseconds;
                        File.AppendAllText(fixture,Event("task_started","b","b")+Event("task_complete","b","b",
                            "你回来啦，今天也辛苦了，要不要和我一起去璃月港散散步，看看夜景呢？今天的任务已经完成了。"));
                        // The last nod stays on screen until the next start event arrives.
                        for(int i=0;i<50 && actor.Input.Local.Count<4;i++)Pump(60);
                        Pump(100);
                        Check(actor.Input.Local.Count==4,"second event missing");
                        nod=false;
                        while(actor.Voice.Played<2 && time.ElapsedMilliseconds-turnStart<14000) Pump(24);
                        Check(actor.Voice.Played==2 && actor.Voice.Question,"warm question");
                        Console.WriteLine("Warm final event to first queued audio ms="+(time.ElapsedMilliseconds-turnStart)
                            +" speech request to first block ms="+actor.Voice.FirstAudioMs);
                        for(int i=0;i<1100&&!nod;i++)Pump(80);
                        Check(nod && actor.Voice.Played>=3 && actor.Voice.WorkerId==id && !actor.Voice.Fallback,
                            "continuous high-quality voice status="+actor.Result+" played="+actor.Voice.Played+" reason="+actor.Voice.Reason);
                        Check(actor.Voice.Underruns==0,"warm speech underrun");
                        Console.WriteLine("PASS local events, continuous HQ, mouth animation and nod. sentences="+actor.Voice.Played+" moving mouth frames="+actor.MouthFrames+" underruns="+actor.Voice.Underruns);
                        return 0;
                    }
                    Check(spoke && open && nod && actor.Voice.Played==1,"speech "+actor.Voice.Status);
                    Send("Stop","a","重复");
                    Check(!actor.Voice.Busy,"duplicate");
                    Send("Stop","b","不应触发",true);
                    Send("UserPromptSubmit","c");
                    Send("Stop","c","这段话在后台也能朗读。",false,false);
                    Check(actor.Voice.Busy && !actor.Waiting,"background start");
                    Pump(250);
                    Check(actor.Voice.Busy,"foreground");
                    Send("UserPromptSubmit","d");
                    Send("Stop","d","这是一段用于测试打断的语音。");
                    Pump(500);
                    Check(actor.Voice.Busy,"started");
                    Send("Interrupt","d");
                    Check(!actor.Voice.Busy,"interrupt");
                    actor.Muted=true;
                    Send("Stop","e","你好吗？");
                    Check(!actor.Voice.Busy && actor.Mode=="done","mute");
                    Console.WriteLine("PASS live tail, no backlog, partial lines, scope, relay, thinking, speech, mouth, nod, duplicate, foreign, background, interrupt, mute. frames="+animated);
                }
                return 0;
            } catch(Exception ex) {Console.Error.WriteLine("FAIL "+ex.Message);return 1;}
            finally{File.Delete(fixture);}
        }
    }
}
